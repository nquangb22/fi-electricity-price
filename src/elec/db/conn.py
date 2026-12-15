import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

load_dotenv()


def get_engine() -> Engine:
    url = os.environ["DATABASE_URL"]
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(url, pool_pre_ping=True)


SCHEMA = Path(__file__).with_name("schema.sql")


def ensure_schema(engine: Engine | None = None) -> None:
    """Create missing tables (all statements are IF NOT EXISTS), so a fresh hosted
    database needs no manual setup — the first pipeline run prepares it."""
    with (engine or get_engine()).begin() as conn:
        conn.exec_driver_sql(SCHEMA.read_text())
