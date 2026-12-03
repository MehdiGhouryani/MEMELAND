"""همه‌ی کیبوردهای inline ربات، یک‌جا."""
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from signal_bot.config.settings import RESULT_LABEL, POINT_TABLE, ROLES, SITE_URL, CHANNELS, RISK_LEVELS


def _feature_snapshot():
    """Load controls once per rendered keyboard; keep navigation usable on read errors."""
    try:
        from signal_bot.site.feature_controls import list_features
        return {item["key"]: item for item in list_features("all")}
    except Exception:
        return {}


def _feature_visible(snapshot, key):
    state = snapshot.get(key)
    return True if state is None else bool(state["visible"])


def _feature_label(snapshot, key, label):
    state = snapshot.get(key)
    if state is not None and not state["enabled"]:
        return f"{label} · ⏸"
    return label


def btn(text, cb, style=None):
    # نکته: تلگرام از رنگی‌کردن دکمه‌های inline پشتیبانی نمی‌کنه.
    # پارامتر style قبلاً مستقیم به InlineKeyboardButton پاس داده می‌شد
    # که با TypeError کرش می‌کرد. امضای تابع رو نگه داشتیم (برای سازگاری با
    # همه‌ی call siteهای موجود)، ولی دیگه style به تلگرام پاس داده نمی‌شه.
    return InlineKeyboardButton(text, callback_data=cb)


def main_menu_kb(is_admin=False, is_vip_helper=False, is_signal_giver=False, is_vip_admin=False):
    """منوی اصلی پویا؛ دکمه‌های پنهان‌شده از رجیستری مرکزی حذف می‌شوند."""
    snapshot = _feature_snapshot()
    rows = []
    if _feature_visible(snapshot, "bot.main.active_signals"):
        rows.append([btn(
            _feature_label(snapshot, "bot.main.active_signals", "📶  سیگنال‌های فعال"),
            "menu_activesignals", "success"
        )])
    if _feature_visible(snapshot, "bot.main.ranking"):
        if rows:
            rows[-1].append(btn(
                _feature_label(snapshot, "bot.main.ranking", "🏆  رتبه‌بندی و جوایز"),
                "menu_leader", "primary"
            ))
        else:
            rows.append([btn(
                _feature_label(snapshot, "bot.main.ranking", "🏆  رتبه‌بندی و جوایز"),
                "menu_leader", "primary"
            )])

    webapp_state = snapshot.get("bot.main.webapp")
    if SITE_URL and _feature_visible(snapshot, "bot.main.webapp"):
        if webapp_state is not None and not webapp_state["enabled"]:
            rows.append([btn(
                "⏸  ورود به Memeland Hub (موقتاً غیرفعال)",
                "feature_disabled_bot_main_webapp",
                "primary",
            )])
        else:
            label = "🌐  ورود به Memeland Hub"
            rows.append([InlineKeyboardButton(label, web_app=WebAppInfo(url=SITE_URL))])

    ordinary = (
        ("bot.main.profile", "👤  پروفایل و آمار", "menu_profile", "primary"),
        ("bot.main.submit_signal", "📡  ثبت سیگنال", "menu_signal", "success"),
        ("bot.main.support", "💬  پشتیبانی", "menu_support", "primary"),
        ("bot.main.notifications", "🔔  اعلان‌ها", "menu_notifications", "primary"),
    )
    for key, label, callback, style in ordinary:
        if _feature_visible(snapshot, key):
            rows.append([btn(_feature_label(snapshot, key, label), callback, style)])

    if (is_signal_giver or is_admin) and _feature_visible(snapshot, "bot.main.caller_hub"):
        rows.append([btn(
            _feature_label(snapshot, "bot.main.caller_hub", "🎙️  منوی سیگنال‌دهنده"),
            "menu_caller_hub", "primary"
        )])
    if is_admin:
        # مسیر دسترسی مدیریت هرگز از رجیستری غیرفعال نمی‌شود.
        rows.append([btn("⚙️  پنل ادمین", "menu_admin", "danger")])
    elif is_vip_admin and _feature_visible(snapshot, "bot.admin.vip"):
        rows.append([btn(
            _feature_label(snapshot, "bot.admin.vip", "👑  مدیریت اشتراک VIP"),
            "adm_vip", "primary"
        )])
    elif is_vip_helper and _feature_visible(snapshot, "bot.admin.pending_signals"):
        rows.append([btn(
            _feature_label(snapshot, "bot.admin.pending_signals", "📋  بررسی سیگنال‌ها (VIP Helper)"),
            "adm_pending", "primary"
        )])
    return InlineKeyboardMarkup(rows)


