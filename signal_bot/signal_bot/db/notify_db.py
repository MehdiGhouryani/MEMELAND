"""
دیتابیس مخصوص اعلان‌ها (ترجیحات، دنبال‌کردن کالر، صف ارسال، کلیدهای ایمنی).

چرا فایل جدا: کارگر صف هم‌زمان با هندلرهای بات می‌نویسد (هر پیام یک تغییر
وضعیت). اگر این ردیف‌ها در signals.db می‌بودند، هر ارسال انبوه با ثبت سیگنال و
پیام کاربران سر قفل رقابت می‌کرد. یک فایل جدا با WAL، آن‌ها را از هم ایزوله
می‌کند — و اگر روزی این فایل خراب شد، سیگنال‌ها و کاربران دست‌نخورده می‌مانند.
"""
import sqlite3

from signal_bot.config import settings


def _path() -> str:
    # در هر فراخوانی resolve می‌شود تا تغییر env در تست‌ها هم اعمال شود.
    return settings.resolve_storage_path("NOTIFY_DB_FILE", "notify.db")


def get_db() -> sqlite3.Connection:
    path = _path()
    settings.ensure_storage_parent(path)
    conn = sqlite3.connect(path, timeout=8.0)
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
            send_attempts INTEGER NOT NULL DEFAULT 0,
            recovery_count INTEGER NOT NULL DEFAULT 0,
            last_attempt_at REAL,
            last_recovered_at REAL,
            UNIQUE (kind, ref_id, chat_id)     -- یکتایی ردیف صف، نه تضمین exactly-once در Telegram
        )""")
        # افزوده‌شدن ستون‌ها بدون حذف یا بازنویسی داده‌های دیتابیس‌های موجود.
        existing_columns = {
            row[1] for row in c.execute("PRAGMA table_info(notification_outbox)").fetchall()
        }
        migrations = (
            ("send_attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("recovery_count", "INTEGER NOT NULL DEFAULT 0"),
            ("last_attempt_at", "REAL"),
            ("last_recovered_at", "REAL"),
        )
        for column, definition in migrations:
            if column not in existing_columns:
                c.execute(f"ALTER TABLE notification_outbox ADD COLUMN {column} {definition}")

        c.execute("CREATE INDEX IF NOT EXISTS idx_outbox_due ON notification_outbox(status, next_try_at)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_outbox_chat ON notification_outbox(chat_id, status)")
        c.execute("""CREATE TABLE IF NOT EXISTS flags (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""")
        conn.commit()
    finally:
        conn.close()
