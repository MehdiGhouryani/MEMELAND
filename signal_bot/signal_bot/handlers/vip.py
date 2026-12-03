"""دستورات مدیریتی دستی اشتراک VIP؛ دسترسی فقط برای ADMIN_IDS است."""
from datetime import datetime

from telegram import Update
from telegram.ext import ContextTypes

from signal_bot.config import settings
from signal_bot.site import vip
from signal_bot.site import auth as site_auth
from signal_bot.services import vip_group
from signal_bot.logger import logger


def _admin_id(update: Update):
    """اعتبارسنجی با همان فهرست مدیران مشترک بات و وب‌اپ."""
    user = update.effective_user
    if not user:
        return None
    try:
        allowed_admins = site_auth.get_admin_ids()
    except Exception:
        # در صورت خرابی یکی از دیتابیس‌ها، فقط سوپرادمین ENV مجاز بماند.
        allowed_admins = settings.ADMIN_IDS
    return user.id if user.id in allowed_admins else None


def _date_label(value):
    if not value:
        return "مادام‌العمر"
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return value


def _membership_label(item):
    if item.get("expires_at") is None:
        expiry = "مادام‌العمر"
    else:
        expiry = _date_label(item["expires_at"])
    days = item.get("days_remaining")
    remaining = "بدون انقضا" if days is None else f"{days} روز باقی‌مانده"
    return f"#{item['id']} · پلن {item['plan_key']} · {remaining} · انقضا: {expiry}"


async def vip_grant(update: Update, context: ContextTypes.DEFAULT_TYPE):
    admin_id = _admin_id(update)
    if admin_id is None:
        await update.effective_message.reply_text("⛔️ دسترسی فقط برای ادمین سامانه.")
        return
    if len(context.args or []) != 2:
        await update.effective_message.reply_text("فرمت: /vip_grant <telegram_id> <days>")
        return
    try:
        telegram_id, days = int(context.args[0]), int(context.args[1])
        if telegram_id <= 0:
            raise ValueError("شناسه تلگرام نامعتبر است.")
        item = vip.grant(telegram_id, days, granted_by=admin_id)
    except (TypeError, ValueError) as exc:
        await update.effective_message.reply_text(f"⚠️ {exc}")
        return
    except Exception:
        logger.exception("VipGrantFailed")
        await update.effective_message.reply_text("❌ خطای داخلی هنگام اعطای اشتراک؛ جزئیات در لاگ ثبت شد.")
        return
    group_status = await vip_group.issue_invite(context.bot, item)
    suffix = {
        "sent": " لینک دعوت تک‌مصرف برای کاربر ارسال شد.",
        "failed": " عضویت فعال است، اما ارسال لینک دعوت ناموفق بود و جاب دوباره تلاش می‌کند.",
        "disabled": "",
    }.get(group_status, "")
    await update.effective_message.reply_text(
        f"✅ عضویت VIP اعطا شد — شناسه: {telegram_id} — {_membership_label(item)}{suffix}"
    )


async def vip_extend(update: Update, context: ContextTypes.DEFAULT_TYPE):
    admin_id = _admin_id(update)
    if admin_id is None:
        await update.effective_message.reply_text("⛔️ دسترسی فقط برای ادمین سامانه.")
        return
    if len(context.args or []) != 2:
        await update.effective_message.reply_text("فرمت: /vip_extend <telegram_id> <days>")
        return
    try:
        telegram_id, days = int(context.args[0]), int(context.args[1])
        if telegram_id <= 0:
            raise ValueError("شناسه تلگرام نامعتبر است.")
        item = vip.extend(telegram_id, days, granted_by=admin_id)
    except (TypeError, ValueError) as exc:
        await update.effective_message.reply_text(f"⚠️ {exc}")
        return
    except Exception:
        logger.exception("VipExtendFailed")
        await update.effective_message.reply_text("❌ خطای داخلی هنگام تمدید اشتراک؛ جزئیات در لاگ ثبت شد.")
        return
    group_status = await vip_group.issue_invite(context.bot, item)
    suffix = {
        "sent": " لینک دعوت تک‌مصرف جدید ارسال شد.",
        "failed": " تمدید ثبت شد، اما ارسال لینک دعوت ناموفق بود و جاب دوباره تلاش می‌کند.",
        "disabled": "",
    }.get(group_status, "")
    await update.effective_message.reply_text(
        f"✅ عضویت VIP تمدید شد — شناسه: {telegram_id} — {_membership_label(item)}{suffix}"
    )


