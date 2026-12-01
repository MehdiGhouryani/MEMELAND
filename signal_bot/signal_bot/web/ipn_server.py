"""
سرور وب داخلی بات (aiohttp) — دو دسته مسیر: وب‌هوک IPN نوپیمنتس، و کل بک‌اند
سایت (site/routes.py: سرو کردن HTML + auth (شامل webapp-auth) + CRUD
سیگنال/امتیاز/محتوا).

⚠️ اسم فایل (ipn_server.py) میراث دورانیه که فقط IPN بود؛ عمداً rename نشده
که diff بزرگ نشه — فقط توابعش عمومی‌تر شدن (create_web_app/start_web_server).

فقط مسیر IPN شرطیه (اگه NOWPAYMENTS_IPN_SECRET خالی باشه، فقط IPN غیرفعاله).
بک‌اند سایت (شامل webapp-auth) همیشه فعاله — به هیچ سرویس بیرونی نیاز نداره،
چون SQLite محلیه.

⚠️ فیکس: قبلاً این فایل خودش هم یه هندلر جدا برای POST /webapp-auth ثبت
می‌کرد (_handle_webapp_auth) که چون زودتر از site_routes.register(app) ثبت
می‌شد، همیشه جواب می‌داد و هندلر کامل‌تر routes.py (که is_admin/quota/
display_name هم برمی‌گردونه) رو برای همون مسیر خاص کاملاً مرده می‌کرد. حذف
شد؛ routes.py از قبل همین مسیر رو (همراه با /site/auth و /site/webapp-auth)
به همون handle_webapp_auth کامل وصل می‌کنه.
"""
import sqlite3
import json
import logging

from aiohttp import web

from signal_bot.config import settings
from signal_bot.site import routes as site_routes
from signal_bot.services import payment_ipn
from signal_bot.services.ipn_signature import matched_variant
from signal_bot.logger import logger as ipn_logger

_IPN_MAX_BODY = 64 * 1024


async def _read_limited(request, limit):
    """بدنه را تا limit بایت می‌خواند؛ بیشتر ⇒ None (قبل از هر پردازش)."""
    buf = b""
    while len(buf) <= limit:
        chunk = await request.content.read(limit + 1 - len(buf))
        if not chunk:
            break
        buf += chunk
    return None if len(buf) > limit else buf
# وضعیت‌های میانی صریحاً «pending» هستند؛ فقط finished پرداخت را نهایی می‌کند.
STATUS_MAP = {
    "waiting": "pending",
    "confirming": "pending",
    "confirmed": "pending",
    "sending": "pending",
    "partially_paid": "pending",
    "finished": "paid",
    "failed": "failed",
    "expired": "failed",
    "refunded": "refunded",
}


