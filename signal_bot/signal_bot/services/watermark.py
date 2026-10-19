"""
ماژول پردازش گرافیکی و اعمال واترمارک کپسولی شیشه‌ای به همراه لاگ‌های فشرده
"""
import io
import os
from PIL import Image, ImageDraw, ImageFont, ImageOps
from signal_bot.logger import logger
from signal_bot.site.kv import kv_get

# ⚠️ S1: سقف مساحت عکس. بررسی اندازه قبل از decode انجام می‌شود، پس عکس‌های بزرگ‌تر اصلاً باز نمی‌شوند.
MAX_IMAGE_PIXELS = 25_000_000
_PILL_MARGIN = 4              # px: حاشیه‌ی ناحیه‌ی کامپوزیت دور کپسول
_EXIF_ORIENTATION = 0x0112


class ImageRejected(ValueError):
    """عکس قابل قبول نیست: فایل تصویری معتبر نیست، خراب است، یا بیش از MAX_IMAGE_PIXELS است."""


def get_configured_watermark_text() -> str:
    text = kv_get("settings:watermark_text")
    if text and text.strip():
        return text.strip()
    return "@MemeLand_Hub"


def is_watermark_enabled() -> bool:
    val = kv_get("settings:watermark_enabled")
    if val is None:
        return True
    return str(val).lower() in ("1", "true", "yes")


def _load_font(font_size: int):
    """(font, persian_capable_used). منطق انتخاب فونت بدون تغییر از نسخه‌ی قبل منتقل شده است."""
    font = None
    # 🚨: قبلاً دو ".." داشت (services/ → signal_bot/signal_bot →
    # signal_bot/memeland_site) که هیچ‌وقت وجود نداره — پوشه‌ی memeland_site
    # کنار signal_bot/ هست، نه توش. باید سه‌تا ".." باشه، دقیقاً مثل الگویی
    # که routes.py و image_upload.py استفاده می‌کنن. تا وقتی این مسیر غلط
    # بود، فونت اختصاصی هیچ‌وقت پیدا نمی‌شد و بی‌صدا به فونت‌های لاتین
    # (DejaVu/Arial) سقوط می‌کرد — که فارسی رو اصلاً پشتیبانی نمی‌کنن، پس
    # متن فارسیِ واترمارک به‌جای حروف، جعبه‌های خالی (tofu) نمایش داده می‌شد.
    candidate_fonts = [
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "memeland_site",
                     "static", "fonts", "Vazirmatn-Bold.ttf"),
        # فونت‌های فارسی/عربیِ رایج روی سرورهای لینوکسی که بسته‌ی fonts-noto
        # نصب دارن — best-effort، اگه نصب نباشن بی‌ضرر رد می‌شن.
        "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
        "/usr/share/fonts/opentype/noto/NotoNaskhArabic-Bold.ttf",
        # فونت‌های لاتین — فقط برای متن انگلیسی درست نمایش داده می‌شن.
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "arialbd.ttf",
        "arial.ttf"
    ]
    persian_capable_used = False
    for i, fpath in enumerate(candidate_fonts):
        if os.path.exists(fpath):
            try:
                font = ImageFont.truetype(fpath, font_size)
                persian_capable_used = i <= 3  # سه کاندیدای اول فارسی/عربی پشتیبانی می‌کنن
                break
            except Exception:
                continue

    if not font:
        try:
            font = ImageFont.load_default()
        except Exception:
            pass
    return font, persian_capable_used


