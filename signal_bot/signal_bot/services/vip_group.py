"""یکپارچه‌سازی امن ورود و خروج عضویت VIP با گروه تلگرام؛ بدون وابستگی گروهی در صورت خاموش بودن تنظیم."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from signal_bot.site import app_settings, vip as vip_service

logger = logging.getLogger(__name__)

# جلوگیری از ساخت چند لینک یا اجرای هم‌زمان ban/unban برای یک دوره‌ی اشتراک.
_ACTION_LOCKS = {}


def _membership_lock(membership_id: int):
    return _ACTION_LOCKS.setdefault(int(membership_id), asyncio.Lock())


def _configured_group_id():
    raw = str(app_settings.get("vip_group_id", "") or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return raw


def group_enabled() -> bool:
    return _configured_group_id() is not None


def _record_failure(membership, purpose: str, error: Exception):
    detail = f"purpose={purpose}; error={str(error).replace(chr(10), ' ')[:350]}"
    try:
        vip_service.log_event(
            membership["id"], membership["telegram_id"],
            "group_action_failed", detail=detail, actor=0,
        )
    except Exception as log_error:
        logger.error(
            "VipGroupFailureEventError: mid=%s uid=%s purpose=%s error=%s",
            membership.get("id"), membership.get("telegram_id"), purpose, log_error,
        )
    logger.error(
        "VipGroupActionFailed: mid=%s uid=%s purpose=%s error=%s",
        membership.get("id"), membership.get("telegram_id"), purpose, error,
    )


async def issue_invite(bot, membership: dict, force: bool = False) -> str:
    """دعوت تک‌مصرف؛ عضویت واقعی را می‌سنجد و لینک منقضی/مصرف‌شده را دوباره صادر می‌کند."""
    group_id = _configured_group_id()
    if group_id is None:
        return "disabled"
    if bot is None:
        _record_failure(membership, "invite_bot_unavailable", RuntimeError("bot unavailable"))
        return "failed"

    membership_id = int(membership["id"])
    async with _membership_lock(membership_id):
        telegram_id = int(membership["telegram_id"])
        try:
            current = vip_service.get_membership(membership_id)
            if not current or current.get("status") != "active":
                return "inactive"

            # خطای API را «عضو نیست» فرض نمی‌کنیم تا دعوت بی‌مورد ساخته نشود.
            chat_member = await bot.get_chat_member(chat_id=group_id, user_id=telegram_id)
            if _is_member(chat_member):
                vip_service.record_group_join(telegram_id)
                return "already_member"

            recent_invite = vip_service.has_recent_event(membership_id, "invite_issued", 48)
            left_after_invite = vip_service.has_event_after(
                membership_id, "left", "invite_issued"
            )
            if recent_invite and not left_after_invite and not force:
                return "already_sent"

            old_link = current.get("tg_invite_link")
            if old_link:
                try:
                    await bot.revoke_chat_invite_link(
                        chat_id=group_id, invite_link=old_link
                    )
                except Exception as revoke_error:
                    logger.warning(
                        "VipInviteRevokeSkipped: uid=%s mid=%s error=%s",
                        telegram_id, membership_id, revoke_error,
                    )

            invite = await bot.create_chat_invite_link(
                chat_id=group_id,
                member_limit=1,
                expire_date=datetime.now(timezone.utc) + timedelta(hours=48),
            )
            invite_link = getattr(invite, "invite_link", None)
            if not invite_link:
                raise RuntimeError("Telegram did not return an invite link")

            vip_service.store_invite_link(membership_id, telegram_id, invite_link)
            await bot.send_message(
                chat_id=telegram_id,
                text=(
                    "👑 عضویت VIP شما فعال است.\n"
                    "برای ورود دوباره به گروه، از لینک اختصاصی زیر استفاده کنید "
                    "(معتبر تا ۴۸ ساعت):\n"
                    f"{invite_link}"
                ),
            )
            vip_service.log_event(
                membership_id, telegram_id, "invite_issued",
                detail=("manual_reissue" if force else "reissued_or_initial")
                + "; member_limit=1; expires_in=48h",
                actor=0,
            )
            logger.info(
                "VipInviteIssued: uid=%s mid=%s group=%s member_limit=1 force=%s",
                telegram_id, membership_id, group_id, force,
            )
            return "sent"
        except Exception as error:
            _record_failure(membership, "invite_issue_or_delivery", error)
            return "failed"


async def remove_membership(bot, membership: dict) -> str:
    """خروج از گروه با الگوی ban/unban؛ وضعیت VIP مستقل از خطای تلگرام باقی می‌ماند."""
    group_id = _configured_group_id()
    if group_id is None:
        return "disabled"
    if bot is None:
        _record_failure(membership, "remove_bot_unavailable", RuntimeError("bot unavailable"))
        return "failed"

    membership_id = int(membership["id"])
    telegram_id = int(membership["telegram_id"])
    if membership.get("status") not in ("expired", "revoked"):
        return "not_applicable"

    async with _membership_lock(membership_id):
        try:
            if vip_service.has_event(membership_id, "removed"):
                return "already_removed"
            await bot.ban_chat_member(chat_id=group_id, user_id=telegram_id)
            await bot.unban_chat_member(
                chat_id=group_id, user_id=telegram_id, only_if_banned=True
            )
            vip_service.record_group_removed(membership_id, telegram_id)
            logger.info(
                "VipGroupRemoved: uid=%s mid=%s group=%s",
                telegram_id, membership_id, group_id,
            )
            return "removed"
        except Exception as error:
            _record_failure(membership, "ban_then_unban", error)
            return "failed"


async def _matches_configured_group(bot, chat_id: int) -> bool:
    configured = _configured_group_id()
    if configured is None:
        return False
    if isinstance(configured, int):
        return int(chat_id) == configured
    try:
        configured_chat = await bot.get_chat(chat_id=configured)
        return int(configured_chat.id) == int(chat_id)
    except Exception as error:
        logger.warning("VipGroupResolveFailed: configured=%s error=%s", configured, error)
        return False


def _is_member(chat_member) -> bool:
    status = getattr(chat_member, "status", None)
    if status in ("member", "administrator", "creator"):
        return True
    return status == "restricted" and bool(getattr(chat_member, "is_member", False))


async def handle_chat_member_update(update, context):
    """ثبت زمان ورود واقعی؛ فقط تغییر عضویت در گروه تنظیم‌شده و برای VIP فعال."""
    change = getattr(update, "chat_member", None)
    if not change or not group_enabled():
        return
    if not await _matches_configured_group(context.bot, change.chat.id):
        return

    old_member = change.old_chat_member
    new_member = change.new_chat_member
    was_member = _is_member(old_member)
    is_member = _is_member(new_member)
    if was_member == is_member:
        return

    user = getattr(new_member, "user", None) or getattr(old_member, "user", None)
    if not user or getattr(user, "is_bot", False):
        return

    try:
        if is_member:
            membership = vip_service.record_group_join(user.id)
            if membership:
                logger.info(
                    "VipGroupJoined: uid=%s mid=%s group=%s",
                    user.id, membership["id"], change.chat.id,
                )
        else:
            recorded = vip_service.record_group_leave(user.id)
            if recorded:
                logger.info(
                    "VipGroupLeft: uid=%s group=%s subscription=active",
                    user.id, change.chat.id,
                )
    except Exception as error:
        logger.error("VipGroupMembershipRecordFailed: uid=%s error=%s", user.id, error)
