"""
ذخیره‌ی محتوای آکادمی (مقاله‌ها/استراتژی‌ها) در جدول واقعی.

🚨 باگ‌هایی که نسخه‌ی قبلی (یک آرایه‌ی JSON در یک کلید kv) داشت:
  ۱. خواندن ← تغییر ← نوشتن بدون قفل: دو انتشار هم‌زمان ⇒ یکی گم می‌شد.
  ۲. شناسه = int(timestamp) با دقت ثانیه: دو مقاله در یک ثانیه ⇒ شناسه‌ی تکراری،
     و حذف یکی هر دو را پاک می‌کرد.
  ۳. json.loads بدون محافظ: یک مقدار خراب ⇒ کل فهرست ۵۰۰.
  ۴. زمان با ساعت محلی سرور و بدون منطقه‌ی زمانی.
اینجا: شناسه‌ی AUTOINCREMENT یکتا، هر عملیات یک تراکنش اتمیک SQLite، زمان UTC
ذخیره می‌شود و برچسب نمایشی به وقت ایران ساخته می‌شود (با همان قالب قبلی
«YYYY-MM-DD HH:MM» تا فرانت‌اند دست‌نخورده کار کند).
"""
import json
import sqlite3
from datetime import datetime

from signal_bot.logger import logger
from signal_bot.site.db import get_db
from signal_bot.utils import fmt_iran

_CREATE = """CREATE TABLE IF NOT EXISTS content_items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    key          TEXT NOT NULL,
    title        TEXT NOT NULL,
    body         TEXT NOT NULL,
    image        TEXT,
    created_at   TEXT NOT NULL,          -- UTC ISO
    created_label TEXT,                  -- برچسب نمایشی (وقت ایران، یا رشته‌ی قدیمیِ مهاجرت‌شده)
    announced_at TEXT                    -- نشانگر «برای کاربران بات ارسال شد»
)"""


def init_table(conn=None) -> None:
    own = conn is None
    conn = conn or get_db()
    try:
        conn.execute(_CREATE)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_content_key ON content_items(key, id)")
        conn.commit()
    finally:
        if own:
            conn.close()


def _row_to_item(r) -> dict:
    return {"id": r[0], "title": r[1], "body": r[2], "desc": _desc(r[2]),
            "image": r[3], "created_at": r[4] or "", "announced": bool(r[5])}


def _desc(text: str) -> str:
    return text[:140] + ("..." if len(text) > 140 else "")


def list_items(key: str) -> list:
    conn = get_db()
    try:
        rows = conn.execute("SELECT id, title, body, image, COALESCE(created_label, created_at), announced_at IS NOT NULL "
                            "FROM content_items WHERE key=? ORDER BY id DESC", (key,)).fetchall()
    finally:
        conn.close()
    return [_row_to_item(r) for r in rows]


def add_item(key: str, title: str, body: str, image=None) -> dict:
    # ورودی‌ها را به نوع امن تبدیل کن (image می‌تواند هر نوع JSON باشد ⇒ bind خطا/۵۰۰)
    title = str(title)[:300]
    body = str(body)[:60000]
    image = str(image)[:2000] if image else None
    now = datetime.utcnow()
    label = fmt_iran(now)
    conn = get_db()
    try:
        cur = conn.execute("INSERT INTO content_items (key, title, body, image, created_at, created_label) "
                           "VALUES (?,?,?,?,?,?)", (key, title, body, image, now.isoformat(), label))
        conn.commit()
        new_id = cur.lastrowid
    finally:
        conn.close()
    return {"id": new_id, "title": title, "body": body, "desc": _desc(body), "image": image,
            "created_at": label, "announced": False}


def get_item(key: str, item_id: int):
    conn = get_db()
    try:
        r = conn.execute("SELECT id, title, body, image, COALESCE(created_label, created_at), announced_at IS NOT NULL "
                         "FROM content_items WHERE key=? AND id=?", (key, int(item_id))).fetchone()
    finally:
        conn.close()
    return _row_to_item(r) if r else None


def delete_item(key: str, item_id: int) -> bool:
    conn = get_db()
    try:
        cur = conn.execute("DELETE FROM content_items WHERE key=? AND id=?", (key, int(item_id)))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def mark_announced(item_id: int) -> bool:
    """اتمیک: فقط اگر هنوز ارسال نشده. True یعنی همین فراخوان علامت زد (ارسال‌کننده‌ی یکتا)."""
    conn = get_db()
    try:
        cur = conn.execute("UPDATE content_items SET announced_at=? WHERE id=? AND announced_at IS NULL",
                           (datetime.utcnow().isoformat(), int(item_id)))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def migrate_legacy_kv(keys=("articles", "strategies")) -> dict:
    """
    انتقال یک‌باره‌ی آرایه‌ی JSON قدیمی kv → جدول. ایمن و idempotent:
      • نشانگر `content_migrated:<key>` جلوی اجرای دوباره را می‌گیرد (حتی اگر
        ادمین بعداً همه‌ی مقاله‌ها را پاک کرد، چیزی دوباره زنده نمی‌شود)؛
      • JSON خراب ⇒ لاگ و رد (بدون کرش، و نشانگر ست نمی‌شود تا بعد از تعمیر دستی
        دوباره تلاش شود)؛
      • مقدار kv قدیمی دست‌نخورده می‌ماند (برگشت‌پذیری).
    """
    from signal_bot.site import kv
    out = {}
    conn = get_db()
    try:
        for key in keys:
            if kv.kv_get(f"content_migrated:{key}"):
                continue
            raw = kv.kv_get(key)
            if not raw:
                kv.kv_set(f"content_migrated:{key}", "1")
                continue
            try:
                items = json.loads(raw)
                if not isinstance(items, list):
                    raise ValueError("آرایه نیست")
            except (ValueError, TypeError) as e:
                logger.error(f"ContentMigrateBad: key={key} err={e} — مقدار قدیمی دست‌نخورده ماند")
                continue
            moved = 0
            # قدیمی‌ترین اول، تا ترتیب id با ترتیب زمانی یکی بماند
            for it in reversed(items):
                if not isinstance(it, dict):
                    continue
                title = str(it.get("title", "")).strip()
                body = str(it.get("body", "") or it.get("desc", "")).strip()
                if not title or not body:
                    continue
                label = str(it.get("created_at") or "")
                try:
                    wanted = int(it.get("id"))
                except (TypeError, ValueError):
                    wanted = None
                try:
                    conn.execute("INSERT INTO content_items (id, key, title, body, image, created_at, created_label) "
                                 "VALUES (?,?,?,?,?,?,?)",
                                 (wanted, key, title, body, it.get("image") or None,
                                  datetime.utcnow().isoformat(), label))
                except sqlite3.IntegrityError:     # شناسه‌ی تکراری (باگ قدیمی ثانیه‌ای) ⇒ شناسه‌ی تازه
                    conn.execute("INSERT INTO content_items (key, title, body, image, created_at, created_label) "
                                 "VALUES (?,?,?,?,?,?)",
                                 (key, title, body, it.get("image") or None,
                                  datetime.utcnow().isoformat(), label))
                moved += 1
            conn.commit()
            kv.kv_set(f"content_migrated:{key}", "1")
            out[key] = moved
            logger.info(f"ContentMigrate: key={key} moved={moved}")
    finally:
        conn.close()
    return out
