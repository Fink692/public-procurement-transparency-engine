# Canadian procurement source strategy

## Current live connector

`POST /sources/canada/federal-contracts/import?limit=1000` imports a bounded sample from the official Government of Canada **Proactive Publication — Contracts** CSV. The source consolidates contract reports submitted by federal reporting entities and is explicitly described by the publisher as unaudited; this engine preserves that limitation in its response and evidence trail. [Official dataset](https://open.canada.ca/data/en/dataset/d8f85d91-7dec-4fd1-8055-483b77225d8b)

## Coverage model

Canada has no single, uniformly structured all-government procurement feed. Coverage is therefore publisher-by-publisher:

| Level | Ingestion approach | Status |
| --- | --- | --- |
| Federal | Official proactive contract-disclosure CSV mapped into a documented OCDS subset | Live connector |
| Provincial / territorial | Register official open-data CSV/API/OCDS feeds as publishers and add a source-specific mapper where schemas differ | Connector-ready |
| Municipal | Register city open-data/OCDS feeds as publishers; use an OCDS mapper where available | Connector-ready |

Every connector must preserve its official source URL, retrieval time, checksum, mapping version, and known limitations. Do not represent a configured source list as complete national coverage.

## Vercel deployment boundary

Vercel serves the dashboard/API through `api/index.py`. Use managed PostgreSQL and Redis plus a separately hosted worker for scheduled or large imports; Vercel functions are request-bounded and are not the durable queue worker.
