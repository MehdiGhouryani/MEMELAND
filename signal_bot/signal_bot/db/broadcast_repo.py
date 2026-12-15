"""Persistent idempotency records for sensitive Telegram broadcast attempts."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from signal_bot.db.connection import get_db


def start_attempt(
    request_token: str,
    admin_id: int,
    message: str,
    recipient_count: int,
) -> bool:
    """Atomically claim a confirmed draft; False means token was already used."""
    now = datetime.now().isoformat()
    conn = get_db()
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO broadcast_attempts(
                request_token, admin_id, message, status,
                recipient_count, sent_count, failed_count,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'sending', ?, 0, 0, ?, ?)
            """,
            (request_token, int(admin_id), str(message), int(recipient_count), now, now),
        )
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


def finish_attempt(
    request_token: str,
    *,
    status: str,
    sent_count: int,
    failed_count: int,
    error: Optional[str] = None,
) -> bool:
    """Persist the final or interrupted state; attempts are never reset to sending."""
    if status not in {"completed", "interrupted"}:
        raise ValueError("Broadcast attempt status must be completed or interrupted.")
    now = datetime.now().isoformat()
    conn = get_db()
    try:
        cur = conn.execute(
            """
            UPDATE broadcast_attempts
            SET status=?, sent_count=?, failed_count=?, last_error=?,
                updated_at=?, finished_at=?
            WHERE request_token=? AND status='sending'
            """,
            (
                status,
                max(0, int(sent_count)),
                max(0, int(failed_count)),
                str(error)[:500] if error else None,
                now,
                now,
                request_token,
            ),
        )
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


def get_attempt(request_token: str):
    """Return one attempt for diagnostics, or None when token was never claimed."""
    conn = get_db()
    try:
        row = conn.execute(
            """
            SELECT request_token, admin_id, message, status,
                   recipient_count, sent_count, failed_count,
                   last_error, created_at, updated_at, finished_at
            FROM broadcast_attempts WHERE request_token=?
            """,
            (request_token,),
        ).fetchone()
        if row is None:
            return None
        keys = (
            "request_token", "admin_id", "message", "status",
            "recipient_count", "sent_count", "failed_count",
            "last_error", "created_at", "updated_at", "finished_at",
        )
        return dict(zip(keys, row))
    finally:
        conn.close()


def insert_broadcast(admin_id, message, sent_count):
    """Write the legacy broadcast history without a prize dependency."""
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO broadcasts (admin_id,message,sent_count,sent_at) VALUES (?,?,?,?)",
            (admin_id, message, sent_count, datetime.now().isoformat()),
        )
        conn.commit()
    finally:
        conn.close()
