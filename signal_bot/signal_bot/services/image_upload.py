"""
سرویس دانلود، اعمال خودکار واترمارک کپسولی و آپلود به Storage
"""
import asyncio
import os
import re
import tempfile
import uuid
import aiohttp
from telegram import Bot

from signal_bot.config import settings
from signal_bot.logger import logger
from signal_bot.services.watermark import apply_watermark, ImageRejected

_TIMEOUT = aiohttp.ClientTimeout(total=15)
BUCKET = "signal-images"

# فایل‌های آپلودشده بخشی از سورس وب‌اپ نیستند و در مسیر پایدار جدا نگه‌داری می‌شوند.
# مسیر پیش‌فرض signal_bot/uploads است؛ در Production مسیر مطلقی مثل
# /var/lib/memeland/uploads را در UPLOAD_STORAGE_DIR تنظیم کنید.
_UPLOAD_DIR = settings.UPLOAD_STORAGE_DIR

# ⚠️ S1: decode + واترمارک + encode سنگین‌اند. در ترد جدا اجرا می‌شوند تا حلقه‌ی رویداد
# (که بات و API هر دو روی آن‌اند) بلاک نشود، و فقط یکی هم‌زمان: آپلودهای همزمان رم را
# چند برابر نمی‌کنند.
_IMAGE_SLOT = asyncio.Semaphore(1)


async def _process_image(image_bytes: bytes) -> bytes:
    async with _IMAGE_SLOT:
        # Cancelling to_thread() does not stop its underlying worker thread.
        # Shield the work and retain the semaphore until the real thread exits,
        # otherwise repeated client disconnects can exceed the memory/CPU limit.
        worker = asyncio.create_task(asyncio.to_thread(apply_watermark, image_bytes))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            try:
                await worker
            except Exception as error:  # preserve cancellation, but observe worker failure
                logger.warning("ImageWorkerAfterCancel: %s", error)
            raise


def _enabled() -> bool:
    return bool(getattr(settings, "SITE_SUPABASE_URL", "") and getattr(settings, "SITE_SUPABASE_SERVICE_KEY", ""))


def _save_local(image_bytes: bytes, filename: str) -> str:
    """
    🚨 فال‌بک محلی — چرا لازم شد:
    پروژه از Supabase به SQLite محلی مهاجرت کرده و SITE_SUPABASE_URL/
    SERVICE_KEY تقریباً قطعاً دیگه ست نیستن. تا اینجا فقط مسیر آپلود *وب‌اپ*
    (routes.py::handle_image_upload) یه fallback محلی مخصوص خودش داشت.
    upload_telegram_photo — که برای عکسِ سیگنال‌های *تأییدشده‌ی ربات* صدا
    زده می‌شه (هم تو تأیید دستی ادمین، هم انتشار خودکار رول‌های بالا) — هیچ
    fallback ی نداشت و فقط None برمی‌گردوند. اثر عملی: تقریباً هر سیگنالی که
    از ربات با عکس تأیید می‌شد، روی سایت بدون عکس می‌موند — کاملاً بی‌صدا،
    بدون یک خط خطا تو لاگ.
    الان این fallback یه‌بار، در سطح _upload_bytes (نقطه‌ی مشترک هر دو
    مسیر) پیاده شده، پس هم upload_telegram_photo هم upload_web_image
    خودکار ازش استفاده می‌کنن — به‌جای اینکه هر Caller مجبور باشه خودش
    یادش بمونه fallback بسازه (دقیقاً همون الگوی باگی که routes.py قبلاً
    داشت و اینجا نداشت).
    """
    if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\.jpg", filename):
        raise ValueError("نام فایل آپلود معتبر نیست")

    os.makedirs(_UPLOAD_DIR, mode=0o750, exist_ok=True)
    file_path = os.path.join(_UPLOAD_DIR, filename)
    fd, temp_path = tempfile.mkstemp(prefix=".upload-", dir=_UPLOAD_DIR)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(image_bytes)
            output.flush()
            os.fsync(output.fileno())
        # hard-link اتمیک از overwrite شدن فایل موجود جلوگیری می‌کند.
        os.link(temp_path, file_path)
    finally:
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass
    return f"/static/uploads/{filename}"


async def _upload_bytes(image_bytes: bytes, filename: str, content_type: str = "image/jpeg") -> str | None:
    if not _enabled():
        try:
            public_url = _save_local(image_bytes, filename)
            logger.info(f"UploadOK(local): {filename}")
            return public_url
        except Exception as e:
            logger.error(f"UploadLocalErr: file={filename} err={e}")
            return None
    url = f"{settings.SITE_SUPABASE_URL.rstrip('/')}/storage/v1/object/{BUCKET}/{filename}"
    headers = {
        "apikey": settings.SITE_SUPABASE_SERVICE_KEY,
        "Authorization": f"Bearer {settings.SITE_SUPABASE_SERVICE_KEY}",
        "Content-Type": content_type,
        "x-upsert": "true",
    }
    try:
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
            async with session.post(url, data=image_bytes, headers=headers) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    logger.warning(f"UploadFail: code={resp.status} msg={body[:80]}")
                    return None
        public_url = f"{settings.SITE_SUPABASE_URL.rstrip('/')}/storage/v1/object/public/{BUCKET}/{filename}"
        logger.info(f"UploadOK: {filename}")
        return public_url
    except Exception as e:
        logger.warning(f"UploadErr: {e}")
        return None


async def upload_telegram_photo(bot: Bot, file_id: str, signal_id: int) -> str | None:
    """
    دانلود عکس از تلگرام، اعمال واترمارک کپسولی، و آپلود نهایی.
    (⚠️ دیگه بی‌قید-و-شرط با _enabled() برنمی‌گرده — نگاه کن به توضیح
    _save_local بالا.)
    """
    try:
        tg_file = await bot.get_file(file_id)
        raw_bytes = bytes(await tg_file.download_as_bytearray())
        logger.info(f"TGPhotoDl: sig#{signal_id} sz={len(raw_bytes)}")
    except Exception as e:
        logger.warning(f"TGPhotoDlErr: sig#{signal_id} err={e}")
        return None

    # تزریق واترمارک قبل از ذخیره‌سازی و ارسال به سایت (S1/S2: عکس نامعتبر رد می‌شود)
    try:
        processed_bytes = await _process_image(raw_bytes)
    except ImageRejected as e:
        logger.warning(f"TGPhotoRejected: sig#{signal_id} err={e}")
        return None

    filename = f"signal-{signal_id}-{uuid.uuid4().hex[:8]}.jpg"
    return await _upload_bytes(processed_bytes, filename)


async def upload_web_image(image_bytes: bytes, filename: str, content_type: str = "image/jpeg") -> str | None:
    """
    اعمال واترمارک و آپلود مستقیم تصویر ارسالی از مینی‌اپ وب.
    اگر تصویر معتبر نباشد یا بزرگ‌تر از سقف باشد، ImageRejected بالا می‌آید.
    """
    processed_bytes = await _process_image(image_bytes)
    return await _upload_bytes(processed_bytes, filename, content_type)