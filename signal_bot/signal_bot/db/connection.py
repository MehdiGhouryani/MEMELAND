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

    c.execute("""CREATE TABLE IF NOT EXISTS prize_pool (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER,
        amount      REAL,
        currency    TEXT DEFAULT 'USDT',
        order_id    TEXT,
        invoice_id  TEXT,
        invoice_url TEXT,
        payment_id  TEXT,
        status      TEXT DEFAULT 'pending',
        added_at    TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS prize_seasons (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        name       TEXT,
        start_date TEXT,
        end_date   TEXT,
        status     TEXT DEFAULT 'active',
        total_prize REAL DEFAULT 0
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS prize_winners (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        season_id INTEGER,
        user_id   INTEGER,
        rank      INTEGER,
        prize_amt REAL,
        paid_at   TEXT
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

    # حمایت مالی مستقیم کاربر از یک Alpha Caller مشخص — کاملاً جدا از prize_pool
    # عمومی (بند ۱۳). donor = کسی که پرداخت می‌کنه، recipient = تحلیلگری که حمایت می‌شه.
    c.execute("""CREATE TABLE IF NOT EXISTS caller_donations (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        donor_user_id     INTEGER,
        recipient_user_id INTEGER,
        amount            REAL,
        currency          TEXT DEFAULT 'USDT',
        order_id          TEXT,
        invoice_id        TEXT,
        invoice_url       TEXT,
        payment_id        TEXT,
        status            TEXT DEFAULT 'pending',
        added_at          TEXT
    )""")

    # دفتر پایدار IPN و صف اعلان‌های پرداخت. وضعیت تجاری و Intent اعلان در
    # همان تراکنش ثبت می‌شوند؛ هیچ تماس شبکه‌ای درون تراکنش SQLite انجام نمی‌شود.
    c.execute("""CREATE TABLE IF NOT EXISTS payment_ipn_events(
        event_key TEXT PRIMARY KEY,
        order_id TEXT NOT NULL,
        payment_id TEXT,
        raw_status TEXT NOT NULL,
        normalized_status TEXT,
        payload_json TEXT NOT NULL,
        received_at REAL NOT NULL,
        processed_at REAL,
        outcome TEXT NOT NULL DEFAULT 'received'
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_payment_ipn_order
                 ON payment_ipn_events(order_id, received_at)""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_payment_ipn_review
                 ON payment_ipn_events(outcome, received_at)""")
    c.execute("""CREATE TABLE IF NOT EXISTS payment_notification_outbox(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        notification_key TEXT NOT NULL UNIQUE,
        event_key TEXT NOT NULL,
        chat_id INTEGER NOT NULL,
        role TEXT NOT NULL,
        text TEXT NOT NULL,
        parse_mode TEXT DEFAULT 'HTML',
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending','sending','sent','dead')),
        attempts INTEGER NOT NULL DEFAULT 0,
        next_try_at REAL NOT NULL DEFAULT 0,
        lease_until REAL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        last_attempt_at REAL,
        sent_at TEXT,
        last_error TEXT,
        UNIQUE(event_key, chat_id, role)
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_payment_notification_due
                 ON payment_notification_outbox(status, next_try_at)""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_payment_notification_lease
                 ON payment_notification_outbox(status, lease_until)""")

    # دفتر پاداش — عمداً مستقل از prize_pool/prize_seasons (بند ۱۲). فعلاً فقط
    # ثبت دستی توسط ادمین؛ ساختارش آماده‌ست تا بعداً یه موتور پاداش خودکار
    # بدون تغییر schema بتونه همین جدول رو پر کنه.
    c.execute("""CREATE TABLE IF NOT EXISTS rewards (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER,
        amount      REAL DEFAULT 0,
        reason      TEXT,
        granted_by  INTEGER,
        granted_at  TEXT,
        status      TEXT DEFAULT 'recorded'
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
        ("idx_prize_pool_order",       "prize_pool", "(order_id)"),
        ("idx_caller_donations_order", "caller_donations", "(order_id)"),
        ("idx_rewards_user",           "rewards",  "(user_id)"),
    ]
    for idx_name, table, cols in indexes:
        c.execute(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table}{cols}")

    from signal_bot.services import durable_sync
    durable_sync.ensure_tables(conn)

    conn.commit()
    conn.close()
