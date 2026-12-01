"""
CRUD سیگنال‌های سایت — جایگزین signal_create/signal_edit/signal_set_result/
signal_toggle_entry_open. مجوز (کی حق ویرایش/تأیید نتیجه داره) این‌جا چک
نمی‌شه — لایه‌ی route اینو با site.auth.get_session قبلش انجام می‌ده.

⚠️ caller_name/date: برخلاف نسخه‌ی قبلی (که این دو رو تو bulk-import سایت
اصلاً به سرور نمی‌فرستاد — باگ‌شده بود)، این‌جا از اول جزو پارامترهای
create_signal هستن، چون خودمون داریم اسکیما رو از صفر می‌سازیم.
"""
import re
import time
from datetime import datetime, timedelta, timezone

from signal_bot.site.db import get_db

_EDITABLE_FIELDS = [
    "channel", "coin", "direction", "tier", "entry_open", "note", "hashtag", "hold_period",
    "thesis", "rating", "before_img", "after_img", "buy_link",
    "contract_address", "dex_type", "caller_name", "created_at",
    "chain", "entry_price", "risk_level",
]

_ENTRY_PRICE_ENQUEUE_MAX_AGE_SECONDS = 15 * 60


def _is_recent_signal_timestamp(value) -> bool:
    """Avoid assigning today's quote as the entry price of an imported old signal."""
    if not value:
        return False
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds()
        return -300 <= age <= _ENTRY_PRICE_ENQUEUE_MAX_AGE_SECONDS
    except (TypeError, ValueError, OverflowError):
        return False


def _enqueue_entry_price_job(conn, signal_id: int, contract_address: str) -> None:
    address = str(contract_address or "").strip()
    if not address:
        conn.execute("DELETE FROM entry_price_jobs WHERE signal_id=?", (signal_id,))
        return
    now = time.time()
    conn.execute(
        """INSERT INTO entry_price_jobs
           (signal_id, contract_address, status, attempts, next_try_at,
            created_at, updated_at, lease_until, last_attempt_at,
            completed_at, last_error)
           VALUES (?, ?, 'pending', 0, 0, ?, ?, NULL, NULL, NULL, NULL)
           ON CONFLICT(signal_id) DO UPDATE SET
             contract_address=excluded.contract_address,
             status='pending', attempts=0, next_try_at=0,
             created_at=excluded.created_at, updated_at=excluded.updated_at,
             lease_until=NULL, last_attempt_at=NULL, completed_at=NULL, last_error=NULL""",
        (signal_id, address, now, now),
    )


def _delete_entry_price_job(conn, signal_id: int) -> None:
    conn.execute("DELETE FROM entry_price_jobs WHERE signal_id=?", (signal_id,))


def _iso_utc(value):
    """
    🚨 فیکس منطقه‌ی زمانی در خروجی API:
    created_at با datetime.utcnow().isoformat() ذخیره می‌شه، یعنی یه رشته‌ی
    «۲۰۲۶-۰۹-۲۰T۱۷:۳۵:۰۰» بدون هیچ نشانگر منطقه‌ی زمانی. طبق استاندارد
    ECMAScript، `new Date(...)` روی یه رشته‌ی date-time بدونِ offset، اون رو
    به‌عنوان **ساعت محلی** تفسیر می‌کنه — نه UTC. پس روی دستگاه کاربر ایرانی
    (+۳:۳۰) هر سیگنال ۳ ساعت‌ونیم قدیمی‌تر از واقعیت دیده می‌شد، که فیلتر
    «امروز/این هفته» رو در لبه‌ها اشتباه می‌کرد.
    در خودِ دیتابیس چیزی عوض نمی‌شه (تا مقایسه‌های رشته‌ای موجود نشکنن)؛
    فقط موقع تحویل به کلاینت، Z اضافه می‌شه.
    """
    if not value:
        return value
    text = str(value)
    if text.endswith("Z") or "+" in text[10:] or text[10:].count("-") > 0:
        return text
    return text + "Z"


