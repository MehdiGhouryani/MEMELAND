"""
مدیریت عضویت‌های VIP در site.db.

تمام خواندن/نوشتن جدول‌های vip_memberships و vip_events فقط از این ماژول انجام می‌شود.
"""
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

from signal_bot.config import settings
from signal_bot.site.db import get_db

logger = logging.getLogger(__name__)

_MEMBERSHIP_COLUMNS = (
    "id, telegram_id, plan_key, status, started_at, expires_at, source, "
    "granted_by, order_id, amount_usd, note, tg_invite_link, joined_group_at, "
    "removed_group_at, created_at, updated_at"
)

def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_datetime(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _positive_id(value, label: str) -> int:
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        raise ValueError(f"{label} معتبر نیست.")
    if isinstance(value, str) and not value.strip().isdecimal():
        raise ValueError(f"{label} معتبر نیست.")
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label} معتبر نیست.")
    if result <= 0:
        raise ValueError(f"{label} معتبر نیست.")
    return result


def _positive_days(value) -> int:
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        raise ValueError("مدت اشتراک باید عدد صحیح مثبت باشد.")
    if isinstance(value, str) and not value.strip().isdecimal():
        raise ValueError("مدت اشتراک باید عدد صحیح مثبت باشد.")
    try:
        days = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("مدت اشتراک باید عدد صحیح مثبت باشد.")
    if days <= 0 or days > 36500:
        raise ValueError("مدت اشتراک باید بین ۱ تا ۳۶۵۰۰ روز باشد.")
    return days


def _plan_for_days(days: Optional[int]) -> str:
    if days is None:
        return "lifetime"
    for key, plan in settings.VIP_PLANS.items():
        if plan.get("days") == days:
            return key
    return "custom"


def _resolve_plan(days=None, plan_key: Optional[str] = None):
    # برای راحتی، grant(uid, "monthly", admin_id) هم پشتیبانی می‌شود.
    if isinstance(days, str) and not days.strip().isdigit() and plan_key is None:
        plan_key, days = days.strip(), None

    if plan_key is not None:
        plan_key = str(plan_key).strip().lower()
        plan = settings.VIP_PLANS.get(plan_key)
        if not plan:
            raise ValueError("پلن VIP معتبر نیست.")
        plan_days = plan.get("days")
        if days is not None and _positive_days(days) != plan_days:
            raise ValueError("مدت واردشده با پلن انتخابی هم‌خوان نیست.")
        days = plan_days
    else:
        days = _positive_days(days)
        plan_key = _plan_for_days(days)

    return plan_key, days


def _insert_event(conn, membership_id, telegram_id, event, detail=None, actor=None, created_at=None):
    cursor = conn.execute(
        "INSERT INTO vip_events (membership_id, telegram_id, event, detail, actor, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (int(membership_id), int(telegram_id), str(event), detail, actor, created_at or _iso(_now())),
    )
    return cursor.lastrowid


