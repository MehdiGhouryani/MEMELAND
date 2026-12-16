"""اتصال به SQLite و ساخت/آپدیت جداول. تمام ماژول‌های db از get_db() اینجا استفاده می‌کنن."""
import sqlite3
import logging

from signal_bot.config import settings


def get_db():
    settings.ensure_storage_parent(settings.DB_FILE)
    # ⚠️ همان سخت‌سازی که دور اول روی site.db انجام شد: timeout=۵ ثانیه‌ی
    # پیش‌فرض و journal_mode=DELETE یعنی خواننده و نویسنده همدیگر را بلاک
    # می‌کنند. با اضافه‌شدن کارگر صف اعلان (که هم‌زمان با هندلرها می‌نویسد)،
    # WAL لازم است تا «database is locked» پیش نیاید.
    conn = sqlite3.connect(settings.DB_FILE, timeout=8.0)
    for pragma in ("PRAGMA journal_mode = WAL", "PRAGMA synchronous = NORMAL",
                   "PRAGMA busy_timeout = 8000"):
        try:
            conn.execute(pragma)
        except sqlite3.Error:
            pass   # فایل‌سیستم شبکه‌ای بدون WAL — به حالت پیش‌فرض برمی‌گردد
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()

    c.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id    INTEGER PRIMARY KEY,
        username   TEXT,
        full_name  TEXT,
        joined_at  TEXT,
        total_pts  INTEGER DEFAULT 0,
        streak     INTEGER DEFAULT 0,
        max_streak INTEGER DEFAULT 0,
        level      TEXT DEFAULT '🪨 مبتدی',
        is_blocked INTEGER DEFAULT 0,
        role       TEXT DEFAULT 'rookie'
    )""")

    # نکته: ستون‌های tp2/tp3/timeframe/leverage/market_type که مال ویزارد قدیمیِ
    # حذف‌شده (فاز ۳) بودن، از schema پاک شدن — هیچ کدی دیگه ازشون استفاده
    # نمی‌کرد (فقط با رشته خالی پر می‌شدن). دو ستون جدید reviewed_by/result_set_by
    # برای accountability اضافه شدن (کدوم ادمین/VIP Helper این کار رو کرده).
    c.execute("""CREATE TABLE IF NOT EXISTS signals (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id       INTEGER,
        coin          TEXT,
        direction     TEXT,
        entry         REAL,
        stop_loss     REAL,
        take_profit   REAL,
        description   TEXT DEFAULT '',
        signal_type   TEXT DEFAULT 'full',
        photo_file_id TEXT DEFAULT '',
        status        TEXT DEFAULT 'pending',
        result        TEXT DEFAULT 'open',
        points        INTEGER DEFAULT 0,
        reviewed_by   INTEGER,
        result_set_by INTEGER,
        created_at    TEXT,
        closed_at     TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS broadcasts (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        admin_id   INTEGER,
        message    TEXT,
        sent_count INTEGER DEFAULT 0,
        sent_at    TEXT
    )""")

    # Durable idempotency guard for confirmed Telegram broadcasts.
    # A request token is claimed before the first recipient send; if the
    # process restarts mid-delivery, the same confirmation cannot replay it.
    c.execute("""CREATE TABLE IF NOT EXISTS broadcast_attempts (
        request_token TEXT PRIMARY KEY,
        admin_id INTEGER NOT NULL,
        message TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'sending'
            CHECK(status IN ('sending','completed','interrupted')),
        recipient_count INTEGER NOT NULL DEFAULT 0,
        sent_count INTEGER NOT NULL DEFAULT 0,
        failed_count INTEGER NOT NULL DEFAULT 0,
        last_error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        finished_at TEXT
    )""")

    # رول‌های مدیریتی غیر از Admin اصلی (که از ADMIN_IDS در .env میاد).
    # فعلاً فقط VIP Helper، ولی ستون role برای گسترش آینده نگه داشته شده.
    # added_by: کدوم ادمین این دسترسی رو داده (accountability).
    c.execute("""CREATE TABLE IF NOT EXISTS staff (
        user_id  INTEGER PRIMARY KEY,
        role     TEXT DEFAULT 'vip_helper',
        added_by INTEGER,
        added_at TEXT
    )""")

    # آپدیت ستون‌های قدیمی (برای دیتابیس‌های از نسخه‌های قبلی).
    # ⚠️ تعمداً دیگه چیزی برای tp2/tp3/timeframe/leverage/market_type/
    # last_signal_date اضافه نمی‌کنیم (بلااستفاده بودن) — دیتابیس‌های قدیمی که
    # از قبل این ستون‌ها رو دارن، بی‌خطر نادیده گرفته می‌شن (کد دیگه بهشون کاری نداره).
    upgrades = [
        ("users", "streak",            "INTEGER DEFAULT 0"),
        ("users", "max_streak",        "INTEGER DEFAULT 0"),
        ("users", "level",             "TEXT DEFAULT '🪨 مبتدی'"),
        ("users", "is_blocked",        "INTEGER DEFAULT 0"),
        ("users", "role",              "TEXT DEFAULT 'rookie'"),
        ("signals", "description",     "TEXT DEFAULT ''"),
        ("signals", "signal_type",     "TEXT DEFAULT 'full'"),
        ("signals", "photo_file_id",   "TEXT DEFAULT ''"),
        ("signals", "reviewed_by",     "INTEGER"),
        ("signals", "result_set_by",   "INTEGER"),
        ("signals", "channel",         "TEXT DEFAULT 'alt'"),
        ("signals", "risk_level",      "TEXT DEFAULT 'low'"),
        # 🚨 سینک دوطرفه: site.signals از قبل ستون bot_signal_id داشت
        # (سایت ← بات)، ولی جهت معکوس هیچ لینکی نداشت. بدون این ستون،
        # سیگنالی که از وب‌اپ ثبت می‌شه هیچ‌وقت نمی‌تونه به ردیف متناظرش تو
        # ربات وصل بشه — و دقیقاً به همین دلیل بود که سیگنال‌های وب‌اپ تو
        # بخش چت دیده نمی‌شدن و برعکس.
        ("signals", "site_signal_id",  "INTEGER"),
        ("prize_pool", "invoice_id",   "TEXT"),
        ("prize_pool", "invoice_url",  "TEXT"),
        ("prize_pool", "payment_id",   "TEXT"),
        ("prize_pool", "status",       "TEXT DEFAULT 'pending'"),
        ("prize_pool", "order_id",     "TEXT"),
        ("staff", "added_by",          "INTEGER"),
    ]
    for table, col, typ in upgrades:
        try:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        except sqlite3.OperationalError as e:
            if "duplicate column" not in str(e).lower():
                logging.warning(f"آپگرید ستون {table}.{col} ناموفق: {e}")

    # ایندکس‌ها — کوئری‌های پرتکرار (شمارش سیگنال روزانه، سیگنال‌های کاربر، فید
    # عمومی، جست‌وجوی سفارش پرداخت با order_id در وب‌هوک) بدون این‌ها فول‌اسکن
    # می‌خوردن. نبود این‌ها باگ نبود، ولی با رشد داده کند می‌شد.
    indexes = [
        ("idx_signals_user_status",    "signals",  "(user_id, status)"),
        ("idx_signals_status_result",  "signals",  "(status, result)"),
        ("idx_signals_created_at",     "signals",  "(created_at)"),
        ("idx_signals_site_id",        "signals",  "(site_signal_id)"),
    ]
    for idx_name, table, cols in indexes:
        c.execute(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table}{cols}")

    from signal_bot.services import durable_sync
    durable_sync.ensure_tables(conn)

    conn.commit()
    conn.close()