# ══════════════════════════════════════════════════════════════════════════
#  ردیابی قیمت لحظه‌ای (طرح: PRICE_TRACKING_DESIGN.md، تصمیم «ترکیبی»)
#
#  یک سیگنال باز با contract_address+chain، تا این پنجره‌ی زمانی *یا* تا
#  بسته‌شدن نتیجه (win/loss) — هرکدام زودتر برسد — قیمتش دنبال می‌شود.
#  بعد از آن، current_price/price_updated_at همان مقدار آخر را نگه می‌دارند
#  (فریز می‌شوند، پاک نمی‌شوند) و UI باید صریح بگوید «آپدیت متوقف شد».
# ══════════════════════════════════════════════════════════════════════════
_PRICE_TRACK_DAYS = 7


def _is_price_tracking_active(row) -> bool:
    """
    ⚠️ فراخوان باید row["created_at"] را *بعد* از _iso_utc() (یعنی با Z در
    انتها) بدهد — چون در get_feed دقیقاً همان لحظه صدا زده می‌شود. این تابع
    خودش Z را قبل از fromisoformat می‌بُرد تا با قرارداد naive-UTC بقیه‌ی
    پروژه (datetime.utcnow() بدون tzinfo) یکی بماند، وگرنه تفریق دو
    datetime آگاه/ناآگاه از منطقه‌ی زمانی خطا می‌دهد.
    """
    if row.get("outcome_status") != "open":
        return False
    if not row.get("contract_address") or not row.get("chain"):
        return False
    raw = row.get("created_at")
    if not raw:
        return False
    try:
        created = datetime.fromisoformat(str(raw).rstrip("Z"))
    except (TypeError, ValueError):
        return False
    return (datetime.utcnow() - created) < timedelta(days=_PRICE_TRACK_DAYS)


def set_entry_price(signal_id: int, chain: str, entry_price: float, current_price: float = None) -> bool:
    """
    قیمت لحظه‌ی ثبت سیگنال — یک‌بار، درست بعد از اینکه contract_address ثبت
    یا ویرایش شد (به‌صورت async، نگاه کن به routes.py::_fetch_and_store_entry_price
    تا مسدود نکنه پاسخ HTTP رو). current_price هم همون لحظه با همون مقدار پر
    می‌شه تا فوراً یه نقطه‌ی شروع برای درصد تغییر داشته باشیم، نه اینکه تا
    اجرای بعدیِ جاب (حداکثر ۴۵ ثانیه) خالی بمونه.
    """
    conn = get_db()
    try:
        c = conn.cursor()
        now = datetime.utcnow().isoformat()
        c.execute(
            "UPDATE signals SET chain=?, entry_price=?, current_price=?, price_updated_at=? WHERE id=?",
            (chain, entry_price, current_price if current_price is not None else entry_price, now, signal_id),
        )
        updated = c.rowcount > 0
        if updated:
            _delete_entry_price_job(conn, signal_id)
        conn.commit()
        return updated
    finally:
        conn.close()


def update_signal_price(signal_id: int, price: float) -> bool:
    """آپدیت دوره‌ای قیمت لحظه‌ای — از جاب (jobs/scheduled.py) صدا زده می‌شه."""
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute(
            "UPDATE signals SET current_price=?, price_updated_at=? WHERE id=?",
            (price, datetime.utcnow().isoformat(), signal_id),
        )
        updated = c.rowcount > 0
        conn.commit()
        return updated
    finally:
        conn.close()


def get_price_tracking_eligible_signals():
    """
    سیگنال‌های باز با chain+contract_address، داخل پنجره‌ی ۷روزه — برای
    آپدیت current_price نمایشی. برخلاف get_alert_eligible_signals، اینجا
    entry_alert_sent مهم نیست (یه سیگنال بعد از آلارم ورود هم باید قیمتش
    برای UI دنبال بشه) و entry_price هم شرط نیست (اگه هنوز واکشی نشده،
    current_price را داشته باش تا وقتی entry_price هم رسید، بشه فوراً
    درصد تغییر محاسبه کرد).
    """
    conn = get_db()
    try:
        c = conn.cursor()
        since = (datetime.utcnow() - timedelta(days=_PRICE_TRACK_DAYS)).isoformat()
        c.execute(
            """SELECT id, contract_address, chain FROM signals
           WHERE outcome_status='open'
             AND contract_address IS NOT NULL AND contract_address != ''
             AND chain IS NOT NULL AND chain != ''
             AND created_at >= ?""",
            (since,),
        )
        rows = [{"id": r[0], "contract_address": r[1], "chain": r[2]} for r in c.fetchall()]
        return rows
    finally:
        conn.close()


