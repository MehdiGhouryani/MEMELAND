#!/usr/bin/env python3
"""Telegram superadmin UI tests for feature controls."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

TMP = tempfile.TemporaryDirectory(prefix="memeland-feature-controls-bot-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("BOT_TOKEN", "123456:FEATURE-CONTROLS-BOT-TEST")
os.environ["ADMIN_IDS"] = "991000001"
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
sys.path.insert(0, str(ROOT))

from signal_bot.config import settings
from signal_bot.site import db as site_db
from signal_bot.site import feature_controls
from signal_bot.handlers import admin as admin_handlers
from signal_bot.keyboards.keyboards import admin_kb, admin_section_kb


SUPERADMIN = 991000001
STAFF_ADMIN = 991000002


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


class FakeQuery:
    def __init__(self, data, user_id):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id)
        self.message = SimpleNamespace(chat_id=12345)
        self.answers = []
        self.edits = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text, **kwargs):
        self.edits.append((text, kwargs))
        self.last_text = text
        self.last_markup = kwargs.get("reply_markup")


async def _call(data, user_id=SUPERADMIN, forced_admin=True):
    q = FakeQuery(data, user_id)

    async def fake_guard(_update, _context):
        return q, q.from_user, forced_admin, False

    old_guard = admin_handlers.guard_callback
    admin_handlers.guard_callback = fake_guard
    try:
        await admin_handlers.admin_callback(
            SimpleNamespace(callback_query=q),
            SimpleNamespace(),
        )
    finally:
        admin_handlers.guard_callback = old_guard
    return q


def _callbacks(markup):
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if getattr(button, "callback_data", None)
    ]


async def main_async():
    old_ids = settings.ADMIN_IDS
    settings.ADMIN_IDS = [SUPERADMIN]
    try:
        site_db.init_db()
        home = admin_kb()
        home_callbacks = _callbacks(home)
        check("ورودی مدیریت قابلیت‌ها در پنل اصلی ادمین اضافه شده",
              "adm_features" in home_callbacks)
        operations = admin_section_kb("operations")
        check("ورودی مدیریت قابلیت‌ها در بخش عملیات هم در دسترس است",
              "adm_features" in _callbacks(operations))

        history_button = _callbacks(admin_handlers._feature_group_keyboard())
        check("دکمه تاریخچه در پنل مدیریت قابلیت‌ها وجود دارد",
              "adm_features_history" in history_button)

        home_view = await _call("adm_features")
        check("سوپرادمین دسته‌بندی‌های قابلیت را می‌بیند",
              len(home_view.edits) == 1
              and "مدیریت قابلیت‌ها" in home_view.last_text
              and set(_callbacks(home_view.last_markup)) >= {
                  "adm_features_group_main", "adm_features_group_caller",
                  "adm_features_group_ranking", "adm_features_group_admin",
              })

        group_view = await _call("adm_features_group_main")
        callbacks = _callbacks(group_view.last_markup)
        check("گروه منوی اصلی دکمه‌های نمایش و اجرا را جدا دارد",
              any(x.startswith("adm_ft_v_bot.main.active_signals_") for x in callbacks)
              and any(x.startswith("adm_ft_e_bot.main.active_signals_") for x in callbacks))
        check("تمام callbackهای تولیدشده در محدودیت ۶۴ بایتی تلگرام هستند",
              all(len(x.encode("utf-8")) <= 64 for x in callbacks))

        disable = await _call("adm_ft_e_bot.main.active_signals_0")
        confirm_callbacks = _callbacks(disable.last_markup)
        check("خاموش‌کردن عملکرد به تأیید دوم نیاز دارد",
              "تأیید توقف قابلیت" in disable.last_text
              and any(x.startswith("adm_ft_confirm_e_bot.main.active_signals_") for x in confirm_callbacks))
        check("قبل از تأیید دوم قابلیت هنوز روشن است",
              feature_controls.is_enabled("bot.main.active_signals") is True)

        confirm_data = next(x for x in confirm_callbacks if x.startswith("adm_ft_confirm_e_"))
        confirmed = await _call(confirm_data)
        check("پس از تأیید دوم عملکرد واقعاً غیرفعال می‌شود",
              feature_controls.is_enabled("bot.main.active_signals") is False)
        check("پس از تغییر، صفحه گروه دوباره رندر می‌شود",
              "عملکرد: ⏸ غیرفعال" in confirmed.last_text)

        activated = await _call("adm_ft_e_bot.main.active_signals_1")
        check("فعال‌سازی مجدد بدون تأیید مخرب انجام می‌شود",
              feature_controls.is_enabled("bot.main.active_signals") is True
              and "عملکرد: 🟢 فعال" in activated.last_text)

        # Actually click the visibility toggle, then inspect the real user menu.
        hidden = await _call("adm_ft_v_bot.main.active_signals_2")
        check("دکمه از طریق پنل سوپرادمین مخفی می‌شود",
              feature_controls.get_feature_state("bot.main.active_signals")["visible"] is False
              and "نمایش: 🚫 پنهان" in hidden.last_text)

        # A hidden button disappears from the actual generated menu.
        from signal_bot.keyboards.keyboards import main_menu_kb
        visible_callbacks = _callbacks(main_menu_kb())
        check("دکمه مخفی‌شده از منوی اصلی حذف می‌شود",
              "menu_activesignals" not in visible_callbacks)

        history_view = await _call("adm_features_history")
        check("تاریخچه تغییرات از داخل تلگرام قابل مشاهده است",
              "تاریخچه تغییرات قابلیت‌ها" in history_view.last_text
              and "سیگنال‌های فعال" in history_view.last_text
              and str(SUPERADMIN) in history_view.last_text)
        history_staff = await _call("adm_features_history", user_id=STAFF_ADMIN)
        check("مشاهده تاریخچه نیز فقط برای سوپرادمین مجاز است",
              len(history_staff.edits) == 1
              and "فقط برای سوپرادمین" in history_staff.last_text)

        feature_controls.update_feature_control(
            "bot.admin.vip", visible=False, updated_by=SUPERADMIN,
            expected_version=0,
        )
        vip_menu = _callbacks(main_menu_kb(is_vip_admin=True))
        check("دکمه مدیریت VIP برای ادمین دیتابیسی هم از وضعیت نمایش تبعیت می‌کند",
              "adm_vip" not in vip_menu)
        feature_controls.update_feature_control(
            "bot.admin.vip", visible=True, updated_by=SUPERADMIN,
            expected_version=1,
        )
        feature_controls.update_feature_control(
            "bot.admin.pending_signals", visible=False, updated_by=SUPERADMIN,
            expected_version=0,
        )
        helper_menu = _callbacks(main_menu_kb(is_vip_helper=True))
        check("دکمه VIP Helper هم با کنترل نمایش قابل‌پنهان‌سازی است",
              "adm_pending" not in helper_menu)

        from signal_bot.keyboards import keyboards as keyboard_module
        old_site_url = keyboard_module.SITE_URL
        keyboard_module.SITE_URL = "https://example.com"
        try:
            feature_controls.update_feature_control(
                "bot.main.webapp", enabled=False, updated_by=SUPERADMIN,
                expected_version=0,
            )
            disabled_web_menu = main_menu_kb()
            web_buttons = [
                button for row in disabled_web_menu.inline_keyboard for button in row
            ]
            check("خاموش‌کردن WebApp، دکمه را به مسیر بی‌اثر تبدیل می‌کند",
                  any(getattr(button, "callback_data", None) == "feature_disabled_bot_main_webapp"
                      for button in web_buttons)
                  and not any(getattr(button, "web_app", None) for button in web_buttons))
            feature_controls.update_feature_control(
                "bot.main.webapp", enabled=True, updated_by=SUPERADMIN,
                expected_version=1,
            )
        finally:
            keyboard_module.SITE_URL = old_site_url

        # Re-enable visibility but disable execution, then prove the shared guard blocks old callbacks.
        feature_controls.update_feature_control(
            "bot.main.active_signals", visible=True, updated_by=SUPERADMIN,
            expected_version=3,
        )
        feature_controls.update_feature_control(
            "bot.main.active_signals", enabled=False, updated_by=SUPERADMIN,
            expected_version=4,
        )
        from signal_bot.handlers import common as common_handlers
        old_is_blocked = common_handlers.users_repo.is_blocked
        old_is_admin = common_handlers.site_auth._is_admin
        old_admin_check = common_handlers.access.is_admin
        old_helper_check = common_handlers.access.is_vip_helper
        common_handlers.users_repo.is_blocked = lambda _uid: False
        common_handlers.site_auth._is_admin = lambda _uid: False
        common_handlers.access.is_admin = lambda _uid: False
        common_handlers.access.is_vip_helper = lambda _uid: False
        try:
            blocked_query = FakeQuery("menu_activesignals", SUPERADMIN)
            guarded = await common_handlers.guard_callback(
                SimpleNamespace(
                    callback_query=blocked_query,
                    effective_chat=SimpleNamespace(type="private"),
                ),
                SimpleNamespace(),
            )
            check("callback قدیمی یا دست‌کاری‌شده برای قابلیت خاموش‌شده متوقف می‌شود",
                  guarded is None and blocked_query.answers[-1][1] is True)
        finally:
            common_handlers.users_repo.is_blocked = old_is_blocked
            common_handlers.site_auth._is_admin = old_is_admin
            common_handlers.access.is_admin = old_admin_check
            common_handlers.access.is_vip_helper = old_helper_check

        # A pending text step must not continue after its feature is disabled.
        from signal_bot.handlers import text_router as text_router_handlers
        old_register_router = text_router_handlers.users_repo.register_user
        old_blocked_router = text_router_handlers.users_repo.is_blocked
        old_admin_router = text_router_handlers.site_auth._is_admin
        old_handler = text_router_handlers.STEP_HANDLERS["broadcast"]
        dispatched = []
        text_router_handlers.users_repo.register_user = lambda *_args: None
        text_router_handlers.users_repo.is_blocked = lambda _uid: False
        text_router_handlers.site_auth._is_admin = lambda _uid: False
        async def should_not_dispatch(*args):
            dispatched.append(True)
        text_router_handlers.STEP_HANDLERS["broadcast"] = should_not_dispatch
        try:
            feature_controls.update_feature_control(
                "bot.admin.broadcast", enabled=False, updated_by=SUPERADMIN,
                expected_version=0,
            )
            class FakeMessage:
                text = "confirm"
                replies = []
                async def reply_text(self, text):
                    self.replies.append(text)
            msg = FakeMessage()
            router_update = SimpleNamespace(
                effective_user=SimpleNamespace(id=1234, username="member", full_name="Member"),
                message=msg,
            )
            router_context = SimpleNamespace(chat_data={"step": "broadcast"})
            await text_router_handlers.text_handler(router_update, router_context)
            check("متنِ مرحله‌ی همگانی پس از خاموش‌شدن قابلیت اجرا نمی‌شود",
                  not dispatched and "step" not in router_context.chat_data
                  and msg.replies and "غیرفعال" in msg.replies[-1])
        finally:
            text_router_handlers.users_repo.register_user = old_register_router
            text_router_handlers.users_repo.is_blocked = old_blocked_router
            text_router_handlers.site_auth._is_admin = old_admin_router
            text_router_handlers.STEP_HANDLERS["broadcast"] = old_handler

        staff_view = await _call("adm_features", user_id=STAFF_ADMIN, forced_admin=True)
        check("حتی با ورود به مسیر callback، ادمین دیتابیسی به مدیریت قابلیت‌ها دسترسی ندارد",
              len(staff_view.edits) == 1
              and "فقط برای سوپرادمین" in staff_view.last_text)

        protected = await _call("adm_ft_v_bot.main.admin_panel_0")
        check("callback دستکاری‌شده هم نمی‌تواند ورودی پنل محافظت‌شده را تغییر دهد",
              feature_controls.is_enabled("bot.main.admin_panel") is True
              and "نامعتبر یا محافظت‌شده" in protected.last_text)
    finally:
        settings.ADMIN_IDS = old_ids


def main():
    import asyncio
    try:
        asyncio.run(main_async())
    finally:
        TMP.cleanup()


if __name__ == "__main__":
    main()
