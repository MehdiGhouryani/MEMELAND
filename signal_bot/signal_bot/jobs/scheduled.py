"""جاب‌های زمان‌بندی‌شده (JobQueue)."""
from datetime import datetime, timedelta

from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from signal_bot.config.settings import CHANNEL_ID
from signal_bot.db import signals_repo
from signal_bot.formatters.texts import leaderboard_text
from signal_bot.logger import logger
from signal_bot.services.notify import safe_send_message
from signal_bot.services.price_feed import get_current_prices
from signal_bot.site import signals as site_signals


async def daily_leaderboard_post(context: ContextTypes.DEFAULT_TYPE):
    """هر شب ساعت ۲۲ لیدربورد توی کانال پست میشه"""
    if not CHANNEL_ID:
        return
    text = leaderboard_text("week")
    await safe_send_message(context.bot, chat_id=CHANNEL_ID, text=text, parse_mode=ParseMode.HTML)


async def update_signal_prices(context: ContextTypes.DEFAULT_TYPE):
    """هر ۴۵ ثانیه: دو کار با هم انجام می‌شه، از یه فراخوانی مشترک قیمت —

    ۱) آلارم رسیدن به ورود (منطق قدیمی check_entry_alerts، بدون تغییر رفتار):
       سیگنال‌های باز با chain+contract_address+entry_price که هنوز آلارم
       نخوردن (entry_alert_sent=0)، وقتی قیمت به ورود برسه یه‌بار تو
       CHANNEL_ID آلارم می‌گیرن.
       direction='long' یعنی ورود = خرید افت‌قیمت → آلارم وقتی قیمت <= entry.
       direction='short' برعکس → آلارم وقتی قیمت >= entry.

    ۲) ردیابی قیمت لحظه‌ای برای نمایش در UI (فیچر جدید — PRICE_TRACKING_DESIGN.md،
       تصمیم «ترکیبی»): current_price/price_updated_at هر سیگنال باز با
       chain+contract_address، تا ۷ روز بعد از ثبت *یا* تا بسته‌شدن نتیجه
       (win/loss) — هرکدام زودتر برسه — به‌روز می‌مونه. بعد از اون، فریز
       می‌مونه (site/signals.py::_is_price_tracking_active تصمیم می‌گیره،
       نه این جاب).

    ⚠️ چرا این دو تا یکی شدن: هر دو دقیقاً همون GeckoTerminal/DexScreener و
    همون batch call رو لازم دارن. جدا نگه داشتنشون یعنی دوبار همون آدرس‌ها
    رو می‌پرسیدیم — این‌جا یه لیست یکتا از (chain, address) ساخته می‌شه و
    فقط یک‌بار get_current_prices صدا زده می‌شه.

    خطای هر API/عدم تنظیم CHANNEL_ID فقط لاگ می‌شه، جاب کرش نمی‌کنه — بخش
    ردیابی قیمت (۲) حتی بدون CHANNEL_ID هم اجرا می‌شه، چون به آلارم چت
    وابسته نیست.
    """
    alert_eligible = site_signals.get_alert_eligible_signals()
    tracked = site_signals.get_price_tracking_eligible_signals()
    if not alert_eligible and not tracked:
        return

    # لیست یکتا از (chain, address) — جلوگیری از پرسیدن تکراری همون آدرس
    # وقتی یه سیگنال هم‌زمان تو هر دو دسته باشه.
    combined = {}
    for s in list(alert_eligible) + list(tracked):
        key = (s["chain"], s["contract_address"].lower())
        combined.setdefault(key, {"chain": s["chain"], "contract_address": s["contract_address"]})
    prices = await get_current_prices(list(combined.values()))

    # ── ۱) ذخیره‌ی قیمت لحظه‌ای برای نمایش UI ──
    updated_count = 0
    for sig in tracked:
        price = prices.get((sig["chain"], sig["contract_address"].lower()))
        if price is not None:
            site_signals.update_signal_price(sig["id"], price)
            updated_count += 1
    if tracked:
        logger.info(f"PriceTrackUpdate: eligible={len(tracked)} updated={updated_count}")

    # ── ۲) آلارم رسیدن به ورود ──
    if not CHANNEL_ID or not alert_eligible:
        return
    for sig in alert_eligible:
        price = prices.get((sig["chain"], sig["contract_address"].lower()))
        if price is None:
            continue
        # ⚠️ سخت‌سازی دفاعی: entry_price تو ستون REAL ذخیره می‌شه، ولی اگه
        # یه‌جا (ویرایش دستی دیتابیس، یا یه فیلد ورودی آینده) رشته‌ی غیرعددی
        # یا خالی توش بیفته، مقایسه‌ی float <= str بدون try/except کل حلقه
        # رو برای *همه‌ی* سیگنال‌های این دور اجرا می‌ترکونه (چون هیچ
        # try/except دور این تابع نیست) — یعنی یه ردیف داده‌ی بد، آلارم
        # قیمت رو برای همه خاموش می‌کرد، هر ۴۵ ثانیه، تا کسی متوجه بشه.
        try:
            entry = float(sig["entry_price"])
        except (TypeError, ValueError):
            logger.warning("update_signal_prices: entry_price نامعتبر sid=%s val=%r",
                           sig["id"], sig["entry_price"])
            continue
        # direction نبود/چیز دیگه‌ای بود -> پیش‌فرض 'long' (رایج‌ترین حالت تو این پروژه).
        hit = price >= entry if sig["direction"] == "short" else price <= entry
        if not hit:
            continue
        pct = ((price - entry) / entry * 100) if entry else 0.0
        pct_sign = "+" if pct >= 0 else ""
        pct_emoji = "🟢" if pct >= 0 else "🔴"
        text = (f"🔔 <b>{sig['coin'] or 'سیگنال'}</b> به قیمت ورود رسید!\n"
                f"قیمت لحظه‌ای: <code>{price}</code> — ورود: <code>{entry}</code>\n"
                f"تغییر نسبت به ورود: {pct_emoji} <code>{pct_sign}{pct:.2f}%</code>")
        if await safe_send_message(context.bot, chat_id=CHANNEL_ID, text=text, parse_mode=ParseMode.HTML):
            site_signals.mark_entry_alert_sent(sig["id"])


async def notify_rank_changes(context: ContextTypes.DEFAULT_TYPE):
    """
    هر ۶ ساعت رتبه‌ها چک میشه.

    ⚠️ همون‌طور که در بررسی اولیه گفته شد: این جاب فعلاً فقط داده رو می‌خونه
    و هیچ مقایسه‌ای با وضعیت قبلی یا ارسال پیامی انجام نمی‌ده (این باگ از
    نسخه قبلی به همین شکل منتقل شده — چون فاز ۱ فقط ساختار رو عوض می‌کنه،
    نه رفتار رو). پیاده‌سازی واقعی این قابلیت به یکی از فازهای بعدی موکول شده.
    """
    since = (datetime.now() - timedelta(days=7)).isoformat()
    signals_repo.get_rank_changes_since(since)