def get_announce_candidates(since_iso: str):
    """سیگنال‌های باز و تأییدشده‌ی اعلام‌نشده که از since_iso به بعد ساخته شدند (UTC)."""
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute(
            """SELECT id, source, owner_telegram_id, caller_name, channel, coin, direction, tier,
                  risk_level, contract_address, entry_price, chain, before_img, created_at
           FROM signals
           WHERE announced_at IS NULL AND outcome_status='open' AND review_status='approved'
             AND created_at >= ?
           ORDER BY id""", (since_iso,))
        cols = [d[0] for d in c.description]
        rows = [dict(zip(cols, r)) for r in c.fetchall()]
        return rows
    finally:
        conn.close()


def mark_announced(signal_id: int) -> bool:
    """اتمیک: True فقط برای فراخوانی‌ای که واقعاً علامت زد."""
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("UPDATE signals SET announced_at=? WHERE id=? AND announced_at IS NULL",
                  (datetime.utcnow().isoformat(), signal_id))
        changed = c.rowcount > 0
        conn.commit()
        return changed
    finally:
        conn.close()


def set_bot_signal_id(site_signal_id: int, bot_signal_id: int):
    """لینک معکوس سایت → ربات (برای سیگنال‌هایی که تو وب‌اپ ساخته شدن)."""
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("UPDATE signals SET bot_signal_id=?, source='site' WHERE id=?",
                  (bot_signal_id, site_signal_id))
        conn.commit()
    finally:
        conn.close()


