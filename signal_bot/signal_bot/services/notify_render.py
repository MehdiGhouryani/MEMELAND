"""
قالب‌بندی اعلان‌ها — توابع خالص: فقط دیکشنری می‌گیرند و payload برمی‌گردانند.
هیچ ارتباط شبکه‌ای، دیتابیس، یا زمان ندارند، پس با ورودی‌های بدخواهانه کامل
تست‌پذیرند. همه‌ی متن آزاد از پاک‌سازی + escape + برش طول می‌گذرد.

قالب payload:
  {"text": str (≤4096), "caption": str|None (≤1024، فقط وقتی photo هست),
   "photo": "https://..."|None, "parse_mode": "HTML",
   "buttons": [[{"text":..., "url"|"web_app"|"callback_data"|"copy_text": ...}]]}
"""
import html
import re

from signal_bot.utils import esc

MAX_TEXT = 4096
MAX_CAPTION = 1024

_ADDR_RE = re.compile(r"^[A-Za-z0-9]{20,100}$")     # 0x…، base58 سولانا، …
# کاراکترهای کنترلی (جز \n \t) و bidi-override ها که می‌توانند متن را جعل/وارونه کنند.
# ⚠️ ZWNJ (U+200C) عمداً حذف نمی‌شود — در فارسی ضروری است.
_BAD_CHARS_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_TAG_RE = re.compile(r"<[^>]*>")

_RISK = {"low": ("🟢", "کم"), "medium": ("🟡", "متوسط"), "high": ("🔴", "زیاد")}


def clean_text(value) -> str:
    text = "" if value is None else str(value)
    return _BAD_CHARS_RE.sub("", text).strip()


def truncate(text: str, limit: int) -> str:
    """برش تمیز: ترجیحاً سر مرز کلمه، همیشه با طول نهایی ≤ limit."""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space >= int(limit * 0.6):
        cut = cut[:space]
    return cut.rstrip() + "…"


def plain_text(html_text: str) -> str:
    """نسخه‌ی متن ساده‌ی یک پیام HTML — برای fallback وقتی تلگرام HTML را رد کرد."""
    return html.unescape(_TAG_RE.sub("", html_text or ""))


