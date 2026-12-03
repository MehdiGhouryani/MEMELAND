"""
اتصال به SQLite سایت (جدا از signals.db خودِ بات — دیتای عمومی/محتوای سایت
از دیتای عملیاتی بات جداست، دقیقاً همون تفکیک مفهومی که قبلاً هم بین
signals داخلی بات و signals_feed سایت وجود داشت، فقط الان هر دو SQLite‌ان
نه یکی SQLite یکی Postgres).

⚠️ صادقانه: این اسکیما جایگزین Postgres/Supabase سایته. جدول signals دقیقاً
از رو migrate_legacy_signals.sql (که واقعاً دیدمش) کپی شده، پس اون یکی
مطمئنم. sessions/caller_ratings/kv_store بر اساس رفتار قابل‌مشاهده‌ی کلاینت
(چی می‌فرسته/چی انتظار داره برگرده) طراحی شده، نه دیدن اسکیمای واقعی قبلی —
چون گفتی دیتای واقعی نیست، این یعنی از صفر شروع می‌کنیم، پس این یه طراحی
جدیده، نه بازسازی چیزی که باید دقیقاً یکی باشه.
"""
import sqlite3

from signal_bot.config import settings

DB_FILE = settings.SITE_DB_FILE

# ⚠️ فیکس پایداری: وب‌سرور aiohttp و بات توی یه پروسه‌ی واحد و یه event loop
# اجرا می‌شن، و همه‌ی فراخوانی‌های sqlite3 همگام‌ان. با تنظیمات پیش‌فرض:
#   • timeout=5s ⇒ زیر بار هم‌زمان (چند کاربر + جاب زمان‌بندی
#     check_entry_alerts هر ۴۵ ثانیه) خطای «database is locked» می‌گرفتیم.
#     site_sync حتی یه retry مخصوص همین خطا داره — یعنی واقعاً اتفاق می‌افتاده.
#   • journal_mode=DELETE ⇒ خواننده و نویسنده همدیگه رو بلاک می‌کنن.
# WAL خواننده‌ها رو از نویسنده جدا می‌کنه و busy_timeout جای تنفس می‌ده.
_PRAGMAS = (
    "PRAGMA foreign_keys = ON",
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = NORMAL",
    "PRAGMA busy_timeout = 8000",
)


