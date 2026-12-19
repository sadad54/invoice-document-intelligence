import uuid

from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery = Celery("docintel", broker=settings.redis_url, backend=None)
celery.conf.update(
    task_acks_late=True,  # a job is only removed from Redis once it finished; a killed worker means redelivery
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,  # long jobs: don't hoard work on one worker
    task_default_queue="ocr",
    broker_connection_retry_on_startup=True,
)


@celery.task(name="run_job")
def run_job_task(job_id: str) -> None:
    from app.workers.runner import run_job

    run_job(uuid.UUID(job_id))