def fmt_price(value):
    """قیمت میم‌کوین‌ها خیلی کوچک است: تا ۸ رقم اعشار با حذف صفرهای انتهایی."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num or num in (float("inf"), float("-inf")) or num < 0:
        return None
    if num == 0:
        return "$0"
    if num >= 1:
        return f"${num:.2f}"
    return "$" + f"{num:.8f}".rstrip("0").rstrip(".")


def _https_base(site_url) -> str:
    base = (site_url or "").strip().rstrip("/")
    return base if base.startswith("https://") else ""


def _open_button(site_url, param, label):
    base = _https_base(site_url)
    if not base:
        return None      # دکمه‌ی WebApp فقط با HTTPS معتبر است
    return {"text": label, "web_app": f"{base}/?open={param}"}


def _photo_url(image, site_url):
    """فقط URL واقعی http(s). data: و بقیه حذف می‌شوند؛ مسیر نسبی با SITE_URL کامل می‌شود."""
    img = clean_text(image)
    if not img:
        return None
    if img.startswith("https://"):
        return img
    if img.startswith("/") and not img.startswith("//"):
        base = _https_base(site_url)
        return base + img if base else None
    return None


def render_signal_message(sig: dict, site_url: str = "", for_channel: bool = False) -> dict:
    sid = sig.get("id")
    coin = truncate(clean_text(sig.get("coin")) or "سیگنال", 40)
    channel = truncate(clean_text(sig.get("channel")), 20)
    caller = truncate(clean_text(sig.get("caller_name")), 40)
    emoji, risk_label = _RISK.get(str(sig.get("risk_level") or "low").lower(), ("⚪", "نامشخص"))

    lines = ["🔔 <b>سیگنال جدید</b>", "━━━━━━━━━━━━━━━━━━"]
    head = f"🪙 <b>{esc(coin)}</b>"
    if channel:
        head += f"  ·  کانال: {esc(channel)}"
    head += f"  ·  ریسک: {emoji} {risk_label}"
    lines.append(head)
    if caller:
        lines.append(f"👤 کالر: {esc(caller)}")
    price = fmt_price(sig.get("entry_price"))
    if price:
        lines.append(f"💵 قیمت ورود: <code>{price}</code>")
    addr = clean_text(sig.get("contract_address"))
    if addr and not _ADDR_RE.match(addr):
        addr = ""                     # چیزی که شبیه آدرس نیست، هرگز در پیام نمی‌آید
    if addr:
        lines.append(f"📍 <code>{addr}</code>")
    text = "\n".join(lines)

    rows = []
    row1 = []
    btn = _open_button(site_url, f"signal_{sid}", "🌐 باز کردن در برنامه") if sid is not None else None
    if btn:
        row1.append(btn)
    if addr:
        row1.append({"text": "📋 کپی آدرس", "copy_text": addr})
    if row1:
        rows.append(row1)
    row2 = []
    caller_id = sig.get("caller_id")
    if isinstance(caller_id, int) and not isinstance(caller_id, bool) and caller and caller_id > 0:
        row2.append({"text": f"👤 دنبال‌کردن {truncate(caller, 18)}", "callback_data": f"notif_follow_{caller_id}"})
    row2.append({"text": "🔕 خاموش", "callback_data": "notif_off_signals"})
    rows.append(row2)

    if for_channel:
        # دکمه‌ی web_app در کانال/گروه مجاز نیست (فقط چت خصوصی)، و callback_data هم به
        # guard_callback (فقط دایرکت) می‌خورد و بی‌پاسخ می‌ماند ⇒ فقط url و copy_text.
        conv = []
        for r in rows:
            nr_ = []
            for b in r:
                if "web_app" in b:
                    nr_.append({"text": b["text"], "url": b["web_app"]})
                elif "callback_data" not in b:
                    nr_.append(b)
            if nr_:
                conv.append(nr_)
        rows = conv

    photo = _photo_url(sig.get("photo"), site_url)
    return {"text": text, "caption": truncate(text, MAX_CAPTION) if photo else None,
            "photo": photo, "parse_mode": "HTML", "buttons": rows}


def render_article_message(article: dict, site_url: str = "") -> dict:
    aid = article.get("id")
    title = truncate(clean_text(article.get("title")) or "بدون عنوان", 200)
    header = "📚 <b>مقاله‌ی جدید — Memeland Academy</b>\n━━━━━━━━━━━━━━━━━━\n"
    title_html = f"<b>{esc(title)}</b>\n\n"

    body = clean_text(article.get("body") or article.get("desc"))
    body = re.sub(r"\s+", " ", _TAG_RE.sub(" ", body)).strip()
    # بودجه‌ی خلاصه: کل پیام باید ≤ ۱۰۲۴ بماند (در حالت عکس‌دار کپشن است) — با حاشیه‌ی امن
    budget = max(0, MAX_CAPTION - 30 - len(header) - len(title_html) - len(title))
    snippet = truncate(body, min(300, budget)) if body else ""
    text = header + title_html + (esc(snippet) if snippet else "")
    text = text.rstrip()

    rows = []
    btn = _open_button(site_url, f"article_{aid}", "📖 خواندن مقاله") if aid is not None else None
    if btn:
        rows.append([btn])
    rows.append([{"text": "🔕 خاموش‌کردن اعلان مقاله‌ها", "callback_data": "notif_off_articles"}])

    photo = _photo_url(article.get("image") or article.get("header_image"), site_url)
    return {"text": text, "caption": text if photo else None,
            "photo": photo, "parse_mode": "HTML", "buttons": rows}
