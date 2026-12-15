#!/usr/bin/env python3
"""Regression tests for the Telegram VIP admin panel and shared membership store."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

TMP = tempfile.TemporaryDirectory(prefix="memeland-vip-panel-")
ROOT = Path(__file__).resolve().parents[1]
SITE_DB = Path(TMP.name) / "site.db"
BOT_DB = Path(TMP.name) / "signals.db"

os.environ.setdefault("BOT_TOKEN", "123456:LOCAL-VIP-PANEL-TEST")
os.environ["ADMIN_IDS"] = "930000001"
os.environ["SITE_DB_FILE"] = str(SITE_DB)
os.environ["DB_FILE"] = str(BOT_DB)
sys.path.insert(0, str(ROOT))

from signal_bot.config import settings
from signal_bot.site import vip
from signal_bot.handlers import vip as vip_handlers
from signal_bot.keyboards.keyboards import admin_kb, admin_section_kb
from signal_bot.handlers.text_router import STEP_HANDLERS


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


def main() -> None:
    original_get_db = vip.get_db
    original_admin_ids = settings.ADMIN_IDS

    def temporary_db():
        conn = sqlite3.connect(SITE_DB, timeout=8)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    try:
        vip.get_db = temporary_db
        settings.ADMIN_IDS = [930000001]
        vip.init_db()

        # One active member, one expired member, and one revoked membership.
        active = vip.grant(940000001, 30, granted_by=930000001)
        expired = vip.grant(940000002, 30, granted_by=930000001)
        conn = temporary_db()
        try:
            conn.execute(
                "UPDATE vip_memberships SET status='expired' WHERE id=?",
                (expired["id"],),
            )
            conn.commit()
        finally:
            conn.close()
        revoked = vip.grant(940000003, 30, granted_by=930000001)
        vip.revoke(940000003, granted_by=930000001, reason="test")

        body, markup = vip_handlers.build_admin_vip_view("all", "", 1)
        callback_data = [
            button.callback_data
            for row in markup.inline_keyboard
            for button in row
        ]
        check("پنل بات همان فهرست مشترک VIP را می‌خواند",
              "940000001" in body and "940000002" in body)
        check("فهرست وضعیت‌های VIP را نمایش می‌دهد",
              "فعال" in body and "منقضی" in body and "لغوشده" in body)
        check("دکمه‌های جزئیات، تمدید، دعوت و لغو برای عضو فعال ساخته می‌شوند",
              f"adm_vip_detail_{active['id']}" in callback_data
              and "adm_vip_extend_940000001" in callback_data
              and "adm_vip_invite_940000001" in callback_data
              and "adm_vip_revoke_940000001" in callback_data)
        check("فیلتر همه‌ی وضعیت‌ها و جست‌وجو در کیبورد هستند",
              "adm_vip_status_all" in callback_data
              and "adm_vip_status_active" in callback_data
              and "adm_vip_status_expired" in callback_data
              and "adm_vip_status_revoked" in callback_data
              and "adm_vip_status_pending" in callback_data
              and "adm_vip_search" in callback_data
              and "adm_vip_grant" in callback_data)

        detail_text, detail_markup = vip_handlers.build_admin_vip_detail(active["id"])
        detail_callbacks = [
            button.callback_data
            for row in detail_markup.inline_keyboard
            for button in row
        ]
        check("جزئیات دوره و تاریخچه رویدادها نمایش داده می‌شود",
              "جزئیات اشتراک VIP" in detail_text and "اشتراک اعطا شد" in detail_text)
        check("بازگشت از جزئیات به فهرست موجود است", "adm_vip" in detail_callbacks)

        admin_callbacks = [
            button.callback_data
            for row in admin_kb().inline_keyboard
            for button in row
        ]
        member_section_callbacks = [
            button.callback_data
            for row in admin_section_kb("members").inline_keyboard
            for button in row
        ]
        check("پنل سطح اول ادمین گزینه‌های موضوعی دارد",
              {"adm_section_signals", "adm_section_members",
               "adm_section_reports", "adm_section_operations"}
              .issubset(set(admin_callbacks)))
        check("مدیریت اشتراک VIP در زیرمنوی کاربران حفظ شده است",
              "adm_vip" in member_section_callbacks)
        expected_active_actions = {
            "adm_pending", "adm_result", "adm_fixresult",
            "adm_users", "adm_vip",
            "adm_stats", "adm_broadcast",
        }
        all_section_callbacks = {
            button.callback_data
            for section in ("signals", "members", "reports", "operations")
            for row in admin_section_kb(section).inline_keyboard
            for button in row
        }
        check("عملیات ضروری باقی مانده‌اند",
              expected_active_actions.issubset(all_section_callbacks))
        check("عملیات منسوخ نمایش داده نمی‌شوند",
              not {"adm_donations", "adm_export", "adm_endseason", "adm_newseason"} & all_section_callbacks)
        check("سه مرحله متنی VIP به TextRouter وصل هستند",
              STEP_HANDLERS.get("vip_grant_input") is vip_handlers.handle_step_vip_grant
              and STEP_HANDLERS.get("vip_extend_input") is vip_handlers.handle_step_vip_extend
              and STEP_HANDLERS.get("vip_search_input") is vip_handlers.handle_step_vip_search)

        # Search must use numeric Telegram IDs and the same store.
        search_body, search_markup = vip_handlers.build_admin_vip_view("all", "940000002", 1)
        check("جست‌وجوی شناسه فقط کاربر موردنظر را برمی‌گرداند",
              "940000002" in search_body and "940000001" not in search_body)
    finally:
        vip.get_db = original_get_db
        settings.ADMIN_IDS = original_admin_ids
        TMP.cleanup()


if __name__ == "__main__":
    main()
