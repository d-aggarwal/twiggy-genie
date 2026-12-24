"""Create the Twiggy Genie tables in a selected PostgreSQL database."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings

load_dotenv()

def _database_url(target: str) -> str:
    """Resolve a database URL without including it in diagnostics."""

    if target == "test":
        database_url = os.environ.get("TEST_DATABASE_URL")
        if not database_url:
            raise RuntimeError(
                "TEST_DATABASE_URL is required when --database test is selected."
            )
        return database_url
    return get_settings().database_url


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database",
        choices=("development", "test"),
        default=os.environ.get("TWIGGY_DATABASE", "development"),
        help="database target; defaults to development or TWIGGY_DATABASE",
    )
    args = parser.parse_args()

    try:
        database_url = _database_url(args.database)
        from app.db import create_database_engine
        from app.models import Base

        engine = create_database_engine(database_url)
        Base.metadata.create_all(engine)
    except (RuntimeError, ValidationError, SQLAlchemyError):
        print(
            f"Could not create tables in the selected {args.database} database.",
            file=sys.stderr,
        )
        return 1

    print(
        f"Created or verified {len(Base.metadata.tables)} tables "
        f"in the {args.database} database."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
