"""
ابزارهای عمومی و کوچیک، مشترک بین چند ماژول.

⚠️ چرا esc() لازمه: همه‌جای ربات از parse_mode=HTML استفاده می‌شه. اگه متن آزاد
کاربر (اسم کوین، توضیحات سیگنال، نام کامل، دلیل پاداش و...) مستقیم و بدون
escape داخل تگ‌های HTML بذاریم، وجود کاراکترهای <, >, & (که کاملاً معمولیه —
مثلاً «قیمت < ۵۰۰۰۰» یا «A&B») باعث می‌شه تلگرام کل پیام رو با خطای
«can't parse entities» رد کنه. با تست شبیه‌سازی‌شده (نه فقط تئوری) این ریسک
تأیید شد. این تابع رو باید دور *هر* متن آزادِ کاربر که داخل پیام HTML میره بذاریم.
"""
import html
from datetime import datetime, timedelta, timezone


def esc(text) -> str:
    """Escape امن برای HTML؛ None/غیر-رشته رو هم بی‌خطر مدیریت می‌کنه."""
    if text is None:
        return ""
    return html.escape(str(text), quote=False)


# ══════════════════════════════════════════════════════════════════════════
#  زمان ایران
#  ⚠️ آفست ثابت +۰۳:۳۰ عمداً، نه zoneinfo("Asia/Tehran"): zoneinfo روی سرورهای
#  مینیمال (داکر ساده، ویندوز) بدون بسته‌ی tzdata خطا می‌دهد — دقیقاً همان
#  دسته‌ی باگ Pillow که در requirements.txt جا افتاده بود. ایران از ۱۴۰۱ ساعت
#  تابستانی ندارد، پس آفست ثابت درست است. اگر روزی تغییر کرد، فقط همین یک
#  مقدار (یا متغیر IRAN_UTC_OFFSET_MINUTES) عوض می‌شود.
# ══════════════════════════════════════════════════════════════════════════
import os as _os

def _iran_offset_minutes() -> int:
    try:
        return int(_os.environ.get("IRAN_UTC_OFFSET_MINUTES", "210"))
    except ValueError:
        return 210


def _as_utc(dt=None):
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:          # قرارداد پروژه: datetime ناآگاه = UTC
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_iran(dt=None):
    """datetime آگاه به وقت ایران. ورودی ناآگاه = UTC."""
    return _as_utc(dt).astimezone(timezone(timedelta(minutes=_iran_offset_minutes())))


def fmt_iran(dt=None, fmt="%Y-%m-%d %H:%M") -> str:
    return to_iran(dt).strftime(fmt)


def is_quiet_hours(dt=None, start_hour: int = 23, end_hour: int = 8) -> bool:
    """۲۳:۰۰ تا ۰۸:۰۰ به وقت ایران (بازه‌ی نیمه‌باز: ۰۸:۰۰ دیگر سکوت نیست)."""
    h = to_iran(dt).hour
    return h >= start_hour or h < end_hour
