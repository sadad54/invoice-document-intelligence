"""Dispatch jobs to a queue backend.

celery: Redis broker, separate `ocr` and `llm` queues so slow OCR never blocks extraction (Docker).
thread: in-process pools with the same two-queue split, for running without Redis.
sync:   run immediately in the caller (tests).
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from app.core.config import get_settings

QUEUE_FOR_STAGE = {"parse": "ocr", "extract": "llm"}


@lru_cache
def _pools() -> dict[str, ThreadPoolExecutor]:
    return {"ocr": ThreadPoolExecutor(max_workers=2, thread_name_prefix="ocr"),
            "llm": ThreadPoolExecutor(max_workers=2, thread_name_prefix="llm")}


def enqueue(job_id, stage: str, countdown: float = 0) -> None:
    backend = get_settings().queue_backend
    queue_name = QUEUE_FOR_STAGE[stage]
    if backend == "celery":
        from app.workers.celery_app import run_job_task

        run_job_task.apply_async(args=[str(job_id)], queue=queue_name, countdown=countdown or None)
        return

    from app.workers.runner import run_job

    if backend == "sync":
        run_job(job_id)
        return

    def submit():
        _pools()[queue_name].submit(run_job, job_id)

    if countdown:
        t = threading.Timer(countdown, submit)
        t.daemon = True
        t.start()
    else:
        submit()
