from __future__ import annotations
import uuid
from datetime import datetime
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


def uid() -> str:
    return str(uuid.uuid4())


class Timestamped(Base):
    __abstract__ = True
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class Publisher(Timestamped):
    __tablename__ = "publishers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    ocid_prefix: Mapped[str | None] = mapped_column(String(128))
    feed_url: Mapped[str | None] = mapped_column(Text)
    polling_schedule: Mapped[str | None] = mapped_column(String(128))
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class RawPayload(Base):
    __tablename__ = "raw_payloads"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    publisher_id: Mapped[str] = mapped_column(ForeignKey("publishers.id"), index=True)
    checksum: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    schema_version: Mapped[str | None] = mapped_column(String(64))


class IngestionJob(Timestamped):
    __tablename__ = "ingestion_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    publisher_id: Mapped[str] = mapped_column(ForeignKey("publishers.id"), index=True)
    raw_payload_id: Mapped[str | None] = mapped_column(ForeignKey("raw_payloads.id"))
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    cursor: Mapped[str | None] = mapped_column(String(512))
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    processed_releases: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Entity(Timestamped):
    __tablename__ = "entities"
    __table_args__ = (UniqueConstraint("publisher_id", "entity_type", "external_id", name="uq_entity_identity"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    publisher_id: Mapped[str] = mapped_column(ForeignKey("publishers.id"), index=True)
    entity_type: Mapped[str] = mapped_column(String(32), index=True)  # buyer, supplier, person
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    identifiers: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    source_release_id: Mapped[str | None] = mapped_column(String(255))


class ProcurementRecord(Timestamped):
    __tablename__ = "procurement_records"
    __table_args__ = (UniqueConstraint("publisher_id", "ocid", name="uq_ocid_by_publisher"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    publisher_id: Mapped[str] = mapped_column(ForeignKey("publishers.id"), index=True)
    ocid: Mapped[str] = mapped_column(String(512), nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(64))
    buyer_id: Mapped[str | None] = mapped_column(ForeignKey("entities.id"), index=True)
    category: Mapped[str | None] = mapped_column(String(255), index=True)
    location: Mapped[str | None] = mapped_column(String(255), index=True)
    tender_value: Mapped[float | None] = mapped_column(Float)
    tender_currency: Mapped[str | None] = mapped_column(String(8))
    tender_date: Mapped[datetime | None] = mapped_column(DateTime)
    source_release_id: Mapped[str | None] = mapped_column(String(255))


class Bid(Base):
    __tablename__ = "bids"
    __table_args__ = (UniqueConstraint("record_id", "supplier_id", name="uq_bid_supplier_record"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    record_id: Mapped[str] = mapped_column(ForeignKey("procurement_records.id"), index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("entities.id"), index=True)
    value: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(8))
    status: Mapped[str | None] = mapped_column(String(64))


class Contract(Base):
    __tablename__ = "contracts"
    __table_args__ = (UniqueConstraint("publisher_id", "external_id", name="uq_contract_by_publisher"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    publisher_id: Mapped[str] = mapped_column(ForeignKey("publishers.id"), index=True)
    record_id: Mapped[str] = mapped_column(ForeignKey("procurement_records.id"), index=True)
    supplier_id: Mapped[str | None] = mapped_column(ForeignKey("entities.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    value: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(8))
    date_signed: Mapped[datetime | None] = mapped_column(DateTime)
    source_release_id: Mapped[str | None] = mapped_column(String(255))


class Amendment(Base):
    __tablename__ = "amendments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id"), index=True)
    rationale: Mapped[str | None] = mapped_column(Text)
    old_value: Mapped[float | None] = mapped_column(Float)
    new_value: Mapped[float | None] = mapped_column(Float)
    date: Mapped[datetime | None] = mapped_column(DateTime)
    source_release_id: Mapped[str | None] = mapped_column(String(255))


class GraphEdge(Base):
    __tablename__ = "graph_edges"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    publisher_id: Mapped[str | None] = mapped_column(ForeignKey("publishers.id"), index=True)
    from_entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id"), index=True)
    to_entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id"), index=True)
    relationship_type: Mapped[str] = mapped_column(String(64), index=True)
    provider: Mapped[str | None] = mapped_column(String(255))
    source_reference: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class RuleConfig(Timestamped):
    __tablename__ = "rule_configs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    publisher_id: Mapped[str | None] = mapped_column(ForeignKey("publishers.id"), index=True)
    rule_id: Mapped[str] = mapped_column(String(128), index=True)
    version: Mapped[str] = mapped_column(String(32), default="1")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class Finding(Timestamped):
    __tablename__ = "findings"
    __table_args__ = (UniqueConstraint("publisher_id", "dedupe_key", name="uq_finding_dedupe"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    publisher_id: Mapped[str] = mapped_column(ForeignKey("publishers.id"), index=True)
    rule_id: Mapped[str] = mapped_column(String(128), index=True)
    rule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(128), nullable=False)
    risk_score: Mapped[float] = mapped_column(Float, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    evidence: Mapped[dict] = mapped_column(JSON, nullable=False)
    source_records: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    affected_entity_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
