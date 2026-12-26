"""Add T23 conversation-turn and tool-link columns to ``messages``.

Run manually against the selected PostgreSQL database after setting
``DATABASE_URL``. This script never runs as part of application startup.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    load_dotenv(ROOT / ".env")
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL is required; no database was modified.", file=sys.stderr)
        return 1

    engine = None
    try:
        from app.db import create_database_engine

        engine = create_database_engine(database_url)
        with engine.begin() as connection:
            # Add nullable first so existing rows remain valid while they are
            # deterministically backfilled below.
            connection.execute(text(
                "ALTER TABLE messages "
                "ADD COLUMN IF NOT EXISTS turn_id UUID"
            ))
            connection.execute(text(
                "ALTER TABLE messages "
                "ADD COLUMN IF NOT EXISTS sequence INTEGER"
            ))
            connection.execute(text(
                "ALTER TABLE messages "
                "ADD COLUMN IF NOT EXISTS tool_call_id VARCHAR(255)"
            ))
            connection.execute(text(
                "ALTER TABLE messages "
                "ADD COLUMN IF NOT EXISTS tool_name VARCHAR(128)"
            ))

            # Existing T22-era rows have no turn metadata. Group each existing
            # user message and all following messages into one turn, while
            # preserving their original created_at/id order. The md5-derived
            # UUID is deterministic and requires no PostgreSQL extension.
            connection.execute(text(
                "WITH ordered AS ("
                " SELECT id, conversation_id, "
                "        ROW_NUMBER() OVER ("
                "          PARTITION BY conversation_id ORDER BY created_at, id"
                "        )::INTEGER AS message_sequence, "
                "        SUM(CASE WHEN role = 'user' THEN 1 ELSE 0 END) OVER ("
                "          PARTITION BY conversation_id ORDER BY created_at, id "
                "          ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW"
                "        ) AS turn_number "
                " FROM messages"
                ") "
                "UPDATE messages AS m "
                "SET turn_id = md5(o.conversation_id::TEXT || ':turn:' || o.turn_number::TEXT)::UUID, "
                "    sequence = o.message_sequence "
                "FROM ordered AS o "
                "WHERE m.id = o.id AND (m.turn_id IS NULL OR m.sequence IS NULL)"
            ))
            connection.execute(text(
                "ALTER TABLE messages ALTER COLUMN turn_id SET NOT NULL"
            ))
            connection.execute(text(
                "ALTER TABLE messages ALTER COLUMN sequence SET NOT NULL"
            ))

            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_messages_turn_id "
                "ON messages (turn_id)"
            ))
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_messages_tool_call_id "
                "ON messages (tool_call_id)"
            ))
            connection.execute(text(
                "DO $$ BEGIN "
                "IF NOT EXISTS ("
                " SELECT 1 FROM pg_constraint "
                " WHERE conrelid = 'messages'::regclass "
                "   AND conname = 'uq_messages_conversation_sequence'"
                ") THEN "
                " ALTER TABLE messages ADD CONSTRAINT uq_messages_conversation_sequence "
                " UNIQUE (conversation_id, sequence); "
                "END IF; END $$;"
            ))
    except (RuntimeError, SQLAlchemyError) as exc:
        print(f"Conversation message schema update failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()

    print("Added or verified T23 conversation message columns and constraints.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