def repair_bot_signal_link(site_signal_id: int, bot_signal_id: int) -> bool:
    """فقط bot_signal_id خالی را ترمیم می‌کند؛ provenance رکورد را تغییر نمی‌دهد."""
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT bot_signal_id FROM signals WHERE id=?", (site_signal_id,)).fetchone()
        if row is None or (row[0] is not None and row[0] != bot_signal_id):
            conn.rollback()
            return False
        conn.execute(
            "UPDATE signals SET bot_signal_id=? WHERE id=? AND bot_signal_id IS NULL",
            (bot_signal_id, site_signal_id),
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_unlinked_rows():
    """
    سیگنال‌های سایت که هنوز به هیچ سیگنال رباتی لینک نشدن — ورودیِ backfill.
    (bot_signal_id NULL یعنی نه از ربات اومده، نه به ربات رفته.)
    """
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("""SELECT id, owner_telegram_id, coin, direction, note, channel,
                        risk_level, created_at, caller_name, result, outcome_status
                 FROM signals WHERE bot_signal_id IS NULL AND owner_telegram_id IS NOT NULL
                 ORDER BY id""")
        cols = [d[0] for d in c.description]
        rows = [dict(zip(cols, r)) for r in c.fetchall()]
        return rows
    finally:
        conn.close()


def get_by_id_full(signal_id: int):
    """
    یه ردیف کامل سیگنال، با هر id (لینک‌شده یا نه) — برخلاف
    get_unlinked_rows که فقط لینک‌نشده‌ها رو می‌ده. برای خودترمیمیِ لحظه‌ای
    تو site_sync.push_result_from_site لازمه: وقتی نتیجه‌ای برای سیگنالی
    ثبت می‌شه که هنوز به ربات لینک نشده، این تابع داده‌ی لازم برای ساختن
    اون لینک رو در همون لحظه فراهم می‌کنه.
    """
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("""SELECT id, owner_telegram_id, coin, direction, note, channel,
                        risk_level, created_at, caller_name, result, outcome_status,
                        contract_address, chain, entry_price, current_price, price_updated_at
                 FROM signals WHERE id=?""", (signal_id,))
        row = c.fetchone()
        if not row:
            return None
        cols = ["id", "owner_telegram_id", "coin", "direction", "note", "channel",
                "risk_level", "created_at", "caller_name", "result", "outcome_status",
                "contract_address", "chain", "entry_price", "current_price", "price_updated_at"]
        return dict(zip(cols, row))
    finally:
        conn.close()


def count_all() -> int:
    conn = get_db()
    try:
        c = conn.cursor()
        n = c.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
        return n
    finally:
        conn.close()


def get_id_by_bot_signal_id(bot_signal_id: int):
    """پیدا کردن id سایتِ سیگنالی که از بات سینک شده (bot_signal_id غیر-null و
    یکتاست، طبق UNIQUE INDEX تو db.py) — لازم برای push_signal_result که فقط
    bot_signal_id رو داره، نه id خودِ سایت."""
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT id FROM signals WHERE bot_signal_id=?", (bot_signal_id,))
        row = c.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def get_owner(signal_id: int):
    """owner_telegram_id یه سیگنال رو برمی‌گردونه (یا None اگه سیگنال نبود
    یا owner نداشت) — برای چک «فقط صاحبش یا ادمین» رو ثبت نتیجه/toggle entry."""
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT owner_telegram_id FROM signals WHERE id=?", (signal_id,))
        row = c.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def create_signal(
    owner_telegram_id=None, caller_name=None, channel="alt", coin="", direction=None,
    tier="free", note="", hashtag=None, before_img=None, buy_link=None,
    contract_address=None, dex_type=None, source="manual", bot_signal_id=None,
    created_at=None, chain=None, entry_price=None, hold_period=None, thesis=None,
    risk_level="low", owner_username=None, sync_to_bot=False,
):
    """ثبت سیگنال جدید. created_at اگه داده نشه، همین لحظه‌ست — ولی برخلاف
    قبل، بولک-ایمپورت می‌تونه صریح تاریخ تاریخی بده (باگ قبلی همین بود که
    این امکان اصلاً وجود نداشت).
    chain/entry_price: برای آلارم رسیدن به ورود (services/price_feed) — هردو
    اختیاری، بدونشون سیگنال فقط تو polling قیمت نادیده گرفته می‌شه، چیزی
    کرش نمی‌کنه.
    ⚠️ فیکس: hold_period/thesis قبلاً این‌جا اصلاً پذیرفته نمی‌شدن با این‌که
    هم تو اسکیمای دیتابیس (site/db.py) و هم تو allowed_fields (routes.py)
    هستن — یعنی اگه یه‌روز فرانت‌اند این دو فیلد رو موقع ساخت سیگنال
    می‌فرستاد، create_signal(**payload) با TypeError رد می‌شد (۴۰۰ به
    کلاینت). الان کامل پشتیبانی می‌شن، هرچند فعلاً هیچ فرمی این دو رو
    موقع ساخت پر نمی‌کنه (می‌شه بعداً هم از طریق آپدیت ست بشن).
    risk_level: فیچر جدید (خواسته‌ی شریک) — 'low' یا 'high'، پیش‌فرض کم‌ریسک."""
    conn = get_db()
    try:
        from signal_bot.services import durable_sync

        c = conn.cursor()
        created_value = created_at or datetime.utcnow().isoformat()
        if sync_to_bot and owner_telegram_id is not None and source != "bot":
            source = "site"
        c.execute(
            """INSERT INTO signals
           (source, bot_signal_id, owner_telegram_id, caller_name, channel, coin, direction,
            tier, entry_open, review_status, outcome_status, note, hashtag,
            before_img, buy_link, contract_address, dex_type, chain, entry_price,
            hold_period, thesis, risk_level, created_at)
           VALUES (?,?,?,?,?,?,?,?,1,'approved','open',?,?,?,?,?,?,?,?,?,?,?,?)""",
            (source, bot_signal_id, owner_telegram_id, caller_name, channel, coin, direction,
             tier, note, hashtag, before_img, buy_link, contract_address, dex_type, chain, entry_price,
             hold_period, thesis, risk_level, created_value),
        )
        signal_id = c.lastrowid
        if (
            contract_address
            and entry_price is None
            and _is_recent_signal_timestamp(created_value)
        ):
            # این Job در همان تراکنش INSERT سیگنال پایدار می‌شود.
            _enqueue_entry_price_job(conn, signal_id, contract_address)
        if sync_to_bot and owner_telegram_id is not None and source != "bot" and bot_signal_id is None:
            durable_sync.enqueue_event(
                conn, signal_id, "signal.created",
                {
                    "owner_telegram_id": int(owner_telegram_id),
                    "username": owner_username,
                    "caller_name": caller_name,
                    "coin": coin or "",
                    "direction": direction,
                    "note": note or "",
                    "channel": channel or "alt",
                    "risk_level": risk_level or "low",
                    "created_at": created_value,
                },
            )
        conn.commit()
        return signal_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_alert_eligible_signals():
    """سیگنال‌های باز (outcome_status='open') که chain+contract_address+entry_price
    دارن و هنوز آلارم نخوردن — ورودی services/price_feed.get_current_prices."""
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("""SELECT id, contract_address, chain, entry_price, direction, coin
                 FROM signals
                 WHERE outcome_status='open' AND entry_alert_sent=0
                   AND contract_address IS NOT NULL AND contract_address != ''
                   AND chain IS NOT NULL AND chain != ''
                   AND entry_price IS NOT NULL""")
        rows = [{"id": r[0], "contract_address": r[1], "chain": r[2], "entry_price": r[3],
                 "direction": r[4], "coin": r[5]} for r in c.fetchall()]
        return rows
    finally:
        conn.close()


def mark_entry_alert_sent(signal_id: int):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("UPDATE signals SET entry_alert_sent=1 WHERE id=?", (signal_id,))
        conn.commit()
    finally:
        conn.close()


def edit_signal(signal_id: int, **fields):
    """الگوی COALESCE: فقط فیلدهایی که واقعاً پاس داده شدن (یعنی تو fields
    هستن، حتی اگه مقدارشون None/خالی باشه) آپدیت می‌شن؛ بقیه دست‌نخورده
    می‌مونن. برای پاک‌کردن یه فیلد اختیاری، مقدارش رو صراحتاً None/'' پاس
    بده — این دقیقاً همون رفتاریه که تو باگ قبلی (قبل از فیکس) نداشت.
    برمی‌گردونه True اگه سیگنال پیدا شد و آپدیت شد، وگرنه False."""
    unknown = set(fields) - set(_EDITABLE_FIELDS)
    if unknown:
        raise ValueError(f"فیلدهای ناشناخته برای edit_signal: {unknown}")
    if not fields:
        return True  # هیچ‌چی برای آپدیت نیست، خطا هم نیست

    set_clause = ", ".join(f"{k}=?" for k in fields)
    values = list(fields.values()) + [signal_id]
    conn = get_db()
    try:
        from signal_bot.services import durable_sync

        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute(
            "SELECT contract_address, entry_price FROM signals WHERE id=?",
            (signal_id,),
        ).fetchone()
        if previous is None:
            conn.commit()
            return False

        cursor = conn.execute(f"UPDATE signals SET {set_clause} WHERE id=?", values)
        updated = cursor.rowcount > 0
        if updated:
            current = conn.execute(
                "SELECT contract_address, entry_price FROM signals WHERE id=?",
                (signal_id,),
            ).fetchone()
            old_address = str(previous[0] or "").strip().lower()
            new_address = str(current[0] or "").strip()
            address_changed = old_address != new_address.lower()

            if address_changed:
                # قیمت/شبکه‌ی قبلی متعلق به قرارداد قدیمی است و نباید روی قرارداد
                # تازه نمایش داده شود. مقادیر صریح همین ویرایش حفظ می‌شوند.
                resets = ["current_price=NULL", "price_updated_at=NULL"]
                if "chain" not in fields:
                    resets.append("chain=NULL")
                if "entry_price" not in fields:
                    resets.append("entry_price=NULL")
                conn.execute(
                    f"UPDATE signals SET {', '.join(resets)} WHERE id=?",
                    (signal_id,),
                )
                current = conn.execute(
                    "SELECT contract_address, entry_price FROM signals WHERE id=?",
                    (signal_id,),
                ).fetchone()

            if "entry_price" in fields:
                if current[1] is None and current[0]:
                    _enqueue_entry_price_job(conn, signal_id, current[0])
                else:
                    _delete_entry_price_job(conn, signal_id)
            elif "contract_address" in fields:
                if current[0] and current[1] is None:
                    _enqueue_entry_price_job(conn, signal_id, current[0])
                else:
                    _delete_entry_price_job(conn, signal_id)

        mirrored = {
            key: fields[key]
            for key in ("coin", "direction", "note", "channel", "risk_level")
            if key in fields
        }
        if updated and mirrored:
            durable_sync.enqueue_event(
                conn, signal_id, "signal.edited", {"fields": mirrored}
            )
        conn.commit()
        return updated
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_result(signal_id: int, result: str, outcome_status: str):
    """ثبت نتیجه، تاریخچه و رویداد سینک را در یک تراکنش ذخیره می‌کند."""
    if outcome_status not in ("open", "win", "loss"):
        raise ValueError(f"outcome_status نامعتبر: {outcome_status!r}")
    conn = get_db()
    try:
        from signal_bot.services import durable_sync

        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "UPDATE signals SET result=?, outcome_status=? WHERE id=?",
            (result, outcome_status, signal_id),
        )
        updated = cursor.rowcount > 0
        if updated:
            conn.execute(
                """INSERT INTO signal_result_history
                   (signal_id, result, outcome_status, changed_at) VALUES (?,?,?,?)""",
                (signal_id, result, outcome_status, datetime.utcnow().isoformat()),
            )
            durable_sync.enqueue_event(
                conn, signal_id, "signal.result",
                {"result_text": result, "outcome_status": outcome_status},
            )
        conn.commit()
        return updated
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def toggle_entry_open(signal_id: int):
    """entry_open رو معکوس می‌کنه (باز↔بسته). برمی‌گردونه مقدار جدید (0/1) یا None اگه سیگنال پیدا نشد."""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT entry_open FROM signals WHERE id=?", (signal_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        return None
    new_val = 0 if row[0] else 1
    c.execute("UPDATE signals SET entry_open=? WHERE id=?", (new_val, signal_id))
    conn.commit()
    conn.close()
    return new_val