def _expire_due(conn, telegram_id: Optional[int] = None, now: Optional[datetime] = None) -> int:
    """اعلان را در موعد پایان اشتراک صف می‌کند؛ وضعیت/حذف گروه پس از grace نهایی می‌شود."""
    now = now or _now()
    grace_hours = max(0, int(settings.VIP_GRACE_HOURS))
    sql = (
        "SELECT id, telegram_id, expires_at FROM vip_memberships "
        "WHERE status='active' AND expires_at IS NOT NULL"
    )
    params = ()
    if telegram_id is not None:
        sql += " AND telegram_id=?"
        params = (int(telegram_id),)

    expired = 0
    now_text = _iso(now)
    for membership_id, uid, expires_at in conn.execute(sql, params).fetchall():
        end_at = _parse_datetime(expires_at)
        if end_at is None:
            continue

        # هشدار پایان اشتراک به grace وابسته نیست؛ حتی اگر سرویس مدتی خاموش
        # بوده باشد، اولین اجرای بعدی این رویداد را به صف اعلان اضافه می‌کند.
        if end_at <= now:
            pending = conn.execute(
                "SELECT 1 FROM vip_events WHERE membership_id=? "
                "AND event='expiry_notification_pending' LIMIT 1",
                (membership_id,),
            ).fetchone()
            if not pending:
                _insert_event(
                    conn, membership_id, uid, "expiry_notification_pending",
                    detail=f"expires_at={expires_at}; grace_hours={grace_hours}",
                    actor=0, created_at=now_text,
                )

        # grace فقط وضعیت نهایی عضویت و عملیات گروهی را عقب می‌اندازد.
        if end_at + timedelta(hours=grace_hours) <= now:
            updated = conn.execute(
                "UPDATE vip_memberships SET status='expired', updated_at=? "
                "WHERE id=? AND status='active'",
                (now_text, membership_id),
            )
            if updated.rowcount == 1:
                _insert_event(
                    conn, membership_id, uid, "expired",
                    detail=f"expires_at={expires_at}; grace_hours={grace_hours}",
                    actor=0, created_at=now_text,
                )
                expired += 1
    return expired


def _membership_from_row(row):
    if not row:
        return None
    item = dict(zip(_MEMBERSHIP_COLUMNS.split(", "), row))
    end_at = _parse_datetime(item["expires_at"])
    if end_at is None:
        item["days_remaining"] = None
    else:
        item["days_remaining"] = max(0, math.ceil((end_at - _now()).total_seconds() / 86400))
    return item


def init_db():
    """ساخت امن دو جدول VIP و ایندکس‌ها در دیتابیس سایت."""
    conn = get_db()
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS vip_memberships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL,
            plan_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active', 'expired', 'revoked', 'pending')),
            started_at TEXT NOT NULL,
            expires_at TEXT,
            source TEXT NOT NULL DEFAULT 'manual',
            granted_by INTEGER,
            order_id TEXT,
            amount_usd REAL,
            note TEXT,
            tg_invite_link TEXT,
            joined_group_at TEXT,
            removed_group_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vip_tg ON vip_memberships(telegram_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vip_expiry ON vip_memberships(status, expires_at)"
        )
        conn.execute("""CREATE TABLE IF NOT EXISTS vip_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            membership_id INTEGER NOT NULL
                REFERENCES vip_memberships(id) ON DELETE CASCADE,
            telegram_id INTEGER NOT NULL,
            event TEXT NOT NULL,
            detail TEXT,
            actor INTEGER,
            created_at TEXT NOT NULL
        )""")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vip_events_lookup ON vip_events(membership_id, event)"
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def log_event(membership_id: int, telegram_id: int, event: str,
              detail: Optional[str] = None, actor: Optional[int] = None) -> int:
    """ثبت یک رویداد در دفتر تاریخچه‌ی VIP."""
    if not event or not str(event).strip():
        raise ValueError("نوع رویداد الزامی است.")
    conn = get_db()
    try:
        event_id = _insert_event(conn, membership_id, telegram_id, event, detail, actor)
        conn.commit()
        return event_id
    finally:
        conn.close()


