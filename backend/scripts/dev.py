"""Run the whole backend locally without Docker: embedded Postgres + pgvector, in-process job queue.

    uv run python scripts/dev.py            # API on http://localhost:8000 (docs at /docs)

Reads backend/.env for the LLM key. Docker Compose is the production-like path; this is for quick runs.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)


def main() -> None:
    from scripts.localdb import start

    url = start(ROOT / "data" / "pg-dev")
    os.environ["DATABASE_URL"] = url
    os.environ.setdefault("QUEUE_BACKEND", "thread")
    os.environ.setdefault("STORAGE_DIR", str(ROOT / "data" / "files"))

    from alembic.config import Config

    from alembic import command

    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")

    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    print(f"Database: {url}\nAPI: http://localhost:{port}  (docs: /docs)")
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
