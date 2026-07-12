"""Deterministic graph/risk rules. Outputs are analyst review leads."""
from __future__ import annotations
import hashlib
from collections import Counter, defaultdict
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models import Amendment, Bid, Contract, Entity, Finding, GraphEdge, ProcurementRecord, RuleConfig

DEFAULTS = {
    "single_bid_repeat": {"minimum_awards": 3, "score": 65},
    "buyer_vendor_exclusivity": {"minimum_contracts": 4, "score": 60},
    "duplicate_contract": {"value_tolerance": 0.03, "score": 70},
    "cost_overrun": {"percent_threshold": 0.2, "score": 75},
    "vendor_concentration": {"share_threshold": 0.7, "minimum_contracts": 3, "score": 60},
    "related_party_award": {"min_confidence": 0.8, "score": 85},
}


def _config(db: Session, publisher_id: str, rule_id: str) -> tuple[dict, str, bool]:
    global_cfg = db.scalar(select(RuleConfig).where(RuleConfig.publisher_id.is_(None), RuleConfig.rule_id == rule_id))
    local = db.scalar(select(RuleConfig).where(RuleConfig.publisher_id == publisher_id, RuleConfig.rule_id == rule_id))
    cfg = {**DEFAULTS[rule_id], **(global_cfg.config if global_cfg else {}), **(local.config if local else {})}
    chosen = local or global_cfg
    return cfg, (chosen.version if chosen else "1"), (chosen.enabled if chosen else True)


def _severity(score: float) -> str:
    return "critical" if score >= 85 else "high" if score >= 70 else "medium" if score >= 50 else "low"


def _save(db: Session, publisher_id: str, rule_id: str, version: str, score: float, evidence: dict, records: list[str], entities: list[str]):
    key = hashlib.sha256(f"{rule_id}:{publisher_id}:{sorted(records)}:{sorted(entities)}".encode()).hexdigest()
    finding = db.scalar(select(Finding).where(Finding.publisher_id == publisher_id, Finding.dedupe_key == key))
    if not finding:
        finding = Finding(publisher_id=publisher_id, rule_id=rule_id, rule_version=version, dedupe_key=key,
                          risk_score=score, severity=_severity(score), evidence=evidence, source_records=records,
                          affected_entity_ids=entities)
        db.add(finding)
    else:
        finding.risk_score, finding.severity, finding.evidence = score, _severity(score), evidence


