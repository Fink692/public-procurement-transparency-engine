# Production deployment guide

## Before exposing the service

1. Provision managed PostgreSQL, Redis, and S3-compatible object storage, or secure their Docker volumes with backups.
2. Set a unique high-entropy `API_KEY`; never use `change-me` outside local development.
3. Put the API behind a TLS reverse proxy and allow only the API port. Do not expose Postgres, Redis, or MinIO consoles publicly.
4. Set a retention policy for raw payloads that matches the publisher’s terms and applicable public-records/privacy rules.
5. Schedule database backups and test restoring them before onboarding a real publisher.

## Launch

```sh
cp .env.example .env
# Edit .env: DATABASE_URL, REDIS_URL, API_KEY, and environment-specific credentials.
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Use `GET /health` for liveness and `GET /ready` for database readiness. Scrape `/metrics` with Prometheus-compatible monitoring. Run Alembic migrations before scaling API replicas.

## First publisher

1. Register the publisher with `POST /publishers`.
2. Upload `examples/sample-release.json` to validate the workflow.
3. Configure the publisher’s OCDS feed URL and polling schedule.
4. Review findings with analysts before relying on any rule operationally; tune the publisher-specific `rule_configs` to the jurisdiction.

## Operational checklist

- Rotate API keys and database passwords.
- Monitor failed/dead-letter ingestion jobs and queue depth.
- Maintain source URLs, checksums, and retrieval timestamps for every payload.
- Document any relationship-data provider, its confidence rules, and its legal basis.
- Never publish a finding as a corruption claim without independent human investigation.
