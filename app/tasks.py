from celery import Celery
from app.config import settings

celery = Celery("procurement", broker=settings.redis_url, backend=settings.redis_url)


@celery.task(bind=True, autoretry_for=(Exception,), retry_backoff=True, max_retries=2)
def process_ingestion(self, job_id: str):
    from app.database import SessionLocal
    from app.ingestion import process_job
    from app.rules import score_publisher
    db = SessionLocal()
    try:
        process_job(db, job_id)
        from app.models import IngestionJob
        job = db.get(IngestionJob, job_id)
        score_publisher(db, job.publisher_id)
    finally:
        db.close()
