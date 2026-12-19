"""Job execution with typed failures, retries with exponential backoff, and a dead-letter state.

A job never crashes its worker: every exception ends as a recorded status on the job and document.
"""

import logging
import traceback
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import DocError, ErrorCode
from app.db.models import Document, Job
from app.db.session import session_scope
from app.pipeline.stages import NEXT, STAGES
from app.workers import queue

log = logging.getLogger(__name__)


def create_job(session, document_id, stage: str) -> Job:
    job = Job(document_id=document_id, stage=stage, status="queued", max_attempts=get_settings().job_max_attempts)
    session.add(job)
    session.flush()
    return job


def run_job(job_id) -> None:
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None or job.status in ("succeeded", "dead"):
            return
        job.status, job.attempts, job.started_at = "running", job.attempts + 1, datetime.now(UTC)
        stage, document_id, attempt, max_attempts = job.stage, job.document_id, job.attempts, job.max_attempts

    try:
        timings = STAGES[stage](document_id)
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, DocError) else DocError(ErrorCode.INTERNAL, f"{type(exc).__name__}: {exc}")
        if not isinstance(exc, DocError):
            log.error("job %s crashed:\n%s", job_id, traceback.format_exc())
        _fail(job_id, document_id, err, attempt, max_attempts)
        return

    with session_scope() as s:
        job = s.get(Job, job_id)
        job.status, job.finished_at, job.timings = "succeeded", datetime.now(UTC), timings
        job.error_code = job.error_msg = None
        nxt = NEXT[stage]
        next_job = create_job(s, document_id, nxt) if nxt else None
        next_id = next_job.id if next_job else None
    if next_id:
        queue.enqueue(next_id, nxt)


def _fail(job_id, document_id, err: DocError, attempt: int, max_attempts: int) -> None:
    s_ = get_settings()
    retry = err.retryable and attempt < max_attempts
    with session_scope() as s:
        job = s.get(Job, job_id)
        job.error_code, job.error_msg, job.finished_at = err.code.value, err.message, datetime.now(UTC)
        doc = s.get(Document, document_id)
        if retry:
            job.status = "retrying"
            doc.error_code, doc.error_msg = err.code.value, f"Attempt {attempt} failed, retrying: {err.message}"
        else:
            # Retryable errors that exhausted their attempts go to the dead-letter state.
            job.status = "dead" if err.retryable else "failed"
            doc.status, doc.stage, doc.error_code, doc.error_msg = "failed", None, err.code.value, err.message
        stage = job.stage
    if retry:
        delay = s_.retry_base_delay_s * (2 ** (attempt - 1))
        log.warning("job %s attempt %s failed (%s), retrying in %.1fs", job_id, attempt, err.code, delay)
        queue.enqueue(job_id, stage, countdown=delay)


def recover_interrupted_jobs() -> int:
    """In-process (thread) mode: re-queue jobs that were running when the process stopped."""
    with session_scope() as s:
        jobs = list(s.scalars(select(Job).where(Job.status.in_(["queued", "running", "retrying"]))))
        ids = [(j.id, j.stage) for j in jobs]
        for j in jobs:
            j.status = "queued"
    for jid, stage in ids:
        queue.enqueue(jid, stage)
    return len(ids)
