"""
هندلرهای مشترک بین همه‌ی دامنه‌ها:
- start
- cmd_help: دستور /help عمومی (برای همه‌ی کاربران، گروه یا دایرکت)
- guard_callback: preamble مشترک همه‌ی CallbackQueryHandlerها (answer + چک بلاک)
- ناوبری مشترک: back_main و cancel
- unhandled_callback: fallback دفاعی برای callback_data ناشناخته
"""
import logging

from telegram import Update
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from signal_bot.config.settings import SEP
from signal_bot.site import app_settings, auth as site_auth
from signal_bot.db import users_repo, signals_repo
from signal_bot.services import access, bot_policy
from signal_bot.keyboards.keyboards import main_menu_kb, caller_menu_kb, back_main_kb, support_kb
from signal_bot.utils import esc


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    users_repo.register_user(user.id, user.username, user.full_name)
    if users_repo.is_blocked(user.id) and not site_auth._is_admin(user.id):
        await update.message.reply_text("⛔️  دسترسی شما مسدود شده.")
        return
    # /start در دایرکت یک شروع مجدد واقعی است؛ فرم نیمه‌کاره‌ای نباید
    # بعد از نمایش منوی اصلی با پیام بعدی کاربر ادامه پیدا کند.
    if update.effective_chat.type == "private":
        context.chat_data.clear()
    # کاربری که بات را بلاک کرده بود و حالا /start زده، دوباره مخاطب اعلان‌هاست.
    # ⚠️ هرگز نباید /start را بشکند — اعلان‌ها یک قابلیت جانبی‌اند.
    try:
        from signal_bot.db import notify_repo
        if notify_repo.get_prefs(user.id)["bot_blocked"]:
            notify_repo.mark_bot_blocked(user.id, False)
    except Exception as e:   # noqa: BLE001
        logging.warning("StartUnblockHookErr: %s", e)

    if update.effective_chat.type != "private":
        await update.message.reply_text("برای ورود به MemeLand در گفتگوی خصوصی /start را بزنید.")
        return

    is_admin = access.is_admin(user.id)
    await update.message.reply_html(
        f"سلام <b>{esc(user.first_name)}</b>! 👋\nبه <b>MemeLand</b> خوش آمدید.",
        reply_markup=main_menu_kb(
            is_admin, access.is_vip_helper(user.id),
            signals_repo.has_any_signal(user.id), site_auth._is_staff_admin(user.id)
        ),
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    users_repo.register_user(user.id, user.username, user.full_name)
    text = "برای مشاهده منو /start را بزنید. تنظیمات اعلان و پشتیبانی از منو در دسترس‌اند."
    if bot_policy.can_submit_signal(user.id):
        text += "\n\nثبت مدیریتی: /fastcall یا /fullsignal"
    await update.message.reply_text(text)


async def guard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    preamble مشترک همه‌ی هندلرهای دکمه: answer کردن کوئری + چک کاربر بلاک‌شده +
    چک نوع چت. خروجی: (q, user, is_admin, is_vip_helper) در صورت مجاز بودن، یا
    None اگه کاربر بلاک باشه یا تو گروه بزنه (که در این حالت خودش پیام رد
    دسترسی/راهنما رو نشون داده و هندلر فراخواننده باید فوراً return کنه).

    ⚠️ چرا چک گروه لازم بود (باگ امنیتی واقعی): تمام مراحل میانیِ فلوهای
    چندمرحله‌ای (منتظر عکس، منتظر مبلغ دلخواه، منتظر پیام همگانی و...) توی
    context.chat_data ذخیره می‌شن که *مخصوص یک چته، نه یک کاربر*. یعنی تو یک
    گروه، اگه کاربر A روی «📸 Full Signal» بزنه، chat_data["signal_step"] برای
    *کل گروه* ست می‌شه — و اگه کاربر B (کاملاً بی‌ربط) بلافاصله بعدش هر پیامی
    بفرسته، به‌اشتباه به‌عنوان ادامه‌ی فلوی کاربر A پردازش می‌شه (و امتیاز/سیگنال
    به نام B ثبت می‌شه، نه A). راه‌حل ریشه‌ای (نه پچ‌کردن هر فلو جداگانه): کل
    منوی تعاملی (دکمه‌محور) رو فقط تو دایرکت فعال کردیم؛ تو گروه فقط دستورهای
    یک‌پیامیِ بدون state (/fastcall، /fullsignal) کار می‌کنن که این ریسک رو
    اصلاً ندارن.
    """
    q    = update.callback_query
    user = q.from_user
    is_admin      = access.is_admin(user.id)
    is_vip_helper = access.is_vip_helper(user.id)
    if users_repo.is_blocked(user.id) and not site_auth._is_admin(user.id):
        await q.answer("⛔️ دسترسی شما مسدود شده!", show_alert=True)
        return None
    if update.effective_chat.type != "private":
        await q.answer("💬  این منو فقط تو دایرکت کار می‌کنه — بهم پیام بده: /start",
                       show_alert=True)
        return None

    # گیت مرکزی اجرای قابلیت‌ها: callback قدیمی یا دست‌کاری‌شده نیز باید رد شود.
    from signal_bot.site import feature_controls
    feature_key = feature_controls.feature_key_for_callback(q.data)
    if feature_key == bot_policy.SUBMISSION_FEATURE and not bot_policy.can_submit_signal(user.id):
        await q.answer(bot_policy.SUBMISSION_DENIED, show_alert=True)
        return None
    if feature_key and not feature_controls.is_enabled(feature_key):
        await q.answer(
            "⏸ این قابلیت در حال حاضر توسط مدیر غیرفعال شده است.",
            show_alert=True,
        )
        return None

    # فقط پس از عبور از تمام گیت‌ها spinner را پاسخ می‌دهیم.
    await q.answer()
    return q, user, is_admin, is_vip_helper


async def common_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """هندلر back_main، cancel، و menu_caller_hub — پترن: ^(back_main|cancel|menu_caller_hub)$"""
    guard = await guard_callback(update, context)
    if guard is None:
        return
    q, user, is_admin, is_vip_helper = guard
    data = q.data

    if data == "back_main":
        # بازگشت باید هر فرم نیمه‌کاره را ببندد؛ در غیر این صورت متن بعدی
        # ممکن است ناخواسته به broadcast، اعطای پاداش یا تأیید پایان فصل برسد.
        # chat_data فقط state موقت همان چت خصوصی را نگه می‌دارد.
        context.chat_data.clear()
        is_signal_giver = signals_repo.has_any_signal(user.id)
        is_vip_admin = site_auth._is_staff_admin(user.id)
        await q.edit_message_text(
            "🏠  <b>منوی اصلی</b>\n\nیه گزینه انتخاب کن 👇",
            reply_markup=main_menu_kb(is_admin, is_vip_helper, is_signal_giver, is_vip_admin), parse_mode=ParseMode.HTML
        )
    elif data == "menu_support":
        support_url = app_settings.get_support_url()
        message = app_settings.get("support_message")
        if not support_url:
            message += "\n\n⚠️ لینک پشتیبانی تنظیم نشده است. با مدیر سامانه تماس بگیرید."
        await q.edit_message_text(message, reply_markup=support_kb(support_url))
    elif data == "menu_caller_hub":
        # فاز ۲: قبلاً استخر جایزه/سیگنال‌هام/ثبت‌نتیجه مستقیم تو منوی اصلی
        # بودن؛ حالا این‌جا جمع شدن — چون فقط برای کسی معنی دارن که سیگنال
        # می‌ده. is_admin هم می‌تونه ببینتش (رجوع کن به main_menu_kb).
        await q.edit_message_text(
            "🎙️  <b>منوی سیگنال‌دهنده</b>\n\nیه گزینه انتخاب کن 👇",
            reply_markup=caller_menu_kb(), parse_mode=ParseMode.HTML
        )
    elif data == "cancel":
        context.chat_data.clear()
        await q.edit_message_text("لغو شد ❌", reply_markup=back_main_kb())


async def unhandled_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    fallback دفاعی: اگه دکمه‌ای callback_data داشته باشه که با هیچ‌کدوم از
    پترن‌های ثبت‌شده مچ نشه (مثلاً یه فیچر جدید که هندلرش هنوز اضافه نشده)،
    حداقل کرش نمی‌کنه و توی لاگ ثبت می‌شه.
    """
    q = update.callback_query
    await q.answer()
    logging.warning(f"callback_data ناشناخته: {q.data!r} از کاربر {q.from_user.id}")