def caller_menu_kb():
    """منوی سیگنال‌دهنده با کنترل نمایش مستقل برای هر گزینه."""
    snapshot = _feature_snapshot()
    rows = []
    my_signals = []
    if _feature_visible(snapshot, "bot.caller.my_signals"):
        my_signals.append(btn(
            _feature_label(snapshot, "bot.caller.my_signals", "📜  سیگنال‌هام"),
            "menu_mysignals", "primary"
        ))
    if _feature_visible(snapshot, "bot.caller.report_result"):
        my_signals.append(btn(
            _feature_label(snapshot, "bot.caller.report_result", "🎯  ثبت نتیجه سیگنالم"),
            "menu_myresults", "success"
        ))
    if my_signals:
        rows.append(my_signals)
    if _feature_visible(snapshot, "bot.caller.prize_pool"):
        rows.append([btn(
            _feature_label(snapshot, "bot.caller.prize_pool", "💎  استخر جایزه"),
            "menu_prize", "primary"
        )])
    rows.append([btn("🔙  بازگشت", "back_main", "secondary")])
    return InlineKeyboardMarkup(rows)


def back_main_kb():
    return InlineKeyboardMarkup([[btn("🔙  برگشت به منو", "back_main", "primary")]])


def cancel_kb():
    """برای مراحل میانی فلو، با برچسب صریح «لغو». هر دو مسیر cancel و back_main state موقت را پاک می‌کنند."""
    return InlineKeyboardMarkup([[btn("🔙  لغو", "cancel", "primary")]])


def signal_menu_kb():
    return InlineKeyboardMarkup([
        [btn("📸  Full Signal", "sigtype_full", "success")],
        [btn("⚡  Fast Call",   "sigtype_fast", "primary")],
        [btn("🔙  برگشت",       "back_main",    "primary")],
    ])


def channel_picker_kb():
    """قدم تازه‌ی انتخاب کانال — بین انتخاب نوع سیگنال (sigtype_full/fast) و
    پرسیدن محتوا/کوین قرار می‌گیره. callback_dataها با ch_ شروع می‌شن."""
    rows = [[btn(label, f"ch_{key}", "primary")] for key, label in CHANNELS]
    rows.append([btn("🔙  لغو", "cancel", "primary")])
    return InlineKeyboardMarkup(rows)


def risk_picker_kb():
    """قدم تازه‌ی انتخاب سطح ریسک — دقیقاً بعد از انتخاب کانال، قبل از محتوا/کوین.
    callback_dataها با risk_ شروع می‌شن (هم‌الگو با channel_picker_kb)."""
    rows = [[btn(label, f"risk_{key}", "primary")] for key, label in RISK_LEVELS]
    rows.append([btn("🔙  لغو", "cancel", "primary")])
    return InlineKeyboardMarkup(rows)


def direction_kb():
    """انتخاب جهت برای Fast Call — اختیاری، قابل رد کردن."""
    return InlineKeyboardMarkup([
        [btn("🟢  LONG  (خرید)", "dir_LONG",  "success"),
         btn("🔴  SHORT (فروش)", "dir_SHORT", "danger")],
        [btn("⏭  رد کردن جهت", "fastcall_skipdir", "primary")],
        [btn("🔙  لغو", "cancel", "primary")],
    ])


def admin_kb():
    """پنل ادمین؛ دسته‌های بدون عملیات قابل‌نمایش از منو حذف می‌شوند."""
    snapshot = _feature_snapshot()
    sections = (
        ("📡 مدیریت سیگنال‌ها", "signals", ("bot.admin.pending_signals", "bot.admin.signal_results", "bot.admin.fix_signal_results")),
        ("👥 کاربران و اشتراک‌ها", "members", ("bot.admin.manage_users", "bot.admin.vip")),
        ("📊 گزارش‌ها و مالی", "reports", ("bot.admin.reports", "bot.admin.donations", "bot.admin.export")),
        ("🗓 فصل و اطلاع‌رسانی", "operations", ("bot.admin.broadcast", "bot.admin.season_controls")),
    )
    rows = [
        [btn(label, f"adm_section_{section}", "primary")]
        for label, section, keys in sections
        if any(_feature_visible(snapshot, key) for key in keys)
    ]
    rows.append([btn("🧩 مدیریت قابلیت‌ها و دکمه‌ها", "adm_features", "primary")])
    if _feature_visible(snapshot, "bot.admin.help"):
        rows.append([btn("❓ راهنمای پنل", "adm_help", "primary")])
    rows.append([btn("🔙 برگشت", "back_main", "primary")])
    return InlineKeyboardMarkup(rows)