def get_active(telegram_id: int):
    """آخرین عضویت فعال یک کاربر؛ عضویت منقضی‌شده هنگام خواندن به expired تبدیل می‌شود."""
    uid = int(telegram_id)
    conn = get_db()
    try:
        _expire_due(conn, telegram_id=uid)
        row = conn.execute(
            f"SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships "
            "WHERE telegram_id=? AND status='active' ORDER BY id DESC LIMIT 1",
            (uid,),
        ).fetchone()
        conn.commit()
        return _membership_from_row(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_active():
    """فهرست همه‌ی عضویت‌های فعال همراه با days_remaining؛ lifetime مقدار None دارد."""
    conn = get_db()
    try:
        _expire_due(conn)
        rows = conn.execute(
            f"SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships "
            "WHERE status='active' ORDER BY expires_at IS NULL, expires_at ASC, id DESC"
        ).fetchall()
        conn.commit()
        return [_membership_from_row(row) for row in rows]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_active_for_notifications():
    """عضویت‌های فعال زمان‌دار را بدون اجرای lazy-expiry برای جاب برمی‌گرداند."""
    conn = get_db()
    try:
        rows = conn.execute(
            f"SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships "
            "WHERE status='active' AND expires_at IS NOT NULL "
            "ORDER BY expires_at ASC, id ASC"
        ).fetchall()
        return [_membership_from_row(row) for row in rows]
    finally:
        conn.close()


def list_pending_expiry_notifications():
    """عضویت‌های منقضی‌شده‌ای که اعلان همه‌ی گیرنده‌ها هنوز کامل نشده است."""
    columns = ", ".join(
        f"m.{column}" for column in _MEMBERSHIP_COLUMNS.split(", ")
    )
    conn = get_db()
    try:
        rows = conn.execute(
            f"""SELECT {columns}
                FROM vip_memberships AS m
                WHERE m.status IN ('active', 'expired')
                  AND EXISTS (
                      SELECT 1 FROM vip_events AS pending
                      WHERE pending.membership_id=m.id
                        AND pending.event='expiry_notification_pending'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM vip_events AS completed
                      WHERE completed.membership_id=m.id
                        AND completed.event='expiry_notifications_complete'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM vip_events AS superseded
                      WHERE superseded.membership_id=m.id
                        AND superseded.event='expiry_notifications_superseded'
                  )
                ORDER BY m.expires_at ASC, m.id ASC"""
        ).fetchall()
        return [_membership_from_row(row) for row in rows]
    finally:
        conn.close()


def expire_due_memberships(now: Optional[datetime] = None) -> int:
    """انقضای عضویت‌های سررسیدشده را ثبت و اعلان آن‌ها را در صف قرار می‌دهد."""
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        count = _expire_due(conn, now=now or _now())
        conn.commit()
        return count
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def has_event(membership_id: int, event: str,
              detail: Optional[str] = None) -> bool:
    """بررسی وجود رویداد برای idempotency؛ در صورت نیاز detail هم دقیق تطبیق می‌شود."""
    conn = get_db()
    try:
        if detail is None:
            row = conn.execute(
                "SELECT 1 FROM vip_events WHERE membership_id=? AND event=? LIMIT 1",
                (int(membership_id), str(event)),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT 1 FROM vip_events "
                "WHERE membership_id=? AND event=? AND detail=? LIMIT 1",
                (int(membership_id), str(event), str(detail)),
            ).fetchone()
        return row is not None
    finally:
        conn.close()


def get_membership(membership_id: int):
    """بازیابی یک دوره‌ی اشتراک بر اساس شناسه‌ی داخلی."""
    conn = get_db()
    try:
        row = conn.execute(
            f"SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships WHERE id=?",
            (int(membership_id),),
        ).fetchone()
        return _membership_from_row(row)
    finally:
        conn.close()


def store_invite_link(membership_id: int, telegram_id: int, invite_link: str) -> bool:
    """ذخیره‌ی آخرین لینک تک‌مصرف فقط برای عضویت فعال."""
    if not invite_link or not str(invite_link).strip():
        raise ValueError("لینک دعوت معتبر نیست.")
    now_text = _iso(_now())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "UPDATE vip_memberships SET tg_invite_link=?, updated_at=? "
            "WHERE id=? AND telegram_id=? AND status='active'",
            (str(invite_link).strip(), now_text, int(membership_id), int(telegram_id)),
        )
        if cursor.rowcount != 1:
            raise ValueError("عضویت فعال برای ذخیره‌ی لینک دعوت پیدا نشد.")
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def record_group_join(telegram_id: int, now: Optional[datetime] = None):
    """ورود/ورود مجدد به گروه را ثبت می‌کند؛ callback تکراری رویداد تکراری نمی‌سازد."""
    uid = _positive_id(telegram_id, "شناسه کاربر")
    now = now or _now()
    now_text = _iso(now)
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _expire_due(conn, telegram_id=uid, now=now)
        row = conn.execute(
            f"SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships "
            "WHERE telegram_id=? AND status='active' ORDER BY id DESC LIMIT 1",
            (uid,),
        ).fetchone()
        member = _membership_from_row(row)
        if not member:
            conn.commit()
            return None

        last_transition = conn.execute(
            "SELECT event FROM vip_events WHERE membership_id=? "
            "AND event IN ('joined', 'rejoined', 'left') "
            "ORDER BY id DESC LIMIT 1",
            (member["id"],),
        ).fetchone()
        if last_transition and last_transition[0] in ("joined", "rejoined"):
            conn.commit()
            return member

        event_name = (
            "rejoined"
            if last_transition or member.get("joined_group_at") or member.get("removed_group_at")
            else "joined"
        )
        conn.execute(
            "UPDATE vip_memberships SET joined_group_at=?, updated_at=? "
            "WHERE id=? AND status='active'",
            (now_text, now_text, member["id"]),
        )
        _insert_event(
            conn, member["id"], uid, event_name,
            detail="telegram_chat_member_update", actor=0, created_at=now_text,
        )
        member["joined_group_at"] = now_text
        member["updated_at"] = now_text
        conn.commit()
        return member
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def record_group_leave(telegram_id: int, now: Optional[datetime] = None) -> bool:
    """خروج داوطلبانه را ثبت می‌کند؛ وضعیت اشتراک فعال را تغییر نمی‌دهد."""
    uid = _positive_id(telegram_id, "شناسه کاربر")
    now = now or _now()
    now_text = _iso(now)
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _expire_due(conn, telegram_id=uid, now=now)
        row = conn.execute(
            "SELECT id, joined_group_at, removed_group_at FROM vip_memberships "
            "WHERE telegram_id=? AND status='active' ORDER BY id DESC LIMIT 1",
            (uid,),
        ).fetchone()
        if not row:
            conn.commit()
            return False

        membership_id, joined_text, removed_text = row
        last_transition = conn.execute(
            "SELECT event FROM vip_events WHERE membership_id=? "
            "AND event IN ('joined', 'rejoined', 'left') "
            "ORDER BY id DESC LIMIT 1",
            (membership_id,),
        ).fetchone()
        if last_transition and last_transition[0] == "left":
            conn.commit()
            return False

        conn.execute(
            "UPDATE vip_memberships SET removed_group_at=?, updated_at=? "
            "WHERE id=? AND status='active'",
            (now_text, now_text, membership_id),
        )
        _insert_event(
            conn, membership_id, uid, "left",
            detail="telegram_chat_member_update", actor=0, created_at=now_text,
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def record_group_removed(membership_id: int, telegram_id: int) -> bool:
    """ثبت خروج موفق از گروه و timestamp آن؛ تکرارپذیر و idempotent."""
    now_text = _iso(_now())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT 1 FROM vip_events WHERE membership_id=? AND event='removed' LIMIT 1",
            (int(membership_id),),
        ).fetchone()
        if existing:
            conn.commit()
            return False
        cursor = conn.execute(
            "UPDATE vip_memberships SET removed_group_at=COALESCE(removed_group_at, ?), "
            "updated_at=? WHERE id=? AND telegram_id=? AND status IN ('expired', 'revoked')",
            (now_text, now_text, int(membership_id), int(telegram_id)),
        )
        if cursor.rowcount != 1:
            raise ValueError("عضویت منقضی یا لغوشده برای ثبت خروج پیدا نشد.")
        _insert_event(
            conn, membership_id, telegram_id, "removed",
            detail="telegram_ban_then_unban", actor=0, created_at=now_text,
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def has_recent_event(membership_id: int, event: str, within_hours: int,
                     now: Optional[datetime] = None) -> bool:
    """بررسی می‌کند رویدادی در بازه‌ی زمانی اخیر ثبت شده است یا نه."""
    hours = max(0, int(within_hours))
    cutoff = _iso((now or _now()) - timedelta(hours=hours))
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT 1 FROM vip_events WHERE membership_id=? AND event=? "
            "AND created_at>=? LIMIT 1",
            (int(membership_id), str(event), cutoff),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def has_event_after(membership_id: int, event: str, after_event: str) -> bool:
    """آیا رویداد event بعد از آخرین after_event اتفاق افتاده است؟"""
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT 1 FROM vip_events AS candidate "
            "WHERE candidate.membership_id=? AND candidate.event=? "
            "AND candidate.id > COALESCE(("
            "SELECT MAX(previous.id) FROM vip_events AS previous "
            "WHERE previous.membership_id=? AND previous.event=?"
            "), 0) LIMIT 1",
            (int(membership_id), str(event), int(membership_id), str(after_event)),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def list_admin_memberships(status: str = "all", query: str = "",
                           page: int = 1, page_size: int = 10):
    """فهرست صفحه‌بندی‌شده‌ی همه‌ی دوره‌های VIP، فقط برای ابزار مدیریتی."""
    allowed_statuses = {"all", "active", "expired", "revoked", "pending"}
    status = str(status or "all").strip().lower()
    if status not in allowed_statuses:
        raise ValueError("فیلتر وضعیت VIP معتبر نیست.")
    query = str(query or "").strip()
    if len(query) > 32 or (query and not query.isdecimal()):
        raise ValueError("جست‌وجو باید شناسه عددی تلگرام باشد.")
    if isinstance(page, bool) or int(page) < 1:
        raise ValueError("شماره صفحه معتبر نیست.")
    if isinstance(page_size, bool) or int(page_size) < 1 or int(page_size) > 50:
        raise ValueError("اندازه صفحه باید بین ۱ تا ۵۰ باشد.")

    page = int(page)
    page_size = int(page_size)
    offset = (page - 1) * page_size
    if offset > 2**63 - 1:
        raise ValueError("شماره صفحه خارج از محدوده مجاز است.")

    where = []
    params = []
    if status != "all":
        where.append("m.status=?")
        params.append(status)
    if query:
        where.append("CAST(m.telegram_id AS TEXT) LIKE ?")
        params.append(f"%{query}%")
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    conn = get_db()
    try:
        counts = {
            str(row[0]): int(row[1])
            for row in conn.execute(
                "SELECT status, COUNT(*) FROM vip_memberships GROUP BY status"
            ).fetchall()
        }
        total = int(conn.execute(
            "SELECT COUNT(*) FROM vip_memberships AS m" + where_sql,
            tuple(params),
        ).fetchone()[0])
        pages = (total + page_size - 1) // page_size
        page = min(page, pages) if pages else 1
        offset = (page - 1) * page_size

        rows = conn.execute(
            f"""SELECT {_MEMBERSHIP_COLUMNS},
                    (SELECT state.event FROM vip_events AS state
                     WHERE state.membership_id=m.id
                       AND state.event IN ('joined', 'rejoined', 'left', 'removed')
                     ORDER BY state.id DESC LIMIT 1) AS group_state_event,
                    (SELECT invite.created_at FROM vip_events AS invite
                     WHERE invite.membership_id=m.id AND invite.event='invite_issued'
                     ORDER BY invite.id DESC LIMIT 1) AS last_invite_at
                FROM vip_memberships AS m
                {where_sql}
                ORDER BY m.updated_at DESC, m.id DESC
                LIMIT ? OFFSET ?""",
            tuple(params + [page_size, offset]),
        ).fetchall()

        items = []
        column_count = len(_MEMBERSHIP_COLUMNS.split(", "))
        for row in rows:
            item = _membership_from_row(row[:column_count])
            group_event = row[column_count]
            last_invite_at = row[column_count + 1]
            if group_event in ("joined", "rejoined"):
                group_status = "member"
            elif group_event == "left":
                group_status = "left"
            elif group_event == "removed":
                group_status = "removed"
            elif item.get("joined_group_at"):
                joined_at = _parse_datetime(item.get("joined_group_at"))
                removed_at = _parse_datetime(item.get("removed_group_at"))
                if joined_at and (removed_at is None or joined_at > removed_at):
                    group_status = "member"
                elif removed_at:
                    group_status = "left"
                else:
                    group_status = "unknown"
            elif last_invite_at:
                group_status = "invited"
            else:
                group_status = "not_joined"
            item["group_status"] = group_status
            item["last_invite_at"] = last_invite_at
            items.append(item)

        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
            "summary": {
                "active": counts.get("active", 0),
                "expired": counts.get("expired", 0),
                "revoked": counts.get("revoked", 0),
                "pending": counts.get("pending", 0),
                "all": sum(counts.values()),
            },
        }
    finally:
        conn.close()


