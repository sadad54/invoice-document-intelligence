import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.routes import router
from app.core.config import get_settings
from app.db.session import get_engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if get_settings().queue_backend == "thread":
        from app.workers.runner import recover_interrupted_jobs

        n = recover_interrupted_jobs()
        if n:
            logging.getLogger(__name__).info("re-queued %s interrupted jobs", n)
    yield


app = FastAPI(
    title="Document Intelligence API",
    description="Upload invoices (PDF, images, spreadsheets); get extracted, evidence-grounded, validated data.",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)


@app.get("/health", tags=["health"])
def health():
    s = get_settings()
    checks = {}
    try:
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as e:  # noqa: BLE001
        checks["database"] = f"error: {type(e).__name__}"
    if s.queue_backend == "celery":
        try:
            import redis

            redis.Redis.from_url(s.redis_url, socket_connect_timeout=2).ping()
            checks["redis"] = "ok"
        except Exception as e:  # noqa: BLE001
            checks["redis"] = f"error: {type(e).__name__}"
    key = {"groq": s.groq_api_key, "openai": s.openai_api_key, "anthropic": s.anthropic_api_key, "mock": "x"}
    checks["llm"] = f"{s.llm_provider} ({'configured' if key.get(s.llm_provider) else 'API key missing'})"
    checks["queue"] = s.queue_backend
    ok = all(v == "ok" for k, v in checks.items() if k in ("database", "redis"))
    return {"status": "ok" if ok else "degraded", "checks": checks}
