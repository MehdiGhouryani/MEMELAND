"""جاب‌های زمان‌بندی‌شده (JobQueue)."""
import time
from datetime import datetime, timedelta, timezone

from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from signal_bot.config import settings
from signal_bot.logger import logger
from signal_bot.site import auth as site_auth
from signal_bot.site import vip as site_vip
from signal_bot.services import vip_group


def _vip_parse_expiry(value: str) -> datetime:
    """تبدیل زمان ذخیره‌شده‌ی VIP به UTC."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


async def _vip_display_name(bot, telegram_id: int):
    """نام تلگرامی کاربر را برای پیام ادمین‌ها می‌خواند؛ شکست آن مانع اعلان نیست."""
    try:
        chat = await bot.get_chat(chat_id=telegram_id)
    except Exception:
        return None

    parts = [
        getattr(chat, "first_name", None),
        getattr(chat, "last_name", None),
    ]
    name = " ".join(str(part).strip() for part in parts if part and str(part).strip())
    if name:
        return name
    username = getattr(chat, "username", None)
    return f"@{username}" if username else None


def _vip_record_notify_failure(membership_id: int, telegram_id: int,
                               purpose: str, target: str, error: Exception):
    """شکست اعلان را ثبت می‌کند، اما آن را قفل نمی‌کند تا جاب دوباره تلاش کند."""
    error_text = str(error).replace(chr(10), " ")[:350]
    detail = f"purpose={purpose}; target={target}; error={error_text}"
    try:
        site_vip.log_event(
            membership_id, telegram_id, "notify_failed",
            detail=detail, actor=0,
        )
    except Exception as event_error:
        logger.error(
            f"VipNotifyFailEventError: uid={telegram_id} mid={membership_id} "
            f"target={target} error={event_error}"
        )
    logger.error(
        f"VipNotifyFail: uid={telegram_id} mid={membership_id} "
        f"purpose={purpose} target={target} error={error_text}"
    )


async def vip_expiry_job(context: ContextTypes.DEFAULT_TYPE):
    """هشدار ۳روزه و اعلان انقضای VIP؛ تمام دسترسی SQL از site.vip عبور می‌کند."""
    started = time.monotonic()
    now = datetime.now(timezone.utc)
    checked = 0
    warned = 0
    expired = 0
    failed = 0

    try:
        admin_ids = site_auth.get_admin_ids()
    except Exception as error:
        logger.error("VipAdminAudienceLoadError: %s", error)
        admin_ids = []
        for raw_id in settings.ADMIN_IDS:
            try:
                admin_id = int(raw_id)
                if admin_id > 0 and admin_id not in admin_ids:
                    admin_ids.append(admin_id)
            except (TypeError, ValueError, OverflowError):
                continue

    try:
        # lazy-expiry در هر مسیر دیگری هم رویداد pending می‌سازد؛ این فراخوانی
        # عضویت‌های سررسیدشده‌ای را که هنوز خوانده نشده‌اند نیز پوشش می‌دهد.
        expired = site_vip.expire_due_memberships(now=now)
        pending_expiry = site_vip.list_pending_expiry_notifications()
        active_members = site_vip.list_active_for_notifications()
        pending_group_removals = site_vip.list_pending_group_removals()
        pending_invites = site_vip.list_active_missing_invite()
    except Exception as error:
        logger.error(f"VipJobLoadError: error={error}")
        return

    # عملیات گروهی فقط وقتی VIP_GROUP_ID تنظیم شده باشد انجام می‌شود.
    if vip_group.group_enabled():
        for member in pending_group_removals:
            result = await vip_group.remove_membership(context.bot, member)
            if result == "removed":
                logger.info(
                    "VipGroupRemovalReconciled: uid=%s mid=%s",
                    member["telegram_id"], member["id"],
                )

        # ارسال ناموفق لینک دعوت در grant/extend در اجرای بعدی دوباره تلاش می‌شود.
        for member in pending_invites:
            await vip_group.issue_invite(context.bot, member)

    # اعلان انقضا برای هر گیرنده جداگانه قفل می‌شود تا شکست یک گیرنده
    # باعث ارسال تکراری پیام به گیرنده‌های موفق نشود.
    for member in pending_expiry:
        membership_id = int(member["id"])
        telegram_id = int(member["telegram_id"])
        display_name = await _vip_display_name(context.bot, telegram_id) if admin_ids else None

        grace_hours = max(0, int(settings.VIP_GRACE_HOURS))
        user_text = "زمان پایان اشتراک VIP شما فرا رسیده است."
        if grace_hours:
            user_text += (
                f"\nدسترسی VIP شما تا {grace_hours} ساعت آینده در مهلت ارفاق باقی می‌ماند "
                "و پس از آن غیرفعال می‌شود."
            )
        targets = [("user", telegram_id, user_text)]
        admin_text = f"اشتراک VIP کاربر {telegram_id}"
        if display_name:
            admin_text += f" ({display_name})"
        admin_text += " به زمان پایان رسید."
        if grace_hours:
            admin_text += (
                f" مهلت ارفاق دسترسی: {grace_hours} ساعت؛ پس از آن وضعیت غیرفعال می‌شود."
            )
        targets.extend(
            (f"admin:{admin_id}", admin_id, admin_text)
            for admin_id in admin_ids
        )

        for target_key, chat_id, message_text in targets:
            marker = f"target={target_key}"
            try:
                if site_vip.has_event(
                    membership_id, "expired_notified", detail=marker
                ):
                    continue

                # ترتیب عمدی است: ارسال موفق، سپس ثبت قفل تحویل.
                await context.bot.send_message(chat_id=chat_id, text=message_text)
                site_vip.log_event(
                    membership_id, telegram_id, "expired_notified",
                    detail=marker, actor=0,
                )
            except Exception as error:
                failed += 1
                _vip_record_notify_failure(
                    membership_id, telegram_id, "expiry", target_key, error
                )

        try:
            all_targets_sent = all(
                site_vip.has_event(
                    membership_id,
                    "expired_notified",
                    detail=f"target={target_key}",
                )
                for target_key, _, _ in targets
            )
            if all_targets_sent and not site_vip.has_event(
                membership_id, "expiry_notifications_complete"
            ):
                site_vip.log_event(
                    membership_id, telegram_id, "expiry_notifications_complete",
                    detail="all_targets_sent", actor=0,
                )
                logger.info(
                    f"VipExpireNotify: uid={telegram_id} mid={membership_id} "
                    f"admins={len(admin_ids)} sent=ok"
                )
        except Exception as error:
            failed += 1
            _vip_record_notify_failure(
                membership_id, telegram_id, "expiry_finalize", "system", error
            )

    # هشدار فقط برای عضویت‌های active؛ membership-level event همان قفل one-shot است.
    warn_days = set()
    for value in settings.VIP_WARN_DAYS:
        try:
            days = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if days > 0:
            warn_days.add(days)

    for member in active_members:
        checked += 1
        membership_id = int(member["id"])
        telegram_id = int(member["telegram_id"])
        try:
            expires_at = _vip_parse_expiry(member["expires_at"])
        except (TypeError, ValueError, OverflowError) as error:
            failed += 1
            logger.error(
                f"VipExpiryParseError: uid={telegram_id} mid={membership_id} error={error}"
            )
            continue

        remaining = (expires_at - now).total_seconds() / 86400
        if remaining <= 0:
            continue

        # اگر جاب در روز سوم اجرا نشد، هشدار در اولین اجرای بعدی تا پیش از
        # انقضا ارسال می‌شود؛ یک رویداد برای هر آستانه جلوی تکرار را می‌گیرد.
        bucket = next(
            (days for days in sorted(warn_days) if remaining <= days),
            None,
        )
        if bucket is None:
            continue

        event_name = f"warn_{bucket}d"
        try:
            if site_vip.has_event(membership_id, event_name):
                continue

            bucket_fa = str(bucket).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
            if remaining < bucket:
                message_text = (
                    f"⏳ کمتر از {bucket_fa} روز تا پایان اشتراک VIP شما باقی مانده است."
                )
            else:
                message_text = (
                    f"⏳ اشتراک VIP شما تا {bucket_fa} روز دیگر به پایان می‌رسد."
                )
            # ترتیب حیاتی: اول پیام، بعد رویداد؛ خطا قفل هشدار ایجاد نمی‌کند.
            await context.bot.send_message(
                chat_id=telegram_id,
                text=message_text,
            )
            site_vip.log_event(
                membership_id, telegram_id, event_name,
                detail=f"days={bucket}", actor=0,
            )
            warned += 1
            logger.info(
                f"VipWarn: uid={telegram_id} days={bucket} sent=ok mid={membership_id}"
            )
        except Exception as error:
            failed += 1
            _vip_record_notify_failure(
                membership_id, telegram_id, event_name, "user", error
            )

    elapsed_ms = int((time.monotonic() - started) * 1000)
    logger.info(
        f"VipJobRun: checked={checked} warned3={warned} "
        f"expired={expired} failed={failed} ms={elapsed_ms}"
    )
