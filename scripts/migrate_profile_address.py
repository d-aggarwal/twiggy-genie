"""Add Profile.delivery_address to an existing development or test database."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", choices=("development", "test"), default="development")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")

    if args.database == "test":
        database_url = os.environ.get("TEST_DATABASE_URL")
        if not database_url:
            print("TEST_DATABASE_URL is required for --database test.", file=sys.stderr)
            return 1
    else:
        database_url = os.environ.get("DATABASE_URL")
        if not database_url:
            print("DATABASE_URL is required for the development database.", file=sys.stderr)
            return 1

    engine = None
    try:
        from app.db import create_database_engine

        engine = create_database_engine(database_url)
        with engine.begin() as connection:
            database_name = connection.execute(text("SELECT current_database()")).scalar_one()
            if args.database == "test" and database_name != "twiggy_test":
                raise RuntimeError(f"Expected twiggy_test, connected to {database_name}.")
            if args.database == "development" and database_name == "twiggy_test":
                raise RuntimeError("Refusing to modify the test database as development.")
            connection.execute(
                text(
                    "ALTER TABLE profiles "
                    "ADD COLUMN IF NOT EXISTS delivery_address TEXT"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE profiles "
                    "ADD COLUMN IF NOT EXISTS lat NUMERIC(9, 6)"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE profiles "
                    "ADD COLUMN IF NOT EXISTS lng NUMERIC(9, 6)"
                )
            )
    except (RuntimeError, SQLAlchemyError) as exc:
        print(f"Profile address schema update failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()

    print(f"Added or verified profiles.delivery_address in the {args.database} database.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
