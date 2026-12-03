#!/usr/bin/env python3
"""Regression tests for clearing pending flows when navigating back to the main menu."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

TMP = tempfile.TemporaryDirectory(prefix="memeland-navigation-state-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("BOT_TOKEN", "123456:LOCAL-NAVIGATION-STATE-TEST")
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
sys.path.insert(0, str(ROOT))

from signal_bot.handlers import common


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


class FakeQuery:
    def __init__(self):
        self.data = "back_main"
        self.from_user = SimpleNamespace(id=123456789)
        self.calls = []

    async def edit_message_text(self, text, **kwargs):
        self.calls.append((text, kwargs))


async def main_async() -> None:
    old_guard = common.guard_callback
    old_has_signal = common.signals_repo.has_any_signal
    old_is_staff_admin = common.site_auth._is_staff_admin
    old_main_menu = common.main_menu_kb

    async def fake_guard(update, context):
        return (
            update.callback_query,
            SimpleNamespace(id=update.callback_query.from_user.id),
            True,
            False,
        )

    common.guard_callback = fake_guard
    common.signals_repo.has_any_signal = lambda user_id: False
    common.site_auth._is_staff_admin = lambda user_id: False
    common.main_menu_kb = lambda *args: "main-menu-keyboard"

    pending_states = [
        ("پیام همگانی", {"step": "broadcast"}),
        ("جست‌وجوی کاربر", {"step": "find_user"}),
        ("تنظیم امتیاز", {"step": "set_pts", "target_user_id": 910000001}),
        ("اعطای پاداش", {"step": "grant_reward", "reward_target_id": 910000002}),
        ("اصلاح نتیجه", {"step": "admin_fix_result_id"}),
        ("تأیید پایان فصل", {"step": "endseason_confirm"}),
        ("اعطای VIP", {"step": "vip_grant_input"}),
        ("تمدید VIP", {"step": "vip_extend_input", "vip_target_id": 910000003}),
        ("جست‌وجوی VIP", {"step": "vip_search_input"}),
        ("ثبت Full Signal", {
            "signal_step": "full_content",
            "pending_type": "full",
            "channel": "dex",
            "risk_level": "low",
        }),
        ("ثبت Fast Call", {
            "signal_step": "fast_coin",
            "pending_type": "fast",
            "channel": "cex",
            "risk_level": "high",
        }),
    ]

    try:
        for label, state in pending_states:
            query = FakeQuery()
            update = SimpleNamespace(callback_query=query)
            context = SimpleNamespace(chat_data={
                **state,
                "vip_admin_status": "expired",
                "vip_admin_query": "910000004",
                "vip_admin_page": 3,
            })

            await common.common_callback(update, context)

            check(
                f"بازگشت از {label} تمام state موقت را پاک می‌کند",
                context.chat_data == {},
            )
            check(
                f"بازگشت از {label} منوی اصلی را نمایش می‌دهد",
                len(query.calls) == 1
                and query.calls[0][1].get("reply_markup") == "main-menu-keyboard",
            )
    finally:
        common.guard_callback = old_guard
        common.signals_repo.has_any_signal = old_has_signal
        common.site_auth._is_staff_admin = old_is_staff_admin
        common.main_menu_kb = old_main_menu


async def start_private_chat_resets_pending_state() -> None:
    from signal_bot.db import notify_repo

    class FakeMessage:
        def __init__(self):
            self.replies = []

        async def reply_html(self, text, **kwargs):
            self.replies.append((text, kwargs))

        async def reply_text(self, text, **kwargs):
            self.replies.append((text, kwargs))

    user = SimpleNamespace(
        id=123456789,
        username="test_user",
        full_name="Test User",
        first_name="Test",
    )
    message = FakeMessage()
    update = SimpleNamespace(
        effective_user=user,
        effective_chat=SimpleNamespace(type="private"),
        message=message,
    )
    context = SimpleNamespace(
        chat_data={
            "step": "broadcast",
            "signal_step": "fast_coin",
            "pending_type": "fast",
            "target_user_id": 910000005,
        }
    )

    patches = [
        (common.users_repo, "register_user", lambda *args: None),
        (common.users_repo, "is_blocked", lambda _uid: False),
        (common.users_repo, "get_total_pts", lambda _uid: 0),
        (common.users_repo, "get_role", lambda _uid: "rookie"),
        (common.site_auth, "_is_admin", lambda _uid: False),
        (common.site_auth, "_is_staff_admin", lambda _uid: False),
        (common.access, "is_admin", lambda _uid: False),
        (common.access, "is_vip_helper", lambda _uid: False),
        (common.access, "get_role_label", lambda _role: "Rookie"),
        (common.signals_repo, "has_any_signal", lambda _uid: False),
        (common.scoring, "get_level", lambda _points: "1"),
        (common, "main_menu_kb", lambda *args: "main-menu-keyboard"),
        (notify_repo, "get_prefs", lambda _uid: {"bot_blocked": False}),
    ]
    originals = [(obj, attr, getattr(obj, attr)) for obj, attr, _ in patches]
    try:
        for obj, attr, value in patches:
            setattr(obj, attr, value)

        await common.start(update, SimpleNamespace())

        check(
            "دستور /start در دایرکت تمام state نیمه‌کاره را پاک می‌کند",
            context.chat_data == {},
        )
        check(
            "دستور /start پس از پاک‌سازی منوی اصلی را نمایش می‌دهد",
            len(message.replies) == 1
            and message.replies[0][1].get("reply_markup") == "main-menu-keyboard",
        )
    finally:
        for obj, attr, original in originals:
            setattr(obj, attr, original)


def main() -> None:
    import asyncio
    try:
        asyncio.run(main_async())
        asyncio.run(start_private_chat_resets_pending_state())
    finally:
        TMP.cleanup()


if __name__ == "__main__":
    main()
