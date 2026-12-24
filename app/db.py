"""SQLAlchemy database engine and session helpers."""

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def _with_psycopg_driver(database_url: str) -> str:
    """Return a PostgreSQL URL using psycopg 3 without exposing its contents."""

    if database_url.startswith("postgresql+psycopg2://"):
        return "postgresql+psycopg://" + database_url.removeprefix(
            "postgresql+psycopg2://"
        )
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix(
            "postgresql://"
        )
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    return database_url


def create_database_engine(database_url: str | None = None) -> Engine:
    """Create an engine from settings or an explicitly selected database URL."""

    url = database_url or get_settings().database_url
    return create_engine(
        _with_psycopg_driver(url),
        pool_pre_ping=True,
        hide_parameters=True,
    )


engine = create_database_engine()
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """Yield a request-scoped session and roll back uncommitted work on error."""

    session = SessionLocal()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """Provide a context-managed session for scripts and non-request code."""

    session = SessionLocal()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
