from __future__ import annotations
from contextlib import asynccontextmanager
from datetime import datetime
import hashlib
import hmac
import httpx
import html
import re
from typing import Any
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from prometheus_client import Counter, make_asgi_app
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from fastapi.staticfiles import StaticFiles
from app.config import settings
from app.database import Base, engine, get_db
from app.ingestion import federal_contract_releases, process_job, releases_from, store_payload
from app.models import Contract, Entity, Finding, GraphEdge, IngestionJob, ProcurementRecord, Publisher
from app.rules import score_publisher
from app.tasks import process_ingestion

REQUESTS = Counter("procurement_api_requests_total", "API requests", ["endpoint"])


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="Public Procurement Transparency Engine", version="0.2.0", lifespan=lifespan)
app.mount("/metrics", make_asgi_app())
app.mount("/dashboard", StaticFiles(directory="app/static", html=True), name="dashboard")


@app.middleware("http")
async def dashboard_cache_control(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/dashboard"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


def auth(x_api_key: str = Header(...)):
    if not hmac.compare_digest(x_api_key, settings.api_key):
        raise HTTPException(401, "Invalid API key")


class PublisherIn(BaseModel):
    name: str
    jurisdiction: str
    ocid_prefix: str | None = None
    feed_url: str | None = None
    polling_schedule: str | None = None


class UploadIn(BaseModel):
    publisher_id: str
    payload: dict[str, Any]
    source_url: str | None = None


class EdgeIn(BaseModel):
    publisher_id: str | None = None
    from_entity_id: str
    to_entity_id: str
    relationship_type: str
    provider: str
    source_reference: str
    confidence: float = Field(ge=0, le=1)


FEDERAL_CONTRACTS_CSV = "https://open.canada.ca/data/dataset/d8f85d91-7dec-4fd1-8055-483b77225d8b/resource/7f9b18ca-f627-4852-93d5-69adeb9437d6/download/load-contracts-2020-10-01.csv"


def retrieve_official_csv(url: str) -> str:
    response = httpx.get(url, timeout=60, follow_redirects=True)
    response.raise_for_status()
    text = response.text
    # Open Canada can return a signed Blob URL in a small HTML redirect page.
    if "<title>Redirecting" in text[:500]:
        match = re.search(r'href="([^"]+\.csv[^\"]*)"', text, flags=re.IGNORECASE)
        if not match:
            raise ValueError("Official source redirect did not contain a CSV URL")
        response = httpx.get(html.unescape(match.group(1)), timeout=60, follow_redirects=True)
        response.raise_for_status()
        text = response.text
    return text


def demo_releases(jurisdiction: str, buyer_name: str, supplier_name: str, multiplier: int) -> dict[str, Any]:
    """A deterministic local OCDS package for trying the product end to end."""
    releases = []
    for number, value in enumerate((120000, 121000, 119500, 280000, 340000), start=1):
        value *= multiplier
        winning_supplier = supplier_name if number < 4 else f"{jurisdiction}-open-market"
        title = "Road resurfacing" if number < 4 else "Water treatment equipment"
        releases.append({"ocid": f"ocds-{jurisdiction}-{number}", "id": f"{jurisdiction}-release-{number}",
            "buyer": {"id": jurisdiction, "name": buyer_name},
            "tender": {"title": title, "value": {"amount": value * .82, "currency": "CAD"}, "tenderPeriod": {"startDate": f"2025-0{number}-01T00:00:00Z"}},
            "parties": [{"id": winning_supplier, "name": winning_supplier.replace("-", " ").title()}],
            "bids": {"details": [{"tenderers": [{"id": winning_supplier}], "value": {"amount": value, "currency": "CAD"}}]},
            "awards": [{"id": f"{jurisdiction}-award-{number}", "suppliers": [{"id": winning_supplier}], "value": {"amount": value, "currency": "CAD"}}],
            "contracts": [{"id": f"{jurisdiction}-contract-{number}", "awardID": f"{jurisdiction}-award-{number}", "title": title, "value": {"amount": value, "currency": "CAD"}, "dateSigned": f"2025-0{number}-15T00:00:00Z"}]})
    return {"version": "1.1", "releases": releases}


@app.get("/health")
def health(): return {"status": "ok"}


@app.get("/ready")
def ready(db: Session = Depends(get_db)):
    """Readiness probe: confirms the database can accept a query."""
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(503, "database unavailable") from exc
    return {"status": "ready", "environment": settings.environment}


@app.post("/publishers", dependencies=[Depends(auth)])
def create_publisher(data: PublisherIn, db: Session = Depends(get_db)):
    if db.scalar(select(Publisher).where(Publisher.jurisdiction == data.jurisdiction)):
        raise HTTPException(409, "jurisdiction already exists")
    obj = Publisher(**data.model_dump()); db.add(obj); db.commit(); db.refresh(obj)
    return obj


@app.get("/publishers", dependencies=[Depends(auth)])
def publishers(db: Session = Depends(get_db)):
    return db.scalars(select(Publisher).order_by(Publisher.name)).all()


@app.post("/ingestions/upload", dependencies=[Depends(auth)])
def upload(data: UploadIn, db: Session = Depends(get_db)):
    if not db.get(Publisher, data.publisher_id): raise HTTPException(404, "publisher not found")
    try: releases_from(data.payload)
    except ValueError as exc: raise HTTPException(422, str(exc))
    raw = store_payload(db, data.publisher_id, data.payload, data.source_url)
    existing = db.scalar(select(IngestionJob).where(IngestionJob.raw_payload_id == raw.id))
    if existing: return {"job_id": existing.id, "status": existing.status, "deduplicated": True}
    job = IngestionJob(publisher_id=data.publisher_id, raw_payload_id=raw.id); db.add(job); db.commit(); db.refresh(job)
    if settings.ingest_synchronous:
        process_job(db, job.id); score_publisher(db, data.publisher_id)
    else:
        process_ingestion.delay(job.id)
    return {"job_id": job.id, "status": "queued", "deduplicated": False}


@app.post("/demo/bootstrap", dependencies=[Depends(auth)])
def bootstrap_demo(db: Session = Depends(get_db)):
    """Create a clearly labelled local demo dataset; it never contacts external systems."""
    dataset = [("demo-city", "Demo City Procurement", "example-roads", 1), ("demo-province", "Demo Provincial Works", "northern-infrastructure", 8), ("demo-health", "Demo Health Authority", "care-systems", 15)]
    publisher_ids = []
    for jurisdiction, name, supplier, multiplier in dataset:
        publisher = db.scalar(select(Publisher).where(Publisher.jurisdiction == jurisdiction))
        if not publisher:
            publisher = Publisher(name=name, jurisdiction=jurisdiction, ocid_prefix="ocds-demo")
            db.add(publisher); db.commit(); db.refresh(publisher)
        raw = store_payload(db, publisher.id, demo_releases(jurisdiction, name, supplier, multiplier), "local://demo/bootstrap")
        job = db.scalar(select(IngestionJob).where(IngestionJob.raw_payload_id == raw.id))
        if not job:
            job = IngestionJob(publisher_id=publisher.id, raw_payload_id=raw.id)
            db.add(job); db.commit(); db.refresh(job); process_job(db, job.id)
        score_publisher(db, publisher.id); publisher_ids.append(publisher.id)
    return {"publisher_ids": publisher_ids, "message": "Three demo public bodies and their spending records are loaded. Findings are simulated review leads."}


@app.post("/sources/canada/federal-contracts/import", dependencies=[Depends(auth)])
def import_federal_contracts(limit: int = Query(1000, ge=1, le=10000), db: Session = Depends(get_db)):
    """Import a bounded sample from Canada's official proactive contract disclosure CSV."""
    publisher = db.scalar(select(Publisher).where(Publisher.jurisdiction == "canada-federal"))
    if not publisher:
        publisher = Publisher(name="Government of Canada — Proactive Contract Disclosure", jurisdiction="canada-federal", ocid_prefix="ca-federal", feed_url=FEDERAL_CONTRACTS_CSV, polling_schedule="manual")
        db.add(publisher); db.commit(); db.refresh(publisher)
    try:
        csv_text = retrieve_official_csv(FEDERAL_CONTRACTS_CSV)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Unable to retrieve the official federal contracts feed") from exc
    payload = {"version": "canada-federal-contracts-v1", "releases": federal_contract_releases(csv_text, limit)}
    if not payload["releases"]:
        raise HTTPException(422, "The official source returned no usable contract records")
    raw = store_payload(db, publisher.id, payload, FEDERAL_CONTRACTS_CSV)
    job = db.scalar(select(IngestionJob).where(IngestionJob.raw_payload_id == raw.id))
    if not job:
        job = IngestionJob(publisher_id=publisher.id, raw_payload_id=raw.id)
        db.add(job); db.commit(); db.refresh(job); process_job(db, job.id)
    score_publisher(db, publisher.id)
    return {"publisher_id": publisher.id, "job_id": job.id, "imported_releases": len(payload["releases"]),
            "source_url": FEDERAL_CONTRACTS_CSV, "notice": "Federal disclosure data is unaudited and should be verified with the reporting entity."}


@app.get("/ingestions", dependencies=[Depends(auth)])
def ingestions(publisher_id: str | None = None, db: Session = Depends(get_db)):
    query = select(IngestionJob).order_by(IngestionJob.created_at.desc())
    if publisher_id: query = query.where(IngestionJob.publisher_id == publisher_id)
    return db.scalars(query).all()


@app.get("/findings", dependencies=[Depends(auth)])
def findings(publisher_id: str | None = None, status: str | None = None, limit: int = Query(50, le=100), cursor: str | None = None, db: Session = Depends(get_db)):
    query = select(Finding).order_by(Finding.created_at.desc()).limit(limit)
    if publisher_id: query = query.where(Finding.publisher_id == publisher_id)
    if status: query = query.where(Finding.status == status)
    if cursor: query = query.where(Finding.id < cursor)
    results = db.scalars(query).all()
    return {"items": results, "next_cursor": results[-1].id if len(results) == limit else None}


@app.get("/findings/{finding_id}", dependencies=[Depends(auth)])
def finding(finding_id: str, db: Session = Depends(get_db)):
    result = db.get(Finding, finding_id)
    if not result: raise HTTPException(404, "finding not found")
    return result


@app.get("/findings/{finding_id}/evidence", dependencies=[Depends(auth)])
def finding_evidence(finding_id: str, db: Session = Depends(get_db)):
    result = db.get(Finding, finding_id)
    if not result: raise HTTPException(404, "finding not found")
    records = db.scalars(select(ProcurementRecord).where(ProcurementRecord.id.in_(result.source_records))).all()
    entities = db.scalars(select(Entity).where(Entity.id.in_(result.affected_entity_ids))).all()
    contracts = db.scalars(select(Contract).where(Contract.record_id.in_(result.source_records))).all()
    publisher = db.get(Publisher, result.publisher_id)
    return {"finding": result, "publisher": publisher, "records": records, "entities": entities, "contracts": contracts,
            "review_note": "This evidence supports analyst review only. It does not establish corruption or wrongdoing."}


@app.patch("/findings/{finding_id}", dependencies=[Depends(auth)])
def update_finding(finding_id: str, status: str, db: Session = Depends(get_db)):
    if status not in {"open", "reviewed", "dismissed"}: raise HTTPException(422, "invalid finding status")
    result = db.get(Finding, finding_id)
    if not result: raise HTTPException(404, "finding not found")
    result.status = status; db.commit(); return result


@app.get("/contracts", dependencies=[Depends(auth)])
def contracts(publisher_id: str, supplier_id: str | None = None, db: Session = Depends(get_db)):
    query = select(Contract).where(Contract.publisher_id == publisher_id)
    if supplier_id: query = query.where(Contract.supplier_id == supplier_id)
    return db.scalars(query.order_by(Contract.date_signed.desc())).all()


@app.get("/vendors", dependencies=[Depends(auth)])
def vendors(publisher_id: str, db: Session = Depends(get_db)):
    return db.scalars(select(Entity).where(Entity.publisher_id == publisher_id, Entity.entity_type == "supplier")).all()


@app.get("/buyers", dependencies=[Depends(auth)])
def buyers(publisher_id: str, db: Session = Depends(get_db)):
    return db.scalars(select(Entity).where(Entity.publisher_id == publisher_id, Entity.entity_type == "buyer")).all()


@app.post("/relationships", dependencies=[Depends(auth)])
def relationship(data: EdgeIn, db: Session = Depends(get_db)):
    if not db.get(Entity, data.from_entity_id) or not db.get(Entity, data.to_entity_id): raise HTTPException(404, "entity not found")
    edge = GraphEdge(**data.model_dump(), retrieved_at=datetime.utcnow()); db.add(edge); db.commit(); return edge


@app.get("/entities/{entity_id}/graph", dependencies=[Depends(auth)])
def graph(entity_id: str, db: Session = Depends(get_db)):
    if not db.get(Entity, entity_id): raise HTTPException(404, "entity not found")
    edges = db.scalars(select(GraphEdge).where((GraphEdge.from_entity_id == entity_id) | (GraphEdge.to_entity_id == entity_id))).all()
    ids = {entity_id} | {e.from_entity_id for e in edges} | {e.to_entity_id for e in edges}
    return {"nodes": db.scalars(select(Entity).where(Entity.id.in_(ids))).all(), "edges": edges}


@app.get("/summaries/concentration", dependencies=[Depends(auth)])
def concentration(publisher_id: str, db: Session = Depends(get_db)):
    contracts = db.scalars(select(Contract).where(Contract.publisher_id == publisher_id)).all()
    total = sum(c.value or 0 for c in contracts); values: dict[str, float] = {}
    for c in contracts:
        if c.supplier_id: values[c.supplier_id] = values.get(c.supplier_id, 0) + (c.value or 0)
    return {"total_contract_value": total, "supplier_shares": [{"supplier_id": k, "value": v, "share": v / total if total else 0} for k, v in values.items()]}


@app.get("/summaries/overview", dependencies=[Depends(auth)])
def overview(publisher_id: str | None = None, db: Session = Depends(get_db)):
    query = select(Contract)
    if publisher_id: query = query.where(Contract.publisher_id == publisher_id)
    contracts = db.scalars(query).all()
    total = sum(contract.value or 0 for contract in contracts)
    supplier_spend: dict[str, float] = {}
    for contract in contracts:
        if contract.supplier_id: supplier_spend[contract.supplier_id] = supplier_spend.get(contract.supplier_id, 0) + (contract.value or 0)
    return {"total_spend": total, "contract_count": len(contracts), "supplier_count": len(supplier_spend),
            "top_supplier_share": max(supplier_spend.values(), default=0) / total if total else 0}


@app.get("/summaries/spending-by-publisher", dependencies=[Depends(auth)])
def spending_by_publisher(db: Session = Depends(get_db)):
    publishers = {publisher.id: publisher for publisher in db.scalars(select(Publisher)).all()}
    grouped: dict[str, dict[str, Any]] = {}
    for contract in db.scalars(select(Contract)).all():
        item = grouped.setdefault(contract.publisher_id, {"spend": 0.0, "contract_count": 0})
        item["spend"] += contract.value or 0
        item["contract_count"] += 1
    results = []
    for publisher_id, values in grouped.items():
        publisher = publishers.get(publisher_id)
        results.append({"publisher_id": publisher_id, "publisher_name": publisher.name if publisher else publisher_id,
                        "jurisdiction": publisher.jurisdiction if publisher else None, **values})
    return sorted(results, key=lambda item: item["spend"], reverse=True)
