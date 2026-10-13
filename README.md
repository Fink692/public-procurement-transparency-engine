# Public Procurement Transparency Engine

A Python/FastAPI service that ingests Open Contracting Data Standard records, preserves their source trail, and computes deterministic procurement signals for analyst review.

**Status: early backend MVP.** A finding is a review lead, not an allegation. Signals link to the records and relationships that produced them.

## How it works

```mermaid
flowchart LR
  A[OCDS releases<br/>or records] --> B[Immutable raw payload]
  B --> C[Normalized procurement graph]
  C --> D[Explainable rule engine]
  D --> E[Versioned findings]
  E --> F[Analyst API]
  G[Optional ownership<br/>or relationship data] --> C
```

1. **Ingest** OCDS releases, release packages, or record packages.
2. **Preserve provenance** with a checksum, retrieval time, publisher, and source URL.
3. **Normalize** buyers, suppliers, tenders, bids, awards, contracts, amendments, and optional relationship edges.
4. **Score patterns** using versioned configurations and show the source records behind each result.
5. **Review** findings through a protected API or connect the API to an analyst-facing interface.

## Risk signals

| Signal | What it highlights | Evidence returned |
| --- | --- | --- |
| Repeated single-bid awards | A supplier repeatedly wins releases with one recorded bid | Award count and affected records |
| Buyer–vendor exclusivity | A buyer repeatedly awards to the same supplier | Award history and linked entities |
| Near-duplicate contracts | Similar supplier, title, and value combinations | Matched values and records |
| Cost overruns | Amended value materially exceeds tender value | Baseline, current value, and percentage |
| Vendor concentration | A supplier dominates contract value for a publisher | Spend share and contract set |
| Relationship-backed awards | Optional external relationship data touches an awarded supplier | Provider, confidence, and cited source |

Thresholds, rule enablement, and scoring weights are versioned in `rule_configs` and can be overridden per publisher.

## Quick start

### 1. Start the stack

```sh
cp .env.example .env
docker compose up --build
```

This starts the API, ingestion worker, scheduler, PostgreSQL, Redis, and a MinIO-compatible object-storage service.

| Service | Local address |
| --- | --- |
| Interactive API documentation | [localhost:8000/docs](http://localhost:8000/docs) |
| Metrics | [localhost:8000/metrics](http://localhost:8000/metrics) |
| MinIO console | [localhost:9001](http://localhost:9001) |

### 2. Register a publisher

```sh
curl -X POST http://localhost:8000/publishers \
  -H 'X-API-Key: change-me' \
  -H 'content-type: application/json' \
  -d '{
    "name": "Example City",
    "jurisdiction": "example-city",
    "ocid_prefix": "ocds-example"
  }'
```

### 3. Upload OCDS data

```sh
curl -X POST http://localhost:8000/ingestions/upload \
  -H 'X-API-Key: change-me' \
  -H 'content-type: application/json' \
  -d '{
    "publisher_id": "<publisher uuid>",
    "payload": { "releases": ["<OCDS release>"] }
  }'
```

For a synchronous local demo, set `INGEST_SYNCHRONOUS=true` in `.env`. Production-style deployments enqueue the job for the worker.

## API

All analyst endpoints require an `X-API-Key` header.

| Endpoint | Purpose |
| --- | --- |
| `POST /publishers` · `GET /publishers` | Register and list data publishers |
| `POST /ingestions/upload` · `GET /ingestions` | Submit OCDS payloads and inspect jobs |
| `GET /findings` · `GET /findings/{id}` | Query evidence-backed review leads |
| `PATCH /findings/{id}` | Mark a finding `open`, `reviewed`, or `dismissed` |
| `GET /contracts`, `/vendors`, `/buyers` | Browse normalized procurement data |
| `GET /entities/{id}/graph` | Inspect an entity’s relationship neighborhood |
| `POST /relationships` | Add optional, sourced relationship evidence |
| `GET /summaries/concentration` | View supplier-spend concentration |

## Data boundaries & safety

- **Publisher-scoped identities:** an entity is isolated to its publisher unless an explicit relationship edge connects it elsewhere.
- **Provenance first:** raw payloads are immutable and each normalized item retains its source release identifier.
- **Human review required:** scores are prioritization aids; they are not determinations of fraud, wrongdoing, or corruption.
- **External enrichments are optional:** relationship evidence records its provider, source reference, retrieval time, and confidence.

## Development

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
```

Schema changes belong in [`migrations/`](migrations/README.md). The application bootstraps a fresh local schema for convenience; apply Alembic migrations before running multiple production replicas.

## Project map

```text
app/
  ingestion.py   OCDS validation, raw payload retention, and normalization
  models.py      Procurement graph and evidence schema
  rules.py       Deterministic, versioned risk indicators
  main.py        Secured FastAPI analyst endpoints
  tasks.py       Celery worker entry point
tests/           API and ingestion/rule regression tests
```

## Contributing

Contributions that strengthen reproducibility, data quality, documentation, or analyst safety are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) before opening an issue or pull request.

## Status

This is an early, backend-first MVP. A production rollout should add publisher-specific data-quality checks, durable object storage integration, observability infrastructure, access-management policy, and an independent evaluation of each risk rule.
