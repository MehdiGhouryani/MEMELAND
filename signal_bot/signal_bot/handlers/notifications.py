"""
دکمه‌ی «🔔 اعلان‌ها» (کاربر) و دستور `/notifyctl` (مدیر ارشد).

تصمیم شما: اعلان سیگنال opt-in است — کاربر خودش با دکمه روشنش می‌کند؛ پیش‌فرض
خاموش. اعلان مقاله پیش‌فرض روشن است (ارسال «همه» را فقط ادمین با تیکِ هر مقاله
تصمیم می‌گیرد) و هر پیام دکمه‌ی «خاموش‌کردن» دارد.
"""
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from signal_bot.config.settings import ADMIN_IDS, SITE_URL
from signal_bot.db import notify_repo, users_repo
from signal_bot.handlers.common import guard_callback
from signal_bot.logger import logger
from signal_bot.services import outbox
from signal_bot.services.notify_render import render_article_message, render_signal_message
from signal_bot.utils import esc

_MODE_LABEL = {"all": "همه‌ی سیگنال‌های معتبر", "followed": "فقط کالرهایی که دنبال می‌کنم"}


def _onoff(v) -> str:
    return "✅ روشن" if v else "❌ خاموش"


def build_panel(prefs: dict, follows: int = 0):
    """(متن HTML، کیبورد) — تابع خالص، برای تست."""
    lines = [
        "🔔 <b>اعلان‌های Memeland</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"📶 سیگنال‌ها: {_onoff(prefs['signals'])}",
        f"📚 مقاله‌ها: {_onoff(prefs['articles'])}",
        f"🎯 حالت سیگنال: {_MODE_LABEL.get(prefs['mode'], prefs['mode'])}",
    ]
    if prefs["mode"] == "followed":
        lines.append(f"👤 کالرهای دنبال‌شده: {follows}" +
                     ("  <i>(هنوز کسی را دنبال نکرده‌اید؛ زیر سیگنالِ کالر دکمه‌ی «دنبال‌کردن» هست)</i>"
                      if follows == 0 else ""))
    lines += ["", "<i>ساعت سکوت مقاله‌ها: ۲۳:۰۰ تا ۰۸:۰۰ به وقت ایران.</i>"]
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📶 سیگنال‌ها: خاموش کن" if prefs["signals"] else "📶 سیگنال‌ها: روشن کن",
                              callback_data="notif_toggle_signals")],
        [InlineKeyboardButton("📚 مقاله‌ها: خاموش کن" if prefs["articles"] else "📚 مقاله‌ها: روشن کن",
                              callback_data="notif_toggle_articles")],
        [InlineKeyboardButton("🎯 تغییر حالت سیگنال", callback_data="notif_mode")],
        [InlineKeyboardButton("🔙  بازگشت", callback_data="back_main")],
    ])
    return "\n".join(lines), kb


def apply_action(user_id: int, action: str):
    """
    اعمال یک اکشن دکمه. برمی‌گرداند (پیام کوتاه، آیا پنل باید دوباره رسم شود).
    خالص از نظر تلگرام ⇒ مستقیم تست‌پذیر. هر تعامل کاربر، پرچم «بات را بلاک کرده» را
    پاک می‌کند (اگر برگشته، دوباره مخاطب اعلان‌ها می‌شود).
    """
    p = notify_repo.get_prefs(user_id)
    if p["bot_blocked"]:
        notify_repo.mark_bot_blocked(user_id, False)
        p["bot_blocked"] = 0

    if action == "notif_toggle_signals":
        notify_repo.set_signals(user_id, not p["signals"])
        return ("اعلان سیگنال روشن شد ✅" if not p["signals"] else "اعلان سیگنال خاموش شد"), True
    if action == "notif_toggle_articles":
        notify_repo.set_articles(user_id, not p["articles"])
        return ("اعلان مقاله روشن شد ✅" if not p["articles"] else "اعلان مقاله خاموش شد"), True
    if action == "notif_mode":
        new = "followed" if p["mode"] == "all" else "all"
        notify_repo.set_mode(user_id, new)
        return f"حالت: {_MODE_LABEL[new]}", True
    if action == "notif_off_signals":
        notify_repo.set_signals(user_id, False)
        return "اعلان سیگنال خاموش شد 🔕", False
    if action == "notif_off_articles":
        notify_repo.set_articles(user_id, False)
        return "اعلان مقاله‌ها خاموش شد 🔕", False
    if action.startswith(("notif_follow_", "notif_unfollow_")):
        try:
            caller_id = int(action.rsplit("_", 1)[1])
        except ValueError:
            return "درخواست نامعتبر", False
        if action.startswith("notif_follow_"):
            if users_repo.find_by_id(caller_id) is None:
                return "این کالر پیدا نشد", False
            if not notify_repo.follow(user_id, caller_id):
                return "نمی‌شود خودتان را دنبال کنید", False
            # دنبال‌کردن بی‌فایده است اگر اعلان سیگنال خاموش باشد — روشنش می‌کنیم
            if not p["signals"]:
                notify_repo.set_signals(user_id, True)
            return "کالر دنبال شد ✅ — سیگنال‌های بعدیِ او را می‌گیرید", False
        notify_repo.unfollow(user_id, caller_id)
        return "دنبال‌کردن لغو شد", False
    return None, False