def create_web_app(bot) -> web.Application:
    """ساخت اپلیکیشن aiohttp با ۲ دسته مسیر: IPN، و کل بک‌اند سایت
    (site/routes.py — سرو کردن HTML + auth + CRUD سیگنال). site همیشه ثبت
    می‌شه (دیگه به هیچ کلید Supabase نیاز نداره)؛ IPN فقط اگه سکرتش ست باشه."""

    async def handle_ipn(request: web.Request) -> web.Response:
        if request.content_length and request.content_length > _IPN_MAX_BODY:
            return web.Response(status=413, text="body too large")
        raw_body = await _read_limited(request, _IPN_MAX_BODY)
        if raw_body is None:
            return web.Response(status=413, text="body too large")
        signature = request.headers.get("x-nowpayments-sig", "")

        try:
            payload = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as e:
            logging.warning(f"IPN: بدنه‌ی نامعتبر JSON دریافت شد: {e}")
            return web.Response(status=400, text="invalid json")
        if not isinstance(payload, dict):
            return web.Response(status=400, text="JSON object required")

        try:
            variant = matched_variant(payload, signature, settings.NOWPAYMENTS_IPN_SECRET, raw_body)
        except (UnicodeError, RecursionError, ValueError, TypeError):
            variant = None  # بدنه‌ی خصمانه (surrogate، تودرتوی عمیق) ⇒ امضا نامعتبر، نه ۵۰۰
        if not variant:
            logging.warning("IPN: امضای نامعتبر — درخواست رد شد (شاید جعلی یا سکرت اشتباه)")
            return web.Response(status=401, text="invalid signature")

        ipn_logger.info(f"IPN signature accepted: variant={variant}")
        order_id = str(payload.get("order_id", "")).strip()
        raw_status = str(payload.get("payment_status", "")).strip().lower()
        if not order_id or not raw_status:
            return web.Response(status=400, text="missing order_id or payment_status")

        try:
            # ثبت رویداد، تغییر وضعیت پرداخت و ساخت اعلان‌های بعدی همگی
            # در یک تراکنش SQLite انجام می‌شوند. ارسال Telegram در Worker جداست.
            result = payment_ipn.record_ipn_event(payload)
        except (sqlite3.OperationalError, TimeoutError) as error:
            logging.error(
                f"IPN persistence temporarily failed for order={order_id}: {error}"
            )
            return web.Response(status=500, text="transient persistence error; retry")
        except Exception as error:
            # تا وقتی رویداد به شکل پایدار ثبت نشده، 500 می‌دهیم تا Provider retry کند.
            logging.exception(
                "IPN persistence failed for order=%s: %s", order_id, error
            )
            return web.Response(status=500, text="processing error; retry")

        outcome = result.get("outcome")
        if outcome in ("unmatched", "ambiguous_order", "payment_id_mismatch", "unknown_status"):
            ipn_logger.warning(
                f"IPN requires review: order={order_id} status={raw_status} outcome={outcome}"
            )
        return web.Response(status=200, text=f"OK: {outcome}")

    # ⚠️ پیش‌فرض aiohttp برای سایز بدنه‌ی درخواست ۱ مگابایته — تا قبل از فیچر
    # آپلود عکس قبل/بعد هیچ‌وقت مهم نبود (بقیه‌ی بدنه‌ها همه JSON کوچیکن). یه
    # عکس base64 (که ~۳۳٪ حجم بیشتر از باینری خامشه) به‌راحتی از ۱ مگابایت رد
    # می‌شه؛ با تست واقعی هم تأیید شد: بدون این خط، درخواست قبل از رسیدن به
    # چک ۶ مگابایتیِ خودمون تو routes.py، با خطای عمومی aiohttp رد می‌شد.
    app = web.Application(client_max_size=10 * 1024 * 1024)
    app["telegram_bot"] = bot
    if settings.NOWPAYMENTS_IPN_ENABLED and settings.NOWPAYMENTS_IPN_SECRET:
        app.router.add_post(settings.IPN_WEBHOOK_PATH, handle_ipn)
    # بک‌اند سایت (HTML + auth شامل webapp-auth + سیگنال‌ها) همیشه ثبت می‌شه —
    # از وقتی پیوت به SQLite انجام شد، دیگه به هیچ کلید Supabase نیازی نداره،
    # فقط site.db.init_db() لازمه که قبلش صدا زده شده باشه (main.py).
    site_routes.register(app)
    return app


async def start_web_server(bot):
    """
    از پیوت به SQLite به بعد، این سرور همیشه بالا میاد (بک‌اند سایت به هیچ
    سرویس بیرونی نیاز نداره) — فقط مسیر IPN شرطیه. فراخواننده (main.py)
    باید runner رو نگه داره تا موقع خاموش‌شدن ربات cleanup کنه.
    """
    ipn_on = bool(settings.NOWPAYMENTS_IPN_ENABLED and settings.NOWPAYMENTS_IPN_SECRET)
    if not ipn_on:
        logging.info("NOWPayments IPN در این فاز غیرفعال است؛ بک‌اند سایت و webapp-auth عادی فعال هستند.")

    app = create_web_app(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, settings.IPN_WEBHOOK_HOST, settings.IPN_WEBHOOK_PORT)
    await site.start()
    routes = ["/", settings.WEBAPP_AUTH_PATH, "/site/*"]
    if ipn_on:
        routes.append(settings.IPN_WEBHOOK_PATH)
    logging.info(f"سرور وب بات روی {settings.IPN_WEBHOOK_HOST}:{settings.IPN_WEBHOOK_PORT} استارت شد — مسیرها: {routes}")
    return runner