def list_membership_events(membership_id: int, limit: int = 30):
    """جدیدترین رویدادهای یک دوره‌ی عضویت برای جزئیات مدیریتی."""
    mid = _positive_id(membership_id, "شناسه عضویت")
    if isinstance(limit, bool) or int(limit) < 1 or int(limit) > 100:
        raise ValueError("تعداد رویداد باید بین ۱ تا ۱۰۰ باشد.")
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, event, detail, actor, created_at FROM vip_events "
            "WHERE membership_id=? ORDER BY id DESC LIMIT ?",
            (mid, int(limit)),
        ).fetchall()
        return [
            {
                "id": int(row[0]),
                "event": row[1],
                "detail": row[2],
                "actor": row[3],
                "created_at": row[4],
            }
            for row in rows
        ]
    finally:
        conn.close()


def list_active_missing_invite(now: Optional[datetime] = None):
    """اعضای فعالِ خارج از گروه که دعوت تازه/قابل‌استفاده ندارند."""
    cutoff = _iso((now or _now()) - timedelta(hours=48))
    conn = get_db()
    try:
        rows = conn.execute(
            f"""SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships AS m
                WHERE m.status='active'
                  AND COALESCE((
                      SELECT state.event FROM vip_events AS state
                      WHERE state.membership_id=m.id
                        AND state.event IN ('joined', 'rejoined', 'left')
                      ORDER BY state.id DESC LIMIT 1
                  ), '') NOT IN ('joined', 'rejoined')
                  AND NOT (
                      NOT EXISTS (
                          SELECT 1 FROM vip_events AS state
                          WHERE state.membership_id=m.id
                            AND state.event IN ('joined', 'rejoined', 'left')
                      )
                      AND m.joined_group_at IS NOT NULL
                      AND (m.removed_group_at IS NULL
                           OR m.joined_group_at > m.removed_group_at)
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM vip_events AS invite
                      WHERE invite.membership_id=m.id
                        AND invite.event='invite_issued'
                        AND invite.created_at>=?
                        AND invite.id > COALESCE((
                            SELECT MAX(left_event.id) FROM vip_events AS left_event
                            WHERE left_event.membership_id=m.id
                              AND left_event.event='left'
                        ), 0)
                  )
                ORDER BY m.id ASC""",
            (cutoff,),
        ).fetchall()
        return [_membership_from_row(row) for row in rows]
    finally:
        conn.close()


