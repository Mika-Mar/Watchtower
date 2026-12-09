import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from app.models import Item


def content_hash(item: Item) -> str:
    content = {
        "title": item.title,
        "body": item.body,
        "url": item.url,
        "published_at": (
            item.published_at.isoformat()
            if item.published_at
            else None
        ),
        "metadata": item.metadata,
    }

    raw = json.dumps(
        content,
        sort_keys=True,
        ensure_ascii=False
    )

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()


DB_PATH = Path("data/watchtower.db")


def init_db():
    DB_PATH.parent.mkdir(exist_ok=True)

    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        conn.execute("""
                     CREATE TABLE IF NOT EXISTS items
                     (
                         id
                         TEXT
                         PRIMARY
                         KEY,
                         source
                         TEXT
                         NOT
                         NULL,
                         category
                         TEXT
                         NOT
                         NULL,
                         title
                         TEXT
                         NOT
                         NULL,
                         body
                         TEXT,
                         url
                         TEXT,
                         published_at
                         TEXT,
                         metadata
                         TEXT,
                         content_hash
                         TEXT
                         NOT
                         NULL,
                         first_seen_at
                         DATETIME
                         DEFAULT
                         CURRENT_TIMESTAMP,
                         updated_at
                         DATETIME
                         DEFAULT
                         CURRENT_TIMESTAMP
                     )
                     """)

        conn.execute("""
                     CREATE TABLE IF NOT EXISTS settings
                     (
                         key
                         TEXT
                         PRIMARY
                         KEY,
                         value
                         TEXT
                         NOT
                         NULL
                     )
                     """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS notification_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipient TEXT NOT NULL,
                item TEXT NOT NULL,
                title TEXT,
                reminder_day TEXT
            )
        """)


def get_setting(key: str) -> str | None:
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        row = conn.execute(
            """
            SELECT value
            FROM settings
            WHERE key = ?
            """,
            (key,)
        ).fetchone()

    return row[0] if row else None


def set_setting(key: str, value: str):
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        conn.execute(
            """
            INSERT INTO settings (key, value)
            VALUES (?, ?) ON CONFLICT(key)
                    DO
            UPDATE SET value = excluded.value
            """,
            (key, value)
        )

def record_item(
    item: Item, recipients: tuple[str, ...], reminder_title: str | None, day: str
) -> bool:
    """Save the item and queue any notifications in the same transaction."""
    item_hash = content_hash(item)
    published_at = item.published_at.isoformat() if item.published_at else None
    with closing(sqlite3.connect(DB_PATH, timeout=30)) as conn, conn:
        changed = conn.execute(
            """
            INSERT INTO items (
                id, source, category, title, body, url, published_at, metadata, content_hash
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                body = excluded.body,
                url = excluded.url,
                published_at = excluded.published_at,
                metadata = excluded.metadata,
                content_hash = excluded.content_hash,
                updated_at = CURRENT_TIMESTAMP
            WHERE items.content_hash != excluded.content_hash
            """,
            (
                item.id, item.source, item.category, item.title, item.body, item.url,
                published_at, json.dumps(item.metadata, ensure_ascii=False), item_hash,
            ),
        ).rowcount == 1

        if not recipients:
            return changed
        if reminder_title is not None:
            should_queue = conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, 'true')
                ON CONFLICT(key) DO NOTHING
                """,
                (f"event_reminder:{item.id}:{day}",),
            ).rowcount == 1
        else:
            should_queue = changed

        if should_queue:
            snapshot = json.dumps({
                "id": item.id,
                "source": item.source,
                "category": item.category,
                "title": item.title,
                "body": item.body,
                "url": item.url,
                "published_at": published_at,
                "metadata": item.metadata,
            }, ensure_ascii=False)
            conn.executemany(
                """
                INSERT INTO notification_queue (recipient, item, title, reminder_day)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (recipient, snapshot, reminder_title, day if reminder_title else None)
                    for recipient in recipients
                ],
            )

    return changed


def pending_notification_ids(day: str, recipients: set[str]) -> list[int]:
    with closing(sqlite3.connect(DB_PATH, timeout=30)) as conn, conn:
        conn.execute("DELETE FROM notification_queue WHERE reminder_day < ?", (day,))
        return [
            notification_id
            for notification_id, recipient in conn.execute(
                "SELECT id, recipient FROM notification_queue ORDER BY id"
            )
            if recipient in recipients
        ]


@contextmanager
def deliver_pending_notification(notification_id: int):
    # Holding the write lock prevents overlapping runs from sending the same row.
    # An exception leaves the row available for the next run.
    with closing(sqlite3.connect(DB_PATH, timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT recipient, item, title FROM notification_queue WHERE id = ?",
            (notification_id,),
        ).fetchone()
        if row is None:
            yield None
            return

        recipient, snapshot, title = row
        fields = json.loads(snapshot)
        if fields["published_at"]:
            fields["published_at"] = datetime.fromisoformat(fields["published_at"])
        yield recipient, Item(**fields), title
        conn.execute("DELETE FROM notification_queue WHERE id = ?", (notification_id,))
