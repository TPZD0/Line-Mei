"""Persistent storage for chat history and long-term notes.

Uses Postgres (e.g. Supabase) when DATABASE_URL is set,
otherwise a local SQLite file (memory.db) for easy local testing.
"""
import os
import sqlite3
import logging

log = logging.getLogger("linebot.memory")

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_PG = bool(DATABASE_URL)
SQLITE_PATH = os.environ.get("SQLITE_PATH", "memory.db")
MAX_STORED = 200  # messages kept per chat in the database

if USE_PG:
    import psycopg2


def _connect():
    if USE_PG:
        return psycopg2.connect(DATABASE_URL, connect_timeout=10)
    return sqlite3.connect(SQLITE_PATH)


def _sql(query: str) -> str:
    return query.replace("?", "%s") if USE_PG else query


def _run(query: str, params: tuple = (), fetch: str | None = None):
    """Run one statement in its own short-lived connection."""
    conn = _connect()
    try:
        cur = conn.cursor()
        cur.execute(_sql(query), params)
        result = None
        if fetch == "all":
            result = cur.fetchall()
        elif fetch == "one":
            result = cur.fetchone()
        conn.commit()
        return result
    finally:
        conn.close()


def init_db() -> None:
    pk = "BIGSERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    _run(
        f"""CREATE TABLE IF NOT EXISTS messages (
            id {pk},
            chat_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL
        )"""
    )
    _run("CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages (chat_id, id)")
    _run(
        """CREATE TABLE IF NOT EXISTS notes (
            chat_id TEXT PRIMARY KEY,
            content TEXT NOT NULL DEFAULT '',
            since_update INTEGER NOT NULL DEFAULT 0
        )"""
    )
    _run(
        """CREATE TABLE IF NOT EXISTS settings (
            chat_id TEXT PRIMARY KEY,
            voice_on INTEGER NOT NULL DEFAULT 0,
            voice_id TEXT NOT NULL DEFAULT ''
        )"""
    )
    log.info("Memory database ready (%s)", "postgres" if USE_PG else "sqlite")


def get_history(chat_id: str, limit: int) -> list[dict]:
    rows = _run(
        "SELECT role, content FROM messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
        (chat_id, limit),
        fetch="all",
    )
    return [{"role": r, "content": c} for r, c in reversed(rows)]


def add_exchange(chat_id: str, user_text: str, assistant_text: str) -> int:
    """Save one user+assistant exchange. Returns messages since notes were last updated."""
    _run("INSERT INTO messages (chat_id, role, content) VALUES (?, 'user', ?)", (chat_id, user_text))
    _run("INSERT INTO messages (chat_id, role, content) VALUES (?, 'assistant', ?)", (chat_id, assistant_text))
    _run(
        "DELETE FROM messages WHERE chat_id = ? AND id NOT IN "
        "(SELECT id FROM messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?)",
        (chat_id, chat_id, MAX_STORED),
    )
    _run("INSERT INTO notes (chat_id) VALUES (?) ON CONFLICT (chat_id) DO NOTHING", (chat_id,))
    _run("UPDATE notes SET since_update = since_update + 2 WHERE chat_id = ?", (chat_id,))
    row = _run("SELECT since_update FROM notes WHERE chat_id = ?", (chat_id,), fetch="one")
    return row[0] if row else 0


def get_notes(chat_id: str) -> str:
    row = _run("SELECT content FROM notes WHERE chat_id = ?", (chat_id,), fetch="one")
    return row[0] if row else ""


def set_notes(chat_id: str, content: str) -> None:
    _run("INSERT INTO notes (chat_id) VALUES (?) ON CONFLICT (chat_id) DO NOTHING", (chat_id,))
    _run("UPDATE notes SET content = ?, since_update = 0 WHERE chat_id = ?", (content, chat_id))


def clear_history(chat_id: str) -> None:
    _run("DELETE FROM messages WHERE chat_id = ?", (chat_id,))


def forget_all(chat_id: str) -> None:
    clear_history(chat_id)
    _run("DELETE FROM notes WHERE chat_id = ?", (chat_id,))
    _run("DELETE FROM settings WHERE chat_id = ?", (chat_id,))


def get_voice_settings(chat_id: str) -> tuple[bool, str]:
    """Returns (voice replies on?, chosen voice id or '' for the default)."""
    row = _run("SELECT voice_on, voice_id FROM settings WHERE chat_id = ?", (chat_id,), fetch="one")
    return (bool(row[0]), row[1]) if row else (False, "")


def set_voice_on(chat_id: str, on: bool) -> None:
    _run("INSERT INTO settings (chat_id) VALUES (?) ON CONFLICT (chat_id) DO NOTHING", (chat_id,))
    _run("UPDATE settings SET voice_on = ? WHERE chat_id = ?", (1 if on else 0, chat_id))


def set_voice_id(chat_id: str, voice_id: str) -> None:
    _run("INSERT INTO settings (chat_id) VALUES (?) ON CONFLICT (chat_id) DO NOTHING", (chat_id,))
    _run("UPDATE settings SET voice_id = ?, voice_on = 1 WHERE chat_id = ?", (voice_id, chat_id))