async def _show_panel(q_or_msg, user_id: int, *, edit: bool):
    prefs = notify_repo.get_prefs(user_id)
    text, kb = build_panel(prefs, notify_repo.count_follows(user_id))
    if edit:
        await q_or_msg.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    else:
        await q_or_msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def notifications_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from signal_bot.site.feature_controls import is_enabled
    if not is_enabled("bot.main.notifications"):
        await update.message.reply_text("⏸ بخش اعلان‌ها در حال حاضر توسط مدیر غیرفعال شده است.")
        return
    user = update.effective_user
    if update.effective_chat.type != "private":
        await update.message.reply_text("🔔 تنظیم اعلان‌ها فقط در دایرکت بات ممکن است — /notifications")
        return
    users_repo.register_user(user.id, user.username, user.full_name)
    if users_repo.is_blocked(user.id):
        return
    apply_action(user.id, "noop")          # فقط پاک‌کردن پرچم بلاک
    await _show_panel(update.message, user.id, edit=False)


async def notifications_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    guard = await guard_callback(update, context)
    if guard is None:
        return
    q, user, _is_admin, _is_helper = guard
    data = q.data
    toast, redraw = apply_action(user.id, data if data != "menu_notifications" else "noop")
    if toast:
        try:
            await q.answer(toast)
        except Exception:      # noqa: BLE001 — پاسخ دوم به callback ممکن است رد شود؛ مهم نیست
            pass
    if data == "menu_notifications" or redraw:
        try:
            await _show_panel(q, user.id, edit=True)
        except Exception as e:     # noqa: BLE001 — «message is not modified» و مشابه
            logger.info(f"NotifPanelEditSkip: {e}")


# ═══════════ مدیر ارشد: /notifyctl ═══════════
async def notifyctl_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /notifyctl                 وضعیت
    /notifyctl on | off        کلید کلی ارسال (پیش‌فرض: خاموش)
    /notifyctl dryrun on|off   آزمایشی: همه‌چیز فقط برای ادمین‌ها
    /notifyctl test            پیش‌نمایش واقعی قالب‌ها برای خودِ شما (بدون صف)
    فقط ADMIN_IDS — ارسال همگانی جزو دستورات سطح ۱ است (دفاع لایه‌ای پروژه).
    """
    user = update.effective_user
    if user.id not in ADMIN_IDS:
        return
    args = [a.lower() for a in (context.args or [])]

    if args[:1] == ["on"]:
        notify_repo.set_flag("broadcast_enabled", "1")
        logger.warning(f"NotifyCtl: broadcast ON by={user.id}")
    elif args[:1] == ["off"]:
        notify_repo.set_flag("broadcast_enabled", "0")
        logger.warning(f"NotifyCtl: broadcast OFF by={user.id}")
    elif args[:1] == ["dryrun"] and len(args) > 1 and args[1] in ("on", "off"):
        notify_repo.set_flag("dry_run", "1" if args[1] == "on" else "0")
        logger.warning(f"NotifyCtl: dry_run {args[1].upper()} by={user.id}")
    elif args[:1] == ["test"]:
        site_url = SITE_URL
        sig = render_signal_message({"id": 1, "coin": "$TEST", "channel": "dex", "risk_level": "low",
                                     "caller_name": "آزمایش", "caller_id": user.id + 1,
                                     "entry_price": 0.0000412,
                                     "contract_address": "0x" + "ab" * 20}, site_url)
        art = render_article_message({"id": 1, "title": "مقاله‌ی آزمایشی",
                                      "body": "این یک پیش‌نمایش است. " * 8}, site_url)
        for payload in (sig, art):
            try:
                await outbox._send_one(context.bot, user.id, payload)
            except Exception as e:     # noqa: BLE001
                await update.message.reply_text(f"❌ خطای ارسال پیش‌نمایش: {esc(str(e))[:200]}")
                return
        return

    st = outbox.stats()
    await update.message.reply_text(
        "📣 <b>وضعیت اعلان‌ها</b>\n"
        f"• ارسال: {'✅ روشن' if st['enabled'] else '⛔️ خاموش'}   • آزمایشی: {'بله' if st['dry_run'] else 'خیر'}\n"
        f"• در صف: {st['pending']}   • در حال ارسال: {st['sending']}\n"
        f"• ارسال‌شده (۲۴ ساعت): {st['sent_24h']}   • شکست‌خورده: {st['dead']}\n"
        f"• کاربران بلاک‌کرده: {st['blocked_users']}\n"
        f"• آخرین خطا: {esc(st['last_error'] or '—')[:120]}\n\n"
        "<code>/notifyctl on</code> | <code>off</code> | <code>dryrun on|off</code> | <code>test</code>",
        parse_mode=ParseMode.HTML,
    )
