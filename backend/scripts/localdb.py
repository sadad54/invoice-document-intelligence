"""Embedded PostgreSQL + pgvector for running without Docker (local dev and tests).

Uses the `pgserver` package, which ships Postgres binaries with pgvector. Docker Compose uses
the official pgvector image instead; the schema and migrations are identical.
"""

from pathlib import Path

import pgserver
import psycopg


def start(data_dir: Path, dbname: str = "docintel") -> str:
    """Start (or reuse) a server in data_dir, make sure the database exists, return its SQLAlchemy URL."""
    data_dir.mkdir(parents=True, exist_ok=True)
    srv = pgserver.get_server(str(data_dir), cleanup_mode=None)
    # pgserver's own psql() helper breaks on paths with spaces, so talk to the server directly.
    with psycopg.connect(srv.get_uri(), autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone():
            conn.execute(f'CREATE DATABASE "{dbname}"')
    uri = srv.get_uri(dbname)
    return uri.replace("postgresql://", "postgresql+psycopg://", 1)


if __name__ == "__main__":
    print(start(Path("./data/pg")))