def _build_pill_overlay(width: int, height: int, watermark_text: str):
    """
    فقط ناحیه‌ی کوچک دور کپسول ساخته می‌شود، نه یک لایه‌ی هم‌اندازه‌ی کل عکس.
    ⚠️ قبلاً سه بافر RGBA هم‌اندازه‌ی عکس (پایه، لایه، ترکیب) هم‌زمان در رم بودند: اندازه‌گیری
    واقعی روی ۲۵ مگاپیکسل ≈ +۴۵۷MB. حالا فقط ناحیه‌ی کپسول ترکیب می‌شود و خروجی بایت‌به‌بایت
    همان قبل است (تست oracle در test_phase1.py).
    خروجی: (overlay RGBA کوچک, (x0, y0)) یا None اگر کپسول کاملاً بیرون عکس باشد.
    """
    font_size = max(16, int(width * 0.035))
    font, persian_capable_used = _load_font(font_size)

    # ⚠️ لاگ تشخیصی: اگه متن واترمارک غیر-ASCII باشه (فارسی/عربی) ولی هیچ
    # فونت فارسی‌ای پیدا نشد، همینجا واضح بگو — وگرنه تنها نشونه‌ی این باگ
    # جعبه‌های خالی روی خودِ عکسه، که هیچ‌جا لاگ نمی‌شه.
    if not persian_capable_used and any(ord(ch) > 127 for ch in watermark_text):
        logger.warning(
            f"WTM_NoPersianFont: text='{watermark_text}' — هیچ فونت فارسی/عربی پیدا "
            f"نشد؛ حروف احتمالاً به‌شکل جعبه‌ی خالی نمایش داده می‌شن. یه فایل .ttf فارسی "
            f"(مثل Vazirmatn-Bold.ttf) رو تو static/fonts/ بذار."
        )

    measure = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = measure.textbbox((0, 0), watermark_text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    pad_x = int(font_size * 0.6)
    pad_y = int(font_size * 0.35)
    pill_w = text_w + (pad_x * 2)
    pill_h = text_h + (pad_y * 2)

    margin_x = int(width * 0.025)
    margin_y = int(height * 0.025)
    pos_x = margin_x
    pos_y = height - pill_h - margin_y

    pill_box = [pos_x, pos_y, pos_x + pill_w, pos_y + pill_h]
    corner_radius = int(pill_h / 2)
    text_pos = (pos_x + pad_x, pos_y + pad_y - int(bbox[1]))

    x0 = max(0, pill_box[0] - _PILL_MARGIN)
    y0 = max(0, pill_box[1] - _PILL_MARGIN)
    x1 = min(width, pill_box[2] + _PILL_MARGIN + 1)
    y1 = min(height, pill_box[3] + _PILL_MARGIN + 1)
    if x1 <= x0 or y1 <= y0:
        return None

    overlay = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle(
        [pill_box[0] - x0, pill_box[1] - y0, pill_box[2] - x0, pill_box[3] - y0],
        radius=corner_radius,
        fill=(15, 23, 42, 160),
        outline=(255, 255, 255, 50),
        width=1
    )
    draw.text((text_pos[0] - x0, text_pos[1] - y0), watermark_text, font=font, fill=(255, 255, 255, 240))
    return overlay, (x0, y0)


def _apply_pill(base: Image.Image, overlay: Image.Image, origin) -> None:
    """ترکیب درجا فقط روی ناحیه‌ی کپسول (base از نوع RGB یا RGBA است)."""
    x0, y0 = origin
    region = base.crop((x0, y0, x0 + overlay.width, y0 + overlay.height))
    if region.mode != "RGBA":
        region = region.convert("RGBA")
    region = Image.alpha_composite(region, overlay)
    base.paste(region if base.mode == "RGBA" else region.convert(base.mode), (x0, y0))


def _prepare_base(probe: Image.Image) -> Image.Image:
    """decode واقعی؛ جهت EXIF اعمال می‌شود؛ خروجی فقط RGB یا RGBA است."""
    orientation = 1
    try:
        orientation = probe.getexif().get(_EXIF_ORIENTATION, 1)
    except Exception:
        pass
    if orientation in (2, 3, 4, 5, 6, 7, 8):
        probe = ImageOps.exif_transpose(probe)   # عکس گوشی بعد از re-encode نباید بچرخد
    if probe.mode in ("RGB", "RGBA"):
        probe.load()
        return probe
    return probe.convert("RGBA")


def apply_watermark(image_bytes: bytes, custom_text: str = None) -> bytes:
    """
    باز کردن امن، بررسی اندازه، واترمارک (اختیاری) و خروجی JPEG بازنویسی‌شده.

    ⚠️ S2: قبلاً هر خطا یا خاموش بودن واترمارک، بایت‌های خام را برمی‌گرداند و فایل
    غیرتصویر با پسوند .jpg ذخیره می‌شد. حالا ورودی غیرعکس یا بزرگ‌تر از MAX_IMAGE_PIXELS
    با ImageRejected رد می‌شود، و خروجی همیشه JPEG بازنویسی‌شده است، حتی وقتی واترمارک
    خاموش است. خطای خود واترمارک (مثلاً فونت) عکس را رد نمی‌کند؛ عکس بدون آن ذخیره می‌شود.
    """
    try:
        probe = Image.open(io.BytesIO(image_bytes))  # lazy: هنوز decode نشده
        width, height = probe.size
    except Image.DecompressionBombError as e:
        raise ImageRejected("اندازه‌ی عکس بیش از حد بزرگ است") from e
    except Exception as e:
        raise ImageRejected("فایل تصویر معتبر نیست") from e

    if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
        raise ImageRejected(
            f"عکس بیش از {MAX_IMAGE_PIXELS // 1_000_000} مگاپیکسل است؛ نسخه‌ی کوچک‌تری را آپلود کن"
        )

    try:
        base = _prepare_base(probe)
    except Exception as e:
        raise ImageRejected("فایل تصویر خراب است") from e
    finally:
        probe = None  # آزادسازی زودهنگام حافظه‌ی decode

    if is_watermark_enabled():
        try:
            text = custom_text or get_configured_watermark_text()
            built = _build_pill_overlay(base.width, base.height, text)
            if built:
                _apply_pill(base, *built)
            logger.info(f"WTM_OK: txt='{text}' sz={base.width}x{base.height}")
        except Exception as e:
            logger.warning(f"WTM_FAIL: err={e} — عکس بدون واترمارک ذخیره شد")

    result = base if base.mode == "RGB" else base.convert("RGB")
    output = io.BytesIO()
    result.save(output, format="JPEG", quality=90, optimize=True)
    return output.getvalue()
