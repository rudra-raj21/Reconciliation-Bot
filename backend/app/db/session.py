from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


def _make_engine(database_url: str):
    connect_args: dict[str, Any] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    eng = create_engine(database_url, connect_args=connect_args, future=True)

    if database_url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    return eng


def ensure_sqlite_schema_compatible(eng=None) -> None:
    """Safely add new omnichannel columns/indexes to existing SQLite databases."""
    target_engine = eng or engine
    if not str(target_engine.url).startswith("sqlite"):
        return

    inbox_migrations = [
        ("approval_status", "VARCHAR(32) NOT NULL DEFAULT 'AUTO_SENT'"),
        ("delivery_mode", "VARCHAR(32) NOT NULL DEFAULT 'SIMULATED'"),
        ("message_id_header", "VARCHAR(255)"),
        ("in_reply_to_header", "VARCHAR(255)"),
        ("detected_intent", "VARCHAR(64)"),
        ("intent_confidence", "NUMERIC(4, 3)"),
        ("intent_summary", "TEXT"),
        ("sla_due_at", "DATETIME"),
        ("escalation_count", "INTEGER NOT NULL DEFAULT 0"),
    ]
    with target_engine.begin() as conn:
        cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(inbox_messages)")).fetchall()
        }
        if cols:
            for col_name, col_ddl in inbox_migrations:
                if col_name not in cols:
                    conn.execute(
                        text(f"ALTER TABLE inbox_messages ADD COLUMN {col_name} {col_ddl}")
                    )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_inbox_messages_message_id_header ON inbox_messages (message_id_header)"
                )
            )
        pe_cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(processed_emails)")).fetchall()
        }
        if pe_cols and "harvested_docs_json" not in pe_cols:
            conn.execute(
                text("ALTER TABLE processed_emails ADD COLUMN harvested_docs_json JSON NOT NULL DEFAULT '[]'")
            )


engine = _make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