def list_pending_group_removals():
    """دوره‌های واقعاً لغوشده/منقضی‌شده که هنوز خروج گروهی‌شان تأیید نشده است."""
    columns = ", ".join(f"m.{column}" for column in _MEMBERSHIP_COLUMNS.split(", "))
    conn = get_db()
    try:
        rows = conn.execute(
            f"""SELECT {columns}
                FROM vip_memberships AS m
                WHERE m.status IN ('expired', 'revoked')
                  AND (
                      (m.status='expired' AND EXISTS (
                          SELECT 1 FROM vip_events AS state_event
                          WHERE state_event.membership_id=m.id AND state_event.event='expired'
                      ))
                      OR
                      (m.status='revoked' AND EXISTS (
                          SELECT 1 FROM vip_events AS state_event
                          WHERE state_event.membership_id=m.id AND state_event.event='revoked'
                      ))
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM vip_events AS removed
                      WHERE removed.membership_id=m.id AND removed.event='removed'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM vip_memberships AS active
                      WHERE active.telegram_id=m.telegram_id AND active.status='active'
                  )
                ORDER BY m.id ASC"""
        ).fetchall()
        return [_membership_from_row(row) for row in rows]
    finally:
        conn.close()


def grant(telegram_id: int, days=None, granted_by: Optional[int] = None,
          note: Optional[str] = None, source: str = "manual",
          plan_key: Optional[str] = None):
    """اعطای یک دوره‌ی جدید؛ برای عضویت فعال موجود باید از extend استفاده شود."""
    uid = _positive_id(telegram_id, "شناسه تلگرام")
    admin_id = _positive_id(granted_by, "شناسه ادمین اعطاکننده")
    plan_key, duration_days = _resolve_plan(days, plan_key)
    source = str(source or "manual").strip().lower()
    if source not in {"manual", "gift", "migration", "payment"}:
        raise ValueError("منبع عضویت معتبر نیست.")

    now = _now()
    now_text = _iso(now)
    expires_at = _iso(now + timedelta(days=duration_days)) if duration_days is not None else None
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _expire_due(conn, telegram_id=uid, now=now)
        active = conn.execute(
            "SELECT id FROM vip_memberships WHERE telegram_id=? AND status='active' LIMIT 1",
            (uid,),
        ).fetchone()
        if active:
            raise ValueError("این کاربر عضویت فعال دارد؛ برای اضافه‌کردن مدت از تمدید استفاده کنید.")

        cursor = conn.execute(
            "INSERT INTO vip_memberships "
            "(telegram_id, plan_key, status, started_at, expires_at, source, granted_by, "
            "note, created_at, updated_at) "
            "VALUES (?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)",
            (uid, plan_key, now_text, expires_at, source, admin_id,
             (str(note).strip()[:500] if note else None), now_text, now_text),
        )
        membership_id = cursor.lastrowid
        _insert_event(
            conn, membership_id, uid, "granted",
            detail=f"plan={plan_key}; days={duration_days if duration_days is not None else 'lifetime'}",
            actor=admin_id, created_at=now_text,
        )
        conn.commit()
        logger.info(
            "VipGrant: uid=%s plan=%s until=%s by=%s src=%s",
            uid, plan_key, expires_at or "lifetime", admin_id, source,
        )
        row = conn.execute(
            f"SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships WHERE id=?",
            (membership_id,),
        ).fetchone()
        return _membership_from_row(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def extend(telegram_id: int, days: int, granted_by: int):
    """تمدید با ایجاد ردیف دوره‌ی جدید و حفظ باقی‌مانده‌ی دوره‌ی قبلی."""
    uid = _positive_id(telegram_id, "شناسه کاربر")
    admin_id = _positive_id(granted_by, "شناسه ادمین")
    duration_days = _positive_days(days)

    now = _now()
    now_text = _iso(now)
    plan_key = _plan_for_days(duration_days)
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _expire_due(conn, telegram_id=uid, now=now)
        row = conn.execute(
            f"SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships "
            "WHERE telegram_id=? AND status='active' ORDER BY id DESC LIMIT 1",
            (uid,),
        ).fetchone()
        current = _membership_from_row(row)
        if not current:
            raise ValueError("عضویت فعال پیدا نشد؛ ابتدا عضویت را اعطا کنید.")
        old_expiry = _parse_datetime(current["expires_at"])
        if old_expiry is None:
            raise ValueError("عضویت مادام‌العمر قابل تمدید نیست.")

        new_start = max(old_expiry, now)
        new_expiry = new_start + timedelta(days=duration_days)
        start_text = _iso(new_start)
        expiry_text = _iso(new_expiry)

        conn.execute(
            "UPDATE vip_memberships SET status='expired', updated_at=? "
            "WHERE id=? AND status='active'",
            (now_text, current["id"]),
        )
        cursor = conn.execute(
            "INSERT INTO vip_memberships "
            "(telegram_id, plan_key, status, started_at, expires_at, source, granted_by, "
            "note, created_at, updated_at) "
            "VALUES (?, ?, 'active', ?, ?, 'manual', ?, ?, ?, ?)",
            (uid, plan_key, start_text, expiry_text, admin_id,
             current.get("note"), now_text, now_text),
        )
        new_id = cursor.lastrowid
        detail = f"previous_id={current['id']}; old_until={current['expires_at']}; new_until={expiry_text}"
        _insert_event(conn, current["id"], uid, "renewed",
                      detail=f"new_membership_id={new_id}; {detail}",
                      actor=admin_id, created_at=now_text)
        # فقط اعلان واقعاً صف‌شده و هنوز تکمیل‌نشده را supersede می‌کنیم تا
        # تاریخچه برای تمدیدهای عادی، رویداد لغوِ بی‌دلیل نمایش ندهد.
        pending_expiry = conn.execute(
            "SELECT 1 FROM vip_events AS pending "
            "WHERE pending.membership_id=? AND pending.event='expiry_notification_pending' "
            "AND NOT EXISTS (SELECT 1 FROM vip_events AS completed "
            "WHERE completed.membership_id=pending.membership_id "
            "AND completed.event='expiry_notifications_complete') LIMIT 1",
            (current["id"],),
        ).fetchone()
        if pending_expiry:
            _insert_event(
                conn, current["id"], uid, "expiry_notifications_superseded",
                detail=f"renewed_to={new_id}", actor=admin_id, created_at=now_text,
            )
        _insert_event(conn, new_id, uid, "granted",
                      detail=f"renewal_of={current['id']}; days={duration_days}",
                      actor=admin_id, created_at=now_text)
        conn.commit()
        logger.info(
            "VipRenew: uid=%s plan=%s old=%s new=%s by=%s",
            uid, plan_key, current["expires_at"], expiry_text, admin_id,
        )
        new_row = conn.execute(
            f"SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships WHERE id=?",
            (new_id,),
        ).fetchone()
        return _membership_from_row(new_row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def revoke(telegram_id: int, granted_by: int, reason: Optional[str] = None):
    """لغو دستی آخرین عضویت فعال کاربر."""
    uid = _positive_id(telegram_id, "شناسه کاربر")
    admin_id = _positive_id(granted_by, "شناسه ادمین")

    now_text = _iso(_now())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _expire_due(conn, telegram_id=uid)
        row = conn.execute(
            f"SELECT {_MEMBERSHIP_COLUMNS} FROM vip_memberships "
            "WHERE telegram_id=? AND status='active' ORDER BY id DESC LIMIT 1",
            (uid,),
        ).fetchone()
        current = _membership_from_row(row)
        if not current:
            raise ValueError("عضویت فعال پیدا نشد.")
        detail = str(reason).strip()[:500] if reason else "manual revoke"
        conn.execute(
            "UPDATE vip_memberships SET status='revoked', updated_at=? WHERE id=?",
            (now_text, current["id"]),
        )
        _insert_event(conn, current["id"], uid, "revoked", detail=detail,
                      actor=admin_id, created_at=now_text)
        conn.commit()
        logger.info("VipRevoke: uid=%s mid=%s by=%s", uid, current["id"], admin_id)
        current["status"] = "revoked"
        current["updated_at"] = now_text
        return current
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
