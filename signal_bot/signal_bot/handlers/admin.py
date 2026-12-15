"""
دامنه ادمین: پنل مدیریت، تایید سیگنال‌ها، ثبت نتیجه، مدیریت متن واترمارک و لاگ‌های فشرده
"""
import secrets
from datetime import datetime, timedelta

from telegram import Update, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from signal_bot.config.settings import (
    SEP, ADMIN_IDS, RESULT_LABEL, CHANNEL_ID, SIGNAL_TYPE_LABELS
)
from signal_bot.db import users_repo, signals_repo, prize_repo, staff_repo, broadcast_repo
from signal_bot.services import scoring, access, results, site_sync, image_upload
from signal_bot.site import auth as site_auth
from signal_bot.services.notify import safe_send_message, safe_send_photo
from signal_bot.keyboards.keyboards import (
    admin_kb, back_main_kb, approve_reject_kb, signal_result_kb, user_manage_kb, btn
)
from signal_bot.handlers.common import guard_callback
from signal_bot.logger import logger
from signal_bot.utils import esc


_FEATURE_GROUPS = {
    "main": "منوی اصلی",
    "caller": "منوی سیگنال‌دهنده",
    "admin": "ابزارهای پنل ادمین",
}


def _feature_group_keyboard():
    rows = [
        [btn("📱 منوی اصلی ربات", "adm_features_group_main", "primary")],
        [btn("🎙️ منوی سیگنال‌دهنده", "adm_features_group_caller", "primary")],
        [btn("⚙️ ابزارهای پنل ادمین", "adm_features_group_admin", "primary")],
        [btn("🧾 تاریخچه تغییرات", "adm_features_history", "primary")],
        [btn("🔙 بازگشت به پنل ادمین", "menu_admin", "primary")],
    ]
    return InlineKeyboardMarkup(rows)


def _feature_group_items(group_key):
    from signal_bot.site.feature_controls import FEATURE_CATALOG
    from signal_bot.services.bot_policy import RETIRED_FEATURES

    group = _FEATURE_GROUPS.get(group_key)
    if not group:
        return []
    return [
        item for item in FEATURE_CATALOG
        if item.get("surface") == "bot"
        and item.get("group") == group
        and not item.get("protected")
        and item["key"] not in RETIRED_FEATURES
    ]


