"""
نقطه ورود ربات. اجرا: python main.py
(قبلش .env رو بر اساس .env.example پر کن.)
"""
import os
import logging
from datetime import datetime

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ChatMemberHandler,
    ContextTypes,
    PicklePersistence,
    filters,
)

from signal_bot.config import settings
from signal_bot.db import connection as db_connection
from signal_bot.db import prize_repo
from signal_bot.db import notify_db
from signal_bot.services import outbox, announce, vip_group, entry_price_queue, payment_ipn, worker_monitor
from signal_bot.site import db as site_db
from signal_bot.site import auth as site_auth
from signal_bot.site import vip as site_vip

from signal_bot.handlers import common, profile, signals, prize, admin, notifications, vip as vip_handlers
from signal_bot.handlers.text_router import text_handler
from signal_bot.jobs.scheduled import (
    daily_leaderboard_post,
    notify_rank_changes,
    update_signal_prices,
    vip_expiry_job,
)
from signal_bot.web.ipn_server import start_web_server
from signal_bot.utils import esc
from signal_bot.logger import get_recent_logs, log_stats, LOG_FILE

WEB_RUNNER = None


async def _post_init(application):
    global WEB_RUNNER
    from signal_bot.services.bot_identity import ensure_bot_username
    await ensure_bot_username(application.bot)
    WEB_RUNNER = await start_web_server(application.bot)


async def _post_shutdown(application):
    global WEB_RUNNER
    if WEB_RUNNER:
        await WEB_RUNNER.cleanup()
        WEB_RUNNER = None
        logging.info("سرور وب بات خاموش شد.")


async def _error_handler(update, context):
    """
    error handler سراسری.
    خطای تکراری «Message is not modified» نادیده گرفته می‌شود.
    """
    err = context.error
    if isinstance(err, BadRequest) and "message is not modified" in str(err).lower():
        logging.debug("کاربر روی محتوای فعلی دوباره کلیک کرد (نادیده گرفته شد).")
        return
    logging.error(f"خطای مدیریت‌نشده در پردازش یک آپدیت: {err}", exc_info=err)


