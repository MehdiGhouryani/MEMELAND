"""
S3 — اعتبارسنجی سمت سرور برای ثبت و ویرایش سیگنال.

قبلاً سرور تقریباً هیچ‌چیز را نمی‌سنجید: هر عضو می‌توانست کوین ۴۰۰KB، لینک javascript:،
یا entry_price و created_at دلخواه (پشت‌تاریخ) بفرستد. این ماژول قواعد را یک‌جا نگه می‌دارد.
فقط کد موجود را می‌خواند؛ هیچ منبع بیرونی‌ای فراخوانی نمی‌شود.
"""
import math
import re
from datetime import datetime, timedelta, timezone

from signal_bot.config import settings


class SignalValidationError(ValueError):
    pass


FA = {
    "coin": "نماد", "caller_name": "نام ثبت‌کننده", "note": "توضیح", "thesis": "تحلیل",
    "hashtag": "هشتگ", "hold_period": "بازه‌ی نگهداری", "dex_type": "نوع صرافی", "chain": "شبکه",
    "direction": "جهت", "tier": "سطح", "channel": "کانال", "contract_address": "آدرس قرارداد",
    "buy_link": "لینک خرید", "before_img": "تصویر", "risk_level": "سطح ریسک",
    "entry_price": "قیمت ورود", "created_at": "زمان ثبت", "owner_telegram_id": "شناسه‌ی مالک",
}
MAX_LEN = {"coin": 50, "caller_name": 60, "note": 2000, "thesis": 2000, "hashtag": 50,
           "hold_period": 50, "dex_type": 30}
CHANNEL_VALUES = {k for k, _ in settings.CHANNELS}
RISK_VALUES = {k for k, _ in settings.RISK_LEVELS}
TIER_VALUES = {"free", "vip"}
OUTCOME_VALUES = {"win", "loss", "open"}
RESULT_MAX_LEN = 60

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DIRECTION = re.compile(r"^[A-Za-z]{1,16}$")
_CHAIN = re.compile(r"^[a-z0-9_-]{1,20}$")
_ADDRESS = re.compile(r"^(0x[0-9A-Fa-f]{40}|[A-Za-z0-9]{20,100})$")
_URL = re.compile(r"^https?://\S{1,500}$")
_IMG = re.compile(r"^(https://\S{1,500}|/static/uploads/[A-Za-z0-9_.\-]{1,120})$")
_LOCAL_IMG = re.compile(r"^/static/uploads/[A-Za-z0-9_.\-]{1,120}$")


def _own_storage_prefix() -> str:
    """اگر ذخیره‌ساز Supabase پیکربندی شده، آپلود URL کامل همان میزبان برمی‌گرداند؛ فقط همان معتبر است."""
    base = (getattr(settings, "SITE_SUPABASE_URL", "") or "").strip().rstrip("/")
    return (base + "/storage/v1/object/public/") if base.startswith("https://") else ""


def _fail(field, msg):
    raise SignalValidationError(f"{FA.get(field, field)}: {msg}")


def _text(field, v, maxlen):
    if not isinstance(v, str):
        _fail(field, "باید متن باشد")
    v = v.strip()
    if len(v) > maxlen:
        _fail(field, f"بیش از {maxlen} نویسه است")
    if _CTRL.search(v):
        _fail(field, "کاراکتر کنترلی دارد")
    return v


def _in(v, allowed) -> bool:
    """عضویت امن: مقدار لیست/دیکشنری (unhashable) استثنا نمی‌دهد، فقط «نامعتبر» است."""
    return isinstance(v, str) and v in allowed


def check_risk(v):
    if not _in(v, RISK_VALUES):
        _fail("risk_level", "یکی از مقادیر مجاز نیست")
    return v


