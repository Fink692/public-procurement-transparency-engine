"""OCDS parsing and idempotent normalization."""
from __future__ import annotations
import hashlib
import json
import csv
from io import StringIO
from datetime import datetime
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models import Amendment, Bid, Contract, Entity, IngestionJob, ProcurementRecord, RawPayload


def _date(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def releases_from(payload: dict) -> list[dict]:
    if "releases" in payload:
        return payload["releases"]
    if "records" in payload:
        return [release for record in payload["records"] for release in record.get("releases", [])]
    if "ocid" in payload:
        return [payload]
    raise ValueError("Expected OCDS release, release package, or record package")


def store_payload(db: Session, publisher_id: str, payload: dict, source_url: str | None = None) -> RawPayload:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    checksum = hashlib.sha256(encoded).hexdigest()
    existing = db.scalar(select(RawPayload).where(RawPayload.checksum == checksum))
    if existing:
        return existing
    raw = RawPayload(publisher_id=publisher_id, checksum=checksum, payload=payload, source_url=source_url,
                     schema_version=payload.get("version"))
    db.add(raw)
    db.flush()
    return raw


def entity(db: Session, publisher_id: str, party: dict, entity_type: str, release_id: str | None) -> Entity | None:
    if not party:
        return None
    identifier = party.get("id") or party.get("identifier", {}).get("id")
    identifier = identifier or party.get("name")
    if not identifier:
        return None
    obj = db.scalar(select(Entity).where(Entity.publisher_id == publisher_id, Entity.entity_type == entity_type,
                                         Entity.external_id == str(identifier)))
    if not obj:
        obj = Entity(publisher_id=publisher_id, entity_type=entity_type, external_id=str(identifier),
                     name=party.get("name") or str(identifier), identifiers=party.get("identifier", {}),
                     source_release_id=release_id)
        db.add(obj); db.flush()
    elif party.get("name"):
        obj.name = party["name"]
        obj.identifiers = party.get("identifier", obj.identifiers)
    return obj


def normalize_release(db: Session, publisher_id: str, release: dict) -> ProcurementRecord:
    ocid = release.get("ocid")
    if not ocid:
        raise ValueError("OCDS release is missing ocid")
    release_id = release.get("id")
    tender = release.get("tender", {})
    buyer = entity(db, publisher_id, release.get("buyer", {}), "buyer", release_id)
    record = db.scalar(select(ProcurementRecord).where(ProcurementRecord.publisher_id == publisher_id,
                                                        ProcurementRecord.ocid == ocid))
    if not record:
        record = ProcurementRecord(publisher_id=publisher_id, ocid=ocid)
        db.add(record); db.flush()
    record.title = tender.get("title") or record.title
    record.description = tender.get("description") or record.description
    record.status = tender.get("status") or record.status
    record.buyer_id = buyer.id if buyer else record.buyer_id
    record.category = next((x.get("classification", {}).get("id") for x in tender.get("items", []) if x.get("classification", {}).get("id")), None) or tender.get("mainProcurementCategory")
    record.location = tender.get("procuringEntity", {}).get("address", {}).get("region")
    value = tender.get("value", {})
    record.tender_value = value.get("amount", record.tender_value)
    record.tender_currency = value.get("currency", record.tender_currency)
    record.tender_date = _date(tender.get("tenderPeriod", {}).get("startDate")) or record.tender_date
    record.source_release_id = release_id

    parties = {p.get("id"): p for p in release.get("parties", [])}
    bid_details = release.get("bids", {}).get("details", [])
    for bid_data in bid_details:
        for party_ref in bid_data.get("tenderers", []):
            supplier = entity(db, publisher_id, parties.get(party_ref.get("id"), party_ref), "supplier", release_id)
            if supplier and not db.scalar(select(Bid).where(Bid.record_id == record.id, Bid.supplier_id == supplier.id)):
                amount = bid_data.get("value", {})
                db.add(Bid(record_id=record.id, supplier_id=supplier.id, value=amount.get("amount"), currency=amount.get("currency"), status=bid_data.get("status")))

    for award in release.get("awards", []):
        for supplier_ref in award.get("suppliers", []):
            supplier = entity(db, publisher_id, parties.get(supplier_ref.get("id"), supplier_ref), "supplier", release_id)
            for c in release.get("contracts", []):
                if c.get("awardID") and c["awardID"] != award.get("id"):
                    continue
                external_id = c.get("id") or award.get("id") or f"{ocid}:{supplier.id if supplier else 'unknown'}"
                contract = db.scalar(select(Contract).where(Contract.publisher_id == publisher_id, Contract.external_id == external_id))
                if not contract:
                    contract = Contract(publisher_id=publisher_id, record_id=record.id, external_id=external_id)
                    db.add(contract); db.flush()
                amount = c.get("value") or award.get("value", {})
                contract.supplier_id = supplier.id if supplier else contract.supplier_id
                contract.title = c.get("title") or award.get("title") or record.title
                contract.value = amount.get("amount", contract.value)
                contract.currency = amount.get("currency", contract.currency)
                contract.date_signed = _date(c.get("dateSigned")) or contract.date_signed
                contract.source_release_id = release_id
                for change in c.get("amendments", []):
                    if not db.scalar(select(Amendment).where(Amendment.contract_id == contract.id, Amendment.source_release_id == release_id)):
                        db.add(Amendment(contract_id=contract.id, rationale=change.get("rationale"), old_value=None,
                                         new_value=contract.value, date=_date(change.get("date")), source_release_id=release_id))
    return record


def process_job(db: Session, job_id: str) -> None:
    job = db.get(IngestionJob, job_id)
    if not job or not job.raw_payload_id:
        raise ValueError("ingestion job/payload not found")
    job.status = "processing"; job.attempts += 1; db.commit()
    try:
        raw = db.get(RawPayload, job.raw_payload_id)
        for release in releases_from(raw.payload):
            normalize_release(db, job.publisher_id, release)
            job.processed_releases += 1
        job.status = "complete"; job.error = None
        db.commit()
    except Exception as exc:
        db.rollback(); job = db.get(IngestionJob, job_id)
        job.status = "dead_letter" if job.attempts >= 3 else "failed"; job.error = str(exc)
        db.commit()
        raise


def federal_contract_releases(csv_text: str, limit: int = 1000) -> list[dict]:
    """Map Canada's official proactive-disclosure CSV into the engine's OCDS subset.

    The original columns are retained in the raw payload; this mapping only creates
    the common buyer/supplier/award/contract fields needed for transparent analysis.
    """
    releases = []
    for row in list(csv.DictReader(StringIO(csv_text.lstrip("\ufeff"))))[:limit]:
        reference = row.get("reference_number") or row.get("contract_number")
        vendor = row.get("vendor_name")
        buyer = row.get("buyer_name") or row.get("owner_org_title") or row.get("contracting_entity") or row.get("owner_org")
        if not reference or not vendor or not buyer:
            continue
        try:
            value = float((row.get("contract_value") or "0").replace(",", ""))
        except ValueError:
            value = 0
        release_id = f"canada-federal-{reference}"
        releases.append({"ocid": release_id, "id": release_id, "buyer": {"id": buyer, "name": buyer},
            "tender": {"title": row.get("description_en") or "Federal contract", "description": row.get("description_en"),
                       "mainProcurementCategory": row.get("commodity_type"), "value": {"amount": value, "currency": "CAD"},
                       "tenderPeriod": {"startDate": row.get("contract_date")}},
            "parties": [{"id": vendor, "name": vendor}],
            "awards": [{"id": reference, "suppliers": [{"id": vendor}], "value": {"amount": value, "currency": "CAD"}}],
            "contracts": [{"id": reference, "awardID": reference, "title": row.get("description_en") or "Federal contract",
                           "value": {"amount": value, "currency": "CAD"}, "dateSigned": row.get("contract_date")}],
        })
    return releases