def get_db():
    settings.ensure_storage_parent(DB_FILE)
    conn = sqlite3.connect(DB_FILE, timeout=8.0)
    for pragma in _PRAGMAS:
        try:
            conn.execute(pragma)
        except sqlite3.Error:
            # WAL روی بعضی فایل‌سیستم‌های شبکه‌ای پشتیبانی نمی‌شه — اون موقع
            # به حالت پیش‌فرض برمی‌گرده، نه این‌که کل اتصال بترکه.
            pass
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()

    # ---------- kv_store: جایگزین عمومی برای هرچی که قبلاً بلاب بود ----------
    # مقاله‌ها، استراتژی‌ها، و کدهای PIN قدیمی (subscriber/community/unlock)
    # همه از همین یه جدول رد می‌شن، دقیقاً مثل قبل — فقط پشتش SQLite‌ه نه
    # Postgres. مقادیر حساس (PIN) هش‌شده ذخیره می‌شن (services/site_auth.py).
    c.execute("""CREATE TABLE IF NOT EXISTS kv_store(
        key TEXT PRIMARY KEY,
        value TEXT,
        updated_at TEXT
    )""")

    # ---------- sessions ----------
    c.execute("""CREATE TABLE IF NOT EXISTS sessions(
        token TEXT PRIMARY KEY,
        telegram_id INTEGER NOT NULL,
        username TEXT,
        first_name TEXT,
        photo_url TEXT,
        role TEXT,                    -- NULL تا وقتی claim_role صدا زده بشه؛ بعدش 'admin' یا 'caller'
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sessions_telegram_id ON sessions(telegram_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at)")

    # ---------- user_profiles (دائمی، به‌ازای telegram_id — نه به‌ازای session) ----------
    # ⚠️ قبلاً role فقط رو خودِ session بود، و نام نمایشی فقط تو localStorage
    # مرورگر؛ یعنی با انقضای session یا عوض‌کردن مرورگر/دستگاه، هردو گم
    # می‌شدن. این جدول همون دو مقدار رو دائمی، وصل به هویت تلگرام نگه می‌داره.
    c.execute("""CREATE TABLE IF NOT EXISTS user_profiles(
        telegram_id INTEGER PRIMARY KEY,
        display_name TEXT,
        role TEXT,
        updated_at TEXT NOT NULL
    )""")

    # ---------- signals (public feed) ----------
    # ⚠️ این بخش دقیقاً از migrate_legacy_signals.sql کپی شده — اون رو واقعاً دیدم.
    c.execute("""CREATE TABLE IF NOT EXISTS signals(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT DEFAULT 'manual',           -- 'bot' | 'manual'
        bot_signal_id INTEGER,                  -- id سیگنال تو signals.db بات، اگه از اون سینک شده (یکتا وقتی NULL نیست)
        owner_telegram_id INTEGER,
        caller_name TEXT,                       -- برای سیگنال‌های دستی/تاریخی بدون owner_telegram_id
        channel TEXT DEFAULT 'alt',
        coin TEXT,
        direction TEXT,
        tier TEXT DEFAULT 'free',
        entry_open INTEGER DEFAULT 1,           -- 0/1 (SQLite بولین نداره)
        review_status TEXT DEFAULT 'approved',  -- 'pending' | 'approved' | 'rejected'
        outcome_status TEXT DEFAULT 'open',     -- 'open' | 'win' | 'loss'
        result TEXT,
        note TEXT,
        hashtag TEXT,
        hold_period TEXT,
        thesis TEXT,
        rating NUMERIC,
        before_img TEXT,
        after_img TEXT,
        buy_link TEXT,
        contract_address TEXT,
        dex_type TEXT,
        created_at TEXT NOT NULL
    )""")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_signals_bot_signal_id ON signals(bot_signal_id) WHERE bot_signal_id IS NOT NULL")
    c.execute("CREATE INDEX IF NOT EXISTS idx_signals_created_at ON signals(created_at)")

    # آلارم قیمت ورود (chain لازمه چون contract_address به‌تنهایی چندمعنایی‌ه —
    # همون آدرس می‌تونه رو چند شبکه‌ی EVM مختلف، توکن‌های کاملاً نامرتبط باشه).
    # entry_alert_sent: 0/1، برای این‌که هر سیگنال فقط یه‌بار آلارم بده.
    for col, typ in [("chain", "TEXT"), ("entry_price", "REAL"), ("entry_alert_sent", "INTEGER DEFAULT 0"),
                      ("risk_level", "TEXT DEFAULT 'low'"),
                      # ⚠️ ردیابی قیمت لحظه‌ای برای نمایش (جدا از آلارم ورود بالا):
                      # current_price هر بار جاب اجرا می‌شه آپدیت می‌شه، تا وقتی
                      # سیگنال باز و داخل پنجره‌ی ۷روزه‌ست (site/signals.py::
                      # _PRICE_TRACK_DAYS). price_updated_at دقیقاً همون لحظه‌ی
                      # آخرین آپدیت رو نگه می‌داره تا UI بتونه «۳ دقیقه پیش» نشون بده.
                      ("current_price", "REAL"), ("price_updated_at", "TEXT"),
                      # نشانگر «اعلام شد» (فاز B اعلان‌ها) — اتمیک، جلوی اعلام دوباره را می‌گیرد
                      ("announced_at", "TEXT")]:
        try:
            c.execute(f"ALTER TABLE signals ADD COLUMN {col} {typ}")
        except sqlite3.OperationalError as e:
            if "duplicate column" not in str(e).lower():
                raise
    c.execute("""CREATE INDEX IF NOT EXISTS idx_signals_entry_alert
                 ON signals(entry_alert_sent) WHERE contract_address IS NOT NULL AND entry_price IS NOT NULL""")

    # صف پایدار واکشی قیمت ورود؛ درج آن همراه با INSERT/UPDATE سیگنال در
    # همان تراکنش انجام می‌شود تا توقف فرایند، کار پس‌زمینه را گم نکند.
    c.execute("""CREATE TABLE IF NOT EXISTS entry_price_jobs(
        signal_id INTEGER PRIMARY KEY,
        contract_address TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending','processing','done','dead')),
        attempts INTEGER NOT NULL DEFAULT 0,
        recovery_count INTEGER NOT NULL DEFAULT 0,
        next_try_at REAL NOT NULL DEFAULT 0,
        lease_until REAL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        last_attempt_at REAL,
        last_recovered_at REAL,
        completed_at TEXT,
        last_error TEXT
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_entry_price_jobs_due
                 ON entry_price_jobs(status, next_try_at, created_at)""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_entry_price_jobs_lease
                 ON entry_price_jobs(status, lease_until)""")

    c.execute("""CREATE TABLE IF NOT EXISTS signal_result_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        signal_id INTEGER NOT NULL REFERENCES signals(id) ON DELETE CASCADE,
        result TEXT,
        outcome_status TEXT,
        changed_at TEXT NOT NULL
    )""")

    # ---------- caller_ratings ----------
    # ⚠️ عمداً caller_telegram_id (نه فقط caller_name) اضافه شد — تو تحلیل قبلی
    # فلگ شده بود که کلید کردن فقط رو اسم نمایشی باعث پخش‌شدن امتیاز کالر
    # می‌شه اگه اسمش تو تلگرام عوض بشه. این‌جا چون از صفر می‌سازیم، از اول
    # درست طراحیش می‌کنیم: caller_telegram_id منبع اصلی هویته وقتی موجوده،
    # caller_name فقط برای کالرهای تاریخی/دستی بدون شناسه‌ی تلگرام.
    c.execute("""CREATE TABLE IF NOT EXISTS caller_ratings(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        caller_telegram_id INTEGER,
        caller_name TEXT,
        rater_telegram_id INTEGER NOT NULL,
        rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
        comment TEXT,
        created_at TEXT NOT NULL,
        UNIQUE(rater_telegram_id, caller_telegram_id, caller_name)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_caller_ratings_caller ON caller_ratings(caller_telegram_id, caller_name)")

    # ---------- caller_tiers (دستی، فقط ادمین می‌ده/می‌گیره — نه محاسبه‌ی خودکار) ----------
    # caller_key = str(caller_telegram_id) اگه باشه، وگرنه 'name:'+caller_name —
    # همون الگوی گروه‌بندی get_top_callers.
    c.execute("""CREATE TABLE IF NOT EXISTS caller_tiers(
        caller_key TEXT PRIMARY KEY,
        caller_telegram_id INTEGER,
        caller_name TEXT,
        tier TEXT NOT NULL,
        set_by INTEGER,
        updated_at TEXT NOT NULL
    )""")

    # ---------- audit ----------
    c.execute("""CREATE TABLE IF NOT EXISTS admin_action_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        admin_telegram_id INTEGER NOT NULL,
        action TEXT NOT NULL,
        target TEXT,
        details TEXT,
        created_at TEXT NOT NULL
    )""")

    # ---------- تنظیمات مرکزی وضعیت/نمایش قابلیت‌ها ----------
    # مقدارها سراسری یا مختص مخاطب هستند؛ هر تغییر در همان تراکنش audit می‌شود.
    c.execute("""CREATE TABLE IF NOT EXISTS feature_controls(
        feature_key TEXT NOT NULL,
        audience TEXT NOT NULL DEFAULT 'all',
        visible INTEGER CHECK(visible IS NULL OR visible IN (0, 1)),
        enabled INTEGER CHECK(enabled IS NULL OR enabled IN (0, 1)),
        version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
        updated_at TEXT NOT NULL,
        updated_by INTEGER NOT NULL,
        PRIMARY KEY(feature_key, audience)
    )""")
    # Upgrade the short-lived initial schema from early rollout revisions:
    # NULL is required to represent "inherit this field from the global scope".
    feature_columns = {
        row[1]: row for row in c.execute("PRAGMA table_info(feature_controls)").fetchall()
    }
    if (
        feature_columns.get("visible", (None, None, None, 0))[3]
        or feature_columns.get("enabled", (None, None, None, 0))[3]
    ):
        c.execute("DROP INDEX IF EXISTS idx_feature_controls_audience")
        c.execute("ALTER TABLE feature_controls RENAME TO feature_controls_legacy_notnull")
        c.execute("""CREATE TABLE feature_controls(
            feature_key TEXT NOT NULL,
            audience TEXT NOT NULL DEFAULT 'all',
            visible INTEGER CHECK(visible IS NULL OR visible IN (0, 1)),
            enabled INTEGER CHECK(enabled IS NULL OR enabled IN (0, 1)),
            version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
            updated_at TEXT NOT NULL,
            updated_by INTEGER NOT NULL,
            PRIMARY KEY(feature_key, audience)
        )""")
        c.execute("""
            INSERT INTO feature_controls(
                feature_key, audience, visible, enabled, version, updated_at, updated_by
            )
            SELECT feature_key, audience, visible, enabled, version, updated_at, updated_by
              FROM feature_controls_legacy_notnull
        """)
        c.execute("DROP TABLE feature_controls_legacy_notnull")
    c.execute("CREATE INDEX IF NOT EXISTS idx_feature_controls_audience ON feature_controls(audience, feature_key)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_admin_action_log_action_created ON admin_action_log(action, created_at)")

    # ---------- throttling (تلاش‌های پین/امتیازدهی) ----------
    c.execute("""CREATE TABLE IF NOT EXISTS attempt_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,          -- 'pin' | 'rating' | ...
        actor_telegram_id INTEGER,
        actor_ip TEXT,
        created_at TEXT NOT NULL
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_attempt_log_lookup ON attempt_log(kind, actor_telegram_id, created_at)")

    # ---------- تنظیمات قابل‌مدیریت از پنل ادمین ----------
    c.execute("""CREATE TABLE IF NOT EXISTS app_settings(
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        updated_by INTEGER
    )""")

    from signal_bot.services import durable_sync
    durable_sync.ensure_tables(conn)

    conn.commit()
    conn.close()

    # محتوای آکادمی: جدول واقعی + مهاجرت یک‌باره‌ی آرایه‌ی JSON قدیمی (site/content.py)
    from signal_bot.site import content as _content
    _content.init_table()
    _content.migrate_legacy_kv()
