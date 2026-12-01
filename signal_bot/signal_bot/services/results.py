"""
منطق مشترکِ ثبت/به‌روزرسانیِ نتیجه‌ی سیگنال.

ثبت نتیجه، تغییر امتیاز/سطح و به‌روزرسانی استریک همگی در یک تراکنش SQLite
انجام می‌شوند. BEGIN IMMEDIATE هم دو درخواست هم‌زمان برای اولین نتیجه را
سریالی می‌کند؛ در نتیجه نتیجه‌ی یکسان فقط یک‌بار امتیاز اولیه و استریک می‌گیرد.
"""
from datetime import datetime

from signal_bot.config import settings
from signal_bot.db.connection import get_db
from signal_bot.services import scoring


def apply_result(
    signal_id: int,
    result_key: str,
    set_by_user_id: int,
    sync_event_id: str = None,
    sync_version_at: str = None,
):
    """
    ثبت یا به‌روزرسانی نتیجه‌ی سیگنال در یک تراکنش اتمیک.

    خروجی موفق: {"ok": True, "owner_id", "coin", "direction", "is_first_time",
    "old_result", "delta_points", "new_points", "new_total_points", "bonus",
    "milestone"}. خطاهای business: not_found / not_approved.
    """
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

        new_points = scoring.get_result_points(result_key)
        is_first_time = old_result == "open"
        delta = new_points if is_first_time else new_points - int(old_points or 0)
        bonus = 0
        milestone = False
        new_total_points = 0

        user_row = conn.execute(
            "SELECT total_pts, streak, max_streak FROM users WHERE user_id=?",
            (owner_id,),
        ).fetchone()

        if user_row:
            current_total = int(user_row[0] or 0)
            streak = int(user_row[1] or 0)
            max_streak = int(user_row[2] or 0)

            if is_first_time:
                if result_key != "loss":
                    streak += 1
                    max_streak = max(max_streak, streak)
                    bonus = int(settings.STREAK_BONUS.get(streak, 0))
                    milestone = bonus > 0
                else:
                    streak = 0

            new_total_points = current_total + delta + bonus
            level = scoring.get_level(new_total_points)
            if is_first_time:
                conn.execute(
                    """UPDATE users
                       SET total_pts=?, level=?, streak=?, max_streak=?
                       WHERE user_id=?""",
                    (new_total_points, level, streak, max_streak, owner_id),
                )
            else:
                conn.execute(
                    "UPDATE users SET total_pts=?, level=? WHERE user_id=?",
                    (new_total_points, level, owner_id),
                )

        conn.execute(
            """UPDATE signals
               SET result=?, points=?, closed_at=?, result_set_by=?
               WHERE id=?""",
            (result_key, new_points, datetime.now().isoformat(), set_by_user_id, signal_id),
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
        elif old_result != result_key or int(old_points or 0) != new_points:
            # Repeated identical submissions must not fan out duplicate site
            # history events or create unnecessary work in the other database.
            durable_sync.enqueue_event(
                conn, signal_id, "signal.result",
                {"result_key": result_key, "points": new_points},
            )
        conn.commit()

        return {
            "ok": True,
            "owner_id": owner_id,
            "coin": coin,
            "direction": direction,
            "is_first_time": is_first_time,
            "old_result": old_result,
            "delta_points": delta,
            "new_points": new_points,
            "new_total_points": new_total_points,
            "bonus": bonus,
            "milestone": milestone,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