def delete_signal(signal_id: int) -> bool:
    """ثبت Tombstone و رویداد حذف را اتمیک با حذف ردیف محلی انجام می‌دهد."""
    conn = get_db()
    try:
        from signal_bot.services import durable_sync

        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT bot_signal_id FROM signals WHERE id=?", (signal_id,)
        ).fetchone()
        if row is None:
            conn.rollback()
            return False
        bot_id = row[0]
        payload = {"bot_signal_id": bot_id}
        event_id = durable_sync.enqueue_event(
            conn, signal_id, "signal.deleted", payload
        )
        durable_sync._store_tombstone(conn, "site", signal_id, event_id)
        if bot_id is not None:
            durable_sync._store_tombstone(conn, "bot", bot_id, event_id)
        conn.execute("DELETE FROM entry_price_jobs WHERE signal_id=?", (signal_id,))
        conn.execute("DELETE FROM signals WHERE id=?", (signal_id,))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# SEC-02: فیلدهای «محتوای پولی» یه سیگنال VIP — چیزی که پی‌وال واقعاً باید
# مخفی نگه داره. فیلدهای متا (نتیجه، owner، وضعیت) عمداً بیرون این لیست‌ان
# چون برای آمار کالر/preview قفل‌شده لازمن، نه محتوای قابل‌فروش.
_VIP_GATED_FIELDS = [
    "coin", "direction", "note", "hashtag", "thesis", "hold_period",
    "before_img", "after_img", "buy_link", "contract_address", "dex_type",
    "entry_open", "result", "history",
    "chain", "entry_price",
    # ⚠️ current_price/price_updated_at هم باید همراه entry_price/contract_address
    # قفل بشن — وگرنه یه بیننده‌ی بدون دسترسی، با اینکه CA و قیمت ورود رو نمی‌بینه،
    # همچنان می‌تونست درصد سود/ضرر لحظه‌ای (که خودش همون اطلاعات پولی رو لو می‌ده)
    # رو ببینه. پی‌وال باید کل بسته رو با هم قفل کنه، نه تکه‌تکه.
    "current_price", "price_updated_at",
]


