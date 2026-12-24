"""Verify configuration, the psycopg driver, and a basic database connection."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal, engine


def main() -> int:
    try:
        settings = get_settings()
        settings_loaded = bool(settings.database_url)
        driver_ok = engine.url.drivername == "postgresql+psycopg"

        with engine.connect() as connection:
            engine_result = connection.execute(text("SELECT 1")).scalar_one()

        session = SessionLocal()
        try:
            session_result = session.execute(text("SELECT 1")).scalar_one()
        finally:
            session.close()
    except Exception:
        print("Connection check: FAIL (configuration or database connection error)")
        return 1

    checks = {
        "DATABASE_URL loaded from .env/configuration": settings_loaded,
        "SQLAlchemy psycopg driver": driver_ok,
        "Engine SELECT 1": engine_result == 1,
        "Session SELECT 1 and close": session_result == 1,
    }
    for label, passed in checks.items():
        print(f"{label}: {'PASS' if passed else 'FAIL'}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
