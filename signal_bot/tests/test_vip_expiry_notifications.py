#!/usr/bin/env python3
"""Regression tests for VIP expiry timing, notification recipients and catch-up."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

TMP = tempfile.TemporaryDirectory(prefix="memeland-vip-expiry-")
ROOT = Path(__file__).resolve().parents[1]
SITE_DB = Path(TMP.name) / "site.db"
BOT_DB = Path(TMP.name) / "signals.db"

os.environ.setdefault("BOT_TOKEN", "123456:LOCAL-VIP-EXPIRY-TEST")
os.environ["ADMIN_IDS"] = "910000001"
os.environ["SITE_DB_FILE"] = str(SITE_DB)
os.environ["DB_FILE"] = str(BOT_DB)
sys.path.insert(0, str(ROOT))

from signal_bot.config import settings
from signal_bot.site import auth, vip
from signal_bot.handlers import vip as vip_handlers
from signal_bot.site.db import get_db as get_site_db
from signal_bot.db.connection import get_db as get_bot_db
from signal_bot.jobs import scheduled
from signal_bot.services import vip_group


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


class FakeBot:
    def __init__(self):
        self.sent = []

    async def get_chat(self, chat_id):
        return SimpleNamespace(first_name="VIP", last_name="Member", username="vip_member")

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((int(chat_id), str(text)))


def main() -> None:
    original_vip_get_db = vip.get_db
    original_group_enabled = vip_group.group_enabled
    original_admin_ids = settings.ADMIN_IDS
    original_grace = settings.VIP_GRACE_HOURS
    original_warn_days = settings.VIP_WARN_DAYS

    def temporary_vip_db():
        conn = sqlite3.connect(SITE_DB, timeout=8)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    try:
        vip.get_db = temporary_vip_db
        vip_group.group_enabled = lambda: False
        settings.ADMIN_IDS = [910000001]
        settings.VIP_GRACE_HOURS = 6
        settings.VIP_WARN_DAYS = [3]
        vip.init_db()

        # Build staff rows in both stores. VIP Helper must not receive admin notices.
        for factory, admin_id, helper_id in (
            (get_site_db, 910000002, 910000004),
            (get_bot_db, 910000003, 910000005),
        ):
            conn = factory()
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS staff ("
                    "user_id INTEGER PRIMARY KEY, role TEXT NOT NULL, added_at TEXT NOT NULL)"
                )
                conn.execute(
                    "INSERT OR REPLACE INTO staff(user_id, role, added_at) VALUES(?,?,?)",
                    (admin_id, "admin", "2026-01-01T00:00:00"),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO staff(user_id, role, added_at) VALUES(?,?,?)",
                    (helper_id, "vip_helper", "2026-01-01T00:00:00"),
                )
                conn.commit()
            finally:
                conn.close()

        admin_ids = auth.get_admin_ids()
        check("ادمین‌های ENV و هر دو دیتابیس شناسایی می‌شوند",
              set(admin_ids) == {910000001, 910000002, 910000003})
        check("VIP Helper به‌اشتباه گیرنده اعلان ادمین نیست",
              910000004 not in admin_ids and 910000005 not in admin_ids)
        check("دستورات VIP بات هم ادمین دیتابیسی وب را می‌پذیرند",
              vip_handlers._admin_id(SimpleNamespace(
                  effective_user=SimpleNamespace(id=910000002)
              )) == 910000002)
        check("دستورات VIP بات به VIP Helper دسترسی مدیریت نمی‌دهند",
              vip_handlers._admin_id(SimpleNamespace(
                  effective_user=SimpleNamespace(id=910000004)
              )) is None)

        now = datetime.now(timezone.utc)
        expiry = now - timedelta(hours=1)
        expired_uid = 920000001
        expired_member = vip.grant(expired_uid, 30, granted_by=910000001)
        conn = temporary_vip_db()
        try:
            conn.execute(
                "UPDATE vip_memberships SET expires_at=? WHERE id=?",
                (expiry.isoformat(), expired_member["id"]),
            )
            conn.commit()
        finally:
            conn.close()

        # Expiry notification must be queued at expires_at, not after the 6-hour grace.
        vip.expire_due_memberships(now=now)
        pending = vip.list_pending_expiry_notifications()
        check("اعلان انقضا در خود زمان پایان، پیش از اتمام grace صف می‌شود",
              any(item["id"] == expired_member["id"] for item in pending))
        check("دوره طی مهلت grace همچنان برای نهایی‌سازی فعال می‌ماند",
              vip.get_active(expired_uid)["status"] == "active")

        bot = FakeBot()
        context = SimpleNamespace(bot=bot)

        async def run_notification_checks():
            await scheduled.vip_expiry_job(context)
            delivered = [chat_id for chat_id, _ in bot.sent]
            check("اعلان انقضا به عضو ارسال می‌شود", delivered.count(expired_uid) == 1)
            check("اعلان انقضا به تمام مدیران ENV/وب/بات می‌رسد",
                  all(delivered.count(uid) == 1 for uid in admin_ids))
            sent_after_first_run = len(bot.sent)

            await scheduled.vip_expiry_job(context)
            check("اجرای مجدد جاب اعلان موفق قبلی را تکرار نمی‌کند",
                  len(bot.sent) == sent_after_first_run)

            # An outage that misses the exact 3-day bucket must still produce
            # one catch-up warning while the membership has not yet expired.
            warning_uid = 920000002
            warning_member = vip.grant(warning_uid, 30, granted_by=910000001)
            future_expiry = datetime.now(timezone.utc) + timedelta(days=1, hours=12)
            conn = temporary_vip_db()
            try:
                conn.execute(
                    "UPDATE vip_memberships SET expires_at=? WHERE id=?",
                    (future_expiry.isoformat(), warning_member["id"]),
                )
                conn.commit()
            finally:
                conn.close()

            start_count = len(bot.sent)
            await scheduled.vip_expiry_job(context)
            warning_messages = [
                message for chat_id, message in bot.sent[start_count:]
                if chat_id == warning_uid
            ]
            check("هشدار سه‌روزه پس از ازدست‌رفتن بازه دقیق، جبرانی ارسال می‌شود",
                  len(warning_messages) == 1 and "کمتر از ۳ روز" in warning_messages[0])
            warning_count = len(bot.sent)
            await scheduled.vip_expiry_job(context)
            check("هشدار جبرانی سه‌روزه فقط یک‌بار ارسال می‌شود",
                  len(bot.sent) == warning_count)

        asyncio.run(run_notification_checks())

        # A renewal made during grace supersedes a queued but not-yet-delivered expiry notice.
        renewed_uid = 920000003
        renewed_member = vip.grant(renewed_uid, 30, granted_by=910000001)
        old_expiry = datetime.now(timezone.utc) - timedelta(hours=1)
        conn = temporary_vip_db()
        try:
            conn.execute(
                "UPDATE vip_memberships SET expires_at=? WHERE id=?",
                (old_expiry.isoformat(), renewed_member["id"]),
            )
            conn.commit()
        finally:
            conn.close()
        renewed = vip.extend(renewed_uid, 30, granted_by=910000001)
        check("تمدید موفق، اعلان انقضای دوره قبلی را از صف خارج می‌کند",
              not any(item["id"] == renewed_member["id"]
                      for item in vip.list_pending_expiry_notifications()))
        check("برای دوره قدیمی رویداد لغو اعلان ثبت شد",
              vip.has_event(renewed_member["id"], "expiry_notifications_superseded"))
        check("بعد از تمدید، دوره جدید فعال است",
              vip.get_active(renewed_uid)["id"] == renewed["id"])

        # Grace controls group/status finalization only.
        final_now = expiry + timedelta(hours=7)
        vip.expire_due_memberships(now=final_now)
        check("پس از پایان grace وضعیت دوره منقضی می‌شود",
              vip.get_membership(expired_member["id"])["status"] == "expired")

    finally:
        vip.get_db = original_vip_get_db
        vip_group.group_enabled = original_group_enabled
        settings.ADMIN_IDS = original_admin_ids
        settings.VIP_GRACE_HOURS = original_grace
        settings.VIP_WARN_DAYS = original_warn_days
        TMP.cleanup()


if __name__ == "__main__":
    main()
