#!/usr/bin/env python3
"""Verify the two-tier admin model and limited VIP entry for database admins."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

TMP = tempfile.TemporaryDirectory(prefix="memeland-admin-parity-")
ROOT = Path(__file__).resolve().parents[1]
SITE_DB = Path(TMP.name) / "site.db"
BOT_DB = Path(TMP.name) / "signals.db"

os.environ.setdefault("BOT_TOKEN", "123456:LOCAL-ADMIN-PARITY-TEST")
os.environ["ADMIN_IDS"] = "980000001"
os.environ["SITE_DB_FILE"] = str(SITE_DB)
os.environ["DB_FILE"] = str(BOT_DB)
sys.path.insert(0, str(ROOT))

from signal_bot.config import settings
from signal_bot.db import connection as bot_db
from signal_bot.site import db as site_db
from signal_bot.site import auth as site_auth
from signal_bot.services import access
from signal_bot.keyboards.keyboards import main_menu_kb
from signal_bot.handlers.common import guard_callback
from signal_bot.handlers import vip as vip_handlers


ENV_ADMIN = 980000001
SITE_ADMIN = 980000002
BOT_ADMIN = 980000003
VIP_HELPER = 980000004


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


class FakeQuery:
    def __init__(self, user_id):
        self.from_user = SimpleNamespace(id=user_id)
        self.data = "adm_vip"
        self.answered = 0

    async def answer(self, *args, **kwargs):
        self.answered += 1


def insert_staff(factory, user_id, role):
    conn = factory()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS staff ("
            "user_id INTEGER PRIMARY KEY, role TEXT NOT NULL, added_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT OR REPLACE INTO staff(user_id, role, added_at) VALUES(?,?,?)",
            (user_id, role, "2026-01-01T00:00:00"),
        )
        conn.commit()
    finally:
        conn.close()


async def main_async():
    original_ids = settings.ADMIN_IDS
    settings.ADMIN_IDS = [ENV_ADMIN]
    try:
        bot_db.init_db()
        site_db.init_db()
        insert_staff(site_db.get_db, SITE_ADMIN, "admin")
        insert_staff(bot_db.get_db, BOT_ADMIN, "admin")
        insert_staff(bot_db.get_db, VIP_HELPER, "vip_helper")

        check("سوپرادمین ENV در بات ادمین کامل است", access.is_admin(ENV_ADMIN))
        check("ادمین سایت ادمین مشترک برای سرویس‌های وب است",
              site_auth._is_admin(SITE_ADMIN))
        check("ادمین بات ادمین مشترک برای سرویس‌های وب است",
              site_auth._is_admin(BOT_ADMIN))
        check("ادمین وب می‌تواند وارد پنل محدود VIP بات شود",
              vip_handlers._admin_id(
                  SimpleNamespace(effective_user=SimpleNamespace(id=SITE_ADMIN))
              ) == SITE_ADMIN)
        check("ادمین بات می‌تواند وارد پنل محدود VIP بات شود",
              vip_handlers._admin_id(
                  SimpleNamespace(effective_user=SimpleNamespace(id=BOT_ADMIN))
              ) == BOT_ADMIN)
        check("VIP Helper نمی‌تواند وارد پنل اشتراک VIP شود",
              vip_handlers._admin_id(
                  SimpleNamespace(effective_user=SimpleNamespace(id=VIP_HELPER))
              ) is None)
        check("ادمین دیتابیسی به پنل کامل بات ارتقا نمی‌گیرد",
              not access.is_admin(SITE_ADMIN) and not access.is_admin(BOT_ADMIN))
        check("VIP Helper ادمین مشترک یا سوپرادمین نیست",
              not site_auth._is_admin(VIP_HELPER) and not access.is_admin(VIP_HELPER))
        check("VIP Helper همچنان نقش دستیار بررسی سیگنال دارد",
              access.is_vip_helper(VIP_HELPER))

        root_callbacks = [
            button.callback_data
            for row in main_menu_kb(is_admin=True).inline_keyboard
            for button in row
        ]
        check("سوپرادمین منوی کامل را می‌بیند", "menu_admin" in root_callbacks)

        for uid in (SITE_ADMIN, BOT_ADMIN):
            callbacks = [
                button.callback_data
                for row in main_menu_kb(is_vip_admin=site_auth._is_staff_admin(uid)).inline_keyboard
                for button in row
            ]
            check(f"ادمین دیتابیسی فقط ورودی مدیریت VIP را می‌بیند: {uid}",
                  "adm_vip" in callbacks and "menu_admin" not in callbacks)

        q = FakeQuery(SITE_ADMIN)
        update = SimpleNamespace(
            callback_query=q,
            effective_chat=SimpleNamespace(type="private"),
        )
        guarded = await guard_callback(update, SimpleNamespace())
        check("ادمین سایت برای پنل محدود VIP از guard عبور می‌کند",
              guarded is not None and guarded[2] is False)

        helper_callbacks = [
            button.callback_data
            for row in main_menu_kb(is_vip_helper=True).inline_keyboard
            for button in row
        ]
        check("VIP Helper فقط دکمه‌ی بررسی سیگنال را می‌بیند",
              "menu_admin" not in helper_callbacks
              and "adm_vip" not in helper_callbacks
              and "adm_pending" in helper_callbacks)
    finally:
        settings.ADMIN_IDS = original_ids


def main():
    import asyncio
    try:
        asyncio.run(main_async())
    finally:
        TMP.cleanup()


if __name__ == "__main__":
    main()