def admin_section_kb(section):
    """زیرمنوها، فقط اکشن‌های قابل‌نمایش را نشان می‌دهند."""
    snapshot = _feature_snapshot()
    actions = {
        "signals": (
            ("📋 سیگنال‌های در انتظار", "adm_pending", "bot.admin.pending_signals"),
            ("🎯 ثبت نتیجه", "adm_result", "bot.admin.signal_results"),
            ("🔧 اصلاح نتیجه", "adm_fixresult", "bot.admin.fix_signal_results"),
        ),
        "members": (
            ("👥 مدیریت کاربران", "adm_users", "bot.admin.manage_users"),
            ("👑 مدیریت اشتراک VIP", "adm_vip", "bot.admin.vip"),
        ),
        "reports": (
            ("📊 آمار کلی", "adm_stats", "bot.admin.reports"),
            ("💰 واریزهای اخیر", "adm_donations", "bot.admin.donations"),
            ("📤 خروجی اکسل", "adm_export", "bot.admin.export"),
        ),
        "operations": (
            ("📢 پیام همگانی", "adm_broadcast", "bot.admin.broadcast"),
            ("🏆 پایان دوره و جایزه", "adm_endseason", "bot.admin.season_controls"),
            ("🆕 شروع فصل جدید", "adm_newseason", "bot.admin.season_controls"),
            ("🧩 مدیریت قابلیت‌ها و دکمه‌ها", "adm_features", "bot.admin.feature_controls"),
        ),
    }
    if section not in actions:
        raise ValueError("بخش پنل ادمین نامعتبر است.")
    rows = [
        [btn(_feature_label(snapshot, key, label), callback, "primary")]
        for label, callback, key in actions[section]
        if _feature_visible(snapshot, key)
    ]
    rows.append([btn("🔙 بازگشت به پنل ادمین", "menu_admin", "primary")])
    return InlineKeyboardMarkup(rows)


def approve_reject_kb(sid):
    return InlineKeyboardMarkup([[
        btn("✅  تأیید", f"approve_{sid}", "success"),
        btn("❌  رد",    f"reject_{sid}",  "danger"),
    ]])


def signal_result_kb(signal_id, prefix="setresult"):
    """
    prefix پیش‌فرض «setresult» برای مسیر ادمینه؛ مسیر خودگزارش‌دهی (سیگنال.py)
    همین تابع رو با prefix="selfresult" صدا می‌زنه — تا کیبورد نتیجه دقیقاً
    یک‌بار تعریف بشه و بین دو مسیر ناهماهنگ نشه.
    """
    styles = {"win_10x":"success","win_5x":"success","win_2x":"success",
              "win_sl":"primary","loss":"danger"}
    rows = []
    for key, label in RESULT_LABEL.items():
        if key == "open":
            continue
        pt   = POINT_TABLE[key]
        sign = "+" if pt >= 0 else ""
        rows.append([btn(f"{label}  ({sign}{pt}pt)",
                         f"{prefix}_{signal_id}_{key}",
                         styles.get(key,"primary"))])
    rows.append([btn("🔙 لغو","cancel","primary")])
    return InlineKeyboardMarkup(rows)


def my_results_list_kb(rows):
    """
    rows: خروجی signals_repo.get_self_reportable_signals — هر آیتم
    (id, coin, direction, signal_type, result, points, created_at).
    """
    kb = []
    for sid, coin, direction, signal_type, result, points, created in rows:
        dir_emoji = ("🟢" if direction == "LONG" else "🔴") if direction else ""
        label = f"#{sid}  {coin or '—'}{dir_emoji}"
        if result and result != "open":
            label += f"  ({RESULT_LABEL.get(result, result)})"
        kb.append([btn(label, f"myresult_{sid}", "primary")])
    kb.append([btn("🔙 برگشت","back_main","primary")])
    return InlineKeyboardMarkup(kb)