def _check_field(name, v, is_admin):
    if name in MAX_LEN:
        return v if v is None else _text(name, v, MAX_LEN[name])
    if name == "chain":
        if v in (None, ""):
            return v
        if not isinstance(v, str) or not _CHAIN.match(v.strip().lower()):
            _fail(name, "فقط حروف کوچک انگلیسی، عدد و - یا _ (حداکثر ۲۰)")
        return v.strip().lower()
    if name == "direction":
        if v in (None, ""):
            return v
        if not isinstance(v, str) or not _DIRECTION.match(v.strip()):
            _fail(name, "فقط حروف انگلیسی تا ۱۶ نویسه")
        return v.strip()
    if name == "channel":
        if not _in(v, CHANNEL_VALUES):
            _fail(name, "کانال نامعتبر است")
        return v
    if name == "tier":
        if not _in(v, TIER_VALUES):
            _fail(name, "سطح نامعتبر است")
        if v == "vip" and not is_admin:
            _fail(name, "فقط ادمین می‌تواند سیگنال VIP بگذارد")
        return v
    if name == "risk_level":
        return check_risk(v)
    if name == "owner_telegram_id":
        if isinstance(v, bool) or not isinstance(v, int) or not (0 < v < 2 ** 53):
            _fail(name, "باید عدد صحیح مثبت باشد")
        return v
    if name == "contract_address":
        if v in (None, ""):
            return v
        if not isinstance(v, str) or not _ADDRESS.match(v.strip()):
            _fail(name, "آدرس قرارداد معتبر نیست (EVM یا الفبای عددی ۲۰ تا ۱۰۰ نویسه)")
        return v.strip()
    if name == "buy_link":
        if v in (None, ""):
            return v
        if not isinstance(v, str) or not _URL.match(v.strip()) or _CTRL.search(v):
            _fail(name, "فقط لینک http(s) بدون فاصله")
        return v.strip()
    if name == "before_img":
        if v in (None, ""):
            return v
        if not isinstance(v, str):
            _fail(name, "فقط نشانی https یا تصویر آپلودشده")
        v = v.strip()
        if _LOCAL_IMG.match(v):
            return v
        own = _own_storage_prefix()
        if own and v.startswith(own) and _IMG.match(v):
            return v
        if is_admin and _IMG.match(v):  # ادمین (ایمپورت دسته‌ای) می‌تواند نشانی https بدهد؛ بقیه فقط تصویر آپلودشده‌ی خود وب‌اپ
            return v
        _fail(name, "فقط تصویر آپلودشده از خود وب‌اپ" if not is_admin else "فقط نشانی https یا تصویر آپلودشده")
    if name == "entry_price":
        if v in (None, ""):
            return v
        try:
            f = float(v)
        except (TypeError, ValueError):
            _fail(name, "عدد نیست")
        if not math.isfinite(f) or f <= 0:
            _fail(name, "باید عدد مثبت باشد")
        return f
    if name == "created_at":
        if v in (None, ""):
            return v
        try:
            ts = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            _fail(name, "قالب تاریخ نامعتبر است")
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts > datetime.now(timezone.utc) + timedelta(days=1):
            _fail(name, "تاریخ آینده مجاز نیست")
        return v
    return v


PRIVILEGED_CREATE = ("entry_price", "created_at")


def validate_signal_payload(payload: dict, is_admin: bool, partial: bool = False) -> dict:
    """
    create (partial=False): coin الزامی؛ فیلدهای ادمین‌محور برای غیرادمین کنار گذاشته می‌شوند
    (سرور قیمت ورود را خودش می‌گیرد)، نه این‌که خطا بدهند.
    edit (partial=True): فقط فیلدهای ارسالی سنجیده می‌شوند.
    """
    out = dict(payload)
    if not partial:
        coin = out.get("coin")
        if not isinstance(coin, str) or not coin.strip():
            _fail("coin", "الزامی است")
        if not is_admin:
            for k in PRIVILEGED_CREATE:
                out.pop(k, None)
    elif "coin" in out and (not isinstance(out["coin"], str) or not out["coin"].strip()):
        _fail("coin", "نمی‌تواند خالی باشد")
    for k in list(out.keys()):
        if k in FA or k == "entry_price":
            out[k] = _check_field(k, out[k], is_admin)
    if "outcome_status" in out and not _in(out["outcome_status"], OUTCOME_VALUES):
        _fail("outcome_status", "نامعتبر است")
    return out


def validate_result(result, outcome_status):
    """متن نتیجه اختیاری است (باز کردن دوباره‌ی سیگنال یا «برد» بدون درصد از قبل مجاز بود)؛ فقط نوع، طول و کاراکتر کنترلی سنجیده می‌شود."""
    if result is None:
        result = ""
    if not isinstance(result, str):
        raise SignalValidationError("نتیجه باید متن باشد")
    if len(result.strip()) > RESULT_MAX_LEN or _CTRL.search(result):
        raise SignalValidationError(f"نتیجه بیش از {RESULT_MAX_LEN} نویسه یا کاراکتر کنترلی دارد")
    if not _in(outcome_status, OUTCOME_VALUES):
        raise SignalValidationError("وضعیت نتیجه نامعتبر است")
    return result.strip()
