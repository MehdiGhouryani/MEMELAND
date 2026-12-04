"""
مسیرهای HTTP وب‌سرور ربات روی اپلیکیشن aiohttp به همراه اندپوینت آپلود، واترمارک و مدیریت محتوای آکادمی
"""

import ipaddress
import asyncio
import json
import logging
import os
import re
import sqlite3
from pathlib import Path
import time
from contextlib import closing
import uuid
from datetime import datetime, timedelta, timezone

from aiohttp import web

from signal_bot.logger import logger
from signal_bot.services import image_upload, vip_group
from signal_bot.services.watermark import ImageRejected
from signal_bot.site import app_settings, auth, content, feature_controls, ratings, signals, traders, vip as vip_service, seo
from signal_bot.site.upload_limits import UploadLimiter
from signal_bot.site import validation

_SITE_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "memeland_site")
)
_STATIC_DIR = os.path.join(_SITE_DIR, "static")

_CANDIDATE_HTML_FILES = [
    os.environ.get("SITE_HTML_PATH"),
    os.path.join(_SITE_DIR, "index.html"),
]


def _resolve_html_path() -> str:
    for path in _CANDIDATE_HTML_FILES:
        if path and os.path.exists(path):
            return path
    return os.path.join(_SITE_DIR, "index.html")


def _resolve_local_upload_path(filename: str):
    """فقط فایل‌های تخت با نام امن را از Storage جدید یا مسیر قدیمی resolve می‌کند."""
    if (
        not isinstance(filename, str)
        or filename.startswith(".")
        or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\.(?:jpg|jpeg|png|webp)",
            filename,
            re.IGNORECASE,
        )
    ):
        return None

    roots = (
        image_upload._UPLOAD_DIR,
        os.path.join(_STATIC_DIR, "uploads"),  # fallback فقط‌خواندنی برای فایل‌های قدیمی
    )
    for root in roots:
        try:
            root_real = os.path.realpath(root)
            candidate = os.path.realpath(os.path.join(root_real, filename))
            if os.path.commonpath((root_real, candidate)) != root_real:
                continue
        except (OSError, ValueError):
            continue
        if os.path.isfile(candidate):
            return candidate
    return None


