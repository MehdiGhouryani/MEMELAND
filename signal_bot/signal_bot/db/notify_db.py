"""
دیتابیس مخصوص اعلان‌ها (ترجیحات، دنبال‌کردن کالر، صف ارسال، کلیدهای ایمنی).

چرا فایل جدا: کارگر صف هم‌زمان با هندلرهای بات می‌نویسد (هر پیام یک تغییر
وضعیت). اگر این ردیف‌ها در signals.db می‌بودند، هر ارسال انبوه با ثبت سیگنال و
پیام کاربران سر قفل رقابت می‌کرد. یک فایل جدا با WAL، آن‌ها را از هم ایزوله
می‌کند — و اگر روزی این فایل خراب شد، سیگنال‌ها و کاربران دست‌نخورده می‌مانند.
"""
import os
import sqlite3


def _path() -> str:
    # در هر فراخوانی خوانده می‌شود (نه در import) تا تست‌ها و .env بعد از import هم اثر کنند.
    return os.environ.get("NOTIFY_DB_FILE", "notify.db")


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(_path(), timeout=8.0)
    for pragma in ("PRAGMA journal_mode = WAL", "PRAGMA synchronous = NORMAL",
                   "PRAGMA busy_timeout = 8000"):
        try:
            conn.execute(pragma)
        except sqlite3.Error:
            pass
    return conn


def init_db() -> None:
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("""CREATE TABLE IF NOT EXISTS notify_prefs (
            user_id     INTEGER PRIMARY KEY,
            signals     INTEGER NOT NULL DEFAULT 0,   -- opt-in: پیش‌فرض خاموش
            articles    INTEGER NOT NULL DEFAULT 1,   -- پیش‌فرض روشن (تصمیم ۴)
            mode        TEXT    NOT NULL DEFAULT 'all',   -- 'all' | 'followed'
            daily_cap   INTEGER NOT NULL DEFAULT 15,
            bot_blocked INTEGER NOT NULL DEFAULT 0,
            updated_at  TEXT
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS caller_follows (
            follower_id INTEGER NOT NULL,
            caller_id   INTEGER NOT NULL,
            created_at  TEXT,
            PRIMARY KEY (follower_id, caller_id)
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_follows_caller ON caller_follows(caller_id)")
        c.execute("""CREATE TABLE IF NOT EXISTS notification_outbox (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            kind        TEXT    NOT NULL,      -- 'signal' | 'article' | ...
            ref_id      TEXT    NOT NULL,      -- شناسه‌ی سیگنال/مقاله
            chat_id     INTEGER NOT NULL,
            payload     TEXT    NOT NULL,      -- JSON
            status      TEXT    NOT NULL DEFAULT 'pending',
                                               -- pending|sending|sent|dead
            attempts    INTEGER NOT NULL DEFAULT 0,
            next_try_at REAL    NOT NULL DEFAULT 0,
            updated_at  REAL    NOT NULL DEFAULT 0,
            created_ts  REAL    NOT NULL DEFAULT 0,
            last_error  TEXT,
            sent_at     TEXT,
            UNIQUE (kind, ref_id, chat_id)     -- تضمین: هرگز پیام تکراری
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_outbox_due ON notification_outbox(status, next_try_at)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_outbox_chat ON notification_outbox(chat_id, status)")
        c.execute("""CREATE TABLE IF NOT EXISTS flags (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""")
        conn.commit()
    finally:
        conn.close()
