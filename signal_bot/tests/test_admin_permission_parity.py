#!/usr/bin/env python3
"""Verify that site staff admins receive the same bot admin permissions as ENV admins."""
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
from signal_bot.services import access
from signal_bot.keyboards.keyboards import main_menu_kb
from signal_bot.handlers.common import guard_callback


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
        self.data = "menu_admin"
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

        check("سوپرادمین ENV در بات ادمین است", access.is_admin(ENV_ADMIN))
        check("مدیر ثبت‌شده در دیتابیس وب در بات ادمین است", access.is_admin(SITE_ADMIN))
        check("مدیر ثبت‌شده در دیتابیس بات در بات ادمین است", access.is_admin(BOT_ADMIN))
        check("VIP Helper ادمین کامل محسوب نمی‌شود", not access.is_admin(VIP_HELPER))
        check("VIP Helper همچنان نقش دستیار بررسی سیگنال دارد",
              access.is_vip_helper(VIP_HELPER))

        for uid in (ENV_ADMIN, SITE_ADMIN, BOT_ADMIN):
            callbacks = [
                button.callback_data
                for row in main_menu_kb(is_admin=access.is_admin(uid)).inline_keyboard
                for button in row
            ]
            check(f"منوی ادمین برای مدیر {uid} نمایش داده می‌شود", "menu_admin" in callbacks)

        q = FakeQuery(SITE_ADMIN)
        update = SimpleNamespace(
            callback_query=q,
            effective_chat=SimpleNamespace(type="private"),
        )
        guarded = await guard_callback(update, SimpleNamespace())
        check("guard_callback مدیر وب را با is_admin=True تحویل می‌دهد",
              guarded is not None and guarded[2] is True)

        helper_callbacks = [
            button.callback_data
            for row in main_menu_kb(is_vip_helper=True).inline_keyboard
            for button in row
        ]
        check("VIP Helper منوی کامل ادمین را نمی‌گیرد",
              "menu_admin" not in helper_callbacks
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