def _build_feature_group_view(group_key):
    from signal_bot.site import feature_controls

    group = _FEATURE_GROUPS.get(group_key)
    if not group:
        raise ValueError("گروه قابلیت‌ها نامعتبر است.")
    items = _feature_group_items(group_key)
    if not items:
        raise ValueError("قابلیتی در این گروه تعریف نشده است.")

    lines = [
        f"<b>🧩 مدیریت قابلیت‌ها — {esc(group)}</b>",
        "نمایش و اجازه‌ی اجرا مستقل هستند. خاموش‌کردن اجرا، دسترسی واقعی قابلیت را هم متوقف می‌کند.",
        "",
    ]
    rows = []
    for item in items:
        state = feature_controls.get_feature_state(item["key"], "all")
        version = state["version"]
        visible = bool(state["visible"])
        enabled = bool(state["enabled"])
        lines.append(
            f"<b>{esc(item['title'])}</b>\n"
            f"نمایش: {'✅ قابل‌مشاهده' if visible else '🚫 پنهان'}  |  "
            f"عملکرد: {'🟢 فعال' if enabled else '⏸ غیرفعال'}"
        )
        rows.append([
            btn(
                "👁 پنهان کن" if visible else "👁 نمایش بده",
                f"adm_ft_v_{item['key']}_{version}",
                "primary",
            ),
            btn(
                "⏸ غیرفعال کن" if enabled else "▶ فعال کن",
                f"adm_ft_e_{item['key']}_{version}",
                "danger" if enabled else "success",
            ),
        ])
    lines.extend([
        "",
        "⚠️ دکمه‌های شروع، بازگشت، لغو و ورود پنل ادمین محافظت شده‌اند و در این فهرست قابل تغییر نیستند.",
    ])
    rows.append([btn("🔙 بازگشت به دسته‌بندی‌ها", "adm_features", "primary")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def _superadmin_feature_access(user):
    return bool(user and getattr(user, "id", None) is not None
                and site_auth._is_super_admin(getattr(user, "id", None)))


def _parse_feature_callback(data, prefix):
    payload = str(data or "")[len(prefix):]
    key, separator, version_text = payload.rpartition("_")
    if not separator or not version_text.isdecimal():
        return None, None
    try:
        version = int(version_text)
    except (TypeError, ValueError, OverflowError):
        return None, None
    return key, version


async def _show_feature_group(q, group_key, notice=None):
    try:
        text, markup = _build_feature_group_view(group_key)
    except ValueError:
        await q.edit_message_text(
            "گروه قابلیت‌ها نامعتبر است.",
            reply_markup=_feature_group_keyboard(),
        )
        return
    except Exception:
        logger.exception("FeatureControlBotViewFailed")
        await q.edit_message_text(
            "تنظیمات قابلیت‌ها موقتاً در دسترس نیست؛ وضعیت قبلی حفظ شده است.",
            reply_markup=_feature_group_keyboard(),
        )
        return
    if notice:
        text = f"⚠️ {esc(notice)}\n\n{text}"
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    guard = await guard_callback(update, context)
    if guard is None:
        return
    q, user, is_admin, is_vip_helper = guard
    data = q.data
    can_review = is_admin or is_vip_helper

    # مدیریت اشتراک VIP در همان سرویس مشترک وب‌اپ؛ callbackهای آن از adm_.* عبور می‌کنند.
    if data == "adm_vip" or data.startswith("adm_vip_"):
        from signal_bot.handlers import vip as vip_handlers
        await vip_handlers.vip_admin_callback(update, context, q, user, data)
        return

    # تنظیم دکمه‌ها و قابلیت‌ها: مخصوص شناسه‌های محیطی ADMIN_IDS، نه staff admin.
    if data == "adm_features":
        if not _superadmin_feature_access(user):
            await q.edit_message_text("⛔️ این بخش فقط برای سوپرادمین است.")
            return
        await q.edit_message_text(
            "<b>🧩 مدیریت قابلیت‌ها و دکمه‌ها</b>\n"
            "یک بخش را انتخاب کن. می‌توانی نمایش یک دکمه را مخفی کنی یا عملکرد آن را جداگانه متوقف کنی.\n\n"
            "این تنظیم‌ها در دیتابیس مشترک بات و وب‌اپ ذخیره می‌شوند.",
            reply_markup=_feature_group_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return

    if data == "adm_features_history":
        if not _superadmin_feature_access(user):
            await q.edit_message_text("⛔️ مشاهده تاریخچه فقط برای سوپرادمین مجاز است.")
            return
        from signal_bot.site import feature_controls
        try:
            items = feature_controls.list_feature_history(20)
        except feature_controls.FeatureControlUnavailable:
            logger.exception("FeatureControlHistoryBotViewFailed")
            await q.edit_message_text(
                "تاریخچه تغییرات فعلاً در دسترس نیست؛ تنظیمات فعلی دست‌نخورده باقی مانده‌اند.",
                reply_markup=_feature_group_keyboard(),
            )
            return

        lines = [
            "<b>🧾 تاریخچه تغییرات قابلیت‌ها</b>",
            "آخرین ۲۰ تغییر ثبت‌شده — اطلاعات از گزارش ممیزی دیتابیس خوانده شده است.",
            "",
        ]
        if not items:
            lines.append("هنوز تغییری در قابلیت‌ها ثبت نشده است.")
        else:
            for entry in items:
                details = entry.get("details") or {}
                before = details.get("before") or {}
                after = details.get("after") or {}
                item = feature_controls.FEATURE_BY_KEY.get(entry.get("key"), {})
                title = item.get("title") or entry.get("key") or "قابلیت نامشخص"
                audience = details.get("audience") or "all"
                before_text = (
                    f"نمایش {'روشن' if before.get('visible') else 'خاموش'} / "
                    f"اجرا {'روشن' if before.get('enabled') else 'خاموش'}"
                )
                after_text = (
                    f"نمایش {'روشن' if after.get('visible') else 'خاموش'} / "
                    f"اجرا {'روشن' if after.get('enabled') else 'خاموش'}"
                )
                lines.append(
                    f"<b>{esc(title)}</b>\n"
                    f"مخاطب: <code>{esc(audience)}</code> · مدیر: <code>{int(entry.get('updated_by') or 0)}</code>\n"
                    f"{esc(before_text)} ← {esc(after_text)}\n"
                    f"<i>{esc(entry.get('created_at') or '')}</i>"
                )
                lines.append("")
        await q.edit_message_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup([[
                btn("🔙 بازگشت به مدیریت قابلیت‌ها", "adm_features", "primary")
            ]]),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("adm_features_group_"):
        if not _superadmin_feature_access(user):
            await q.edit_message_text("⛔️ این بخش فقط برای سوپرادمین است.")
            return
        group_key = data[len("adm_features_group_"):]
        await _show_feature_group(q, group_key)
        return

    if data.startswith("adm_ft_cancel_"):
        if not _superadmin_feature_access(user):
            await q.edit_message_text("⛔️ دسترسی ندارید.")
            return
        group_key = data[len("adm_ft_cancel_"):]
        await _show_feature_group(q, group_key)
        return

    if data.startswith("adm_ft_confirm_e_") or data.startswith("adm_ft_v_") or data.startswith("adm_ft_e_"):
        if not _superadmin_feature_access(user):
            await q.edit_message_text("⛔️ دسترسی ندارید.")
            return

        from signal_bot.site import feature_controls
        is_confirm = data.startswith("adm_ft_confirm_e_")
        is_visible = data.startswith("adm_ft_v_")
        prefix = "adm_ft_confirm_e_" if is_confirm else "adm_ft_v_" if is_visible else "adm_ft_e_"
        feature_key, expected_version = _parse_feature_callback(data, prefix)
        item = feature_controls.FEATURE_BY_KEY.get(feature_key or "")
        if not item or item.get("surface") != "bot" or item.get("protected"):
            await q.edit_message_text("قابلیت نامعتبر یا محافظت‌شده است.")
            return

        group_key = next(
            (key for key, title in _FEATURE_GROUPS.items() if title == item.get("group")),
            None,
        )
        if not group_key:
            await q.edit_message_text("گروه قابلیت نامعتبر است.")
            return

        notice = None
        try:
            state = feature_controls.get_feature_state(feature_key, "all")
            if state["version"] != expected_version:
                raise feature_controls.FeatureControlConflict(
                    "وضعیت این دکمه تغییر کرده است؛ فهرست تازه شد."
                )

            if not is_confirm and not is_visible and state["enabled"]:
                confirm_data = f"adm_ft_confirm_e_{feature_key}_{expected_version}"
                cancel_data = f"adm_ft_cancel_{group_key}"
                await q.edit_message_text(
                    f"<b>تأیید توقف قابلیت</b>\n\n"
                    f"عملکرد «{esc(item['title'])}» برای همه‌ی کاربران متوقف می‌شود. "
                    "دکمه می‌تواند همچنان نمایش داده شود، اما مسیر اجرا مسدود خواهد شد.\n\n"
                    "ادامه می‌دهی؟",
                    reply_markup=InlineKeyboardMarkup([[
                        btn("⛔ بله، غیرفعال کن", confirm_data, "danger"),
                        btn("انصراف", cancel_data, "primary"),
                    ]]),
                    parse_mode=ParseMode.HTML,
                )
                return

            if is_visible:
                feature_controls.update_feature_control(
                    feature_key,
                    audience="all",
                    visible=not state["visible"],
                    updated_by=int(user.id),
                    expected_version=expected_version,
                )
                notice = "وضعیت نمایش ذخیره شد."
            else:
                target_enabled = False if is_confirm else not state["enabled"]
                feature_controls.update_feature_control(
                    feature_key,
                    audience="all",
                    enabled=target_enabled,
                    updated_by=int(user.id),
                    expected_version=expected_version,
                )
                notice = "عملکرد قابلیت فعال شد." if target_enabled else "عملکرد قابلیت غیرفعال شد."
        except feature_controls.FeatureControlConflict as exc:
            notice = str(exc)
        except feature_controls.FeatureControlValidationError as exc:
            notice = str(exc)
        except feature_controls.FeatureControlUnavailable:
            logger.exception("FeatureControlBotUpdateFailed")
            await q.edit_message_text(
                "ذخیره تنظیمات ممکن نشد؛ هیچ تغییری تأیید نشده است.",
                reply_markup=_feature_group_keyboard(),
            )
            return
        await _show_feature_group(q, group_key, notice=notice)
        return

    if data.startswith("adm_section_"):
        if not is_admin:
            return
        section = data[len("adm_section_"):]
        section_content = {
            "signals": (
                "📡 <b>مدیریت سیگنال‌ها</b>\nتأیید و رد، ثبت نتیجه و اصلاح نتیجه‌ی سیگنال‌ها.",
            ),
            "members": (
                "👥 <b>کاربران و اشتراک‌ها</b>\nمدیریت کاربران، نقش‌ها و اشتراک VIP.",
            ),
            "reports": (
                "📊 <b>گزارش‌ها</b>\nآمار سامانه.",
            ),
            "operations": (
                "📢 <b>اطلاع‌رسانی</b>\nپیام همگانی با تأیید مدیر.",
            ),
        }
        if section not in section_content:
            await q.answer("بخش پنل نامعتبر است.", show_alert=True)
            return
        from signal_bot.keyboards.keyboards import admin_section_kb
        await q.edit_message_text(
            section_content[section][0],
            reply_markup=admin_section_kb(section),
            parse_mode=ParseMode.HTML,
        )

    elif data == "menu_admin":
        if not is_admin:
            await q.answer("⛔️ دسترسی ندارید!", show_alert=True)
            return
        total_users  = users_repo.count_users()
        pending_sigs = signals_repo.count_pending_signals()
        await q.edit_message_text(
            f"<b>⚙️  پنل مدیریت</b>\n{SEP}\n\n"
            f"👥  کاربران: <b>{total_users}</b>\n"
            f"⏳  سیگنال در انتظار: <b>{pending_sigs}</b>\n"
            f"{SEP}",
            reply_markup=admin_kb(), parse_mode=ParseMode.HTML
        )

    elif data == "adm_help":
        if not is_admin:
            return
        role_lines = access.get_role_limits_lines()
        await q.edit_message_text(
            f"<b>❓  راهنمای پنل ادمین</b>\n{SEP}\n\n"
            f"📋 <b>در انتظار</b> — تأیید/رد سیگنال (Admin + VIP Helper)\n"
            f"🎯 <b>ثبت نتیجه</b> — برد/باخت سیگنال‌های تأییدشده\n"
            f"📢 <b>همگانی</b> — پیش‌نمایش و تأیید صریح قبل از ارسال به کاربران\n"
            f"📊 <b>آمار</b> — کاربر/سیگنال/VIP Helper\n"
            f"🖼 <b>واترمارک</b> — دستور <code>/setwatermark متن</code>\n"
            f"👥 <b>کاربران</b> — جست‌وجو → بلاک/VIP Helper\n"
            f"👑 <b>مدیریت اشتراک VIP</b> — فهرست، فیلتر، جست‌وجو، تمدید، لغو و تاریخچه\n"
            f"{SEP}\n"
            f"🎖  <b>سقف سیگنال روزانه هر درجه</b>\n"
            f"{role_lines}\n{SEP}",
            reply_markup=admin_kb(), parse_mode=ParseMode.HTML
        )

    elif data == "adm_pending":
        if not can_review:
            return
        rows = signals_repo.get_pending_signals(limit=10)
        if not rows:
            await q.answer("✅  سیگنال در انتظاری نیست!", show_alert=True)
            return
        await q.edit_message_text(f"<b>📋  سیگنال‌های در انتظار ({len(rows)})</b>", parse_mode=ParseMode.HTML)
        for row in rows:
            sid, name, uname, coin, direction, entry, sl, tp, desc, created, signal_type, photo_file_id = row
            type_label = SIGNAL_TYPE_LABELS.get(signal_type, signal_type)
            dir_part = ""
            if direction:
                emoji = "🟢" if direction == "LONG" else "🔴"
                dir_part = f"  {emoji} {direction}"
            price_part = ""
            if entry or sl or tp:
                price_part = f"💵  ورود: <code>{entry or '—'}</code>  🛑 <code>{sl or '—'}</code>  🎯 <code>{tp or '—'}</code>\n"
            desc_line = f"\n📝  {esc(desc[:250])}" if desc else ""
            caption = (
                f"<b>سیگنال #{sid}</b>  {type_label}  —  👤 {esc(name) or '@'+esc(uname)}\n{SEP}\n"
                f"<b>{esc(coin)}</b>{dir_part}\n"
                f"{price_part}"
                f"{desc_line}\n🕐  {created[:16]}"
            )
            if signal_type == "full" and photo_file_id:
                await safe_send_photo(context.bot, chat_id=q.message.chat_id, photo=photo_file_id,
                                      caption=caption, reply_markup=approve_reject_kb(sid), parse_mode=ParseMode.HTML)
            else:
                await safe_send_message(context.bot, chat_id=q.message.chat_id, text=caption,
                                        reply_markup=approve_reject_kb(sid), parse_mode=ParseMode.HTML)

    elif data.startswith("approve_"):
        if not can_review:
            return
        sid = int(data.split("_")[1])
        row = signals_repo.get_signal_owner(sid)
        if not row:
            # ⚠️ فیکس: قبلاً اگه سیگنال پیدا نمی‌شد (مثلاً کلیک دوبار روی
            # تأیید)، بازم پیام «✅ تأیید شد» نشون داده می‌شد بدون این‌که
            # هیچ سینکی به سایت انجام بشه. حالا واقعاً به ادمین می‌گیم.
            await q.edit_message_text(f"⚠️  سیگنال #{sid} پیدا نشد (شاید قبلاً پردازش شده).")
            return

        signals_repo.set_signal_status(sid, "approved", reviewed_by=user.id)
        logger.info(f"SigApprove: sid={sid} by={user.id}")

        uid, coin, direction, photo_file_id, signal_type, description, channel, risk_level = row
        photo_url = None
        if photo_file_id:
            photo_url = await image_upload.upload_telegram_photo(context.bot, photo_file_id, sid)
        # ⚠️ فیکس: قبلاً پیام «تأیید شد» همین‌جا، قبل از تلاش برای سینک به سایت
        # نشون داده می‌شد — یعنی حتی اگه خط زیر شکست می‌خورد، ادمین فکر می‌کرد
        # همه‌چی اوکیه. حالا اول سینک رو امتحان می‌کنیم و بر اساس نتیجه‌ی واقعیش
        # پیام مناسب رو نشون می‌دیم.
        synced = await site_sync.push_signal_created(
            bot_signal_id=sid, owner_telegram_id=uid, coin=coin, direction=direction,
            signal_type=signal_type, note=description or "", photo_url=photo_url, channel=channel,
            caller_name=users_repo.get_full_name(uid), risk_level=risk_level or "low"
        )
        if synced:
            await q.edit_message_text(f"✅  سیگنال #{sid} تأیید شد.")
        else:
            await q.edit_message_text(
                f"✅  سیگنال #{sid} تو ربات تأیید شد، ولی نمایشش تو وب‌سایت با خطا مواجه شد.\n"
                f"برای ترمیم همگام‌سازی، دستور /sync_all apply را اجرا کن."
            )
        dir_part = ""
        if direction:
            emoji = "🟢" if direction == "LONG" else "🔴"
            dir_part = f"  {emoji} {direction}"
        await safe_send_message(context.bot, chat_id=uid,
            text=(
                f"🎉  <b>سیگنال #{sid} تأیید شد!</b>\n{SEP}\n\n"
                f"<b>{esc(coin)}</b>{dir_part}\n\n"
                f"سیگنالت توی فید عمومی و لیدربورد قرار گرفت ✅"
            ),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[btn("📊  آمار من","menu_stats","primary")]]))

    elif data.startswith("reject_"):
        if not can_review:
            return
        sid = int(data.split("_")[1])
        row = signals_repo.get_signal_owner(sid)
        signals_repo.set_signal_status(sid, "rejected", reviewed_by=user.id)
        logger.info(f"SigReject: sid={sid} by={user.id}")
        await q.edit_message_text(f"❌  سیگنال #{sid} رد شد.")
        if row:
            uid = row[0]
            await safe_send_message(context.bot, chat_id=uid,
                text=f"❌  <b>سیگنال #{sid} رد شد</b>\n\nبا ادمین در ارتباط باش.",
                parse_mode=ParseMode.HTML)

    elif data == "adm_result":
        if not is_admin:
            return
        rows = signals_repo.get_open_approved_signals(limit=15)
        if not rows:
            await q.answer("سیگنال باز تأییدشده‌ای نیست!", show_alert=True)
            return
        await q.edit_message_text("<b>🎯  ثبت نتیجه سیگنال‌ها</b>", parse_mode=ParseMode.HTML)
        for sid, name, coin, direction, entry, signal_type in rows:
            type_label = SIGNAL_TYPE_LABELS.get(signal_type, signal_type)
            dir_part = ""
            if direction:
                emoji = "🟢" if direction == "LONG" else "🔴"
                dir_part = f"  {emoji} {direction}"
            entry_part = f" @ {entry}" if entry else ""
            await safe_send_message(context.bot, chat_id=q.message.chat_id,
                text=f"<b>#{sid}</b>  {type_label}  {esc(coin)}{dir_part}{entry_part}  —  👤 {esc(name)}",
                reply_markup=signal_result_kb(sid), parse_mode=ParseMode.HTML)

    elif data.startswith("setresult_"):
        if not is_admin:
            return
        parts  = data.split("_", 2)
        sid    = int(parts[1])
        result = parts[2]
        outcome = results.apply_result(sid, result, set_by_user_id=user.id)
        if not outcome["ok"]:
            msg = "سیگنال پیدا نشد!" if outcome["error"] == "not_found" else "این سیگنال هنوز تأیید نشده!"
            await q.answer(msg, show_alert=True)
            return
        uid, coin, direction = outcome["owner_id"], outcome["coin"], outcome["direction"]
        pts, new_pts = outcome["new_points"], outcome["new_total_points"]
        logger.info(f"ResultApply: sid={sid} res={result} pts={pts} uid={uid}")
        await site_sync.push_signal_result(bot_signal_id=sid, result_key=result, points=pts)
        label = RESULT_LABEL.get(result, result)
        streak_msg = ""
        if outcome["milestone"]:
            s_row = users_repo.get_streak_info(uid)
            current_streak = s_row[0] if s_row else ""
            streak_msg = (
                f"\n\n🔥  <b>استریک {current_streak}!</b>\n"
                f"بونوس: +{outcome['bonus']} امتیاز اضافه شد 🎁"
            )
        shown_pts  = pts if outcome["is_first_time"] else outcome["delta_points"]
        shown_sign = "+" if shown_pts >= 0 else ""
        update_note = "" if outcome["is_first_time"] else (
            f"\n<i>(اصلاح نتیجه‌ی قبلی — {RESULT_LABEL.get(outcome['old_result'], outcome['old_result'])} → {label})</i>"
        )
        dir_part = f" {direction}" if direction else ""
        await safe_send_message(context.bot, chat_id=uid,
            text=(
                f"{'🎉' if pts>0 else '😔'}  <b>نتیجه سیگنال #{sid}</b>\n{SEP}\n\n"
                f"کوین:   <b>{esc(coin)}{dir_part}</b>\n"
                f"نتیجه:  {label}{update_note}\n"
                f"امتیاز: <b>{shown_sign}{shown_pts} ⭐️</b>\n"
                f"سطح:    <b>{scoring.get_level(new_pts)}</b>"
                f"{streak_msg}"
            ),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[btn("📊 آمار من","menu_stats","primary")]]))
        await q.edit_message_text(f"✅  نتیجه #{sid} ثبت شد  —  {label}")

    elif data == "adm_fixresult":
        if not is_admin:
            return
        context.chat_data["step"] = "admin_fix_result_id"
        await q.edit_message_text(
            "🔧  <b>اصلاح نتیجه‌ی یک سیگنال</b>\n\n"
            "شماره‌ی سیگنال رو بفرست (همون #عددی که تو پیام‌ها می‌بینی).\n"
            "برای سیگنال‌های خودگزارش‌دهی‌شده یا نتیجه‌ی قبلاً ثبت‌شده هم کار می‌کنه.",
            parse_mode=ParseMode.HTML, reply_markup=back_main_kb())

    elif data == "adm_stats":
        if not is_admin:
            return
        total_users = users_repo.count_users()
        total_sigs  = signals_repo.count_total_signals()
        win_sigs    = signals_repo.count_win_signals()
        loss_sigs   = signals_repo.count_loss_signals()
        new_users   = users_repo.count_new_users_since((datetime.now()-timedelta(days=7)).isoformat())
        helpers     = staff_repo.list_vip_helpers()
        helpers_line = ""
        if helpers:
            names = ", ".join(esc(name or ('@'+uname if uname else uid)) for uid, name, uname in helpers)
            helpers_line = f"\n💎  VIP Helper ({len(helpers)}): {names}\n"
        await q.edit_message_text(
            f"<b>📊  آمار کلی ربات</b>\n{SEP}\n\n"
            f"👥  کل کاربران:      <b>{total_users}</b>\n"
            f"👤  کاربر جدید هفتگی: <b>{new_users}</b>\n"
            f"📡  کل سیگنال:       <b>{total_sigs}</b>\n"
            f"✅  سیگنال موفق:     <b>{win_sigs}</b>\n"
            f"❌  سیگنال ضرر:      <b>{loss_sigs}</b>\n"
            f"{helpers_line}\n{SEP}",
            reply_markup=back_main_kb(), parse_mode=ParseMode.HTML
        )

    elif data == "adm_broadcast":
        if not is_admin:
            return
        # Start a fresh draft; never reuse an older preview or its token.
        for key in ("broadcast_draft", "broadcast_recipient_count", "broadcast_token"):
            context.chat_data.pop(key, None)
        context.chat_data["step"] = "broadcast"
        await q.edit_message_text(
            f"<b>📢  پیام همگانی</b>\n{SEP}\n\nمتن پیام رو بفرست.\n"
            "اول پیش‌نمایش می‌بینی و فقط با تأیید جداگانه ارسال می‌شه.",
            reply_markup=back_main_kb(), parse_mode=ParseMode.HTML
        )

    elif data.startswith("adm_broadcast_cancel_"):
        if not is_admin:
            return
        token = data[len("adm_broadcast_cancel_"):]
        stored_token = context.chat_data.get("broadcast_token")
        if (
            context.chat_data.get("step") not in {"broadcast", "broadcast_confirm"}
            or not isinstance(stored_token, str)
            or not token
            or not secrets.compare_digest(token, stored_token)
        ):
            return
        for key in ("step", "broadcast_draft", "broadcast_recipient_count", "broadcast_token"):
            context.chat_data.pop(key, None)
        from signal_bot.keyboards.keyboards import admin_section_kb
        await q.edit_message_text(
            "❌ پیش‌نویس پیام همگانی لغو شد؛ هیچ پیامی ارسال نشد.",
            reply_markup=admin_section_kb("operations"),
        )

    elif data.startswith("adm_broadcast_confirm_"):
        if not is_admin:
            return
        token = data[len("adm_broadcast_confirm_"):]
        stored_token = context.chat_data.get("broadcast_token")
        draft = context.chat_data.get("broadcast_draft")
        if (
            context.chat_data.get("step") != "broadcast_confirm"
            or not isinstance(draft, str)
            or not draft
            or not isinstance(stored_token, str)
            or not token
            or not secrets.compare_digest(token, stored_token)
        ):
            # Stale buttons from older previews can never confirm a newer draft.
            return

        # Reserve in-memory state synchronously, then claim the token in SQLite
        # before any recipient send. The DB primary key prevents replay after
        # process restarts as well as duplicate callback delivery.
        context.chat_data["step"] = "broadcast_sending"
        for key in ("broadcast_draft", "broadcast_recipient_count", "broadcast_token"):
            context.chat_data.pop(key, None)

        all_users = []
        sent = 0
        failed = 0
        attempt_claimed = False
        result_text = ""
        try:
            all_users = users_repo.list_unblocked_user_ids()
            attempt_claimed = broadcast_repo.start_attempt(
                token, user.id, draft, len(all_users)
            )
            if not attempt_claimed:
                result_text = (
                    "⚠️ این پیش‌نویس قبلاً ثبت یا تأیید شده است؛ "
                    "برای جلوگیری از ارسال تکراری دوباره اجرا نمی‌شود."
                )
            else:
                await q.edit_message_text("⏳ تأیید ثبت شد؛ ارسال پیام همگانی آغاز شد...")
                try:
                    for uid in all_users:
                        ok = await safe_send_message(
                            context.bot,
                            chat_id=uid,
                            text=f"📢  <b>پیام از ادمین</b>\n{SEP}\n\n{esc(draft)}",
                            parse_mode=ParseMode.HTML,
                        )
                        if ok:
                            sent += 1
                        else:
                            failed += 1
                except Exception as error:
                    logger.exception("BroadcastSendFailed")
                    broadcast_repo.finish_attempt(
                        token,
                        status="interrupted",
                        sent_count=sent,
                        failed_count=failed,
                        error=str(error),
                    )
                    result_text = (
                        f"⚠️ ارسال با خطای غیرمنتظره متوقف شد.\n"
                        f"ارسال موفق تا این لحظه: <b>{sent}</b> از <b>{len(all_users)}</b>.\n"
                        "این درخواست دوباره اجرا نمی‌شود؛ برای ارسال تازه، پیش‌نویس جدید بساز."
                    )
                else:
                    broadcast_repo.finish_attempt(
                        token,
                        status="completed",
                        sent_count=sent,
                        failed_count=failed,
                    )
                    try:
                        prize_repo.insert_broadcast(user.id, draft, sent)
                    except Exception:
                        # Delivery is complete even if the legacy history insert fails.
                        logger.exception("BroadcastHistoryInsertFailed")
                    logger.info(
                        f"Broadcast: sent={sent}/{len(all_users)} failed={failed} by={user.id}"
                    )
                    result_text = (
                        f"✅ پیام همگانی به <b>{sent}</b> از <b>{len(all_users)}</b> کاربر ارسال شد."
                        + (f"\n⚠️ ناموفق: <b>{failed}</b>" if failed else "")
                    )
        except Exception as error:
            logger.exception("BroadcastAttemptFailed")
            if attempt_claimed:
                try:
                    broadcast_repo.finish_attempt(
                        token,
                        status="interrupted",
                        sent_count=sent,
                        failed_count=failed,
                        error=str(error),
                    )
                except Exception:
                    logger.exception("BroadcastAttemptFinalizeFailed")
            result_text = (
                f"⚠️ اجرای پیام همگانی کامل نشد.\n"
                f"ارسال موفق ثبت‌شده در این اجرا: <b>{sent}</b> از <b>{len(all_users)}</b>.\n"
                "برای جلوگیری از ارسال تکراری، این درخواست دوباره اجرا نمی‌شود."
            )
        finally:
            context.chat_data.pop("step", None)
            for key in ("broadcast_draft", "broadcast_recipient_count", "broadcast_token"):
                context.chat_data.pop(key, None)

        from signal_bot.keyboards.keyboards import admin_section_kb
        await q.edit_message_text(
            result_text,
            reply_markup=admin_section_kb("operations"),
            parse_mode=ParseMode.HTML,
        )

    elif data == "adm_users":
        if not is_admin:
            return
        context.chat_data["step"] = "find_user"
        await q.edit_message_text(
            f"<b>👥  مدیریت کاربران</b>\n{SEP}\n\nیوزرنیم یا آیدی کاربر رو بنویس:",
            reply_markup=back_main_kb(), parse_mode=ParseMode.HTML
        )

    elif data.startswith("block_"):
        if not is_admin:
            return
        target_id = int(data.split("_")[1])
        users_repo.set_blocked(target_id, True)
        logger.info(f"UserBlock: uid={target_id} by={user.id}")
        await q.edit_message_text(f"🔒  کاربر {target_id} بلاک شد.")

    elif data.startswith("unblock_"):
        if not is_admin:
            return
        target_id = int(data.split("_")[1])
        users_repo.set_blocked(target_id, False)
        logger.info(f"UserUnblock: uid={target_id} by={user.id}")
        await q.edit_message_text(f"🔓  کاربر {target_id} آنبلاک شد.")

    elif data.startswith("vip_add_"):
        if not is_admin:
            return
        target_id = int(data.split("_")[2])
        staff_repo.add_vip_helper(target_id, added_by=user.id)
        site_auth.sync_staff_row_from_bot(target_id, "vip_helper")  # ⚠️ هماهنگی با وب‌اپ
        logger.info(f"VipAdd: uid={target_id} by={user.id}")
        await q.edit_message_text(f"✅  کاربر {target_id} به VIP Helper ارتقا یافت.")
        await safe_send_message(context.bot, chat_id=target_id,
            text="💎  <b>تبریک!</b> شما به عنوان VIP Helper منصوب شدید و حالا می‌تونید سیگنال‌های در انتظار رو تأیید/رد کنید.",
            parse_mode=ParseMode.HTML)

    elif data.startswith("vip_remove_"):
        if not is_admin:
            return
        target_id = int(data.split("_")[2])
        staff_repo.remove_vip_helper(target_id)
        site_auth.unsync_staff_row_from_bot(target_id)  # ⚠️ هماهنگی با وب‌اپ
        logger.info(f"VipDel: uid={target_id} by={user.id}")
        await q.edit_message_text(f"🔻  دسترسی VIP Helper کاربر {target_id} حذف شد.")