def _viewer_has_vip_access(viewer, owner_telegram_id=None) -> bool:
    """دسترسی فقط برای عضویت فعال VIP یا ادمین؛ نقش عادی و مالکیت سیگنال کافی نیست."""
    if not viewer or viewer.get("unverified"):
        return False
    return bool(
        viewer.get("is_vip") is True
        or viewer.get("is_admin") is True
        or viewer.get("is_super_admin") is True
    )


def get_feed(limit: int = 200, offset: int = 0, status: str = None, channel: str = None, q: str = None, viewer=None):
    """معادل sb.from('signals_feed').select('*').order('created_at', desc) —
    شامل caller (نام نمایشی) و history (آرایه‌ی نتایج قبلی).
    ⚠️ owner_first_name/owner_username تو این اسکیما denormalize نشدن (برخلاف
    signals_feed قدیمی Postgres) — برای سیگنال‌هایی که caller_name صریح
    ندارن ولی owner_telegram_id دارن، از آخرین session همون کاربر (اگه
    باشه) اسم نمایشی می‌گیریم؛ وگرنه خودِ کلاینت (rowToSignalObj) به
    'ناشناس' fallback می‌کنه — رفتار قبلی حفظ می‌شه، فقط با یه منبع دیگه.

    ⚠️ SEC-02: قبلاً این تابع همیشه همه‌ی فیلدهای همه‌ی سیگنال‌ها (حتی VIP) رو
    برمی‌گردوند و کل پی‌وال فقط سمت کلاینت (renderSignals) اجرا می‌شد — یعنی
    با یه curl ساده کل محتوای پولی رایگان دیده می‌شد. حالا viewer (session، اگه
    باشه) پاس داده می‌شه: برای سیگنال‌های tier='vip' که viewer بهشون دسترسی
    نداره، _VIP_GATED_FIELDS خالی می‌شن و row["locked"]=True ست می‌شه — ردیف
    کامل حذف نمی‌شه (برای این‌که شمارش «۳ تای رایگان» و آمار کالر هنوز درست
    کار کنن).

    ⚠️ فاز A': offset/status/channel/q اضافه شدن (قبلاً فقط limit هاردکد ۲۰۰
    بدون فیلتر سرور بود، کل فیلترینگ سمت کلاینت انجام می‌شد). status='open'
    یعنی outcome_status='open'؛ status='closed' یعنی IN ('win','loss').
    خروجی حالا {"items": [...], "total": N} هست، نه یه آرایه‌ی خام — total
    برای ساخت UI صفحه‌بندی لازمه (چندتا صفحه هست، نه فقط این صفحه)."""
    conn = get_db()
    try:
        c = conn.cursor()

        where, params = [], []
        if status == "open":
            where.append("outcome_status = 'open'")
        elif status == "closed":
            where.append("outcome_status IN ('win', 'loss')")
        if channel:
            where.append("channel = ?")
            params.append(channel)
        if q:
            where.append("coin LIKE ?")
            params.append(f"%{q}%")
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""

        c.execute(f"SELECT COUNT(*) FROM signals {where_sql}", params)
        total = c.fetchone()[0]

        c.execute(
            f"""SELECT id, source, bot_signal_id, owner_telegram_id, caller_name, channel, coin,
                  direction, tier, entry_open, review_status, outcome_status, result, note,
                  hashtag, hold_period, thesis, rating, before_img, after_img, buy_link,
                  contract_address, dex_type, chain, entry_price, risk_level, created_at,
                  current_price, price_updated_at
           FROM signals {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?""",
            params + [limit, offset],
        )
        cols = [d[0] for d in c.description]
        rows = [dict(zip(cols, r)) for r in c.fetchall()]
        for row in rows:
            if not row["caller_name"] and row["owner_telegram_id"]:
                c.execute(
                    "SELECT username, first_name FROM sessions WHERE telegram_id=? ORDER BY created_at DESC LIMIT 1",
                    (row["owner_telegram_id"],),
                )
                sess = c.fetchone()
                if sess:
                    row["owner_username"], row["owner_first_name"] = sess[0], sess[1]
            c.execute(
                "SELECT result, outcome_status, changed_at FROM signal_result_history WHERE signal_id=? ORDER BY changed_at",
                (row["id"],),
            )
            # ⚠️ همون فیکس _iso_utc که created_at گرفت، اینجا هم لازمه: changed_at
            # هم با datetime.utcnow() بدون نشانگر منطقه‌ی زمانی ذخیره می‌شه، پس
            # new Date() سمت کلاینت بدونش به‌غلط به‌عنوان ساعت محلی می‌خوندش.
            row["history"] = [{"result": r[0], "outcome_status": r[1], "changed_at": _iso_utc(r[2])} for r in c.fetchall()]
            row["created_at"] = _iso_utc(row.get("created_at"))
            # ⚠️ ردیابی قیمت لحظه‌ای: باید *قبل* از ماسک VIP محاسبه بشه، چون
            # price_tracking_active خودش یه فیلد حساسه (نشون می‌ده سیگنال هنوز
            # زیر نظره یا نه) و باید همراه بقیه‌ی بسته‌ی VIP قفل بشه.
            row["price_tracking_active"] = _is_price_tracking_active(row)
            row["price_updated_at"] = _iso_utc(row.get("price_updated_at"))
            if row["tier"] == "vip" and not _viewer_has_vip_access(viewer):
                for field in _VIP_GATED_FIELDS:
                    row[field] = None
                row["history"] = []
                row["price_tracking_active"] = False
                # وضعیت برد/باخت فقط به «بسته‌شده» تقلیل می‌یابد تا فیلتر تب‌ها حفظ شود.
                if row.get("outcome_status") in ("win", "loss"):
                    row["outcome_status"] = "closed"
                row["locked"] = True
        return {"items": rows, "total": total}
    finally:
        conn.close()


