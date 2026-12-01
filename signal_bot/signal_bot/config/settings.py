"""
تنظیمات مرکزی ربات و وب‌سرور Memeland
"""
import ipaddress
import logging
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

try:
    from dotenv import load_dotenv
    _default_env_file = Path(__file__).resolve().parents[2] / ".env"
    _configured_env_file = os.environ.get("MEMELAND_ENV_FILE", "").strip()
    load_dotenv(
        dotenv_path=Path(_configured_env_file).expanduser() if _configured_env_file else _default_env_file,
        override=False,
    )
except ImportError:
    pass

# مسیر مبنای برنامه مستقل از WorkingDirectory است.
APP_ROOT = Path(__file__).resolve().parents[2]
RELEASE_ROOT = APP_ROOT.parent.resolve()
MEMELAND_ENV = os.environ.get("MEMELAND_ENV", "development").strip().lower()
WEBAPP_AUTH_MAX_AGE_SECONDS = int(os.environ.get("WEBAPP_AUTH_MAX_AGE_SECONDS", "86400"))


def resolve_storage_path(env_name: str, default_name: str) -> str:
    """مسیر پایدار فایل را به‌صورت مطلق برمی‌گرداند.

    مسیر نسبی به ریشه‌ی پوشه‌ی signal_bot نسبت داده می‌شود. برای سازگاری با
    نصب‌های قدیمی، فایل موجود در WorkingDirectory حفظ می‌شود. اگر هم‌زمان
    هر دو مسیر وجود داشته باشند، Startup متوقف می‌شود تا مسیر صحیح صریح باشد.
    """
    raw = os.environ.get(env_name, "").strip()
    value = Path(raw).expanduser() if raw else Path(default_name)
    if value.is_absolute():
        return str(value.resolve())

    app_candidate = (APP_ROOT / value).resolve()
    cwd_candidate = (Path.cwd() / value).resolve()
    if cwd_candidate != app_candidate and cwd_candidate.exists():
        if app_candidate.exists():
            raise RuntimeError(
                f"دو مسیر برای {env_name} وجود دارد: {cwd_candidate} و {app_candidate}. "
                "مسیر صحیح را به‌صورت مطلق در متغیر محیطی مشخص کنید."
            )
        logging.warning("مسیر قدیمی %s از WorkingDirectory حفظ شد: %s", env_name, cwd_candidate)
        return str(cwd_candidate)
    return str(app_candidate)