async def cmd_setwatermark(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /setwatermark TEXT  — تنظیم متن و آیدی واترمارک کپسولی
    /setwatermark off   — غیرفعال‌سازی موقت
    """
    user = update.effective_user
    if user.id not in ADMIN_IDS:
        return
    raw = (update.message.text or "").split(maxsplit=1)
    if len(raw) < 2:
        from signal_bot.services.watermark import get_configured_watermark_text, is_watermark_enabled
        status = "فعال ✅" if is_watermark_enabled() else "غیرفعال ❌"
        await update.message.reply_html(
            f"<b>🖼  تنظیمات واترمارک</b>\n{SEP}\n\n"
            f"متن فعلی: <code>{esc(get_configured_watermark_text())}</code>\n"
            f"وضعیت: <b>{status}</b>\n\n"
            "استفاده:\n"
            "<code>/setwatermark @ChannelID</code>\n"
            "<code>/setwatermark off</code> (جهت غیرفعال‌سازی)"
        )
        return

    from signal_bot.site.kv import kv_set
    val = raw[1].strip()
    if val.lower() == "off":
        kv_set("settings:watermark_enabled", "false")
        logger.info(f"WTM_TOGGLE: disabled by uid={user.id}")
        await update.message.reply_html("❌  واترمارک تصاویر سیگنال <b>غیرفعال</b> شد.")
    else:
        kv_set("settings:watermark_enabled", "true")
        kv_set("settings:watermark_text", val)
        logger.info(f"WTM_SET: '{val}' by uid={user.id}")
        await update.message.reply_html(f"✅  واترمارک کپسولی تنظیم شد:\n<code>{esc(val)}</code>")


async def handle_step_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE, user, text):
    """Collect a draft and show it; delivery only happens on explicit confirmation."""
    if user.id not in ADMIN_IDS or context.chat_data.get("step") != "broadcast":
        return

    draft = str(text or "").strip()
    if not draft:
        await update.message.reply_text("متن پیام خالی است؛ یک متن بنویس یا با «بازگشت» خارج شو.")
        return

    # The delivered body is HTML-escaped. Validate the rendered Telegram
    # message size before asking for confirmation to avoid late send failures.
    rendered = f"📢  <b>پیام از ادمین</b>\n{SEP}\n\n{esc(draft)}"
    if len(rendered) > 4096:
        await update.message.reply_text(
            "متن پس از آماده‌سازی از محدودیت تلگرام طولانی‌تر می‌شود. کوتاه‌ترش کن؛ هنوز چیزی ارسال نشده."
        )
        return

    all_users = users_repo.list_unblocked_user_ids()
    preview = (
        "👀 پیش‌نمایش پیام همگانی\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"{draft}\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"گیرندگان فعلی: {len(all_users)} کاربر\n"
        "هنوز هیچ پیامی ارسال نشده است. برای ارسال، «تأیید و ارسال» را بزن."
    )
    if len(preview) > 4096:
        await update.message.reply_text(
            "متن برای نمایش پیش‌نمایش طولانی است. کوتاه‌ترش کن؛ هنوز چیزی ارسال نشده."
        )
        return

    token = secrets.token_hex(8)
    context.chat_data["broadcast_draft"] = draft
    context.chat_data["broadcast_recipient_count"] = len(all_users)
    context.chat_data["broadcast_token"] = token
    context.chat_data["step"] = "broadcast_confirm"
    keyboard = InlineKeyboardMarkup([
        [btn("✅ تأیید و ارسال", f"adm_broadcast_confirm_{token}", "success")],
        [btn("❌ لغو پیش‌نویس", f"adm_broadcast_cancel_{token}", "danger")],
    ])
    await update.message.reply_text(preview, reply_markup=keyboard)


async def handle_step_find_user(update: Update, context: ContextTypes.DEFAULT_TYPE, user, text):
    if user.id not in ADMIN_IDS:
        return
    if text.isdigit():
        row = users_repo.find_by_id(int(text))
    else:
        row = users_repo.find_by_username(text.lstrip("@"))
    if not row:
        await update.message.reply_text("کاربری پیدا نشد!")
        return
    uid, fname, uname, pts, blocked, role = row
    status = "🔒 بلاک" if blocked else "✅ فعال"
    is_vip_now = access.is_vip_helper(uid)
    admin_role_label = access.get_admin_role_label(uid)
    admin_line = f"\nرول مدیریتی: <b>{admin_role_label}</b>" if admin_role_label else ""
    await update.message.reply_html(
        f"<b>👤  کاربر پیدا شد</b>\n{SEP}\n\n"
        f"نام: <b>{esc(fname)}</b>\n"
        f"یوزر: @{esc(uname)}\n"
        f"آیدی: <code>{uid}</code>\n"
        f"وضعیت: {status}"
        f"{admin_line}",
        reply_markup=user_manage_kb(uid, bool(blocked), is_vip_now)
    )
    context.chat_data.clear()


async def handle_step_admin_fix_result_id(update: Update, context: ContextTypes.DEFAULT_TYPE, user, text):
    if user.id not in ADMIN_IDS:
        return
    context.chat_data.clear()
    if not text.strip().lstrip("#").isdigit():
        await update.message.reply_text("⚠️  فقط شماره‌ی سیگنال (عدد) رو بفرست.")
        return
    sid = int(text.strip().lstrip("#"))
    row = signals_repo.get_signal_for_result(sid)
    if not row:
        await update.message.reply_text(f"سیگنال #{sid} پیدا نشد!")
        return
    owner_id, coin, direction, status, result, points = row
    if status != "approved":
        await update.message.reply_text(f"سیگنال #{sid} تأیید نشده، پس نتیجه‌ای براش قابل ثبت نیست.")
        return
    current = f"  (فعلی: {RESULT_LABEL.get(result, result)})" if result != "open" else "  (هنوز باز)"
    dir_part = f" {direction}" if direction else ""
    await update.message.reply_html(
        f"<b>#{sid}</b>  {esc(coin)}{dir_part}{current}\n\nنتیجه‌ی جدید رو انتخاب کن:",
        reply_markup=signal_result_kb(sid)
    )