async def vip_revoke(update: Update, context: ContextTypes.DEFAULT_TYPE):
    admin_id = _admin_id(update)
    if admin_id is None:
        await update.effective_message.reply_text("⛔️ دسترسی فقط برای ادمین سامانه.")
        return
    if len(context.args or []) != 1:
        await update.effective_message.reply_text("فرمت: /vip_revoke <telegram_id>")
        return
    try:
        telegram_id = int(context.args[0])
        if telegram_id <= 0:
            raise ValueError("شناسه تلگرام نامعتبر است.")
        item = vip.revoke(telegram_id, granted_by=admin_id, reason="manual revoke via Telegram")
    except (TypeError, ValueError) as exc:
        await update.effective_message.reply_text(f"⚠️ {exc}")
        return
    except Exception:
        logger.exception("VipRevokeFailed")
        await update.effective_message.reply_text("❌ خطای داخلی هنگام لغو اشتراک؛ جزئیات در لاگ ثبت شد.")
        return
    group_status = await vip_group.remove_membership(context.bot, item)
    suffix = " کاربر از گروه خارج شد." if group_status == "removed" else (
        " خروج گروهی ناموفق بود و جاب دوباره تلاش می‌کند."
        if group_status == "failed" else ""
    )
    await update.effective_message.reply_text(
        f"✅ عضویت VIP کاربر {telegram_id} لغو شد.{suffix}"
    )


async def vip_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if _admin_id(update) is None:
        await update.effective_message.reply_text("⛔️ دسترسی فقط برای ادمین سامانه.")
        return
    try:
        items = vip.list_active()
    except Exception:
        logger.exception("VipListFailed")
        await update.effective_message.reply_text("❌ دریافت فهرست VIP با خطا مواجه شد؛ جزئیات در لاگ ثبت شد.")
        return
    if not items:
        await update.effective_message.reply_text("در حال حاضر عضویت VIP فعالی وجود ندارد.")
        return

    lines = ["👑 عضویت‌های فعال VIP", "━━━━━━━━━━━━━━━━━━"]
    for item in items[:35]:
        lines.append(f"• {item['telegram_id']} — {_membership_label(item)}")
    if len(items) > 35:
        lines.append(f"و {len(items) - 35} عضویت دیگر در فهرست وجود دارد.")
    await update.effective_message.reply_text("\n".join(lines))



async def vip_invite(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """صدور/ارسال مجدد لینک دعوت برای یک عضویت فعال."""
    admin_id = _admin_id(update)
    if admin_id is None:
        await update.effective_message.reply_text("⛔️ دسترسی فقط برای ادمین سامانه.")
        return
    if len(context.args or []) != 1:
        await update.effective_message.reply_text("فرمت: /vip_invite <telegram_id>")
        return
    try:
        telegram_id = int(context.args[0])
        if telegram_id <= 0:
            raise ValueError("شناسه تلگرام نامعتبر است.")
        item = vip.get_active(telegram_id)
        if not item:
            await update.effective_message.reply_text("برای این کاربر عضویت VIP فعالی پیدا نشد.")
            return
    except (TypeError, ValueError) as exc:
        await update.effective_message.reply_text(f"⚠️ {exc}")
        return
    except Exception:
        logger.exception("VipInviteLookupFailed")
        await update.effective_message.reply_text("❌ دریافت عضویت با خطا مواجه شد؛ جزئیات در لاگ ثبت شد.")
        return

    result = await vip_group.issue_invite(context.bot, item, force=True)
    messages = {
        "sent": "✅ لینک دعوت تازه به‌صورت خصوصی ارسال شد.",
        "already_member": "✅ کاربر همین حالا عضو گروه VIP است؛ لینک تازه لازم نیست.",
        "disabled": "⚠️ شناسه گروه VIP تنظیم نشده است.",
        "failed": "❌ عملیات دعوت ناموفق بود؛ خطا در لاگ ثبت شد.",
        "inactive": "⚠️ این دوره‌ی عضویت دیگر فعال نیست.",
        "already_sent": "ℹ️ لینک معتبر قبلی از قبل ارسال شده است.",
    }
    await update.effective_message.reply_text(messages.get(result, "عملیات دعوت انجام نشد."))