def support_kb(support_url=None):
    """کیبورد تماس مستقیم با لینک محاسبه‌شده در لایه‌ی مرکزی تنظیمات."""
    rows = []
    if support_url:
        rows.append([InlineKeyboardButton("💬  پیام به پشتیبانی", url=support_url)])
    rows.append([btn("🔙  برگشت به منو", "back_main", "primary")])
    return InlineKeyboardMarkup(rows)


def profile_headline_kb():
    """فاز ۲: کیبورد نسخه‌ی خلاصه‌ی پروفایل — یه دکمه برای رفتن به جزئیات کامل."""
    return InlineKeyboardMarkup([
        [btn("🔍  جزئیات بیشتر", "menu_profile_details", "primary")],
        [btn("🔙  برگشت به منو","back_main","primary")],
    ])


def ranking_hub_kb(active_tab="leader", period="week"):
    """هاب رتبه‌بندی؛ تب‌های مخفی‌شده در رجیستری نمایش داده نمی‌شوند."""
    snapshot = _feature_snapshot()
    tabs = []
    row_one = []
    for key, label, callback in (
        ("bot.ranking.leaderboard", "🏆 لیدربورد", "menu_leader"),
        ("bot.ranking.hall_of_fame", "🎖 افتخار", "menu_halloffame"),
        ("bot.ranking.my_rewards", "🎁 پاداش من", "menu_myrewards"),
        ("bot.ranking.prize_pool", "💎 استخر جایزه", "menu_prize"),
    ):
        if not _feature_visible(snapshot, key):
            continue
        text = _feature_label(snapshot, key, label)
        row_one.append(btn(f"{text}{' ✓' if active_tab == callback.removeprefix('menu_') else ''}",
                           callback, "success" if active_tab == callback.removeprefix("menu_") else "primary"))
    if row_one:
        tabs.append(row_one[:2])
        if len(row_one) > 2:
            tabs.append(row_one[2:4])
    if active_tab == "leader" and _feature_visible(snapshot, "bot.ranking.leaderboard"):
        tabs.append([
            btn(f"📅 هفتگی{'✓' if period=='week' else ''}", "leader_week",
                "success" if period=="week" else "primary"),
            btn(f"🗓 ماهانه{'✓' if period=='month' else ''}", "leader_month",
                "success" if period=="month" else "primary"),
            btn(f"🌟 همه وقت{'✓' if period=='all' else ''}", "leader_all",
                "success" if period=="all" else "primary"),
        ])
    tabs.append([btn("🔙  برگشت به منو", "back_main", "primary")])
    return InlineKeyboardMarkup(tabs)


def mysignals_filter_kb():
    return InlineKeyboardMarkup([
        [btn("⏳ باز","mysig_open","primary"),
         btn("✅ تأیید","mysig_approved","success"),
         btn("❌ رد شده","mysig_rejected","danger")],
        [btn("🔙 برگشت","back_main","primary")],
    ])


def user_manage_kb(target_id, is_blocked_now, is_vip_helper_now=False):
    block_text = "🔓 آنبلاک" if is_blocked_now else "🔒 بلاک"
    block_cb   = f"unblock_{target_id}" if is_blocked_now else f"block_{target_id}"
    block_style= "success" if is_blocked_now else "danger"
    vip_text   = "🔻 حذف VIP Helper" if is_vip_helper_now else "💎 ارتقا به VIP Helper"
    vip_cb     = f"vip_remove_{target_id}" if is_vip_helper_now else f"vip_add_{target_id}"
    return InlineKeyboardMarkup([
        [btn(block_text, block_cb, block_style),
         btn("⭐ تنظیم امتیاز", f"setpts_{target_id}", "primary")],
        [btn("🎖 تغییر درجه", f"setrole_{target_id}", "primary")],
        [btn("🎁 اعطای پاداش", f"grantreward_{target_id}", "success")],
        [btn(vip_text, vip_cb, "primary")],
        [btn("🔙 برگشت","adm_users","primary")],
    ])


def role_picker_kb(target_id):
    rows = [[btn(label, f"role_{target_id}_{key}", "primary")] for key, label in ROLES]
    rows.append([btn("🔙 لغو", "cancel", "primary")])
    return InlineKeyboardMarkup(rows)