def get_stats():
    """فاز ۵ (لندینگ‌پیج): آمار کلان — کل سیگنال‌های بسته‌شده، win rate کلی،
    تعداد سیگنال‌دهنده‌های متمایز (owner_telegram_id یکتا، همه‌ی زمان‌ها)."""
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM signals WHERE outcome_status IN ('win','loss')")
        total_closed = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM signals WHERE outcome_status='win'")
        wins = c.fetchone()[0]
        c.execute("SELECT COUNT(DISTINCT owner_telegram_id) FROM signals WHERE owner_telegram_id IS NOT NULL")
        active_signal_givers = c.fetchone()[0]
        win_rate = round(100.0 * wins / total_closed, 1) if total_closed else 0
        return {"total_closed": total_closed, "win_rate": win_rate, "active_signal_givers": active_signal_givers}
    finally:
        conn.close()


def get_top_recent_wins(days: int = 7, limit: int = 5, viewer=None):
    """فاز ۵ (لندینگ‌پیج): بهترین کال‌های N روز اخیر — بر اساس بیشترین درصد
    نتیجه، نه فقط جدیدترین. عمداً از get_feed دوباره استفاده می‌کنه (نه یه
    query جدا) تا masking فیلدهای VIP (SEC-02) خودکار همینجا هم اعمال بشه —
    این صفحه‌ی *عمومی*/لندینگه، هیچ‌وقت نباید محتوای پولی رایگان لو بره.
    result یه متن آزاده (مثل '+50%')؛ عددش با regex استخراج می‌شه، ردیفی که
    عدد نداشته باشه ته لیست می‌ره (رد نمی‌شه)."""
    since_iso = (datetime.utcnow() - timedelta(days=days)).isoformat()
    closed = get_feed(limit=100, status="closed", viewer=viewer)["items"]
    wins = [r for r in closed if r.get("outcome_status") == "win" and (r.get("created_at") or "") >= since_iso]

    def extract_pct(row):
        m = re.search(r"-?\d+(\.\d+)?", row.get("result") or "")
        return float(m.group()) if m else -1e9
    wins.sort(key=extract_pct, reverse=True)
    return wins[:limit]
