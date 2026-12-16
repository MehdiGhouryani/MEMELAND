"""Atomic Call result and durable synchronization; no gamification writes."""
from datetime import datetime

from signal_bot.config import settings
from signal_bot.db.connection import get_db


def apply_result(
    signal_id: int,
    result_key: str,
    set_by_user_id: int,
    sync_event_id: str = None,
    sync_version_at: str = None,
):
    """Save a result and its event atomically; retain the legacy points field as zero."""
    if result_key not in settings.RESULT_LABEL:
        return {"ok": False, "error": "invalid_result"}
    from signal_bot.services import durable_sync

    conn = get_db()
    try:
        durable_sync.ensure_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        if sync_event_id and conn.execute(
            "SELECT 1 FROM sync_inbox WHERE event_id=?", (sync_event_id,)
        ).fetchone():
            conn.rollback()
            return {"ok": False, "duplicate": True}
        row = conn.execute(
            """SELECT user_id, coin, direction, status, result, points
               FROM signals WHERE id=?""",
            (signal_id,),
        ).fetchone()
        if not row:
            conn.rollback()
            return {"ok": False, "error": "not_found"}

        owner_id, coin, direction, status, old_result, old_points = row
        if status != "approved":
            conn.rollback()
            return {"ok": False, "error": "not_approved"}

        if sync_event_id and sync_version_at:
            accepted = durable_sync._store_field_version(
                conn, signal_id, "result", sync_version_at, sync_event_id
            )
            if not accepted:
                durable_sync._record_inbox(
                    conn,
                    {
                        "event_id": sync_event_id,
                        "signal_id": signal_id,
                        "event_type": "signal.result",
                    },
                    "site",
                    signal_id,
                )
                conn.commit()
                return {"ok": True, "stale": True}

        is_first_time = old_result == "open" and result_key != "open"
        changed = old_result != result_key or int(old_points or 0) != 0
        if changed:
            conn.execute(
                """UPDATE signals
                   SET result=?, points=0, closed_at=?, result_set_by=?
                   WHERE id=?""",
                (result_key, None if result_key == "open" else datetime.now().isoformat(),
                 set_by_user_id, signal_id),
            )
        if sync_event_id:
            durable_sync._record_inbox(
                conn,
                {
                    "event_id": sync_event_id,
                    "signal_id": signal_id,
                    "event_type": "signal.result",
                },
                "site",
                signal_id,
            )
        elif changed:
            # Repeated identical submissions must not fan out duplicate site
            # history events or create unnecessary work in the other database.
            durable_sync.enqueue_event(
                conn, signal_id, "signal.result",
                {"result_key": result_key, "points": 0},
            )
        conn.commit()

        return {
            "ok": True,
            "owner_id": owner_id,
            "coin": coin,
            "direction": direction,
            "is_first_time": is_first_time,
            "old_result": old_result,
            "new_points": 0,
            "changed": changed,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