async def handle_logs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    لاگ‌های اخیر سرور — با فیلتر.

    قبلاً فقط «N خط آخر» بود. مشکل عملی: لاگ پر از خطوط روتین INFO می‌شه و
    برای پیدا کردن یه خطا باید چند بار /logs 100 می‌زدی و چشمی می‌گشتی.
    حالا:
        /logs            →  ۳۰ خط آخر
        /logs 80         →  ۸۰ خط آخر
        /logs err        →  فقط ERROR
        /logs warn       →  WARNING و بالاتر
        /logs js         →  فقط لاگ‌های کلاینت وب‌اپ
        /logs auth       →  هر خطی که «auth» توش باشه
        /logs err 60     →  ۶۰ خط آخر از ERROR ها
        /logs file       →  ارسال فایل کامل
    """
    user_id = update.effective_user.id
    if not site_auth._is_admin(user_id):
        return

    args = [a.lower() for a in (context.args or [])]

    if "file" in args:
        if os.path.exists(LOG_FILE):
            with open(LOG_FILE, "rb") as doc:
                await update.message.reply_document(
                    document=doc, filename="memeland_bot.log", caption="📄 لاگ کامل سرور"
                )
        else:
            await update.message.reply_text("فایل لاگ هنوز ایجاد نشده است.")
        return

    lines_count = 30
    level = None
    contains = None
    _ALIASES = {"err": "E", "error": "E", "warn": "W", "warning": "W", "info": "I", "debug": "D"}

    for a in args:
        if a.isdigit():
            lines_count = min(int(a), 120)
        elif a in _ALIASES:
            level = _ALIASES[a]
        elif a == "js":
            contains = "[js"
        else:
            contains = a

    recent_text = get_recent_logs(lines=lines_count, level=level, contains=contains)
    if len(recent_text) > 3800:
        recent_text = recent_text[-3800:]

    tag = []
    if level:
        tag.append({"E": "خطاها", "W": "هشدار به‌بالا", "I": "info", "D": "debug"}[level])
    if contains:
        tag.append(f"شامل «{contains}»")
    suffix = f" ({'، '.join(tag)})" if tag else ""

    await update.message.reply_text(
        f"📋 <b>آخرین {lines_count} خط لاگ{suffix}:</b>\n\n<code>{recent_text}</code>",
        parse_mode=ParseMode.HTML,
    )


async def handle_diag_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /diag — یه عکس فوری از وضعیت سیستم، بدون نیاز به خوندن لاگ.

    این دستور دقیقاً برای جلوگیری از همون حلقه‌ی «لاگ بگیر، حدس بزن، دوباره
    دیپلوی کن» اضافه شده: هر چیزی که برای جواب دادن به «چرا وب‌اپ کار
    نمی‌کنه» لازمه، یک‌جا و با داده‌ی واقعی نشون داده می‌شه.
    """
    user_id = update.effective_user.id
    if not site_auth._is_admin(user_id):
        return

    from signal_bot.site import signals as site_signals
    from signal_bot.site.db import DB_FILE as SITE_DB_FILE

    def ok(v):
        return "✅" if v else "❌"

    try:
        feed_total = site_signals.get_feed(limit=1).get("total", 0)
    except Exception as e:
        feed_total = f"خطا: {e}"

    in_env = user_id in settings.ADMIN_IDS
    in_staff = site_auth._is_staff_admin(user_id)
    stats = log_stats()

    site_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "memeland_site")
    )
    html_ok = os.path.exists(os.path.join(site_dir, "index.html"))
    js_dir = os.path.join(site_dir, "static", "js")
    js_files = sorted(os.listdir(js_dir)) if os.path.isdir(js_dir) else []
    logger_deployed = "logger.js" in js_files

    from signal_bot.services import site_sync, durable_sync
    sync = site_sync.sync_health()
    sync_queue_health = durable_sync.pending_health()
    sync_pending = sync.get("sync_outbox_pending", {}) or {}
    field_drift = sync.get("field_drift", {}) or {}
    ob = outbox.stats()
    ep = entry_price_queue.stats()
    pay = payment_ipn.stats()
    worker_health = worker_monitor.health_snapshot()
    worker_lines = []
    for worker in worker_health["workers"]:
        last_success = worker["last_success_age_sec"]
        last_label = "هنوز اجرا نشده" if last_success is None else f"{last_success}ث"
        line = f"• {worker['name']}: {worker['status']} | آخرین موفق: {last_label}"
        if worker["consecutive_failures"]:
            line += f" | خطاهای پیاپی: {worker['consecutive_failures']}"
        if worker["last_error"]:
            line += f" | {esc(worker['last_error'])[:100]}"
        worker_lines.append(line)
    staff = site_auth.get_staff_list()
    n_admin = sum(1 for r in staff if r["role"] == "admin")
    n_helper = sum(1 for r in staff if r["role"] == "vip_helper")
    n_trader = len(staff) - n_admin - n_helper

    lines = [
        "🩺 <b>وضعیت سیستم</b>",
        "",
        "<b>هویت شما</b>",
        f"• آیدی: <code>{user_id}</code>",
        f"• در ADMIN_IDS ({len(settings.ADMIN_IDS)} نفر): {ok(in_env)}",
        f"• در جدول staff: {ok(in_staff)}",
        "",
        "<b>دیتابیس</b>",
        f"• بات: <code>{os.path.abspath(settings.DB_FILE)}</code>",
        f"• سایت: <code>{os.path.abspath(SITE_DB_FILE)}</code>",
        f"• سیگنال در فید سایت: <b>{feed_total}</b>",
        f"• سشن‌های فعال: {site_auth.count_sessions()}",
        "",
        "<b>وب‌اپ</b>",
        f"• index.html: {ok(html_ok)}",
        f"• تعداد فایل JS: {len(js_files)}",
        f"• logger.js دیپلوی شده: {ok(logger_deployed)}",
        f"• SITE_URL: <code>{settings.SITE_URL or '—'}</code>",
        "",
        "<b>سینک ربات ↔ سایت</b>",
        f"• وضعیت: {'✅ همگام' if sync.get('in_sync') else '⚠️ ناهمگام'}",
        f"• سیگنال ربات (approved): {sync.get('bot_approved', '?')}",
        f"• سیگنال سایت: {sync.get('site_total', '?')}",
        f"• در ربات هست/در سایت نیست: {sync.get('bot_missing_in_site', '?')}",
        f"• در سایت هست/در ربات نیست: {sync.get('site_missing_in_bot', '?')}",
        f"• Outbox منتظر: بات {sync_pending.get('bot', '?')} | سایت {sync_pending.get('site', '?')}",
        f"• قدیمی‌ترین Outbox فعال: بات {sync_queue_health['bot']['oldest_active_age_sec']}ث | سایت {sync_queue_health['site']['oldest_active_age_sec']}ث",
        f"• Retryهای فعال: بات {sync_queue_health['bot']['retrying']} (حداکثر تلاش {sync_queue_health['bot']['max_attempts']}) | سایت {sync_queue_health['site']['retrying']} (حداکثر تلاش {sync_queue_health['site']['max_attempts']})",
        (f"• آخرین خطای سینک: {esc(sync_queue_health['bot']['last_error'] or sync_queue_health['site']['last_error'])[:100]}" if (sync_queue_health['bot']['last_error'] or sync_queue_health['site']['last_error']) else ""),
        f"• لینک معیوب/یتیم: {sync.get('link_mismatches', 0) + sync.get('dangling_bot_links', 0) + sync.get('dangling_site_links', 0)}",
        f"• اختلاف فیلدهای مشترک: {sum(field_drift.values())}",
        ("" if sync.get("in_sync") else "• ترمیم: <code>/sync_all apply</code>"),
        "",
        "<b>اعلان‌ها (صف ارسال)</b>",
        f"• ارسال: {'✅ روشن' if ob['enabled'] else '⛔️ خاموش'} | آزمایشی: {'بله' if ob['dry_run'] else 'خیر'}",
        f"• در صف: {ob['pending']} | ارسال‌شده ۲۴ساعت: {ob['sent_24h']} | شکست: {ob['dead']} | بلاک‌کرده: {ob['blocked_users']}",
        f"• بازیابی با نتیجه نامعلوم: {ob['recovered_24h']} در ۲۴ساعت (کل: {ob['recovered_total']})",
        f"• Retry فعال: {ob['retrying']} | قدیمی‌ترین کار فعال: {ob['oldest_active_age_sec']} ثانیه",
        "",
        "<b>قیمت ورود (صف پایدار)</b>",
        f"• منتظر: {ep['pending']} | در حال پردازش: {ep['processing']} | تکمیل: {ep['done']} | شکست نهایی: {ep['dead']}",
        f"• بازیابی Worker: {ep['recovered_24h']} در ۲۴ساعت | قدیمی‌ترین کار فعال: {ep['oldest_active_age_sec']} ثانیه",
        (f"• آخرین خطا: {esc(ep['last_error'])[:100]}" if ep['last_error'] else ""),
        "",
        "<b>پرداخت و IPN (دفتر پایدار)</b>",
        f"• رویدادهای ثبت‌شده: {pay['events']} | اعلان منتظر: {pay['pending']} | در حال ارسال: {pay['sending']}",
        f"• اعلان موفق: {pay['sent']} | شکست نهایی: {pay['dead']} | نیازمند بررسی: {pay['review']}",
        f"• قدیمی‌ترین اعلان فعال: {pay['oldest_active_age_sec']} ثانیه",
        (f"• آخرین خطای پرداخت: {esc(pay['last_error'])[:100]}" if pay['last_error'] else ""),
        (f"• آخرین خطای اعلان: {esc(ob['last_error'])[:100]}" if ob['last_error'] else ""),
        "",
        "<b>Workerهای زمان‌بندی‌شده</b>",
        f"• سلامت Scheduler: {worker_health['status']} | Worker حیاتی سالم: {worker_health['required_healthy']}/{worker_health['required_total']}",
        *worker_lines,
        "",
        "<b>کادر و نقش‌ها</b>",
        f"• مدیر: {n_admin} | دستیار: {n_helper} | تریدر ویژه: {n_trader}",
        "",
        "<b>لاگ</b>",
        f"• حجم: {stats.get('size_kb', 0)} کیلوبایت",
        f"• خطا: {stats.get('errors', 0)} | هشدار: {stats.get('warnings', 0)}",
        "",
        "<i>برای جزئیات: /logs err 40</i>",
    ]
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def handle_sync_all_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /sync_all        →  فقط گزارش می‌دهد، چیزی نمی‌نویسد
    /sync_all apply  →  واقعاً هر دو جهت را همگام می‌کند

    چرا لازم است: سینک لحظه‌ای فقط سیگنال‌های *جدید* را درست می‌کند. هرچه
    پیش از این نسخه ثبت شده، همچنان فقط در یک طرف وجود دارد — همان علامتی
    که دیده شد: «سیگنال‌های قبلی فقط در چت دیده می‌شوند».
    """
    user_id = update.effective_user.id
    if not site_auth._is_admin(user_id):
        return

    from signal_bot.services import site_sync

    apply = bool(context.args) and context.args[0].lower() in ("apply", "yes", "اعمال")
    msg = await update.message.reply_text(
        "⏳ در حال بررسی…" if apply else "⏳ در حال شمارش (بدون تغییر)…"
    )

    try:
        st = await site_sync.reconcile(dry_run=not apply)
    except Exception as e:
        await msg.edit_text(f"❌ خطا: {e}")
        return

    if not apply:
        total = st["bot_to_site"] + st["site_to_bot"]
        body = (
            f"🔍 <b>گزارش سینک (بدون تغییر)</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"سیگنال‌های ربات: <b>{st['bot_total']}</b>\n"
            f"سیگنال‌های سایت: <b>{st['site_total']}</b>\n\n"
            f"در ربات هست، در سایت نیست: <b>{st['bot_to_site']}</b>\n"
            f"در سایت هست، در ربات نیست: <b>{st['site_to_bot']}</b>\n"
            f"از قبل همگام: {st['already']}\n"
        )
        body += ("\n✅ همه‌چیز همگام است." if total == 0
                 else f"\nبرای همگام‌سازی این {total} مورد:\n<code>/sync_all apply</code>")
    else:
        body = (
            f"✅ <b>همگام‌سازی انجام شد</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"ربات ← سایت: <b>{st['bot_to_site']}</b>\n"
            f"سایت ← ربات: <b>{st['site_to_bot']}</b>\n"
            f"از قبل همگام: {st['already']}\n"
        )
        failed = st["bot_failed"] + st["site_failed"]
        if failed:
            body += f"\n⚠️ ناموفق: <b>{failed}</b> — جزئیات: <code>/logs err 30</code>"
        body += "\n\n<i>توجه: تصویرِ سیگنال‌های قدیمی منتقل نمی‌شود (فقط متن و متادیتا).</i>"

    await msg.edit_text(body, parse_mode=ParseMode.HTML)


async def handle_wipe_sessions_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /wipe_sessions confirm

    🔒 پیرو دور اول امنیتی: قبل از اون پچ، مسیر X-Telegram-User-Id هم
    ارتقای کامل دسترسی رو ممکن می‌کرد و هم یه توکن سشن واقعیِ ۳۰روزه صادر
    می‌کرد. آسیب‌پذیری بسته شده، ولی هر توکنی که *قبل* از دیپلوی پچ صادر
    شده، همچنان تو جدول sessions زنده‌ست — و get_session() فرقی بین «توکنِ
    صادرشده از مسیر امن» و «توکنِ صادرشده قبل از فیکس» نمی‌ذاره.
    این دستور همه‌ی سشن‌ها رو یک‌جا باطل می‌کنه (همه باید دوباره وارد وب‌اپ
    بشن، که خودکار و بی‌درده). توصیه: یه‌بار، بلافاصله بعد از دیپلوی پچ
    امنیتی، اجرا بشه.
    """
    user_id = update.effective_user.id
    if not site_auth._is_admin(user_id):
        return
    if not context.args or context.args[0].lower() != "confirm":
        await update.message.reply_text(
            "⚠️ این دستور همه‌ی نشست‌های فعال وب‌اپ رو باطل می‌کنه (همه باید "
            "دوباره وارد بشن).\nبرای تأیید:\n<code>/wipe_sessions confirm</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    n = site_auth.count_sessions()
    site_auth.wipe_all_sessions()
    await update.message.reply_text(f"✅ {n} نشست باطل شد. همه باید دوباره وب‌اپ رو باز کنند.")


async def _purge_sessions_job(context: ContextTypes.DEFAULT_TYPE):
    """پاک‌سازی دوره‌ی سشن‌های منقضی — قبلاً هیچ‌وقت چیزی حذف نمی‌شد."""
    site_auth.purge_expired_sessions()


def _schedule_monitored_job(job_queue, name, callback, *, interval, first, required=False):
    worker_monitor.register_worker(
        name, interval_sec=interval, first_delay_sec=first, required=required
    )
    job_queue.run_repeating(
        worker_monitor.wrap_job(name, callback),
        interval=interval, first=first, name=name,
    )

def _schedule_monitored_daily_job(job_queue, name, callback, *, time):
    worker_monitor.register_worker(
        name, interval_sec=86400, first_delay_sec=0, required=False
    )
    job_queue.run_daily(
        worker_monitor.wrap_job(name, callback),
        time=time, name=name,
    )


def main():
    settings.setup_logging()
    settings.validate()
    settings.ensure_storage_parent(settings.PERSISTENCE_FILE)

    db_connection.init_db()
    site_db.init_db()
    site_vip.init_db()
    notify_db.init_db()

    if prize_repo.get_active_season() is None:
        prize_repo.create_next_season(days=14)

    app = (
        ApplicationBuilder()
        .token(settings.TOKEN)
        .persistence(PicklePersistence(filepath=settings.PERSISTENCE_FILE))
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    app.add_error_handler(_error_handler)

    # ── هندلرهای دستورات (Commands) ──────────────────────
    app.add_handler(CommandHandler("start", common.start))
    app.add_handler(CommandHandler("help", common.cmd_help))
    app.add_handler(CommandHandler("fastcall", signals.cmd_fastcall))
    app.add_handler(CommandHandler("fullsignal", signals.cmd_fullsignal))
    app.add_handler(CommandHandler("markpaid", admin.cmd_markpaid))
    app.add_handler(CommandHandler(["logs", "syslog"], handle_logs_command))
    app.add_handler(CommandHandler("diag", handle_diag_command))
    app.add_handler(CommandHandler("sync_all", handle_sync_all_command))
    app.add_handler(CommandHandler("wipe_sessions", handle_wipe_sessions_command))
    app.add_handler(CommandHandler("vip_grant", vip_handlers.vip_grant))
    app.add_handler(CommandHandler("vip_extend", vip_handlers.vip_extend))
    app.add_handler(CommandHandler("vip_revoke", vip_handlers.vip_revoke))
    app.add_handler(CommandHandler("vip_list", vip_handlers.vip_list))
    app.add_handler(CommandHandler("vip_invite", vip_handlers.vip_invite))
    app.add_handler(
        ChatMemberHandler(
            vip_group.handle_chat_member_update,
            ChatMemberHandler.CHAT_MEMBER,
        )
    )

    # ── هندلرهای کال‌بک (Callbacks) ──────────────────────
    app.add_handler(CallbackQueryHandler(signals.direction_callback, pattern="^dir_"))
    app.add_handler(
        CallbackQueryHandler(
            common.common_callback, pattern="^(back_main|cancel|menu_caller_hub|menu_support)$"
        )
    )
    app.add_handler(
        CallbackQueryHandler(
            profile.profile_callback,
            pattern=(
                "^(menu_leader|leader_week|leader_month|leader_all|"
                "menu_stats|menu_profile|menu_profile_details|"
                "menu_halloffame|menu_myrewards)$"
            ),
        )
    )
    app.add_handler(
        CallbackQueryHandler(
            signals.signals_callback,
            pattern=(
                "^(menu_mysignals|mysig_open|mysig_approved|mysig_rejected|"
                "menu_signal|sigtype_full|sigtype_fast|ch_.*|"
                "menu_activesignals|fastcall_skipdir|"
                "menu_myresults|myresult_.*|selfresult_.*)$"
            ),
        )
    )
    app.add_handler(
        CallbackQueryHandler(
            prize.prize_callback,
            pattern="^menu_prize$",
        )
    )
    app.add_handler(
        CallbackQueryHandler(
            admin.admin_callback,
            pattern=(
                "^(menu_admin|adm_.*|approve_.*|reject_.*|"
                "setresult_.*|block_.*|unblock_.*|setpts_.*|"
                "setrole_.*|role_.*|vip_add_.*|vip_remove_.*|"
                "grantreward_.*)$"
            ),
        )
    )
    # 🔔 اعلان‌ها (فاز A): دکمه‌ها باید *قبل* از catch-all ثبت شوند
    app.add_handler(CommandHandler("notifications", notifications.notifications_command))
    app.add_handler(CommandHandler("notifyctl", notifications.notifyctl_command))
    app.add_handler(CallbackQueryHandler(notifications.notifications_callback,
                                         pattern="^(menu_notifications|notif_.*)$"))
    app.add_handler(CallbackQueryHandler(common.unhandled_callback))

    # ── هندلرهای پیام و مدیا ─────────────────────────────
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_handler(MessageHandler(filters.PHOTO, signals.photo_handler))

    # ── جاب‌های زمان‌بندی (Job Queue) ────────────────────
    jq = app.job_queue
    worker_monitor.set_scheduler_available(jq is not None)
    if jq is not None:
        _schedule_monitored_daily_job(
            jq, "daily_leaderboard", daily_leaderboard_post,
            time=datetime.strptime("22:00", "%H:%M").time(),
        )
        _schedule_monitored_job(
            jq, "rank_changes", notify_rank_changes,
            interval=21600, first=60, required=False,
        )

        _schedule_monitored_job(
            jq, "notification_outbox", outbox.outbox_job,
            interval=1, first=5, required=True,
        )
        from signal_bot.services import durable_sync
        _schedule_monitored_job(
            jq, "durable_sync", durable_sync.sync_outbox_job,
            interval=2, first=8, required=True,
        )
        _schedule_monitored_job(
            jq, "entry_price", entry_price_queue.entry_price_job,
            interval=15, first=20, required=True,
        )
        _schedule_monitored_job(
            jq, "payment_notifications", payment_ipn.payment_notification_job,
            interval=5, first=25,
        )
        _schedule_monitored_job(
            jq, "announce_sweep", announce.announce_sweep,
            interval=10, first=15, required=True,
        )
        _schedule_monitored_job(
            jq, "signal_price_refresh", update_signal_prices,
            interval=45, first=30,
        )
        _schedule_monitored_job(
            jq, "worker_health_watchdog", worker_monitor.watchdog_job,
            interval=30, first=65,
        )
        _schedule_monitored_job(
            jq, "purge_sessions", _purge_sessions_job,
            interval=86400, first=300, required=False,
        )
        _schedule_monitored_job(
            jq, "vip_expiry", vip_expiry_job,
            interval=3600, first=60, required=False,
        )
    else:
        logging.error("WorkerSchedulerUnavailable: python-telegram-bot JobQueue is missing")

    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    print("  Signal Master Bot — فاز ۵ ✅")
    print("  ✅ Full/Fast Signal    ✅ Alpha Score        ")
    print("  ✅ رول‌ها/VIP Helper    ✅ Prize Pool / IPN   ")
    print("  ✅ Reward مستقل        ✅ وب‌هوک IPN (اختیاری) ")
    print("  ✅ لاگر یکپارچه (/logs) ✅ تشخیص سریع (/diag)   ")
    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    # Telegram این نوع update را به‌صورت پیش‌فرض حذف می‌کند؛ برای ChatMemberHandler باید صریح باشد.
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()