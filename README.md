# Public Procurement Transparency Engine

An explainable, graph-oriented backend for ingesting [Open Contracting Data Standard](https://standard.open-contracting.org/) (OCDS) releases and surfacing procurement **review leads**. Findings are evidence-backed signals for analysts; the service never labels an entity corrupt.

## Run locally

```sh
cp .env.example .env
docker compose up --build
```

The API is available at `http://localhost:8000/docs`. Send `X-API-Key: change-me` (or your configured `API_KEY`) with requests.

## Quick start

```sh
curl -X POST http://localhost:8000/publishers \
  -H 'X-API-Key: change-me' -H 'content-type: application/json' \
  -d '{"name":"Example City","jurisdiction":"example-city","ocid_prefix":"ocds-example"}'

curl -X POST http://localhost:8000/ingestions/upload \
  -H 'X-API-Key: change-me' -H 'content-type: application/json' \
  -d '{"publisher_id":"<publisher uuid>","payload":{"releases":[...]}}'
```

Uploads are retained as immutable source payloads. The worker normalizes releases and computes rule findings. For local, synchronous development set `INGEST_SYNCHRONOUS=true`.

## Design notes

- PostgreSQL stores normalized procurement graph nodes and edges; every row carries publisher and source-release provenance.
- Entity identity is publisher-scoped by default. Cross-publisher edges must be explicitly created as enrichment relationships.
- Rule thresholds and enablement live in `rule_configs` and can be overridden per publisher.
- The ingestion endpoint accepts an OCDS release, release package (`releases`), record package (`records[].releases`), or a `releases` list.

