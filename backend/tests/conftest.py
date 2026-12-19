"""Test setup: a real PostgreSQL + pgvector (embedded via pgserver), the offline mock LLM,
hash embeddings and the synchronous queue, so API tests exercise the full pipeline end to end."""

import os
import tempfile
from pathlib import Path

import pytest

# Keep test data inside the project (backend/data/, gitignored) rather than the system temp drive.
_DATA = Path(__file__).resolve().parent.parent / "data"
_DATA.mkdir(exist_ok=True)
_tmp = Path(tempfile.mkdtemp(prefix="test-files-", dir=_DATA))
_PG_DIR = Path(os.environ.get("TEST_PG_DIR", _DATA / "pg-test"))


def _setup_env() -> None:
    from scripts.localdb import start

    url = os.environ.get("TEST_DATABASE_URL") or start(_PG_DIR, "docintel_test")
    os.environ.update({
        "DATABASE_URL": url,
        "QUEUE_BACKEND": "sync",
        "LLM_PROVIDER": "mock",
        "EMBEDDING_BACKEND": "hash",
        "STORAGE_DIR": str(_tmp / "files"),
        "API_KEY": "test-key",
        "RETRY_BASE_DELAY_S": "0",
        "GROQ_API_KEY": "",
        # pin settings a developer .env might change, so tests are hermetic
        "JOB_MAX_ATTEMPTS": "3",
        "EXTRACT_WORKERS": "4",
        "LLM_MAX_RETRIES": "0",
        "CONFIDENCE_THRESHOLD": "0.6",
    })


_setup_env()


@pytest.fixture(scope="session", autouse=True)
def _schema():
    from sqlalchemy import text

    from app.db.models import Base
    from app.db.session import get_engine

    eng = get_engine()
    with eng.begin() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield


@pytest.fixture(autouse=True)
def _clean_db():
    from sqlalchemy import text

    from app.db.session import get_engine

    yield
    with get_engine().begin() as c:
        c.execute(text("TRUNCATE documents, jobs, pages, invoices, line_items, validation_errors, corrections, "
                       "chunks RESTART IDENTITY CASCADE"))


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, headers={"X-API-Key": "test-key"}) as c:
        yield c


def upload(client, *files: tuple[str, bytes]):
    resp = client.post("/documents", files=[("files", (name, data)) for name, data in files])
    assert resp.status_code == 202, resp.text
    return resp.json()