def ensure_storage_parent(path: str) -> None:
    """پوشه‌ی والد دیتابیس یا Persistence را بدون لمس خود فایل بسازد."""
    if not path or path == ":memory:" or path.startswith("file:"):
        return
    Path(path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


# ══════════════════════════════════════════════════════════
#  مقادیر حساس و متغیرهای محیطی
# ══════════════════════════════════════════════════════════
TOKEN = os.environ.get("BOT_TOKEN", "").strip()

# پارس ایمن و مقاوم در برابر کوتیشن و فاصله‌های اضافی
_raw_admin_ids = os.environ.get("ADMIN_IDS", "").split(",")
ADMIN_IDS = []
INVALID_ADMIN_ID_VALUES = []
for _aid in _raw_admin_ids:
    _clean_aid = _aid.strip().strip('"').strip("'")
    if _clean_aid.isdigit():
        ADMIN_IDS.append(int(_clean_aid))
    elif _clean_aid:
        INVALID_ADMIN_ID_VALUES.append(_clean_aid)

CHANNEL_ID = os.environ.get("CHANNEL_ID", "").strip()
DB_FILE = resolve_storage_path("DB_FILE", "signals.db")
SITE_DB_FILE = resolve_storage_path("SITE_DB_FILE", "site.db")
NOTIFY_DB_FILE = resolve_storage_path("NOTIFY_DB_FILE", "notify.db")
PERSISTENCE_FILE = resolve_storage_path("PERSISTENCE_FILE", "bot_state.pkl")
UPLOAD_STORAGE_DIR = resolve_storage_path("UPLOAD_STORAGE_DIR", "uploads")

SITE_SUPABASE_URL = os.environ.get("SITE_SUPABASE_URL", "").strip()
SITE_SUPABASE_SERVICE_KEY = os.environ.get("SITE_SUPABASE_SERVICE_KEY", "").strip()

SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")

SUPPORT_TELEGRAM_ID = os.environ.get("SUPPORT_TELEGRAM_ID", "").strip()
SUPPORT_USERNAME = os.environ.get("SUPPORT_USERNAME", "").strip().lstrip("@")
_DEFAULT_SUPPORT_MESSAGE = "برای خرید اشتراک VIP یا پشتیبانی، به پیوی ادمین پیام بده."
SUPPORT_MESSAGE = (
    os.environ.get("SUPPORT_MESSAGE", _DEFAULT_SUPPORT_MESSAGE).strip()
    or _DEFAULT_SUPPORT_MESSAGE
)



IMAGES_PREWATERMARKED = True
SEP = "━━━━━━━━━━━━━━━━━━━━━━━━"
SEP2 = "▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰▰"

LEVELS = [
    (0, "🪨 مبتدی"),
    (50, "⚔️ معامله‌گر"),
    (150, "💫 حرفه‌ای"),
    (300, "💎 الماس"),
    (500, "👑 لجند"),
    (1000, "🔱 گرندماستر"),
]

POINT_TABLE = {
    "win_10x": 10,
    "win_5x": 5,
    "win_2x": 3,
    "win_sl": 2,
    "loss": -1,
}

RESULT_LABEL = {
    "win_10x": "🚀 بالای ۱۰ایکس",
    "win_5x": "💎 ۵ تا ۱۰ایکس",
    "win_2x": "✅ ۲ تا ۵ایکس",
    "win_sl": "🎯 SL/TP عالی",
    "loss": "❌ ضرر",
    "open": "⏳ باز",
}

STREAK_BONUS = {3: 2, 5: 5, 10: 15}
DAILY_LIMIT = 5

ROLES = [
    ("rookie", "🐣 Memeland Rookie"),
    ("explorer", "🐸 Memeland Explorer"),
    ("guardian", "🦈 Memeland Guardian"),
    ("alpha", "🚀 Memeland Alpha Master"),
    ("og", "👑 Memeland OG"),
]
ROLE_LABELS = dict(ROLES)
DEFAULT_ROLE = "rookie"

CHANNELS = [
    ("alt", "🪙 آلت‌کوین"),
    ("dex", "🦄 دکس"),
    ("stock", "📈 بورس جهانی"),
    ("irbourse", "🇮🇷 بورس ایران"),
]
CHANNEL_LABELS = dict(CHANNELS)
DEFAULT_CHANNEL = "alt"

# ⚠️ فیچر جدید (خواسته‌ی شریک): سطح ریسک هر سیگنال. پیش‌فرض کم‌ریسکه چون طبق
# گفته‌ی خودش، الان اکثر سیگنال‌هاش کم‌ریسک هستن؛ پرریسک یه گزینه‌ی اضافه‌ست.
RISK_LEVELS = [
    ("low", "🟢 کم‌ریسک"),
    ("high", "🔴 پرریسک"),
]
RISK_LEVEL_LABELS = dict(RISK_LEVELS)
DEFAULT_RISK_LEVEL = "low"

ROLE_DAILY_LIMITS = {
    "rookie": 3,
    "explorer": 5,
    "guardian": 8,
    "alpha": 15,
    "og": 50,
}

AUTO_PUBLISH_ROLES = {"guardian", "alpha", "og"}

ADMIN_ROLE_ADMIN = "admin"
ADMIN_ROLE_VIP_HELPER = "vip_helper"
ADMIN_ROLE_LABELS = {
    ADMIN_ROLE_ADMIN: "👑 Admin",
    ADMIN_ROLE_VIP_HELPER: "💎 VIP Helper",
}

SIGNAL_TYPE_LABELS = {
    "full": "📸 Full Signal",
    "fast": "⚡ Fast Call",
}

PUBLIC_FEED_LIMIT = 10
ALPHA_SCORE_CONFIDENCE_Z = 1.96

# پلن‌های پایه‌ی اشتراک VIP؛ مدیریت این فاز فقط دستی است.
VIP_PLANS = {
    "trial":     {"label": "🎁 آزمایشی",     "days": 7,    "price_usd": 0},
    "monthly":   {"label": "📅 یک‌ماهه",      "days": 30,   "price_usd": 25},
    "quarterly": {"label": "📅 سه‌ماهه",      "days": 90,   "price_usd": 65},
    "yearly":    {"label": "📅 یک‌ساله",      "days": 365,  "price_usd": 200},
    "lifetime":  {"label": "♾️ مادام‌العمر",  "days": None, "price_usd": 500},
}

# هشدار و مهلت نهایی‌سازی انقضای عضویت VIP
VIP_WARN_DAYS = [3]
VIP_GRACE_HOURS = 6
VIP_GROUP_ID = os.environ.get("VIP_GROUP_ID", "").strip()

# زیرساخت IPN باقی مانده، اما در فاز حذف پرداخت کاربر عمداً غیرفعال است.
NOWPAYMENTS_IPN_ENABLED = False
NOWPAYMENTS_IPN_SECRET = os.environ.get("NOWPAYMENTS_IPN_SECRET", "").strip()
IPN_CALLBACK_URL = os.environ.get("IPN_CALLBACK_URL", "").strip()
IPN_WEBHOOK_HOST = os.environ.get("IPN_WEBHOOK_HOST", "0.0.0.0").strip()
IPN_WEBHOOK_PORT = int(os.environ.get("IPN_WEBHOOK_PORT", "8443"))
# S8: پروکسی‌هایی که هدر X-Forwarded-For آن‌ها معتبر است (لیست با کاما). پیش‌فرض: فقط loopback
# (nginx/Caddy روی همین میزبان). اگر پروکسی روی شبکه‌ی دیگری است، IP آن را این‌جا بگذارید.
TRUSTED_PROXY_IPS = [x.strip() for x in os.environ.get("TRUSTED_PROXY_IPS", "127.0.0.1,::1").split(",") if x.strip()]
# S11: سقف آپلود تصویر از وب‌اپ (هم‌زمانی کل سرور و حداقل سهمیه‌ی روزانه‌ی غیرادمین)
UPLOAD_MAX_INFLIGHT = int(os.environ.get("UPLOAD_MAX_INFLIGHT", "4"))
UPLOAD_DAILY_MIN = int(os.environ.get("UPLOAD_DAILY_MIN", "20"))
# S10: CSP به‌صورت پیش‌فرض Report-Only است؛ بعد از ۳ روز گزارش تمیز، CSP_ENFORCE=1 بگذارید.
CSP_ENFORCE = os.environ.get("CSP_ENFORCE", "0").strip() == "1"
IPN_WEBHOOK_PATH = "/nowpayments-ipn"
WEBAPP_AUTH_PATH = "/webapp-auth"


def setup_logging():
    """
    🚨 فیکس: این تابع قبلاً یه سیستم لاگ *دوم* می‌ساخت (root logger →
    فایل bot.log توی پوشه‌ی جاری) در حالی که signal_bot/logger.py یه سیستم
    مستقل داشت (logs/bot.log). نتیجه: لاگ‌ها بین دو فایل پخش می‌شدن،
    `/logs` فقط یکی‌شون رو می‌خوند، و کنسول همه‌چی رو دوبار چاپ می‌کرد.
    الان فقط به logger.py دلگیت می‌شه که هندلرها رو روی root نصب می‌کنه —
    پس هم logging.* و هم logger.* دقیقاً یک بار، توی یک فایل می‌نویسن.
    """
    from signal_bot.logger import setup_logging as _setup
    _setup()


def _is_within_directory(path: Path, directory: Path) -> bool:
    """True when a resolved path is equal to or nested under directory."""
    try:
        Path(path).expanduser().resolve().relative_to(Path(directory).expanduser().resolve())
        return True
    except ValueError:
        return False


def _validate_production_storage_paths() -> None:
    """Production state must survive a code Release replacement."""
    state_files = {
        "DB_FILE": DB_FILE,
        "SITE_DB_FILE": SITE_DB_FILE,
        "NOTIFY_DB_FILE": NOTIFY_DB_FILE,
        "PERSISTENCE_FILE": PERSISTENCE_FILE,
    }
    resolved_files = []
    for name, raw_path in state_files.items():
        raw = str(raw_path or "").strip()
        if not raw or raw == ":memory:" or raw.startswith("file:"):
            sys.exit(f"❌ {name} باید در Production یک مسیر فایل پایدار باشد.")
        if not Path(raw).expanduser().is_absolute():
            sys.exit(f"❌ {name} در Production باید مسیر مطلق باشد.")
        resolved = Path(raw).expanduser().resolve()
        if _is_within_directory(resolved, RELEASE_ROOT):
            sys.exit(
                f"❌ {name} داخل پوشه Release قرار دارد: {resolved}؛ "
                "مسیر مطلقی خارج از سورس/Release در .env تعیین کنید."
            )
        resolved_files.append(str(resolved))

    if len(resolved_files) != len(set(resolved_files)):
        sys.exit("❌ مسیر فایل‌های دیتابیس و Persistence باید از یکدیگر جدا باشند.")

    upload_raw = str(UPLOAD_STORAGE_DIR or "").strip()
    if not upload_raw or not Path(upload_raw).expanduser().is_absolute():
        sys.exit("❌ UPLOAD_STORAGE_DIR در Production باید یک مسیر مطلق و پایدار باشد.")
    upload_dir = Path(upload_raw).expanduser().resolve()
    if _is_within_directory(upload_dir, RELEASE_ROOT):
        sys.exit(
            f"❌ UPLOAD_STORAGE_DIR داخل پوشه Release قرار دارد: {upload_dir}؛ "
            "از مسیر دائمی خارج از سورس/Release استفاده کنید."
        )
    for name, raw_path in state_files.items():
        if _is_within_directory(Path(raw_path), upload_dir):
            sys.exit(f"❌ {name} نباید داخل UPLOAD_STORAGE_DIR قرار بگیرد.")


def validate():
    """اعتبارسنجی تنظیمات پیش از اتصال به دیتابیس و بازکردن پورت شبکه."""
    if not TOKEN:
        sys.exit("❌ BOT_TOKEN تنظیم نشده است!")

    if MEMELAND_ENV not in {"development", "test", "staging", "production"}:
        sys.exit("❌ MEMELAND_ENV باید development، test، staging یا production باشد.")

    if INVALID_ADMIN_ID_VALUES and MEMELAND_ENV == "production":
        sys.exit(
            "❌ ADMIN_IDS فقط باید شامل شناسه‌های عددی باشد؛ مقدار نامعتبر: "
            + ", ".join(INVALID_ADMIN_ID_VALUES)
        )
    if not ADMIN_IDS:
        message = "ADMIN_IDS خالی است؛ دسترسی ادمین برای هیچ شناسه‌ای فعال نیست."
        if MEMELAND_ENV == "production":
            sys.exit("❌ " + message)
        logging.warning("⚠️ " + message)

    if not 60 <= WEBAPP_AUTH_MAX_AGE_SECONDS <= 86400:
        sys.exit("❌ WEBAPP_AUTH_MAX_AGE_SECONDS باید بین ۶۰ و ۸۶۴۰۰ ثانیه باشد.")

    if not 1 <= IPN_WEBHOOK_PORT <= 65535:
        sys.exit("❌ IPN_WEBHOOK_PORT خارج از محدوده‌ی معتبر است.")
    if UPLOAD_MAX_INFLIGHT < 1 or UPLOAD_DAILY_MIN < 0:
        sys.exit("❌ محدودیت‌های UPLOAD باید مقادیر معتبر و غیرمنفی داشته باشند.")

    if SITE_URL:
        parsed = urlsplit(SITE_URL)
        valid_https_url = (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )
        try:
            if parsed.port is not None and not 1 <= parsed.port <= 65535:
                valid_https_url = False
        except ValueError:
            valid_https_url = False
        if not valid_https_url:
            message = f"SITE_URL باید یک URL معتبر HTTPS باشد: {SITE_URL}"
            if MEMELAND_ENV == "production":
                sys.exit("❌ " + message)
            logging.warning("⚠️ " + message)
    elif MEMELAND_ENV == "production":
        sys.exit("❌ در Production مقدار HTTPS برای SITE_URL الزامی است.")

    if MEMELAND_ENV == "production":
        invalid_proxies = []
        for value in TRUSTED_PROXY_IPS:
            try:
                ipaddress.ip_address(value)
            except ValueError:
                invalid_proxies.append(value)
        if invalid_proxies:
            sys.exit(
                "❌ TRUSTED_PROXY_IPS شامل IP نامعتبر است: "
                + ", ".join(invalid_proxies)
            )

        bind_host = IPN_WEBHOOK_HOST.strip()
        if not bind_host:
            sys.exit("❌ IPN_WEBHOOK_HOST در Production نباید خالی باشد.")
        try:
            bind_ip = ipaddress.ip_address(bind_host)
        except ValueError:
            bind_ip = None  # نام میزبان صریح مجاز است؛ wildcardهای IP رد می‌شوند.
        if bind_ip is not None and bind_ip.is_unspecified:
            sys.exit(
                "❌ IPN_WEBHOOK_HOST در Production نمی‌تواند 0.0.0.0 یا :: باشد؛ "
                "آن را به IP صریح سرویس (ترجیحاً 127.0.0.1) متصل کنید."
            )

        _validate_production_storage_paths()

        if NOWPAYMENTS_IPN_ENABLED and not NOWPAYMENTS_IPN_SECRET:
            sys.exit("❌ IPN فعال است اما NOWPAYMENTS_IPN_SECRET تنظیم نشده است.")
