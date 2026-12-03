"""دستورات مدیریتی دستی اشتراک VIP؛ دسترسی فقط برای ADMIN_IDS است."""
from datetime import datetime

from telegram import Update, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from signal_bot.config import settings
from signal_bot.site import vip
from signal_bot.site import auth as site_auth
from signal_bot.services import vip_group
from signal_bot.logger import logger
from signal_bot.keyboards.keyboards import btn
from signal_bot.utils import esc


async def _require_vip_feature(update: Update) -> bool:
    """Honor the central VIP kill switch for both callbacks and direct commands."""
    from signal_bot.site.feature_controls import is_enabled
    if is_enabled("bot.admin.vip"):
        return True
    message = update.effective_message
    if message:
        await message.reply_text("⏸ مدیریت اشتراک VIP در حال حاضر توسط مدیر غیرفعال شده است.")
    return False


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
    if not await _require_vip_feature(update):
        return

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
    if not await _require_vip_feature(update):
        return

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
    if not await _require_vip_feature(update):
        return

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
    if not await _require_vip_feature(update):
        return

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
    if not await _require_vip_feature(update):
        return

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


# ── پنل یکپارچه‌ی مدیریت اشتراک VIP در بات ──────────────────────────────

_VIP_STATUS_LABELS = {
    "all": "همه",
    "active": "فعال",
    "expired": "منقضی",
    "revoked": "لغوشده",
    "pending": "در انتظار",
}
_VIP_GROUP_LABELS = {
    "member": "عضو گروه",
    "left": "خارج‌شده",
    "removed": "حذف‌شده",
    "invited": "دعوت‌شده",
    "not_joined": "هنوز وارد نشده",
    "unknown": "نامشخص",
}
_VIP_EVENT_LABELS = {
    "granted": "اشتراک اعطا شد",
    "renewed": "اشتراک تمدید شد",
    "revoked": "اشتراک لغو شد",
    "expired": "اشتراک منقضی شد",
    "expiry_notification_pending": "اعلان انقضا در صف قرار گرفت",
    "expiry_notifications_superseded": "اعلان انقضا با تمدید جدید لغو شد",
    "expiry_notifications_complete": "اعلان‌های انقضا تکمیل شد",
    "expired_notified": "اعلان انقضا ارسال شد",
    "warn_3d": "هشدار سه‌روزه ارسال شد",
    "invite_issued": "لینک دعوت صادر شد",
    "joined": "عضویت در گروه ثبت شد",
    "rejoined": "ورود مجدد به گروه ثبت شد",
    "left": "کاربر گروه را ترک کرد",
    "removed": "کاربر از گروه حذف شد",
}


