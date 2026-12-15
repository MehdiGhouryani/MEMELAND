#!/usr/bin/env python3
"""Regression tests for the consolidated profile/statistics entry in the main menu."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

TMP = tempfile.TemporaryDirectory(prefix="memeland-main-menu-ux-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("BOT_TOKEN", "123456:LOCAL-MENU-UX-TEST")
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
sys.path.insert(0, str(ROOT))

from signal_bot.keyboards.keyboards import main_menu_kb
from signal_bot.handlers import profile as profile_handlers


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


class FakeQuery:
    def __init__(self, data: str):
        self.data = data
        self.from_user = SimpleNamespace(id=123456789)
        self.calls = []

    async def edit_message_text(self, text, **kwargs):
        self.calls.append((text, kwargs))


async def check_callback_compatibility() -> None:
    old_guard = profile_handlers.guard_callback
    old_text = profile_handlers.profile_headline_text
    old_keyboard = profile_handlers.profile_headline_kb

    async def fake_guard(update, context):
        return (
            update.callback_query,
            SimpleNamespace(id=update.callback_query.from_user.id),
            False,
            False,
        )

    profile_handlers.guard_callback = fake_guard
    profile_handlers.profile_headline_text = lambda user_id: f"profile-headline:{user_id}"
    profile_handlers.profile_headline_kb = lambda: "profile-headline-keyboard"
    try:
        results = []
        for callback_data in ("menu_profile", "menu_stats"):
            query = FakeQuery(callback_data)
            update = SimpleNamespace(callback_query=query)
            await profile_handlers.profile_callback(update, SimpleNamespace())
            check(
                f"callback قدیمی و جدید هر دو نمای مشترک را باز می‌کنند: {callback_data}",
                len(query.calls) == 1
                and query.calls[0][0] == "profile-headline:123456789"
                and query.calls[0][1].get("reply_markup") == "profile-headline-keyboard",
            )
            results.append(query.calls[0])

        check(
            "خروجی دو callback قدیمی/جدید کاملاً یکسان است",
            results[0] == results[1],
        )
    finally:
        profile_handlers.guard_callback = old_guard
        profile_handlers.profile_headline_text = old_text
        profile_handlers.profile_headline_kb = old_keyboard


def main() -> None:
    try:
        buttons = [
            button
            for row in main_menu_kb().inline_keyboard
            for button in row
        ]
        combined = [
            button for button in buttons
            if button.text == "👤  پروفایل و آمار"
        ]
        callbacks = [button.callback_data for button in buttons]

        check(
            "منوی اصلی دقیقاً یک دکمه پروفایل و آمار دارد",
            len(combined) == 1 and combined[0].callback_data == "menu_profile",
        )
        check(
            "دو ورودی تکراری قبلی دیگر جداگانه نمایش داده نمی‌شوند",
            "menu_stats" not in callbacks
            and not any(button.text in ("📊  آمار من", "👤  پروفایل") for button in buttons),
        )

        check("ordinary menu excludes ranking and signal submission",
              "menu_leader" not in callbacks and "menu_signal" not in callbacks)
        admin_callbacks = [button.callback_data for row in main_menu_kb(is_admin=True).inline_keyboard for button in row]
        check("admin retains submission but not ranking",
              "menu_signal" in admin_callbacks and "menu_leader" not in admin_callbacks)

        import asyncio
        asyncio.run(check_callback_compatibility())
    finally:
        TMP.cleanup()


if __name__ == "__main__":
    main()
