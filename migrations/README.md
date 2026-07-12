# Schema migrations

For the MVP, `app.main` creates the SQLAlchemy metadata on startup so a fresh Docker deployment is immediately usable. Production deployments should apply migrations before starting application replicas. Apply the tracked baseline and generate future revisions with Alembic:

```sh
alembic revision --autogenerate -m "describe change"
alembic upgrade head
```

This directory is intentionally kept in version control as the migration home.