async def handle_local_upload(request: web.Request) -> web.Response:
    path = _resolve_local_upload_path(request.match_info.get("filename", ""))
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(
        path,
        headers={
            "Cache-Control": "public, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _json_error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def _feature_gate_response(feature_key: str):
    """Server-side gate for public web features; never trust hidden client tabs."""
    try:
        state = feature_controls.get_feature_state(feature_key, "all")
    except feature_controls.FeatureControlUnavailable:
        logger.exception("FeatureGateReadFailed: key=%s", feature_key)
        return _json_error(503, "تنظیمات این بخش موقتاً در دسترس نیست")
    except feature_controls.FeatureControlValidationError:
        logger.exception("FeatureGateCatalogError: key=%s", feature_key)
        return _json_error(503, "تعریف این قابلیت در دسترس نیست")
    if not state.get("enabled", False):
        return _json_error(404, "این بخش در حال حاضر در دسترس نیست")
    return None


_MAX_DB_INT = 2 ** 63 - 1  # بیشینه‌ی INTEGER در SQLite؛ بزرگ‌تر ⇒ OverflowError (قبلاً ۵۰۰)


def _to_id(value):
    """متن/عدد ⇒ شناسه‌ی صحیح مثبت داخل محدوده‌ی SQLite، وگرنه None (هرگز استثنا نمی‌دهد)."""
    if isinstance(value, bool):
        return None
    try:
        v = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if 0 < v <= _MAX_DB_INT else None


def _path_int(request: web.Request, key: str):
    """
    ⚠️ فیکس: چند هندلر مستقیم `int(request.match_info["id"])` صدا می‌زدن
    بدون try. یه درخواست به `/site/signals/abc` باعث ValueError مدیریت‌نشده
    و پاسخ ۵۰۰ می‌شد (به‌علاوه‌ی یه traceback توی لاگ) به‌جای یه ۴۰۰ تمیز.
    """
    return _to_id(request.match_info.get(key, ""))


def _get_session_from_request(request: web.Request):
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        token = header[len("Bearer "):].strip()
        if token and token not in ("null", "undefined", "none"):
            return token
    return None


def _resolve_user_session(request: web.Request, body_data: dict = None):
    from signal_bot.config import settings

    token = _get_session_from_request(request)
    if token:
        session = auth.get_session(token)
        if session:
            return session

    init_data_header = request.headers.get("X-Telegram-Init-Data")
    if init_data_header:
        auth_res = auth.authenticate_webapp(init_data_header, settings.TOKEN)
        if auth_res:
            return auth_res

    if body_data and isinstance(body_data, dict):
        init_data_body = body_data.get("init_data") or body_data.get("initData")
        if init_data_body:
            auth_res = auth.authenticate_webapp(init_data_body, settings.TOKEN)
            if auth_res:
                return auth_res

    user_id_hdr = request.headers.get("X-Telegram-User-Id")
    # ⚠️ فیکس مقاوم‌سازی (شبکه): قبلاً فقط هدر چک می‌شد. کلاینت (api.js) از
    # قبل user_id رو تو بدنه‌ی همون درخواست هم می‌فرسته، ولی این‌جا هیچ‌وقت
    # خونده نمی‌شد. اگه یه پروکسی جلوی سرور (مثلاً nginx بدون تنظیم صریح
    # proxy_set_header) هدرهای سفارشی رو حذف کنه — یه اشتباه پیکربندی خیلی
    # رایج — بدنه‌ی POST همیشه دست‌نخورده می‌رسه، پس این fallback دقیقاً
    # برای همین سناریو لازمه.
    if not user_id_hdr and body_data and isinstance(body_data, dict):
        body_uid = body_data.get("user_id")
        if body_uid:
            user_id_hdr = str(body_uid)

    if user_id_hdr and _to_id(user_id_hdr) is not None:
        # 🚨 مسیر «تأییدنشده»: هدر/بدنه‌ی X-Telegram-User-Id هیچ اعتبارسنجی
        # رمزنگاری‌شده‌ای نداره — هرکسی با یه curl ساده می‌تونه ادعا کنه
        # آیدی‌ش هرچیزیه (آیدی تلگرام محرمانه نیست؛ از پیام‌های فوروارد‌شده
        # یا کانال‌های عمومی قابل‌کشفه). پس این مسیر فقط برای شناسایی سطح
        # «عضو عادی» مجازه. دو باگ جدی که اینجا باقی مونده بود:
        #
        #   ۱. 🚨 ارتقای دسترسی: اینجا is_admin سطح بالا False می‌شد، ولی یه
        #      توکن سشن واقعی *صادر* می‌شد. دفعه‌ی بعد که همون توکن با هدر
        #      Authorization برمی‌گشت، auth.get_session() دوباره از صفر
        #      is_admin رو از روی telegram_id حساب می‌کرد و True برمی‌گردوند.
        #      یعنی: curl با آیدی یه ادمین ⇒ توکن ⇒ دسترسی کامل ادمین. کل
        #      محافظت این بلوک با یه رفت‌وبرگشت دور زده می‌شد.
        #      فیکس: توی این مسیر اصلاً توکنی صادر نمی‌شه. هویت تأییدنشده
        #      برای هر درخواست دوباره از همون هدر حل می‌شه و هیچ‌وقت به یه
        #      اعتبارنامه‌ی ماندگار تبدیل نمی‌شه.
        #
        #   ۲. 🚨 نشت از طریق quota: دیکشنری quota دست‌نخورده برگردونده
        #      می‌شد و داخلش is_admin/is_super_admin/display_role واقعی بود.
        #      کلاینت (app.js → updateUserInterface) دقیقاً
        #      `quota?.is_admin === true` رو هم چک می‌کنه ⇒ پنل ادمین برای
        #      هویت اثبات‌نشده باز می‌شد.
        #      فیکس: elevate=False، پس quota از پایه بدون ارتقا ساخته می‌شه.
        #
        # برای دسترسی واقعی ادمین فقط دو راه امن هست: توکن سشن معتبر
        # (که فقط از مسیر امضاشده صادر می‌شه) یا initData امضاشده‌ی تلگرام.
        uid = _to_id(user_id_hdr)
        prof = auth.get_profile(uid)

        return {
            "telegram_id": uid,
            "display_name": prof.get("display_name") or f"User_{uid}",
            "role": "member",
            "is_admin": False,
            "is_super_admin": False,
            "quota": auth.get_user_role_and_quota(uid, elevate=False),
            "unverified": True,
        }

    return None


def _require_verified(session) -> bool:
    """
    هویت «اثبات‌شده» یعنی یکی از این دو:
      • توکن سشن معتبر (که فقط از مسیر initData امضاشده صادر می‌شه)
      • خودِ initData امضاشده‌ی تلگرام توی همین درخواست
    مسیر X-Telegram-User-Id هیچ‌کدوم نیست — فقط یه ادعای خام و قابل‌جعله.
    """
    return bool(session) and not session.get("unverified")


def _require_admin(request: web.Request, body_data: dict = None):
    session = _resolve_user_session(request, body_data)
    if not session:
        return None

    # 🚨🚨 مهم‌ترین فیکس امنیتی این پچ.
    #
    # بلوک قبلی، بعد از این‌که چک اول رد می‌شد، دوباره *فقط بر اساس
    # telegram_id* دسترسی ادمین می‌داد:
    #
    #     if telegram_id in ADMIN_IDS or telegram_id in auth.get_admin_ids():
    #         session["is_admin"] = True
    #         return session
    #
    # و روی مسیر تأییدنشده، telegram_id مستقیماً از هدر
    # X-Telegram-User-Id میاد — یعنی کاملاً تحت کنترل درخواست‌دهنده.
    # نتیجه‌ی عملی:
    #
    #     curl -H "X-Telegram-User-Id: <آیدی ادمین>" https://.../site/staff
    #
    # ...دسترسی کامل ادمین می‌داد. همین برای /site/signals (حذف)،
    # /site/staff (افزودن ادمین جدید) و /site/content هم صادق بود.
    # آیدی عددی تلگرام محرمانه نیست؛ از هر پیام فوروارد‌شده‌ای قابل‌کشفه.
    # این باگ، تمام محافظت‌های داخل _resolve_user_session رو دور می‌زد،
    # چون *بعد* از اون اجرا می‌شد.
    #
    # فیکس: هیچ مسیری به دسترسی ادمین ختم نمی‌شه مگر هویت اثبات‌شده باشه.
    if not _require_verified(session):
        logger.warning(
            f"AdminDenyUnverified: uid={session.get('telegram_id')} path={request.path}"
        )
        return None

    if session.get("is_admin") or session.get("is_super_admin"):
        return session

    # شبکه‌ی ایمنی: اگه get_user_role_and_quota به‌خاطر خطای دیتابیس is_admin
    # رو از دست داده باشه، ADMIN_IDS از .env هنوز معتبره — ولی فقط و فقط
    # برای یه سشن اثبات‌شده (چک بالا).
    from signal_bot.config.settings import ADMIN_IDS
    telegram_id = session.get("telegram_id")
    if telegram_id and (int(telegram_id) in [int(x) for x in ADMIN_IDS] or int(telegram_id) in auth.get_admin_ids()):
        session["is_admin"] = True
        return session

    return None


def _require_super_admin(request: web.Request, body_data: dict = None):
    """ادمین ارشد فقط با هویت تأییدشده‌ی تلگرام و عضویت در ADMIN_IDS."""
    session = _require_admin(request, body_data)
    if not session:
        return None
    if not auth._is_super_admin(session.get("telegram_id")):
        logger.warning(
            f"SuperAdminDeny: uid={session.get('telegram_id')} path={request.path}"
        )
        return None
    session["is_super_admin"] = True
    return session


def _require_owner_or_admin(request: web.Request, signal_id: int, body_data: dict = None):
    # ⚠️ فیکس: قبلاً body_data رو مثل _require_admin پاس نمی‌داد؛ یعنی اگه
    # کلاینتی init_data رو فقط تو بدنه‌ی JSON بفرسته (نه هدر Authorization/
    # X-Telegram-Init-Data)، این تابع همیشه رد می‌کرد حتی برای صاحب واقعی سیگنال.
    session = _resolve_user_session(request, body_data)
    # 🚨 همون خانواده‌ی باگ: چک مالکیت، telegram_id سشن رو با owner سیگنال
    # مقایسه می‌کنه. روی مسیر تأییدنشده اون آیدی از هدر میاد، پس هرکسی
    # می‌تونست ادعا کنه صاحب هر سیگنالیه و نتیجه‌ش رو عوض کنه (win/loss) —
    # که مستقیماً روی لیدربورد و امتیاز کالرها اثر می‌ذاره.
    if not _require_verified(session):
        return None
    if session.get("is_admin") or session.get("is_super_admin"):
        return session
    owner = signals.get_owner(signal_id)
    if owner is not None and owner == session.get("telegram_id"):
        return session
    return None


async def handle_index(request: web.Request) -> web.Response:
    html_path = _resolve_html_path()
    if not os.path.exists(html_path):
        return web.Response(status=404, text=f"HTML template not found at {html_path}")

    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()

    html = html.replace("<!-- SEO_HEAD_TAGS -->", seo.webapp_root_head_tags())

    return web.Response(
        text=html,
        content_type="text/html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


# ================= لاگ کلاینت =================
#
# 🚨 مشکلات نسخه‌ی قبلی:
#   • هیچ سقف طولی نداشت ⇒ یه POST با ۱۰ مگابایت متن، مستقیم می‌رفت توی
#     فایل لاگ.
#   • \n رو فیلتر نمی‌کرد ⇒ هر کاربری می‌تونست خطوط لاگ *جعلی* بسازه که
#     دقیقاً شبیه خروجی خود سرور به‌نظر برسن (log injection).
#   • هیچ محدودیت نرخی نداشت ⇒ یه حلقه‌ی ساده می‌تونست لاگ رو پر کنه و با
#     rotation، شواهد واقعی رو از بین ببره.
#   • هر خط لاگ یه درخواست جدا بود (توی لاگ خودتون: ۱۴ درخواست در ۴۰ ثانیه
#     فقط برای loadSignalsOK).
#   • همه‌چی با سطح INFO ثبت می‌شد، حتی خطاهای JS ⇒ فیلتر کردن ممکن نبود.
# الان: batch، سقف طول، پاک‌سازی، محدودیت نرخ per-IP، و سطح واقعی.

_CLIENT_LOG_MAX_LEN = 300
_CLIENT_LOG_MAX_EVENTS = 25
_CLIENT_LOG_MAX_BODY = 16 * 1024
_CLIENT_LOG_WINDOW = 10.0          # ثانیه
_CLIENT_LOG_MAX_PER_WINDOW = 60    # رویداد روتین در هر پنجره، به ازای هر IP
_CLIENT_LOG_ERROR_CAP = 200        # سقف سخت، حتی برای batch هایی که خطا دارن
_CLIENT_LOG_BUCKETS = {}

_CLIENT_LEVELS = {"E": logging.ERROR, "W": logging.WARNING,
                  "I": logging.INFO, "D": logging.DEBUG}

# رویدادهای روتینی که ارزش نگه‌داری ندارن.
_CLIENT_LOG_DROP = ("PTR_INIT", "PTR: Triggered", "IMG_OK")


def _normalize_ip(value):
    """آدرس IP معتبر را به شکل متن استاندارد برمی‌گرداند (::ffff:1.2.3.4 ⇒ 1.2.3.4)، وگرنه None."""
    try:
        ip = ipaddress.ip_address(str(value).strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return str(ip)


def _trusted_proxies() -> set:
    from signal_bot.config import settings
    raw = getattr(settings, "TRUSTED_PROXY_IPS", ["127.0.0.1", "::1"])
    return {n for n in (_normalize_ip(x) for x in raw) if n}


_REQUEST_RATE_BUCKETS = {}
_REQUEST_RATE_LIMITS = {
    "auth": (30, 60.0),
    "feed": (180, 60.0),
    "upload": (15, 60.0),
}


def _request_rate_allowed(namespace: str, ip: str) -> bool:
    """Rate limit درون‌پردازه‌ای با پاک‌سازی سطل‌های قدیمی."""
    limit, window = _REQUEST_RATE_LIMITS[namespace]
    now = time.monotonic()
    key = f"{namespace}:{ip}"
    started, used = _REQUEST_RATE_BUCKETS.get(key, (now, 0))
    if now - started >= window:
        started, used = now, 0
    if used >= limit:
        _REQUEST_RATE_BUCKETS[key] = (started, used)
        return False
    _REQUEST_RATE_BUCKETS[key] = (started, used + 1)

    if len(_REQUEST_RATE_BUCKETS) > 4096:
        cutoff = now - max(window for _, window in _REQUEST_RATE_LIMITS.values()) * 2
        for bucket, value in list(_REQUEST_RATE_BUCKETS.items()):
            if value[0] < cutoff:
                _REQUEST_RATE_BUCKETS.pop(bucket, None)
        while len(_REQUEST_RATE_BUCKETS) > 4096:
            _REQUEST_RATE_BUCKETS.pop(next(iter(_REQUEST_RATE_BUCKETS)))
    return True


def _rate_limited_response() -> web.Response:
    return web.json_response(
        {"error": "تعداد درخواست‌ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید."},
        status=429,
        headers={"Retry-After": "60", "Cache-Control": "no-store"},
    )


def _client_ip(request: web.Request) -> str:
    """IP کلاینت برای سهمیه‌ی لاگ (محدودیت نرخ per-IP).

    ⚠️ S8: قبلاً سرِ X-Forwarded-For، که خود کلاینت می‌نویسد، باور می‌شد؛ پس هر درخواست
    با یک هدر جعلی سقف را دور می‌زد. حالا XFF فقط وقتی خوانده می‌شود که اتصال از یک
    پروکسی مورد اعتماد (TRUSTED_PROXY_IPS، پیش‌فرض loopback) آمده باشد، و راست‌ترین
    مقدار را می‌گیریم، چون پروکسی خودش IP واقعی کلاینت را به انتهای همین هدر اضافه می‌کند.
    مقدار باید یک IP معتبر باشد؛ متن دلخواه هرگز کلید سطل محدودیت نمی‌شود.
    """
    remote_raw = request.remote or "?"
    remote = _normalize_ip(remote_raw) or remote_raw
    fwd = request.headers.get("X-Forwarded-For", "")
    if fwd and remote in _trusted_proxies():
        last = _normalize_ip(fwd.split(",")[-1])
        if last:
            return last
    return remote


def _client_log_allowed(ip: str, count: int, has_error: bool = False) -> bool:
    """
    سهمیه‌ی مبتنی بر بودجه، per-IP.

    ⚠️ تصمیم طراحی: رویدادهای سطح ERROR هیچ‌وقت به‌خاطر محدودیت نرخ دور
    ریخته نمی‌شن (تا سقف سخت‌گیرانه‌تر). هدف این محدودیت، جلوگیری از پر شدن
    لاگ با رویدادهای روتینه — نه بلعیدن دقیقاً همون خطایی که داریم دنبالش
    می‌گردیم. یه کرش پشت‌سرهم دقیقاً وقتی اتفاق می‌افته که نرخ لاگ بالاست.
    """
    now = time.monotonic()
    start, used = _CLIENT_LOG_BUCKETS.get(ip, (now, 0))
    if now - start > _CLIENT_LOG_WINDOW:
        start, used = now, 0

    cap = _CLIENT_LOG_ERROR_CAP if has_error else _CLIENT_LOG_MAX_PER_WINDOW
    if used + count > cap:
        _CLIENT_LOG_BUCKETS[ip] = (start, used)
        return False
    _CLIENT_LOG_BUCKETS[ip] = (start, used + count)
    # جلوگیری از رشد بی‌نهایت دیکشنری باکت‌ها.
    if len(_CLIENT_LOG_BUCKETS) > 500:
        cutoff = now - _CLIENT_LOG_WINDOW * 2
        for k in [k for k, v in _CLIENT_LOG_BUCKETS.items() if v[0] < cutoff]:
            _CLIENT_LOG_BUCKETS.pop(k, None)
    return True


def _sanitize_log(msg: str) -> str:
    """خطوط جدید و کاراکترهای کنترلی رو حذف می‌کنه تا کلاینت نتونه خط لاگ جعلی بسازه."""
    clean = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(msg)).strip()
    if len(clean) > _CLIENT_LOG_MAX_LEN:
        clean = clean[:_CLIENT_LOG_MAX_LEN] + "…"
    return clean


async def handle_client_log(request: web.Request) -> web.Response:
    if request.content_length is not None and request.content_length > _CLIENT_LOG_MAX_BODY:
        return web.json_response({"ok": False}, status=413)

    body = bytearray()
    while len(body) <= _CLIENT_LOG_MAX_BODY:
        chunk = await request.content.read(_CLIENT_LOG_MAX_BODY + 1 - len(body))
        if not chunk:
            break
        body.extend(chunk)
    if len(body) > _CLIENT_LOG_MAX_BODY:
        return web.json_response({"ok": False}, status=413)

    try:
        data = json.loads(bytes(body))
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return web.json_response({"ok": False}, status=400)

    if not isinstance(data, dict):
        return web.json_response({"ok": False}, status=400)

    # فرمت جدید (batch) و فرمت قدیمی (تک‌پیام) هر دو پشتیبانی می‌شن، تا
    # مرورگرهایی که هنوز نسخه‌ی کش‌شده‌ی قدیمی رو دارن ساکت نشن.
    events = data.get("events")
    if not isinstance(events, list):
        events = [{"lv": "I", "msg": data.get("msg", "")}]

    events = events[:_CLIENT_LOG_MAX_EVENTS]
    has_error = any(
        isinstance(e, dict) and str(e.get("lv", "")).upper().startswith("E")
        for e in events
    )
    if not _client_log_allowed(_client_ip(request), len(events), has_error):
        return web.json_response({"ok": True, "throttled": True})

    sid = _sanitize_log(data.get("sid", ""))[:12] or "?"

    for ev in events:
        if not isinstance(ev, dict):
            continue
        msg = _sanitize_log(ev.get("msg", ""))
        if not msg or any(tag in msg for tag in _CLIENT_LOG_DROP):
            continue
        level = _CLIENT_LEVELS.get(str(ev.get("lv", "I")).upper()[:1], logging.INFO)
        logger.log(level, f"[JS:{sid}] {msg}")

    return web.json_response({"ok": True})

async def handle_webapp_auth(request: web.Request) -> web.Response:
    from signal_bot.config import settings

    if not _request_rate_allowed("auth", _client_ip(request)):
        return _rate_limited_response()
    if request.content_length is not None and request.content_length > 64 * 1024:
        return _json_error(413, "بدنه‌ی درخواست احراز هویت بیش از حد بزرگ است")

    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return _json_error(400, "invalid json")
    if not isinstance(payload, dict):
        return _json_error(400, "بدنه باید یک شیء JSON باشد")

    init_data = payload.get("init_data") or payload.get("initData")
    # ⚠️ تشخیصی: این خط دقیقاً می‌گه سرور چی گرفته (طول init_data، وجود هدرهای
    # تلگرام، user_id تو بدنه) — با مقایسه‌ش با لاگ AuthAttempt سمت کلاینت،
    # می‌فهمیم اگه initData خالی می‌رسه، مشکل قبل از رسیدن به سرور بوده
    # (یعنی خودِ کلاینت خالی فرستاده) یا رسیده ولی همینجا رد شده.
    logger.info(
        f"WebAppAuthReq: path={request.path} initDataLen={len(init_data or '')} "
        f"hasInitHeader={bool(request.headers.get('X-Telegram-Init-Data'))} "
        f"hasUserId={bool(request.headers.get('X-Telegram-User-Id') or payload.get('user_id'))}"
    )

    if not init_data:
        session = _resolve_user_session(request, payload)
        if session:
            return web.json_response(_with_publish_flag(session))
        return _json_error(400, "init_data الزامی است")

    auth_result = auth.authenticate_webapp(init_data, settings.TOKEN)
    if not auth_result:
        session = _resolve_user_session(request, payload)
        if session:
            return web.json_response(_with_publish_flag(session))
        return _json_error(401, "داده‌های تلگرام نامعتبر است")

    return web.json_response(_with_publish_flag(auth_result))


async def handle_session(request: web.Request) -> web.Response:
    session = _resolve_user_session(request)
    if not session:
        return _json_error(401, "نشست نامعتبر است یا منقضی شده")
    logger.info(
        f"SessOK: uid={session.get('telegram_id')} adm={session.get('is_admin')} "
        f"verified={0 if session.get('unverified') else 1} role={session.get('role')}"
    )
    return web.json_response(_with_publish_flag(session))


# ================= آپلود تصویر =================

_UPLOAD_LIMITER = None


def _upload_limiter() -> UploadLimiter:
    global _UPLOAD_LIMITER
    if _UPLOAD_LIMITER is None:
        from signal_bot.config import settings
        _UPLOAD_LIMITER = UploadLimiter(getattr(settings, "UPLOAD_MAX_INFLIGHT", 4))
    return _UPLOAD_LIMITER


def _upload_daily_cap(session) -> int:
    """سقف روزانه‌ی آپلود برای غیرادمین: دو برابر سهمیه‌ی سیگنال نقش، و حداقل UPLOAD_DAILY_MIN."""
    from signal_bot.config import settings
    role_daily = int((session.get("quota") or {}).get("daily_limit") or 0)
    return max(int(getattr(settings, "UPLOAD_DAILY_MIN", 20)), 2 * role_daily)


async def handle_image_upload(request: web.Request) -> web.Response:
    if not _request_rate_allowed("upload", _client_ip(request)):
        return _rate_limited_response()
    session = _resolve_user_session(request)
    # 🚨 فیکس: قبلاً نتیجه‌ی این فراخوانی هیچ‌وقت چک نمی‌شد — یعنی یه غریبه‌ی
    # کاملاً ناشناس می‌تونست هر فایل ۱۰ مگابایتی رو توی /static/uploads بنویسه
    # (اسمش .jpg می‌شد ولی محتواش اصلاً اعتبارسنجی نمی‌شه). هم پر شدن دیسک،
    # هم میزبانی فایل دلخواه روی دامنه‌ی خودتون.
    if not _require_verified(session):
        return _json_error(401, "برای آپلود باید از داخل تلگرام وارد شده باشی")
    if not _can_publish_from_web(session):
        return _json_error(403, "آپلود تصویر سیگنال فقط برای ادمین و نقش‌های مجاز است")

    uid = int(session["telegram_id"])
    cap = None if session.get("is_admin") else _upload_daily_cap(session)
    limiter = _upload_limiter()
    ok, why = limiter.try_acquire(uid, cap)
    if not ok:
        return _json_error(429, why)
    try:
        return await _process_upload(request, session)
    finally:
        limiter.release()


async def _process_upload(request: web.Request, session) -> web.Response:
    try:
        reader = await request.multipart()
        field = await reader.next()
        if not field or field.name != "image":
            return _json_error(400, "فیلد image یافت نشد")

        raw_bytes = await field.read()
    except Exception as e:
        logger.warning(f"UploadReadErr: {e}")
        return _json_error(400, "خواندن فایل ناموفق بود؛ دوباره تلاش کن")  # متن استثنا به کلاینت نمی‌رود

    if not raw_bytes or len(raw_bytes) == 0:
        return _json_error(400, "فایل تصویر خالی است")

    if len(raw_bytes) > 10 * 1024 * 1024:
        return _json_error(400, "حجم عکس نباید بیشتر از ۱۰ مگابایت باشد")

    filename = f"web_{uuid.uuid4().hex[:10]}.jpg"

    # ⚠️ فال‌بک محلی حالا داخل image_upload._upload_bytes متمرکز شده (نگاه
    # کن به services/image_upload.py) — این تابع دیگه لازم نیست بدونه
    # Supabase تنظیم هست یا نه؛ فقط صدا می‌زنه و نتیجه رو چک می‌کنه.
    try:
        public_url = await image_upload.upload_web_image(raw_bytes, filename)
    except ImageRejected as e:
        return _json_error(400, str(e))

    if not public_url:
        return _json_error(500, "خطا در پردازش و ذخیره تصویر")

    uid = session.get('telegram_id') if session else 'anon'
    logger.info(f"WebUploadOK: uid={uid} file={filename}")
    return web.json_response({"url": public_url})


# ================= مدیریت کادر =================

async def handle_staff_list(request: web.Request) -> web.Response:
    if not _require_admin(request):
        return _json_error(403, "دسترسی فقط برای ادمین")
    return web.json_response(auth.get_staff_list())


async def handle_staff_add(request: web.Request) -> web.Response:
    body, err = await _read_json_object(request)
    if err is not None:
        return err

    if not _require_admin(request, body):
        return _json_error(403, "دسترسی فقط برای ادمین")

    target_uid = _vip_positive_int(body.get("user_id")) if isinstance(body, dict) else None
    if target_uid is None:
        return _json_error(400, "user_id عددی و role الزامی است")
    role = str(body.get("role", "admin")).strip()

    ok = auth.add_or_update_staff(target_uid, role)
    return web.json_response({"ok": ok}) if ok else _json_error(500, "ثبت با خطا مواجه شد")


async def handle_staff_delete(request: web.Request) -> web.Response:
    if not _require_admin(request):
        return _json_error(403, "دسترسی فقط برای ادمین")

    target_uid = _path_int(request, "user_id")
    if target_uid is None:
        return _json_error(400, "user_id نامعتبر است")

    ok = auth.remove_staff(target_uid)
    return web.json_response({"ok": ok}) if ok else _json_error(400, "امکان حذف سوپرادمین وجود ندارد")



# ================= تنظیمات قابل‌مدیریت اپلیکیشن =================

_APP_SETTING_KEYS = (
    "support_username",
    "support_telegram_id",
    "support_message",
    "vip_group_id",
)


async def handle_settings_get(request: web.Request) -> web.Response:
    if not _require_admin(request):
        return _json_error(403, "دسترسی فقط برای ادمین تأییدشده")
    return web.json_response({"settings": app_settings.get_many(_APP_SETTING_KEYS)})


async def handle_settings_post(request: web.Request) -> web.Response:
    body, err = await _read_json_object(request)
    if err is not None:
        return err
    session = _require_admin(request, body)
    if not session:
        return _json_error(403, "دسترسی فقط برای ادمین تأییدشده")

    unknown = set(body) - set(_APP_SETTING_KEYS)
    if unknown or not body:
        return _json_error(400, "فقط کلیدهای تنظیمات پشتیبانی و VIP مجاز هستند")

    values = {}
    for key, raw_value in body.items():
        if isinstance(raw_value, bool) or not isinstance(raw_value, (str, int)):
            return _json_error(400, f"مقدار {key} باید متن باشد")
        value = str(raw_value).strip() if key != "support_message" else raw_value

        if key == "support_username":
            if value and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", value):
                return _json_error(400, "یوزرنیم باید بدون @، بدون فاصله و بین ۵ تا ۳۲ نویسه باشد")
        elif key == "support_telegram_id":
            if value:
                if not value.isdecimal():
                    return _json_error(400, "شناسه پشتیبانی باید عدد مثبت یا خالی باشد")
                try:
                    number = int(value)
                except (ValueError, OverflowError):
                    return _json_error(400, "شناسه پشتیبانی نامعتبر است")
                if number <= 0 or number > _MAX_DB_INT:
                    return _json_error(400, "شناسه پشتیبانی خارج از محدوده معتبر است")
                value = str(number)
        elif key == "support_message":
            if not isinstance(value, str) or len(value) > 500:
                return _json_error(400, "متن پشتیبانی نباید بیش از ۵۰۰ نویسه باشد")
        elif key == "vip_group_id":
            if value:
                if not re.fullmatch(r"-[1-9][0-9]{4,18}", value):
                    return _json_error(400, "شناسه گروه VIP باید یک شناسه عددی منفی معتبر یا خالی باشد")
                try:
                    number = int(value)
                except (ValueError, OverflowError):
                    return _json_error(400, "شناسه گروه VIP نامعتبر است")
                if number < -(2**63) or number >= 0:
                    return _json_error(400, "شناسه گروه VIP خارج از محدوده معتبر است")
                value = str(number)

        values[key] = value

    try:
        app_settings.set_many(values, updated_by=int(session["telegram_id"]))
    except (TypeError, ValueError):
        return _json_error(400, "مقادیر تنظیمات معتبر نیستند")
    return web.json_response({
        "ok": True,
        "settings": app_settings.get_many(_APP_SETTING_KEYS),
    })


# ================= مدیریت قابلیت‌ها و دکمه‌ها =================

async def handle_features_public(_request: web.Request) -> web.Response:
    """Safe public snapshot used only to render the web navigation."""
    try:
        items = feature_controls.list_features("all")
    except feature_controls.FeatureControlUnavailable:
        logger.exception("PublicFeatureControlsReadFailed")
        return _json_error(503, "وضعیت بخش‌های وب‌اپ موقتاً در دسترس نیست")

    features = {
        item["key"]: {
            "visible": bool(item["visible"]),
            "enabled": bool(item["enabled"]),
        }
        for item in items
        if item.get("surface") == "web"
        and str(item.get("key", "")).startswith("web.nav.")
    }
    return web.json_response(
        {"features": features},
        headers={"Cache-Control": "no-store"},
    )


async def handle_features_get(request: web.Request) -> web.Response:
    if not _require_super_admin(request):
        return _json_error(403, "مدیریت قابلیت‌ها فقط برای سوپرادمین مجاز است")
    audience = str(request.query.get("audience", "all") or "all").strip().lower()
    try:
        items = feature_controls.list_features(audience)
    except feature_controls.FeatureControlValidationError as exc:
        return _json_error(400, str(exc))
    except feature_controls.FeatureControlUnavailable:
        logger.exception("FeatureControlsReadFailed")
        return _json_error(503, "تنظیمات قابلیت‌ها موقتاً در دسترس نیست")
    return web.json_response({"audience": audience, "features": items})


async def handle_features_post(request: web.Request) -> web.Response:
    body, err = await _read_json_object(request)
    if err is not None:
        return err
    session = _require_super_admin(request, body)
    if not session:
        return _json_error(403, "مدیریت قابلیت‌ها فقط برای سوپرادمین مجاز است")

    allowed = {"key", "audience", "visible", "enabled", "expected_version"}
    if set(body) - allowed or not body.get("key"):
        return _json_error(400, "ساختار درخواست مدیریت قابلیت معتبر نیست")
    if "expected_version" not in body:
        return _json_error(400, "نسخه فعلی تنظیم برای جلوگیری از بازنویسی هم‌زمان الزامی است")
    if "visible" not in body and "enabled" not in body:
        return _json_error(400, "حداقل یکی از وضعیت‌های نمایش یا اجرا باید ارسال شود")
    for field in ("visible", "enabled"):
        if field in body and not isinstance(body[field], bool):
            return _json_error(400, f"{field} باید true یا false باشد")
    expected_version = body.get("expected_version")
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
        return _json_error(400, "نسخه تنظیم نامعتبر است")

    try:
        result = feature_controls.update_feature_control(
            body["key"],
            audience=body.get("audience", "all"),
            visible=body.get("visible"),
            enabled=body.get("enabled"),
            updated_by=int(session["telegram_id"]),
            expected_version=expected_version,
        )
    except feature_controls.FeatureControlConflict as exc:
        return _json_error(409, str(exc))
    except feature_controls.FeatureControlValidationError as exc:
        return _json_error(400, str(exc))
    except feature_controls.FeatureControlUnavailable:
        logger.exception("FeatureControlsWriteFailed")
        return _json_error(503, "ذخیره تنظیم قابلیت ناموفق بود؛ تغییر اعمال نشد")
    return web.json_response({"ok": True, "feature": result})


async def handle_features_history(request: web.Request) -> web.Response:
    if not _require_super_admin(request):
        return _json_error(403, "مشاهده تاریخچه قابلیت‌ها فقط برای سوپرادمین مجاز است")
    raw_limit = request.query.get("limit", "50")
    try:
        items = feature_controls.list_feature_history(raw_limit)
    except feature_controls.FeatureControlValidationError as exc:
        return _json_error(400, str(exc))
    except feature_controls.FeatureControlUnavailable:
        logger.exception("FeatureControlsHistoryReadFailed")
        return _json_error(503, "تاریخچه تغییرات موقتاً در دسترس نیست")
    return web.json_response({"items": items})


def _vip_positive_int(value):
    """اعتبارسنجی شناسه/مدت VIP بدون تبدیل بی‌صدای float به int."""
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value.isdecimal():
            return None
    if not isinstance(value, (int, str)):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 else None


# ================= مدیریت اشتراک VIP =================

async def handle_vip_list(request: web.Request) -> web.Response:
    if not _require_admin(request):
        return _json_error(403, "دسترسی فقط برای ادمین تأییدشده")

    status = str(request.query.get("status", "all") or "all").strip().lower()
    query = str(request.query.get("q", "") or "").strip()
    try:
        page = int(request.query.get("page", "1"))
        page_size = int(request.query.get("limit", "10"))
    except (TypeError, ValueError, OverflowError):
        return _json_error(400, "پارامترهای صفحه‌بندی باید عدد صحیح باشند")
    if page < 1 or page > 2**31 - 1:
        return _json_error(400, "شماره صفحه خارج از محدوده مجاز است")
    if page_size < 1 or page_size > 50:
        return _json_error(400, "اندازه صفحه باید بین ۱ تا ۵۰ باشد")
    if len(query) > 32 or (query and not query.isdecimal()):
        return _json_error(400, "جست‌وجو باید شناسه عددی تلگرام باشد")
    try:
        result = vip_service.list_admin_memberships(
            status=status, query=query, page=page, page_size=page_size
        )
    except ValueError as exc:
        return _json_error(400, str(exc))
    except Exception:
        logger.exception("VipAdminListFailed")
        return _json_error(503, "فهرست VIP موقتاً در دسترس نیست")

    for item in result["items"]:
        name, username = auth._resolve_identity(item["telegram_id"])
        item["display_name"] = name
        item["username"] = username
    return web.json_response(result)


async def handle_vip_events(request: web.Request) -> web.Response:
    if not _require_admin(request):
        return _json_error(403, "دسترسی فقط برای ادمین تأییدشده")
    membership_id = _path_int(request, "membership_id")
    if membership_id is None:
        return _json_error(400, "شناسه عضویت معتبر نیست")
    try:
        membership = vip_service.get_membership(membership_id)
        if not membership:
            return _json_error(404, "دوره عضویت پیدا نشد")
        events = vip_service.list_membership_events(membership_id, limit=30)
    except ValueError as exc:
        return _json_error(400, str(exc))
    except Exception:
        logger.exception("VipHistoryLoadFailed")
        return _json_error(503, "تاریخچه VIP موقتاً در دسترس نیست")
    return web.json_response({"items": events, "membership_id": membership_id})


async def handle_vip_invite(request: web.Request) -> web.Response:
    if not _require_admin(request):
        return _json_error(403, "دسترسی فقط برای ادمین تأییدشده")
    telegram_id = _path_int(request, "telegram_id")
    if telegram_id is None:
        return _json_error(400, "شناسه کاربر معتبر نیست")
    membership = vip_service.get_active(telegram_id)
    if not membership:
        return _json_error(404, "عضویت فعال VIP پیدا نشد")
    result = await vip_group.issue_invite(
        request.app.get("telegram_bot"), membership, force=True
    )
    return web.json_response({
        "ok": result in {"sent", "already_member"},
        "invite_status": result,
        "membership_id": membership["id"],
    })


async def handle_vip_grant(request: web.Request) -> web.Response:
    body, err = await _read_json_object(request)
    if err is not None:
        return err
    session = _require_admin(request, body)
    if not session:
        return _json_error(403, "دسترسی فقط برای ادمین تأییدشده")

    telegram_id = _vip_positive_int(body.get("user_id"))
    days = _vip_positive_int(body.get("days"))
    if telegram_id is None or days is None or days > 36500:
        return _json_error(400, "user_id و days معتبر الزامی هستند (۱ تا ۳۶۵۰۰ روز)")
    note = str(body.get("note") or "").strip()[:500] or None
    try:
        item = vip_service.grant(
            telegram_id, days, granted_by=int(session["telegram_id"]),
            note=note, source="manual",
        )
    except ValueError as exc:
        message = str(exc)
        return _json_error(409 if "عضویت فعال" in message else 400, message)
    item["group_invite_status"] = await vip_group.issue_invite(
        request.app.get("telegram_bot"), item
    )
    return web.json_response(item, status=201)


async def handle_vip_extend(request: web.Request) -> web.Response:
    body, err = await _read_json_object(request)
    if err is not None:
        return err
    session = _require_admin(request, body)
    if not session:
        return _json_error(403, "دسترسی فقط برای ادمین تأییدشده")

    telegram_id = _path_int(request, "telegram_id")
    days = _vip_positive_int(body.get("days"))
    if telegram_id is None or days is None or days > 36500:
        return _json_error(400, "شناسه کاربر یا تعداد روز معتبر نیست")
    try:
        item = vip_service.extend(
            telegram_id, days, granted_by=int(session["telegram_id"])
        )
    except ValueError as exc:
        return _json_error(400, str(exc))
    item["group_invite_status"] = await vip_group.issue_invite(
        request.app.get("telegram_bot"), item
    )
    return web.json_response(item)


async def handle_vip_revoke(request: web.Request) -> web.Response:
    session = _require_admin(request)
    if not session:
        return _json_error(403, "دسترسی فقط برای ادمین تأییدشده")
    telegram_id = _path_int(request, "telegram_id")
    if telegram_id is None:
        return _json_error(400, "شناسه کاربر نامعتبر است")
    try:
        item = vip_service.revoke(
            telegram_id, granted_by=int(session["telegram_id"]),
            reason="manual revoke via web admin",
        )
    except ValueError as exc:
        return _json_error(400, str(exc))
    group_status = await vip_group.remove_membership(
        request.app.get("telegram_bot"), item
    )
    return web.json_response({
        "ok": True,
        "membership": item,
        "group_removal_status": group_status,
    })


# ================= مسیرهای فید سیگنال‌ها =================

async def handle_signals_get(request: web.Request) -> web.Response:
    blocked = _feature_gate_response("web.nav.signals")
    if blocked is not None:
        return blocked
    if not _request_rate_allowed("feed", _client_ip(request)):
        return _rate_limited_response()

    # ⚠️ فیکس امنیتی: قبلاً وقتی session معتبر نبود، به یه ادمین ساختگی
    # fallback می‌کرد (احتمالاً یه shortcut دیباگ که به‌اشتباه commit شده بود)
    # و کل پی‌وال VIP رو برای هر بازدیدکننده‌ی ناشناس دور می‌زد. viewer=None
    # دقیقاً همون چیزیه که signals.get_feed()/​_viewer_has_vip_access از قبل
    # برای مهمانِ بدون دسترسی طراحی شده بودن که باهاش کار کنن.
    viewer = _with_vip_flags(_resolve_user_session(request))

    try:
        limit = int(request.query.get("limit", 200))
        offset = int(request.query.get("offset", 0))
    except (ValueError, TypeError, OverflowError):
        return _json_error(400, "پارامترهای limit و offset باید عدد صحیح باشند")

    # LIMIT منفی در SQLite به معنی «بدون محدودیت» است؛ بنابراین ورودی
    # باید پیش از رسیدن به لایه‌ی دیتابیس اعتبارسنجی شود.
    if limit < 1:
        return _json_error(400, "پارامتر limit باید حداقل ۱ باشد")
    if offset < 0 or offset > _MAX_DB_INT:
        return _json_error(400, "پارامتر offset خارج از محدوده‌ی مجاز است")
    limit = min(limit, 200)

    try:
        feed_data = signals.get_feed(limit=limit, offset=offset, viewer=viewer)
    except Exception:
        # خطای دیتابیس نباید با فید خالی اشتباه گرفته شود؛ جزئیات خطا فقط در لاگ می‌ماند.
        logger.exception("SignalsFeedErr")
        return _json_error(503, "فید سیگنال‌ها موقتاً در دسترس نیست")

    if isinstance(feed_data, dict):
        raw_list = feed_data.get("items", [])
    elif isinstance(feed_data, list):
        raw_list = feed_data
    else:
        logger.error("SignalsFeedErr: unexpected feed result type=%s", type(feed_data).__name__)
        return _json_error(503, "ساختار پاسخ فید سیگنال‌ها نامعتبر است")

    if not isinstance(raw_list, list):
        logger.error("SignalsFeedErr: feed items is not a list")
        return _json_error(503, "ساختار پاسخ فید سیگنال‌ها نامعتبر است")

    # ⚠️ اضافه شدن هویت بیننده: وقتی فید خالی برمی‌گرده، تنها سؤال مهم اینه
    # که «خالیه چون دیتابیس خالیه، یا چون بیننده دسترسی نداره؟». بدون uid و
    # total این خط چیزی رو مشخص نمی‌کرد.
    support_url = app_settings.get_support_url()
    for item in raw_list:
        if isinstance(item, dict) and item.get("locked"):
            item["support_url"] = support_url

    logger.info(
        f"FeedDeliver: count={len(raw_list)} total={feed_data.get('total') if isinstance(feed_data, dict) else '?'} "
        f"uid={(viewer or {}).get('telegram_id', 'anon')} adm={(viewer or {}).get('is_admin', False)} "
        f"vip={(viewer or {}).get('is_vip', False)}"
    )
    return web.json_response(raw_list)


def _can_publish_from_web(session) -> bool:
    """S4: ثبت سیگنال و آپلود تصویر از وب‌اپ فقط برای ادمین و نقش‌های مجاز.

    همان قاعده‌ی اعتماد اعلان‌ها (announce.trust_reason): ادمین، VIP Helper، و نقش‌های
    auto-publish (Guardian/Alpha/OG). کاربر عادی (Rookie/Explorer) از وب نمی‌تواند سیگنال
    بگذارد؛ باید از ربات ثبت کند که مسیر تأیید دارد. هر خطای تشخیص ⇒ رد (fail-closed).
    """
    if not session or session.get("unverified"):  # هویت تأییدنشده هرگز حق ثبت ندارد
        return False
    try:
        if session.get("is_admin"):
            return True
        from signal_bot.services import access
        from signal_bot.db import users_repo
        uid = int(session["telegram_id"])
        return bool(access.can_review_signals(uid) or access.is_auto_publish_role(users_repo.get_role(uid)))
    except Exception as e:  # noqa: BLE001
        logger.warning(f"PublishGateErr: err={e}")
        return False


def _with_vip_flags(session: dict) -> dict:
    """فلگ دسترسی VIP فقط بر اساس عضویت فعال site.vip؛ هویت تأییدنشده مجوز نمی‌گیرد."""
    if not session:
        return None
    out = dict(session)
    out["is_vip"] = False
    out["vip_expires_at"] = None
    out["vip_days_remaining"] = None

    if not _require_verified(session):
        return out

    telegram_id = _to_id(session.get("telegram_id"))
    if telegram_id is None:
        return out

    try:
        membership = vip_service.get_active(telegram_id)
    except Exception as error:  # noqa: BLE001
        logger.warning("VipAccessLookupFailed: uid=%s error=%s", telegram_id, error)
        return out

    if membership:
        out["is_vip"] = True
        out["vip_expires_at"] = membership.get("expires_at")
        out["vip_days_remaining"] = membership.get("days_remaining")
    return out


def _with_publish_flag(session: dict) -> dict:
    """فلگ‌های نشست؛ VIP از عضویت واقعی و لینک پشتیبانی از تنظیمات مرکزی می‌آید."""
    from signal_bot.services.bot_identity import get_bot_username
    out = _with_vip_flags(session)
    out["can_publish"] = _can_publish_from_web(session)
    out["bot_username"] = get_bot_username()
    out["support_url"] = app_settings.get_support_url()
    return out


async def _read_json_object(request: web.Request):
    """بدنه‌ی JSON باید یک «شیء» باشد. (body, None) یا (None, پاسخ ۴۰۰).

    قبلاً هر هندلر جداگانه `await request.json()` می‌کرد و فقط بعضی نوع را می‌سنجیدند؛ بدنه‌ی `[]` یا `"s"`
    روی ایجاد/ویرایش سیگنال و ایجاد مقاله AttributeError و ۵۰۰ می‌داد.
    """
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return None, _json_error(400, "invalid json")
    if not isinstance(body, dict):
        return None, _json_error(400, "بدنه باید یک شیء JSON باشد")
    return body, None


async def handle_signals_create(request: web.Request) -> web.Response:
    body, err = await _read_json_object(request)
    if err is not None:
        return err

    session = _resolve_user_session(request, body)
    if not session:
        return _json_error(401, "اول باید با تلگرام وارد شده باشی")
    # 🚨 بدون این چک، یه هدر جعلی کافی بود تا سیگنال به اسم هر کاربری ثبت
    # بشه (owner_telegram_id از همون سشن پر می‌شه) — یعنی آلوده کردن آمار و
    # اعتبار کالرهای واقعی، و دور زدن سهمیه با عوض کردن آیدی.
    if not _require_verified(session):
        return _json_error(403, "برای ثبت سیگنال باید از داخل تلگرام وارد شده باشی")
    if not _can_publish_from_web(session):
        return _json_error(403, "ثبت سیگنال از وب‌اپ فقط برای ادمین و نقش‌های مجاز است؛ از ربات ثبت کن")

    quota = session.get("quota", {})
    if not session.get("is_admin") and quota.get("remaining_signals", 0) <= 0:
        return _json_error(403, f"سهمیه روزانه شما ({quota.get('daily_limit')} سیگنال) به پایان رسیده است")

    allowed_fields = (
        "owner_telegram_id", "caller_name", "channel", "coin", "direction", "tier",
        "note", "hashtag", "before_img", "buy_link", "contract_address", "dex_type",
        "created_at", "chain", "entry_price", "hold_period", "thesis", "risk_level"
    )
    payload = {k: v for k, v in body.items() if k in allowed_fields}

    if not session.get("is_admin") or "owner_telegram_id" not in payload:
        payload["owner_telegram_id"] = session["telegram_id"]
    if not session.get("is_admin") or not payload.get("caller_name"):  # عضو عادی نمی‌تواند خود را با نام دیگری نشان دهد
        payload["caller_name"] = session.get("display_name") or session.get("first_name") or session.get("username")

    try:
        payload = validation.validate_signal_payload(payload, is_admin=bool(session.get("is_admin")))
        if "risk_level" in body:
            validation.check_risk(body.get("risk_level"))
    except validation.SignalValidationError as e:
        return _json_error(400, str(e))

    try:
        sid = signals.create_signal(
            **payload, owner_username=session.get("username"), sync_to_bot=True
        )
    except TypeError as e:
        return _json_error(400, str(e))

    # 🚨 سینک دوطرفه: بدون این، سیگنالِ ثبت‌شده در وب‌اپ هیچ‌وقت وارد
    # دیتابیس ربات نمی‌شد و در بخش چت اصلاً دیده نمی‌شد. مقصر اصلی یکی از
    # دو علامتی بود که گزارش شد.
    from signal_bot.services import site_sync
    synced = await asyncio.to_thread(
        site_sync.push_signal_from_site,
        site_signal_id=sid,
        owner_telegram_id=payload["owner_telegram_id"],
        coin=payload.get("coin"),
        direction=payload.get("direction"),
        note=payload.get("note", ""),
        channel=payload.get("channel", "alt"),
        risk_level=body.get("risk_level") if body.get("risk_level") in validation.RISK_VALUES else "low",
        created_at=payload.get("created_at"),
        display_name=session.get("display_name"),
        username=session.get("username"),
    )
    logger.info(
        f"SigNew: sid={sid} coin={payload.get('coin')} img={bool(payload.get('before_img'))} "
        f"by={payload['owner_telegram_id']} botSync={'ok' if synced else 'FAIL'}"
    )

    # Job قیمت ورود به‌صورت اتمیک در signals.create_signal ثبت شده است؛
    # worker مستقل آن را بدون مسدودکردن پاسخ HTTP و با Retry اجرا می‌کند.
    return web.json_response({"id": sid, "bot_synced": synced})


async def handle_signals_edit(request: web.Request) -> web.Response:
    body, err = await _read_json_object(request)
    if err is not None:
        return err

    if not _require_admin(request, body):
        return _json_error(403, "دسترسی فقط برای ادمین")

    signal_id = _path_int(request, "id")
    if signal_id is None:
        return _json_error(400, "شناسه سیگنال نامعتبر است")

    # ⚠️ فیکس: قبلاً کل بدنه به edit_signal پاس داده می‌شد. هر کلید اضافه‌ای
    # (مثل id یا token که فرانت‌اند ممکنه بفرسته) باعث ValueError و پاسخ ۴۰۰
    # برای یه ویرایش کاملاً معتبر می‌شد. الان فقط فیلدهای مجاز رد می‌شن.
    clean = {k: v for k, v in body.items() if k in signals._EDITABLE_FIELDS}
    if not clean:
        return _json_error(400, "هیچ فیلد قابل‌ویرایشی ارسال نشده")
    try:
        clean = validation.validate_signal_payload(clean, is_admin=True, partial=True)
    except validation.SignalValidationError as e:
        return _json_error(400, str(e))

    try:
        ok = signals.edit_signal(signal_id, **clean)
        logger.info(f"SigEdit: sid={signal_id}")
    except (ValueError, json.JSONDecodeError) as e:
        return _json_error(400, str(e))

    bot_synced = True
    if ok:
        from signal_bot.services import site_sync
        mirrored = {
            key: clean[key]
            for key in ("coin", "direction", "note", "channel", "risk_level")
            if key in clean
        }
        if mirrored:
            bot_synced = await asyncio.to_thread(
                site_sync.push_signal_edits_from_site, signal_id, mirrored
            )

    # signals.edit_signal تغییر قرارداد را در همان تراکنش در صف پایدار ثبت می‌کند.
    return web.json_response({"ok": ok, "bot_synced": bot_synced}) if ok else _json_error(404, "signal not found")


async def handle_trader_dossier(request: web.Request) -> web.Response:
    trader_id = _path_int(request, "user_id")
    if trader_id is None:
        return _json_error(400, "شناسه تریدر نامعتبر است")

    logger.info(f"DossierReq: target_uid={trader_id}")
    viewer = _with_vip_flags(_resolve_user_session(request))
    dossier = traders.get_trader_dossier(trader_id, viewer=viewer)
    if not dossier:
        return _json_error(404, "پرونده تریدر یافت نشد")

    return web.json_response(dossier)


async def handle_signals_result(request: web.Request) -> web.Response:
    signal_id = _path_int(request, "id")
    if signal_id is None:
        return _json_error(400, "شناسه سیگنال نامعتبر است")
    body, err = await _read_json_object(request)
    if err is not None:
        return err

    if not _require_owner_or_admin(request, signal_id, body):
        return _json_error(403, "فقط صاحب سیگنال یا ادمین")

    try:
        result_text = body.get("result", "")
        status = body.get("outcome_status", "open")
        result_text = validation.validate_result(result_text, status)
        ok = signals.set_result(signal_id, result_text, status)
    except (ValueError, AttributeError) as e:
        return _json_error(400, str(e))

    # نتیجه هم باید به ربات برسه، وگرنه امتیاز/استریک/لیدربورد ربات از
    # وب‌اپ عقب می‌مونه و دو طرف واگرا می‌شن.
    bot_synced = False
    if ok:
        from signal_bot.services import site_sync
        bot_synced = await asyncio.to_thread(site_sync.push_result_from_site, signal_id, result_text, status)
    logger.info(
        f"SigResult: sid={signal_id} res={result_text} stat={status} "
        f"botSync={'ok' if bot_synced else 'skip'}"
    )

    # ⚠️ bot_synced قبلاً فقط تو لاگ سرور بود، نه تو پاسخ. اضافه کردنش به
    # پاسخ باعث می‌شه فرانت‌اند (و تست‌ها) بدون نیاز به خواندن لاگ سرور
    # بفهمن آیا سینک واقعاً انجام شده یا نه.
    return web.json_response({"ok": ok, "bot_synced": bot_synced}) if ok else _json_error(404, "signal not found")


async def handle_signals_delete(request: web.Request) -> web.Response:
    session = _require_admin(request)
    if not session:
        # ⚠️ لاگ تشخیصی: اگه حذف "کار نمی‌کنه" ولی هیچ خط SigDel ای تو لاگ
        # نیست، یعنی درخواست اصلاً به این نقطه نرسیده (مشکل سمت کلاینت —
        # مثلاً دیالوگ تأییدِ حذف نتونسته resolve بشه) نه اینکه سرور ردش کرده.
        # این خط اون دو حالت رو از هم جدا می‌کنه.
        logger.warning(f"SigDelDenied: path={request.path} hasAuthHeader={bool(request.headers.get('Authorization'))}")
        return _json_error(403, "دسترسی فقط برای ادمین")

    signal_id = _path_int(request, "id")
    if signal_id is None:
        return _json_error(400, "شناسه سیگنال نامعتبر است")
    # حذف محلی، Tombstone و رویداد همگام‌سازی در یک تراکنش ثبت می‌شوند.
    # اگر دیتابیس مقصد موقتاً در دسترس نباشد، worker رویداد را بعداً تحویل می‌دهد.
    try:
        ok = signals.delete_signal(signal_id)
    except Exception:
        logger.exception("SigDelSourceFailed: sid=%s by=%s", signal_id, session.get("telegram_id"))
        return _json_error(503, "ثبت حذف ناموفق بود؛ دوباره تلاش کنید")
    if not ok:
        return _json_error(404, "signal not found")

    from signal_bot.services import site_sync
    bot_del = await asyncio.to_thread(site_sync.delete_from_site, signal_id)
    logger.info(
        "SigDel: sid=%s ok=True botDel=%s by=%s",
        signal_id, "ok" if bot_del else "queued", session.get("telegram_id"),
    )
    if bot_del:
        return web.json_response({"ok": True, "bot_deleted": True})
    return web.json_response(
        {"ok": True, "bot_deleted": False, "sync_pending": True},
        status=202,
    )


async def handle_leaderboard(request: web.Request) -> web.Response:
    blocked = _feature_gate_response("web.nav.leaderboard")
    if blocked is not None:
        return blocked
    from signal_bot.db import signals_repo

    period = request.query.get("period", "week")
    # ⚠️ فیکس منطقه‌ی زمانی: created_at همه‌جا با datetime.utcnow() نوشته
    # می‌شه، ولی این خط از datetime.now() (ساعت محلی سرور) استفاده می‌کرد.
    # روی یه سرور با ساعت محلی ایران (+۳:۳۰) پنجره‌ی «هفته» سه‌ساعت‌ونیم
    # جابه‌جا می‌شد و سیگنال‌های مرزی از لیدربورد می‌افتادن بیرون.
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    since = (now_utc - timedelta(days=7)).isoformat() if period == "week" else "2000-01-01"

    signal_giver_rows = signals_repo.get_leaderboard_rows(since, limit=10)
    signal_givers = [
        {
            "user_id": r[0],
            "full_name": r[1],
            "username": r[2],
            "level": r[3],
            "points": r[4],
            "count": r[5],
            "wins": r[6],
        }
        for r in signal_giver_rows
    ]
    callers = ratings.get_top_callers(limit=10)
    # ⚠️ لاگ تشخیصی فشرده: اگه لیدربورد یه‌روز خالی یا عجیب دیده شد، این یه
    # خط کافیه بفهمی مشکل از «داده‌ای نیست» بوده یا «فیلتر since اشتباهه» —
    # بدون این، باید مستقیم رو دیتابیس کوئری می‌زدی.
    logger.info(f"LeaderboardDeliver: period={period} since={since} givers={len(signal_givers)} callers={len(callers)}")
    return web.json_response({
        "callers": callers,
        "signal_givers": signal_givers,
    })


# ================= مدیریت محتوای آکادمی =================

_ALLOWED_CONTENT_KEYS = {"articles", "strategies"}


async def handle_content_get(request: web.Request) -> web.Response:
    key = request.match_info["key"]
    if key not in _ALLOWED_CONTENT_KEYS:
        return _json_error(404, "کلید نامعتبر است")
    blocked = _feature_gate_response("web.nav.academy")
    if blocked is not None:
        return blocked

    # Authenticated admins may inspect drafts; public readers only receive published content.
    session = _require_admin(request)
    include_unpublished = bool(session and session.get("is_admin"))
    return web.json_response(
        content.list_items(key, include_unpublished=include_unpublished),
        headers={"Cache-Control": "private, no-store"},
    )


async def handle_content_post(request: web.Request) -> web.Response:
    key = request.match_info["key"]
    if key not in _ALLOWED_CONTENT_KEYS:
        return _json_error(404, "کلید نامعتبر است")

    body, err = await _read_json_object(request)
    if err is not None:
        return err

    session = _require_admin(request, body)

    if not session or not session.get("is_admin"):
        logger.warning(f"ART_PUB_REJECT: 403 Forbidden for key={key}")
        return _json_error(403, "دسترسی فقط برای ادمین")

    title = str(body.get("title", "")).strip()
    text = str(body.get("body", "") or body.get("desc", "")).strip()
    document = body.get("document") if "document" in body else None
    image = body.get("image") or body.get("header_image") or None

    if not title or (not text and document is None):
        return _json_error(400, "عنوان و متن مقاله الزامی است")

    status = body.get("status", "published")
    if status not in ("draft", "published"):
        return _json_error(400, "وضعیت محتوا نامعتبر است")

    # ⚠️ تیک «ارسال به همه‌ی کاربران بات»: فقط JSON true واقعی و فقط برای محتوای منتشرشده.
    want_announce = body.get("announce") is True and key == "articles"
    if want_announce and not session.get("is_super_admin"):
        return _json_error(403, "ارسال همگانی فقط برای مدیر ارشد مجاز است")
    if want_announce and status != "published":
        return _json_error(400, "پیش‌نویس قابل ارسال همگانی نیست")

    try:
        new_item = content.add_item(
            key, title, text, image, status=status,
            actor_id=session.get("telegram_id"), document=document,
            seo_description=body.get("seo_description"),
            image_alt=body.get("image_alt"),
            slug=body.get("slug"),
            author_name=body.get("author_name"),
            author_type=body.get("author_type"),
            sources=body.get("sources"),
            tags=body.get("tags"),
        )
    except content.ContentValidationError as exc:
        return _json_error(400, str(exc))
    logger.info(f"ContentAdd: key={key} id={new_item['id']} title='{title[:25]}' by={session.get('telegram_id')} "
                f"announce={want_announce}")

    result = {"ok": True, "item": new_item}
    if want_announce:
        from signal_bot.services import announce as announce_svc
        result["announce"] = announce_svc.announce_article(new_item["id"])
        new_item["announced"] = result["announce"]["status"] == "queued"
    return web.json_response(result)




async def handle_content_versions(request: web.Request) -> web.Response:
    """Immutable version history for an article/strategy; admin only."""
    key = request.match_info["key"]
    if key not in _ALLOWED_CONTENT_KEYS:
        return _json_error(404, "کلید نامعتبر است")
    session = _require_admin(request)
    if not session or not session.get("is_admin"):
        return _json_error(403, "دسترسی فقط برای ادمین")
    item_id = _path_int(request, "item_id")
    if item_id is None:
        return _json_error(400, "شناسه محتوا نامعتبر است")
    if not content.get_item(key, item_id):
        return _json_error(404, "محتوا یافت نشد")
    return web.json_response(
        {"items": content.list_versions(key, item_id)},
        headers={"Cache-Control": "private, no-store"},
    )


async def handle_content_patch(request: web.Request) -> web.Response:
    """Update an item with optimistic concurrency; every successful write creates a version."""
    key = request.match_info["key"]
    if key not in _ALLOWED_CONTENT_KEYS:
        return _json_error(404, "کلید نامعتبر است")
    body, err = await _read_json_object(request)
    if err is not None:
        return err
    session = _require_admin(request, body)
    if not session or not session.get("is_admin"):
        return _json_error(403, "دسترسی فقط برای ادمین")
    item_id = _path_int(request, "item_id")
    if item_id is None:
        return _json_error(400, "شناسه محتوا نامعتبر است")
    title = str(body.get("title", "")).strip()
    text = str(body.get("body", "") or body.get("desc", "")).strip()
    document = body.get("document") if "document" in body else None
    if not title or (not text and document is None):
        return _json_error(400, "عنوان و متن محتوا الزامی است")
    status = body.get("status")
    if status is not None and status not in ("draft", "published"):
        return _json_error(400, "وضعیت محتوا نامعتبر است")
    expected_version = body.get("expected_version")
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
        return _json_error(400, "نسخه مورد انتظار نامعتبر است")
    try:
        metadata_fields = {}
        if "seo_description" in body:
            metadata_fields["seo_description"] = body.get("seo_description")
        if "image_alt" in body:
            metadata_fields["image_alt"] = body.get("image_alt")
        if "slug" in body:
            metadata_fields["slug"] = body.get("slug")
        if "author_name" in body:
            metadata_fields["author_name"] = body.get("author_name")
        if "author_type" in body:
            metadata_fields["author_type"] = body.get("author_type")
        if "sources" in body:
            metadata_fields["sources"] = body.get("sources")
        if "tags" in body:
            metadata_fields["tags"] = body.get("tags")
        item = content.update_item(
            key, item_id, title, text, body.get("image"),
            actor_id=session.get("telegram_id"),
            expected_version=expected_version,
            status=status,
            document=document,
            **metadata_fields,
        )
    except content.ContentNotFound:
        return _json_error(404, "محتوا یافت نشد")
    except content.ContentVersionConflict as exc:
        return web.json_response({"error": str(exc), "conflict": True}, status=409)
    except content.ContentValidationError as exc:
        return _json_error(400, str(exc))
    logger.info(
        "ContentUpdate: key=%s id=%s version=%s by=%s status=%s",
        key, item_id, item["version"], session.get("telegram_id"), item["status"],
    )
    return web.json_response(
        {"ok": True, "item": item},
        headers={"Cache-Control": "private, no-store"},
    )


async def handle_content_publish(request: web.Request) -> web.Response:
    """Publish a draft without implicitly broadcasting it to bot users."""
    key = request.match_info["key"]
    if key not in _ALLOWED_CONTENT_KEYS:
        return _json_error(404, "کلید نامعتبر است")
    body, err = await _read_json_object(request)
    if err is not None:
        return err
    session = _require_admin(request, body)
    if not session or not session.get("is_admin"):
        return _json_error(403, "دسترسی فقط برای ادمین")
    item_id = _path_int(request, "item_id")
    expected_version = body.get("expected_version")
    if item_id is None:
        return _json_error(400, "شناسه محتوا نامعتبر است")
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
        return _json_error(400, "نسخه مورد انتظار نامعتبر است")
    try:
        item = content.publish_item(
            key, item_id, actor_id=session.get("telegram_id"),
            expected_version=expected_version,
        )
    except content.ContentNotFound:
        return _json_error(404, "محتوا یافت نشد")
    except content.ContentVersionConflict as exc:
        return web.json_response({"error": str(exc), "conflict": True}, status=409)
    except content.ContentValidationError as exc:
        return _json_error(400, str(exc))
    logger.info(
        "ContentPublish: key=%s id=%s version=%s by=%s",
        key, item_id, item["version"], session.get("telegram_id"),
    )
    return web.json_response({"ok": True, "item": item})


async def handle_article_announce_preview(request: web.Request) -> web.Response:
    """GET /site/content/announce-preview — تعداد دریافت‌کنندگان، برای تأییدیه (فقط مدیر ارشد)."""
    session = _require_admin(request)
    if not session or not session.get("is_super_admin"):
        return _json_error(403, "فقط مدیر ارشد")
    from signal_bot.services import announce as announce_svc
    return web.json_response(announce_svc.article_audience_preview())


async def handle_article_announce(request: web.Request) -> web.Response:
    """POST /site/content/articles/{id}/announce — ارسالِ یک مقاله‌ی منتشرشده (برای وقتی تیک را
    فراموش کرده یا ارسال آن لحظه خاموش بود). فقط مدیر ارشد؛ هر مقاله فقط یک‌بار."""
    session = _require_admin(request)
    if not session or not session.get("is_super_admin"):
        return _json_error(403, "فقط مدیر ارشد")
    item_id = _path_int(request, "id")
    if item_id is None:
        return _json_error(400, "شناسه نامعتبر است")
    from signal_bot.services import announce as announce_svc
    out = announce_svc.announce_article(item_id)
    if out["status"] == "not-found":
        return _json_error(404, "مقاله یافت نشد")
    logger.info(f"ArticleAnnounceReq: id={item_id} status={out['status']} by={session.get('telegram_id')}")
    return web.json_response(out)


async def handle_content_delete(request: web.Request) -> web.Response:
    key = request.match_info["key"]
    if key not in _ALLOWED_CONTENT_KEYS:
        return _json_error(404, "کلید نامعتبر است")

    if not _require_admin(request):
        return _json_error(403, "دسترسی فقط برای ادمین")

    target_id = _path_int(request, "item_id")
    if target_id is None:
        return _json_error(400, "شناسه آیتم نامعتبر است")

    if not content.delete_item(key, target_id):
        return _json_error(404, "آیتم یافت نشد")
    logger.info(f"ContentDel: key={key} id={target_id}")

    return web.json_response({"ok": True})


# ================= تشخیص و سلامت =================

async def handle_diag(request: web.Request) -> web.Response:
    """
    یه عکس فوری از وضعیت سیستم — فقط برای ادمین.

    چرا لازمه: تا حالا برای جواب دادن به سؤال ساده‌ی «چرا وب‌اپ منو ادمین
    نمی‌شناسه؟» باید لاگ‌ها رو دستی می‌خوندیم و حدس می‌زدیم. این اندپوینت
    همون سؤال رو با داده جواب می‌ده: سرور چه initData ای گرفته، آیدی رو از
    کجا خونده، این آیدی توی کدوم لیست ادمین هست، و فید چندتا ردیف داره.
    از داخل وب‌اپ با /site/diag و از داخل ربات با دستور /diag در دسترسه.
    """
    session = _require_admin(request)
    if not session:
        return _json_error(403, "دسترسی فقط برای ادمین")

    from signal_bot.config import settings
    from signal_bot.logger import log_stats
    from signal_bot.services import worker_monitor

    uid = session.get("telegram_id")
    try:
        feed = signals.get_feed(limit=1)
        feed_total = feed.get("total", 0) if isinstance(feed, dict) else 0
    except Exception as e:
        feed_total = f"err: {e}"

    return web.json_response({
        "viewer": {
            "telegram_id": uid,
            "is_admin": session.get("is_admin"),
            "is_super_admin": session.get("is_super_admin"),
            "verified": not session.get("unverified"),
            "role": session.get("role"),
            "in_env_admin_ids": uid in [int(x) for x in settings.ADMIN_IDS],
            "in_staff_table": auth._is_staff_admin(int(uid)) if uid else False,
        },
        "request": {
            "has_bearer": bool(_get_session_from_request(request)),
            "has_init_header": bool(request.headers.get("X-Telegram-Init-Data")),
            "init_header_len": len(request.headers.get("X-Telegram-Init-Data", "")),
            "has_uid_header": bool(request.headers.get("X-Telegram-User-Id")),
        },
        "server": {
            "admin_ids_count": len(settings.ADMIN_IDS),
            "bot_token_set": bool(settings.TOKEN),
            "site_db": os.path.abspath(getattr(__import__("signal_bot.site.db", fromlist=["DB_FILE"]), "DB_FILE")),
            "bot_db": os.path.abspath(settings.DB_FILE),
            "sessions": auth.count_sessions(),
            "feed_total": feed_total,
            "html_path": _resolve_html_path(),
            "static_dir_exists": os.path.exists(_STATIC_DIR),
            "log": log_stats(),
            "worker_health": worker_monitor.health_snapshot(),
        },
    })



async def _read_operations_component(name: str, callback):
    """Run an operational stats reader off-loop and fail closed without leaking internals."""
    try:
        value = await asyncio.to_thread(callback)
    except Exception:
        logger.exception("OperationsHealthReadFailed: component=%s", name)
        return None
    return value if isinstance(value, dict) else None


def _project_operations_metrics(value: dict | None, fields: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        return {"status": "error"}
    result = {"status": "ok"}
    for field in fields:
        result[field] = value.get(field)
    result["has_last_error"] = bool(value.get("last_error"))
    return result


async def handle_operations_health(request: web.Request) -> web.Response:
    """Read-only operations snapshot. It is intentionally restricted to verified superadmins."""
    session = _require_admin(request)
    if not session or session.get("is_super_admin") is not True:
        return _json_error(403, "دسترسی فقط برای سوپرادمین")

    from signal_bot.config import settings
    from signal_bot.logger import log_stats
    from signal_bot.services import (
        durable_sync, entry_price_queue, outbox, payment_ipn, worker_monitor,
    )

    database_paths = {
        "bot_db": settings.DB_FILE,
        "site_db": settings.SITE_DB_FILE,
        "notify_db": settings.NOTIFY_DB_FILE,
    }
    database_results = await asyncio.gather(*(
        asyncio.to_thread(_sqlite_read_check, path)
        for path in database_paths.values()
    ))
    databases = {
        name: ("ok" if healthy else "error")
        for name, healthy in zip(database_paths, database_results)
    }

    try:
        raw_workers = worker_monitor.health_snapshot()
        worker_snapshot = {
            "status": raw_workers.get("status", "unavailable"),
            "required_healthy": raw_workers.get("required_healthy", 0),
            "required_total": raw_workers.get("required_total", 0),
            "missing_workers": list(raw_workers.get("missing_workers") or []),
            "workers": [
                {
                    "name": worker.get("name"),
                    "required": bool(worker.get("required")),
                    "status": worker.get("status", "unavailable"),
                    "interval_sec": worker.get("interval_sec"),
                    "run_count": worker.get("run_count", 0),
                    "failure_count": worker.get("failure_count", 0),
                    "consecutive_failures": worker.get("consecutive_failures", 0),
                    "running": bool(worker.get("running")),
                    "last_success_age_sec": worker.get("last_success_age_sec"),
                    "last_started_age_sec": worker.get("last_started_age_sec"),
                    "duration_ms": worker.get("duration_ms"),
                    "has_last_error": bool(worker.get("last_error")),
                }
                for worker in raw_workers.get("workers", [])
            ],
        }
    except Exception:
        logger.exception("OperationsHealthReadFailed: component=workers")
        worker_snapshot = {
            "status": "unavailable",
            "required_healthy": 0,
            "required_total": 0,
            "missing_workers": [],
            "workers": [],
        }

    raw_outbox, raw_durable, raw_entry, raw_payment, raw_logs = await asyncio.gather(
        _read_operations_component("notification_outbox", outbox.stats),
        _read_operations_component("durable_sync", durable_sync.pending_health),
        _read_operations_component("entry_price", entry_price_queue.stats),
        _read_operations_component("payment_ipn", payment_ipn.stats),
        _read_operations_component("logs", log_stats),
    )
    queues = {
        "notification_outbox": _project_operations_metrics(
            raw_outbox,
            ("pending", "sending", "dead", "sent_24h", "blocked_users",
             "recovered_24h", "recovered_total", "retrying", "oldest_active_age_sec",
             "enabled", "dry_run"),
        ),
        "entry_price": _project_operations_metrics(
            raw_entry,
            ("pending", "processing", "done", "dead", "recovered_24h",
             "recovered_total", "oldest_active_age_sec"),
        ),
        "payment_ipn": _project_operations_metrics(
            raw_payment,
            ("events", "pending", "sending", "sent", "dead", "review",
             "oldest_active_age_sec"),
        ),
    }
    durable_ok = isinstance(raw_durable, dict) and all(
        isinstance(raw_durable.get(source), dict) for source in ("bot", "site")
    )
    durable = {"status": "ok" if durable_ok else "error"}
    for source in ("bot", "site"):
        raw_source = raw_durable.get(source) if durable_ok else None
        if not isinstance(raw_source, dict):
            durable[source] = {"status": "error"}
            continue
        durable[source] = {
            "status": "ok",
            "pending": raw_source.get("pending"),
            "processing": raw_source.get("processing"),
            "active": raw_source.get("active"),
            "retrying": raw_source.get("retrying"),
            "max_attempts": raw_source.get("max_attempts"),
            "oldest_active_age_sec": raw_source.get("oldest_active_age_sec"),
            "has_last_error": bool(raw_source.get("last_error")),
        }
    queues["durable_sync"] = durable

    logs = _project_operations_metrics(raw_logs, ("size_kb", "errors", "warnings"))
    components_ok = (
        all(value == "ok" for value in databases.values())
        and worker_snapshot["status"] == "ok"
        and all(value.get("status") == "ok" for value in queues.values())
        and logs.get("status") == "ok"
    )
    return web.json_response(
        {
            "status": "ok" if components_ok else "degraded",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "databases": databases,
            "workers": worker_snapshot,
            "queues": queues,
            "logs": logs,
            "backups": {
                "schedule_status": "not_configured",
                "pre_release_backup": True,
                "offsite_publish": "manual",
                "retention": "manual",
            },
        },
        headers={"Cache-Control": "no-store"},
    )


_CSP_POLICY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' https://telegram.org; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: blob: https:; "
    "connect-src 'self'; frame-ancestors 'self' https://*.telegram.org https://telegram.org; "
    "base-uri 'self'; form-action 'self'; object-src 'none'; report-uri /site/csp-report"
)
_CSP_REPORT_MAX = 8192


@web.middleware
async def _error_backstop_mw(request: web.Request, handler):
    """پشتیبان: هر استثنای پیش‌بینی‌نشده به یک JSON تمیز تبدیل می‌شود (نه متن «Server got itself in trouble»).

    ریشه‌ی باگ‌ها همچنان باید در نقطه‌ی ورود اصلاح شود (_to_id، اعتبارسنجی)؛ این فقط جلوی نشت و ناسازگاری
    فرانت‌اند را می‌گیرد. traceback کامل همیشه لاگ می‌شود، پس چیزی پنهان نمی‌ماند.
    OverflowError (عدد بیش از INTEGER) = ورودی بد کاربر ⇒ ۴۰۰ نه ۵۰۰.
    """
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except asyncio.CancelledError:
        raise
    except OverflowError:
        logger.warning(f"Backstop400: {request.method} {request.path} OverflowError")
        return _json_error(400, "مقدار عددی نامعتبر است")
    except Exception as e:  # noqa: BLE001
        logger.exception(f"Backstop500: {request.method} {request.path}: {type(e).__name__}: {e}")
        return _json_error(500, "خطای داخلی سرور")


@web.middleware
async def _security_headers_mw(request: web.Request, handler):
    """S10: هدرهای امنیتی پایه روی همه‌ی پاسخ‌ها؛ CSP فقط روی صفحه‌ی اصلی.

    CSP پیش‌فرض Report-Only است (گزارش به /site/csp-report). با CSP_ENFORCE=1 اجباری می‌شود.
    'unsafe-inline' لازم است چون هندلرهای onclick در HTML و الگوهای JS هنوز inline‌اند؛
    پس CSP جلوی بارگذاری اسکریپت خارجی، خروج داده با fetch به دامنه‌ی دیگر، و <base> را می‌گیرد.
    """
    try:
        resp = await handler(request)
    except web.HTTPException as ex:  # 404/405 از router به‌صورت استثنا می‌آیند
        _apply_security_headers(ex, request)
        raise
    _apply_security_headers(resp, request)
    return resp


def _apply_security_headers(resp, request) -> None:
    try:
        h = resp.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        h.setdefault("Referrer-Policy", "no-referrer")

        private_prefixes = ("/site/staff", "/site/settings", "/site/features", "/site/vip", "/site/operations")
        is_private = (
            request.path in {
                "/webapp-auth", "/site/auth", "/site/webapp-auth",
                "/site/session", "/site/diag",
            }
            or request.path.startswith(private_prefixes)
            or bool(request.headers.get("Authorization"))
            or bool(request.headers.get("X-Telegram-Init-Data"))
        )
        if is_private:
            h["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
            h["Pragma"] = "no-cache"

        if request.path == "/" and (resp.content_type or "") == "text/html":
            from signal_bot.config import settings
            name = ("Content-Security-Policy" if getattr(settings, "CSP_ENFORCE", False)
                    else "Content-Security-Policy-Report-Only")
            h.setdefault(name, _CSP_POLICY)
    except Exception:  # noqa: BLE001 — هدر نباید هیچ پاسخی را خراب کند
        pass


async def handle_csp_report(request: web.Request) -> web.Response:
    """گزارش‌گیر CSP: همیشه ۲۰۴ (برای جلوگیری از کاوش)؛ بدنه‌ی بزرگ ۴۱۳؛ لاگ کوتاه و محدود به نرخ."""
    ip = _client_ip(request)
    if not _client_log_allowed(ip, 1):
        return web.Response(status=204)
    buf = b""
    while len(buf) <= _CSP_REPORT_MAX:
        chunk = await request.content.read(_CSP_REPORT_MAX + 1 - len(buf))
        if not chunk:
            break
        buf += chunk
    if len(buf) > _CSP_REPORT_MAX:
        return web.Response(status=413)
    try:
        data = json.loads(buf) if buf else {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        return web.Response(status=204)
    rep = data.get("csp-report", data) if isinstance(data, dict) else {}
    if isinstance(rep, dict):
        logger.warning(
            f"CSPReport: directive={str(rep.get('violated-directive'))[:80]} "
            f"blocked={str(rep.get('blocked-uri'))[:120]} doc={str(rep.get('document-uri'))[:120]}"
        )
    return web.Response(status=204)


def _sqlite_read_check(database_path: str) -> bool:
    """Read-only readiness probe; never creates a missing database or exposes its path."""
    try:
        path = Path(database_path).expanduser().resolve()
        uri = path.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as conn:
            row = conn.execute("SELECT 1").fetchone()
        return row == (1,)
    except (OSError, ValueError, sqlite3.Error, TypeError, RuntimeError):
        return False


async def handle_healthz(_request: web.Request) -> web.Response:
    """Unauthenticated, minimal readiness endpoint for reverse proxies and monitoring."""
    from signal_bot.config import settings

    paths = {
        "bot_db": settings.DB_FILE,
        "site_db": settings.SITE_DB_FILE,
        "notify_db": settings.NOTIFY_DB_FILE,
    }
    results = await asyncio.gather(
        *(asyncio.to_thread(_sqlite_read_check, path) for path in paths.values())
    )
    checks = {
        name: ("ok" if healthy else "error")
        for name, healthy in zip(paths, results)
    }
    from signal_bot.services import worker_monitor
    worker_health = worker_monitor.health_snapshot()
    checks["workers"] = worker_health["status"]
    ready = all(results) and worker_health["status"] == "ok"
    return web.json_response(
        {"status": "ok" if ready else "unavailable", "checks": checks},
        status=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )


def register(app: web.Application):
    app.middlewares.append(_error_backstop_mw)
    app.middlewares.append(_security_headers_mw)
    seo.register(app)
    app.router.add_post("/site/csp-report", handle_csp_report)
    app.router.add_get("/healthz", handle_healthz)
    app.router.add_get("/", handle_index)
    # پیش از StaticResource عمومی ثبت می‌شود: Storage جدید و مسیر legacy هر دو سرو می‌شوند.
    app.router.add_get(
        "/static/uploads/{filename}", handle_local_upload, name="local_upload"
    )

    if os.path.exists(_STATIC_DIR):
        app.router.add_static("/static/", _STATIC_DIR, name="static")

    app.router.add_post("/site/client-log", handle_client_log)
    app.router.add_post("/site/upload", handle_image_upload)
    app.router.add_post("/webapp-auth", handle_webapp_auth)
    app.router.add_post("/site/auth", handle_webapp_auth)
    app.router.add_post("/site/webapp-auth", handle_webapp_auth)
    app.router.add_get("/site/session", handle_session)
    app.router.add_get("/site/diag", handle_diag)
    app.router.add_get("/site/operations/health", handle_operations_health)
    app.router.add_get("/site/traders/{user_id}", handle_trader_dossier)
    app.router.add_get("/site/staff", handle_staff_list)
    app.router.add_post("/site/staff", handle_staff_add)
    app.router.add_delete("/site/staff/{user_id}", handle_staff_delete)
    app.router.add_get("/site/settings", handle_settings_get)
    app.router.add_post("/site/settings", handle_settings_post)
    app.router.add_get("/site/features/public", handle_features_public)
    app.router.add_get("/site/features/history", handle_features_history)
    app.router.add_get("/site/features", handle_features_get)
    app.router.add_post("/site/features", handle_features_post)
    app.router.add_get("/site/vip", handle_vip_list)
    app.router.add_post("/site/vip", handle_vip_grant)
    app.router.add_get("/site/vip/{membership_id}/events", handle_vip_events)
    app.router.add_post("/site/vip/{telegram_id}/invite", handle_vip_invite)
    app.router.add_post("/site/vip/{telegram_id}/extend", handle_vip_extend)
    app.router.add_delete("/site/vip/{telegram_id}", handle_vip_revoke)
    app.router.add_get("/site/signals", handle_signals_get)
    app.router.add_post("/site/signals", handle_signals_create)
    app.router.add_patch("/site/signals/{id}", handle_signals_edit)
    app.router.add_post("/site/signals/{id}/result", handle_signals_result)
    app.router.add_delete("/site/signals/{id}", handle_signals_delete)
    app.router.add_get("/site/leaderboard", handle_leaderboard)
    # ⚠️ ترتیب مهم است: مسیرِ ثابت «announce-preview» باید *قبل* از الگوی {key} ثبت شود،
    # وگرنه aiohttp آن را به‌عنوان key=«announce-preview» به handle_content_get می‌دهد.
    app.router.add_get("/site/content/announce-preview", handle_article_announce_preview)
    app.router.add_post("/site/content/articles/{id}/announce", handle_article_announce)
    app.router.add_get("/site/content/{key}/{item_id}/versions", handle_content_versions)
    app.router.add_patch("/site/content/{key}/{item_id}", handle_content_patch)
    app.router.add_post("/site/content/{key}/{item_id}/publish", handle_content_publish)
    app.router.add_get("/site/content/{key}", handle_content_get)
    app.router.add_post("/site/content/{key}", handle_content_post)
    app.router.add_delete("/site/content/{key}/{item_id}", handle_content_delete)