def score_publisher(db: Session, publisher_id: str) -> None:
    records = db.scalars(select(ProcurementRecord).where(ProcurementRecord.publisher_id == publisher_id)).all()
    contracts = db.scalars(select(Contract).where(Contract.publisher_id == publisher_id)).all()
    bids = db.scalars(select(Bid).join(ProcurementRecord).where(ProcurementRecord.publisher_id == publisher_id)).all()
    by_record = defaultdict(list)
    for bid in bids: by_record[bid.record_id].append(bid)

    # Same supplier repeatedly wins records with exactly one known bid.
    cfg, ver, enabled = _config(db, publisher_id, "single_bid_repeat")
    if enabled:
        wins = defaultdict(list)
        for contract in contracts:
            if contract.supplier_id and len(by_record[contract.record_id]) == 1:
                wins[contract.supplier_id].append(contract)
        for supplier, group in wins.items():
            if len(group) >= cfg["minimum_awards"]:
                _save(db, publisher_id, "single_bid_repeat", ver, cfg["score"],
                      {"message": "Repeated awards where the release contains one bid", "single_bid_awards": len(group)},
                      [x.record_id for x in group], [supplier])

    # Strong buyer-supplier exclusivity.
    cfg, ver, enabled = _config(db, publisher_id, "buyer_vendor_exclusivity")
    if enabled:
        rec_by_id = {r.id: r for r in records}; pairs = defaultdict(list)
        for contract in contracts:
            buyer = rec_by_id.get(contract.record_id).buyer_id if rec_by_id.get(contract.record_id) else None
            if buyer and contract.supplier_id: pairs[(buyer, contract.supplier_id)].append(contract)
        for (buyer, supplier), group in pairs.items():
            if len(group) >= cfg["minimum_contracts"]:
                _save(db, publisher_id, "buyer_vendor_exclusivity", ver, cfg["score"],
                      {"message": "Buyer-supplier pair has repeated awards", "award_count": len(group)},
                      [x.record_id for x in group], [buyer, supplier])

    # Same supplier and title/value indicate potentially duplicate contracts.
    cfg, ver, enabled = _config(db, publisher_id, "duplicate_contract")
    if enabled:
        groups = defaultdict(list)
        for c in contracts:
            if c.supplier_id and c.title and c.value is not None: groups[(c.supplier_id, c.title.strip().lower())].append(c)
        for (supplier, _), group in groups.items():
            for i, left in enumerate(group):
                for right in group[i + 1:]:
                    if abs(left.value - right.value) <= max(left.value, right.value) * cfg["value_tolerance"]:
                        _save(db, publisher_id, "duplicate_contract", ver, cfg["score"],
                              {"message": "Same supplier has near-identical contract title and value", "values": [left.value, right.value]},
                              [left.record_id, right.record_id], [supplier])

    # Contract amendments are compared against tender value where present.
    cfg, ver, enabled = _config(db, publisher_id, "cost_overrun")
    if enabled:
        rec_by_id = {r.id: r for r in records}
        for c in contracts:
            baseline = rec_by_id.get(c.record_id).tender_value if rec_by_id.get(c.record_id) else None
            amendments = db.scalars(select(Amendment).where(Amendment.contract_id == c.id)).all()
            if baseline and c.value and amendments and (c.value - baseline) / baseline >= cfg["percent_threshold"]:
                pct = (c.value - baseline) / baseline
                _save(db, publisher_id, "cost_overrun", ver, cfg["score"],
                      {"message": "Amended contract exceeds tender value", "tender_value": baseline, "current_value": c.value, "overrun_percent": pct},
                      [c.record_id], [x for x in [c.supplier_id] if x])

    cfg, ver, enabled = _config(db, publisher_id, "vendor_concentration")
    if enabled:
        total = sum(c.value or 0 for c in contracts)
        vendor_values = Counter()
        vendor_records = defaultdict(list)
        for c in contracts:
            if c.supplier_id: vendor_values[c.supplier_id] += c.value or 0; vendor_records[c.supplier_id].append(c)
        for supplier, amount in vendor_values.items():
            share = amount / total if total else 0
            if share >= cfg["share_threshold"] and len(vendor_records[supplier]) >= cfg["minimum_contracts"]:
                _save(db, publisher_id, "vendor_concentration", ver, cfg["score"],
                      {"message": "Supplier accounts for a high share of publisher contract value", "spend_share": share, "contract_value": amount},
                      [x.record_id for x in vendor_records[supplier]], [supplier])

    cfg, ver, enabled = _config(db, publisher_id, "related_party_award")
    if enabled:
        edges = db.scalars(select(GraphEdge).where(GraphEdge.publisher_id == publisher_id, GraphEdge.confidence >= cfg["min_confidence"])).all()
        awarded = {c.supplier_id: c for c in contracts if c.supplier_id}
        for edge in edges:
            if edge.relationship_type in {"beneficial_owner", "related_party", "family_member"} and edge.to_entity_id in awarded:
                c = awarded[edge.to_entity_id]
                _save(db, publisher_id, "related_party_award", ver, cfg["score"],
                      {"message": "Externally sourced relationship touches an awarded supplier", "relationship": edge.relationship_type,
                       "provider": edge.provider, "confidence": edge.confidence, "source_reference": edge.source_reference},
                      [c.record_id], [edge.from_entity_id, edge.to_entity_id])
    db.commit()
