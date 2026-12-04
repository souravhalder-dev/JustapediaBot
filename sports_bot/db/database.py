"""PostgreSQL database connection and migration helpers using psycopg3."""
from contextlib import contextmanager
from pathlib import Path
from typing import Generator
import psycopg
from psycopg.rows import dict_row

from sports_bot.config import get_settings


def _normalized_dsn() -> str:
    dsn = get_settings().database_url.strip()
    if not dsn:
        raise RuntimeError("DATABASE_URL environment variable is not set.")
    # psycopg3 handles sslmode=require cleanly; strip channel_binding if needed for pooler compatibility
    if "channel_binding=require" in dsn:
        dsn = dsn.replace("&channel_binding=require", "").replace("channel_binding=require&", "")
    return dsn


@contextmanager
def get_conn() -> Generator[psycopg.Connection, None, None]:
    conn = psycopg.connect(_normalized_dsn(), row_factory=dict_row, autocommit=False)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def run_migrations() -> list[str]:
    """Execute schema.sql against PostgreSQL and return list of public tables."""
    schema_path = Path(__file__).parent / "schema.sql"
    sql = schema_path.read_text(encoding="utf-8")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            # Sync API-key configured flags from environment
            settings = get_settings()
            if settings.api_football_key:
                cur.execute("UPDATE data_sources SET is_configured = TRUE WHERE slug = 'api_football'")
            if settings.cricapi_key:
                cur.execute("UPDATE data_sources SET is_configured = TRUE WHERE slug = 'cricapi'")
            if settings.thesportsdb_key:
                cur.execute("UPDATE data_sources SET is_configured = TRUE WHERE slug = 'thesportsdb'")
            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_name"
            )
            return [r["table_name"] for r in cur.fetchall()]