def build_admin_vip_view(status="all", query="", page=1):
    """ساخت نمای فهرست VIP از همان داده‌ای که پنل وب‌اپ مصرف می‌کند."""
    status = status if status in _VIP_STATUS_LABELS else "all"
    query = str(query or "").strip()
    result = vip.list_admin_memberships(
        status=status, query=query, page=page, page_size=4
    )
    summary = result["summary"]
    lines = [
        "<b>👑 مدیریت اشتراک VIP</b>",
        "━━━━━━━━━━━━━━━━━━",
        (
            f"فعال: <b>{summary['active']}</b>  ·  "
            f"منقضی: <b>{summary['expired']}</b>  ·  "
            f"لغوشده: <b>{summary['revoked']}</b>"
        ),
        f"فیلتر: <b>{_VIP_STATUS_LABELS[status]}</b>"
        + (f"  ·  جست‌وجو: <code>{esc(query)}</code>" if query else ""),
        "",
    ]
    rows = []

    for item in result["items"]:
        uid = int(item["telegram_id"])
        membership_id = int(item["id"])
        try:
            display_name, username = site_auth._resolve_identity(uid)
        except Exception:
            display_name, username = None, None
        identity = display_name or (f"@{username}" if username else f"کاربر {uid}")
        status_label = _VIP_STATUS_LABELS.get(item["status"], item["status"])
        group_label = _VIP_GROUP_LABELS.get(item.get("group_status"), "نامشخص")
        lines.append(
            f"• <b>{esc(identity)}</b>  ·  <code>{uid}</code>\n"
            f"  {_membership_label(item)}\n"
            f"  وضعیت: <b>{status_label}</b>  ·  گروه: {group_label}"
        )
        rows.append([btn(
            f"📄 جزئیات {uid} · دوره #{membership_id}",
            f"adm_vip_detail_{membership_id}",
        )])
        if item["status"] == "active":
            rows.append([
                btn("➕ تمدید", f"adm_vip_extend_{uid}"),
                btn("✉️ دعوت", f"adm_vip_invite_{uid}"),
                btn("⛔ لغو", f"adm_vip_revoke_{uid}"),
            ])
        lines.append("")

    if not result["items"]:
        lines.append("موردی مطابق این فیلتر پیدا نشد.\n")

    rows.append([
        btn("همه", "adm_vip_status_all"),
        btn("فعال", "adm_vip_status_active"),
    ])
    rows.append([
        btn("منقضی", "adm_vip_status_expired"),
        btn("لغوشده", "adm_vip_status_revoked"),
        btn("در انتظار", "adm_vip_status_pending"),
    ])
    rows.append([
        btn("➕ اعطای VIP", "adm_vip_grant"),
        btn("🔎 جست‌وجو", "adm_vip_search"),
        btn("🧹 پاک‌کردن جست‌وجو", "adm_vip_clear"),
    ])

    page = result["page"]
    pages = result["pages"]
    if pages > 1:
        nav = []
        if page > 1:
            nav.append(btn("◀️ قبلی", f"adm_vip_page_{page - 1}"))
        nav.append(btn(f"{page}/{pages}", "adm_vip"))
        if page < pages:
            nav.append(btn("بعدی ▶️", f"adm_vip_page_{page + 1}"))
        rows.append(nav)
    rows.append([btn("🔙 پنل ادمین", "menu_admin")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def build_admin_vip_detail(membership_id):
    """نمای جزئیات و تاریخچه‌ی دوره‌ی VIP."""
    item = vip.get_membership(membership_id)
    if not item:
        raise ValueError("دوره‌ی VIP پیدا نشد.")
    uid = int(item["telegram_id"])
    try:
        display_name, username = site_auth._resolve_identity(uid)
    except Exception:
        display_name, username = None, None
    identity = display_name or (f"@{username}" if username else f"کاربر {uid}")
    status_label = _VIP_STATUS_LABELS.get(item["status"], item["status"])
    lines = [
        "<b>📄 جزئیات اشتراک VIP</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"کاربر: <b>{esc(identity)}</b>",
        f"شناسه تلگرام: <code>{uid}</code>",
        f"دوره: <code>#{item['id']}</code>  ·  پلن: <b>{esc(item['plan_key'])}</b>",
        f"وضعیت: <b>{status_label}</b>",
        f"شروع: <code>{esc(item['started_at'] or '—')}</code>",
        f"پایان: <code>{esc(item['expires_at'] or 'مادام‌العمر')}</code>",
        f"مدت باقی‌مانده: <b>{item.get('days_remaining') if item.get('days_remaining') is not None else 'بدون انقضا'}</b>",
        "",
        "<b>تاریخچه‌ی اخیر</b>",
    ]
    events = vip.list_membership_events(membership_id, limit=8)
    if not events:
        lines.append("هنوز رویدادی ثبت نشده است.")
    for event in events:
        label = _VIP_EVENT_LABELS.get(event["event"], event["event"])
        stamp = (event.get("created_at") or "")[:16].replace("T", " ")
        lines.append(f"• {esc(label)}  <code>{esc(stamp)}</code>")
        if event.get("detail"):
            lines.append(f"  <i>{esc(event['detail'][:100])}</i>")

    rows = []
    if item["status"] == "active":
        rows.append([
            btn("➕ تمدید", f"adm_vip_extend_{uid}"),
            btn("✉️ ارسال دعوت", f"adm_vip_invite_{uid}"),
            btn("⛔ لغو اشتراک", f"adm_vip_revoke_{uid}"),
        ])
    rows.append([btn("🔙 بازگشت به فهرست", "adm_vip")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def _vip_cancel_markup():
    return InlineKeyboardMarkup([[btn("لغو و بازگشت", "adm_vip")]])


def _parse_vip_callback_int(data, prefix, maximum=2**63 - 1):
    """خواندن امن شناسه/صفحه از callback_data ورودی تلگرام."""
    if not isinstance(data, str) or not data.startswith(prefix):
        return None
    raw = data[len(prefix):]
    if not raw or not raw.isdecimal() or len(raw) > 19:
        return None
    value = int(raw)
    return value if 1 <= value <= maximum else None


async def _show_admin_vip_list(q, context, *, status=None, query=None, page=None):
    if status is not None:
        context.chat_data["vip_admin_status"] = status
    if query is not None:
        context.chat_data["vip_admin_query"] = query
    if page is not None:
        context.chat_data["vip_admin_page"] = page
    status = context.chat_data.get("vip_admin_status", "all")
    query = context.chat_data.get("vip_admin_query", "")
    page = context.chat_data.get("vip_admin_page", 1)
    try:
        text, keyboard = build_admin_vip_view(status, query, page)
    except ValueError as error:
        await q.answer(str(error), show_alert=True)
        return
    except Exception:
        logger.exception("VipAdminListFailed")
        await q.answer("❌ دریافت فهرست VIP ناموفق بود.", show_alert=True)
        return
    await q.edit_message_text(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)


async def vip_admin_callback(update, context, q, user, data):
    """مسیریاب callbackهای پنل VIP؛ مجوز فقط برای مدیر سامانه است."""
    if _admin_id(update) is None:
        await q.answer("⛔️ دسترسی مدیریت VIP ندارید.", show_alert=True)
        return

    if data == "adm_vip":
        # دکمه‌ی بازگشت/لغو باید مرحله‌ی ورودی جاری را هم پاک کند؛ وگرنه
        # متن بعدی ادمین ممکن است ناخواسته به‌عنوان days یا Telegram ID مصرف شود.
        if context.chat_data.get("step") in {
            "vip_grant_input", "vip_extend_input", "vip_search_input"
        }:
            context.chat_data.pop("step", None)
            context.chat_data.pop("vip_target_id", None)
        await _show_admin_vip_list(q, context, page=1)
    elif data.startswith("adm_vip_status_"):
        status = data.rsplit("_", 1)[-1]
        if status not in _VIP_STATUS_LABELS:
            await q.answer("فیلتر وضعیت نامعتبر است.", show_alert=True)
            return
        context.chat_data.pop("step", None)
        context.chat_data.pop("vip_target_id", None)
        await _show_admin_vip_list(q, context, status=status, page=1)
    elif data == "adm_vip_clear":
        await _show_admin_vip_list(q, context, query="", page=1)
    elif data.startswith("adm_vip_page_"):
        page = _parse_vip_callback_int(data, "adm_vip_page_", maximum=2**31 - 1)
        if page is None:
            await q.answer("شماره صفحه نامعتبر است.", show_alert=True)
            return
        await _show_admin_vip_list(q, context, page=page)
    elif data == "adm_vip_grant":
        context.chat_data["step"] = "vip_grant_input"
        await q.edit_message_text(
            "<b>➕ اعطای اشتراک VIP</b>\nشناسه تلگرام و تعداد روز را با فاصله بفرست.\n"
            "نمونه: <code>123456789 30</code>",
            reply_markup=_vip_cancel_markup(), parse_mode=ParseMode.HTML,
        )
    elif data == "adm_vip_search":
        context.chat_data["step"] = "vip_search_input"
        await q.edit_message_text(
            "<b>🔎 جست‌وجوی عضو VIP</b>\nشناسه عددی تلگرام را بفرست.",
            reply_markup=_vip_cancel_markup(), parse_mode=ParseMode.HTML,
        )
    elif data.startswith("adm_vip_detail_"):
        membership_id = _parse_vip_callback_int(data, "adm_vip_detail_")
        if membership_id is None:
            await q.answer("شناسه‌ی دوره نامعتبر است.", show_alert=True)
            return
        try:
            text, keyboard = build_admin_vip_detail(membership_id)
        except ValueError as error:
            await q.answer(str(error), show_alert=True)
            return
        await q.edit_message_text(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)
    elif data.startswith("adm_vip_extend_"):
        target_id = _parse_vip_callback_int(data, "adm_vip_extend_")
        if target_id is None:
            await q.answer("شناسه‌ی کاربر نامعتبر است.", show_alert=True)
            return
        context.chat_data["vip_target_id"] = target_id
        context.chat_data["step"] = "vip_extend_input"
        await q.edit_message_text(
            f"<b>➕ تمدید اشتراک</b>\nشناسه کاربر: <code>{target_id}</code>\n"
            "تعداد روز اضافه را بفرست.",
            reply_markup=_vip_cancel_markup(), parse_mode=ParseMode.HTML,
        )
    elif data.startswith("adm_vip_revoke_yes_"):
        target_id = _parse_vip_callback_int(data, "adm_vip_revoke_yes_")
        if target_id is None:
            await q.answer("شناسه‌ی کاربر نامعتبر است.", show_alert=True)
            return
        try:
            item = vip.revoke(
                target_id, granted_by=user.id, reason="manual revoke via VIP admin panel"
            )
            result = await vip_group.remove_membership(context.bot, item)
            note = "خروج از گروه انجام شد." if result == "removed" else (
                "خروج گروهی در صف تلاش مجدد قرار گرفت." if result == "failed"
                else "وضعیت گروه نیاز به اقدام دیگری ندارد."
            )
            await q.answer("اشتراک لغو شد.")
            await _show_admin_vip_list(q, context, page=1)
            await context.bot.send_message(
                chat_id=q.message.chat_id,
                text=f"✅ اشتراک VIP کاربر <code>{target_id}</code> لغو شد. {note}",
                parse_mode=ParseMode.HTML,
            )
        except (ValueError, Exception) as error:
            logger.exception("VipPanelRevokeFailed")
            await q.answer(f"لغو ناموفق بود: {str(error)[:150]}", show_alert=True)
    elif data.startswith("adm_vip_revoke_"):
        target_id = _parse_vip_callback_int(data, "adm_vip_revoke_")
        if target_id is None:
            await q.answer("شناسه‌ی کاربر نامعتبر است.", show_alert=True)
            return
        await q.edit_message_text(
            f"⚠️ <b>لغو اشتراک VIP</b>\nمطمئنی اشتراک کاربر <code>{target_id}</code> لغو شود؟",
            reply_markup=InlineKeyboardMarkup([[
                btn("✅ بله، لغو شود", f"adm_vip_revoke_yes_{target_id}"),
                btn("انصراف", "adm_vip"),
            ]]),
            parse_mode=ParseMode.HTML,
        )
    elif data.startswith("adm_vip_invite_"):
        target_id = _parse_vip_callback_int(data, "adm_vip_invite_")
        if target_id is None:
            await q.answer("شناسه‌ی کاربر نامعتبر است.", show_alert=True)
            return
        try:
            item = vip.get_active(target_id)
            if not item:
                await q.answer("اشتراک فعال پیدا نشد.", show_alert=True)
                return
            result = await vip_group.issue_invite(context.bot, item, force=True)
            messages = {
                "sent": "✅ لینک دعوت تازه به‌صورت خصوصی ارسال شد.",
                "already_member": "✅ کاربر هم‌اکنون عضو گروه VIP است.",
                "disabled": "⚠️ شناسه گروه VIP تنظیم نشده است.",
                "failed": "❌ صدور یا ارسال دعوت ناموفق بود؛ جاب مجدداً تلاش می‌کند.",
                "inactive": "⚠️ عضویت دیگر فعال نیست.",
                "already_sent": "ℹ️ لینک دعوت معتبر قبلی از قبل ارسال شده است.",
            }
            await q.answer(messages.get(result, "عملیات انجام شد."), show_alert=True)
        except Exception as error:
            logger.exception("VipPanelInviteFailed")
            await q.answer(f"عملیات دعوت ناموفق بود: {str(error)[:120]}", show_alert=True)


async def handle_step_vip_grant(update, context, user, text):
    admin_id = _admin_id(update)
    if admin_id is None:
        context.chat_data.pop("step", None)
        await update.message.reply_text("⛔️ دسترسی مدیریت VIP ندارید.")
        return
    parts = text.split()
    if len(parts) != 2:
        await update.message.reply_text("فرمت درست: شناسه تلگرام و تعداد روز؛ نمونه: 123456789 30")
        return
    try:
        telegram_id, days = int(parts[0]), int(parts[1])
        item = vip.grant(telegram_id, days, granted_by=admin_id)
        invite_result = await vip_group.issue_invite(context.bot, item)
    except (TypeError, ValueError) as error:
        await update.message.reply_text(f"⚠️ {error}")
        return
    except Exception:
        logger.exception("VipPanelGrantFailed")
        await update.message.reply_text("❌ اعطای اشتراک انجام نشد؛ جزئیات در لاگ ثبت شد.")
        return
    context.chat_data.pop("step", None)
    context.chat_data.pop("vip_target_id", None)
    suffix = " لینک دعوت برای کاربر ارسال شد." if invite_result == "sent" else (
        " ارسال دعوت ناموفق بود؛ جاب بعداً تلاش می‌کند." if invite_result == "failed" else ""
    )
    await update.message.reply_text(
        f"✅ اشتراک VIP برای {telegram_id} ثبت شد. {_membership_label(item)}{suffix}",
        reply_markup=_vip_cancel_markup(),
    )


async def handle_step_vip_extend(update, context, user, text):
    admin_id = _admin_id(update)
    if admin_id is None:
        context.chat_data.pop("step", None)
        await update.message.reply_text("⛔️ دسترسی مدیریت VIP ندارید.")
        return
    target_id = context.chat_data.get("vip_target_id")
    if not target_id:
        context.chat_data.pop("step", None)
        await update.message.reply_text("شناسه کاربر برای تمدید موجود نیست؛ دوباره از فهرست انتخاب کن.")
        return
    try:
        days = int(text)
        item = vip.extend(int(target_id), days, granted_by=admin_id)
        invite_result = await vip_group.issue_invite(context.bot, item)
    except (TypeError, ValueError) as error:
        await update.message.reply_text(f"⚠️ {error}")
        return
    except Exception:
        logger.exception("VipPanelExtendFailed")
        await update.message.reply_text("❌ تمدید اشتراک انجام نشد؛ جزئیات در لاگ ثبت شد.")
        return
    context.chat_data.pop("step", None)
    context.chat_data.pop("vip_target_id", None)
    suffix = " لینک دعوت تازه ارسال شد." if invite_result == "sent" else (
        " ارسال دعوت ناموفق بود؛ جاب دوباره تلاش می‌کند." if invite_result == "failed" else ""
    )
    await update.message.reply_text(
        f"✅ اشتراک VIP کاربر {target_id} تمدید شد. {_membership_label(item)}{suffix}",
        reply_markup=_vip_cancel_markup(),
    )


async def handle_step_vip_search(update, context, user, text):
    if _admin_id(update) is None:
        context.chat_data.pop("step", None)
        await update.message.reply_text("⛔️ دسترسی مدیریت VIP ندارید.")
        return
    query = text.strip()
    if not query.isdecimal() or len(query) > 32:
        await update.message.reply_text("فقط شناسه عددی تلگرام را بفرست.")
        return
    context.chat_data.pop("step", None)
    context.chat_data["vip_admin_query"] = query
    context.chat_data["vip_admin_page"] = 1
    body, keyboard = build_admin_vip_view(
        context.chat_data.get("vip_admin_status", "all"), query, 1
    )
    await update.message.reply_text(body, reply_markup=keyboard, parse_mode=ParseMode.HTML)
