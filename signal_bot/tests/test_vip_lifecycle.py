#!/usr/bin/env python3
"""آزمون رگرسیون مستقل چرخه‌ی ورود/خروج VIP و بازصدور لینک دعوت."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
TEMP = tempfile.TemporaryDirectory(prefix="memeland-vip-lifecycle-")
DB_PATH = Path(TEMP.name) / "site.db"

os.environ.setdefault("BOT_TOKEN", "123456:LOCAL-VIP-TEST-TOKEN")
os.environ.setdefault("ADMIN_IDS", "1")
os.environ["SITE_DB_FILE"] = str(DB_PATH)
os.environ["DB_FILE"] = str(Path(TEMP.name) / "signals.db")
sys.path.insert(0, str(ROOT))

from signal_bot.site import vip
from signal_bot.services import vip_group


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


class FakeBot:
    def __init__(self):
        self.member_status = "left"
        self.created = 0
        self.sent = 0
        self.revoked = 0

    async def get_chat_member(self, chat_id, user_id):
        return SimpleNamespace(status=self.member_status, is_member=False)

    async def create_chat_invite_link(self, **kwargs):
        self.created += 1
        return SimpleNamespace(invite_link=f"https://t.me/+test-{self.created}")

    async def send_message(self, **kwargs):
        self.sent += 1

    async def revoke_chat_invite_link(self, **kwargs):
        self.revoked += 1


def main() -> None:
    original_get_db = vip.get_db
    original_group_id = vip_group._configured_group_id
    try:
        def temporary_db():
            conn = sqlite3.connect(DB_PATH, timeout=5)
            conn.execute("PRAGMA foreign_keys=ON")
            return conn

        vip.get_db = temporary_db
        vip.init_db()
        vip_group._configured_group_id = lambda: -1001234567890

        uid = 990001234
        item = vip.grant(uid, 30, granted_by=1)
        bot = FakeBot()

        async def exercise_invites():
            first = await vip_group.issue_invite(bot, item)
            second = await vip_group.issue_invite(bot, item)
            check("اولین دعوت ارسال شد", first == "sent")
            check("دعوت تازه دوباره‌کاری نمی‌شود", second == "already_sent")
            check("برای دعوت تازه فقط یک لینک ساخته شد", bot.created == 1)

            conn = temporary_db()
            try:
                old = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
                conn.execute(
                    "UPDATE vip_events SET created_at=? "
                    "WHERE membership_id=? AND event='invite_issued'",
                    (old, item["id"]),
                )
                conn.commit()
            finally:
                conn.close()

            third = await vip_group.issue_invite(bot, item)
            check("پس از انقضای ۴۸ساعته لینک جدید صادر شد", third == "sent")
            check("لینک قبلی پیش از بازصدور لغو شد", bot.revoked == 1)
            check("پیام دعوت تازه تحویل شد", bot.sent == 2)

            bot.member_status = "member"
            before = bot.created
            current = await vip_group.issue_invite(bot, item, force=True)
            check("عضو فعلی دعوت تازه دریافت نمی‌کند", current == "already_member")
            check("برای عضو فعلی لینک اضافه ساخته نشد", bot.created == before)

        asyncio.run(exercise_invites())

        # The actual membership transition remains independent from subscription status.
        now = datetime.now(timezone.utc) + timedelta(seconds=10)
        joined = vip.record_group_join(uid, now=now)
        check("ورود واقعی روی دوره‌ی فعال ثبت شد", bool(joined and joined["joined_group_at"]))
        check("عضو فعلی در صف دعوت مجدد نیست", not vip.list_active_missing_invite(now=now))

        left = vip.record_group_leave(uid, now=now + timedelta(seconds=2))
        duplicate_left = vip.record_group_leave(uid, now=now + timedelta(seconds=3))
        check("خروج داوطلبانه ثبت شد", left is True)
        check("callback خروج تکراری idempotent است", duplicate_left is False)
        check("خروج گروهی، اشتراک را لغو نمی‌کند", vip.get_active(uid)["status"] == "active")
        check("خروج بعد از دعوت، کاربر را برای بازصدور لینک واجد شرایط می‌کند",
              len(vip.list_active_missing_invite(now=now + timedelta(seconds=3))) == 1)

        rejoined = vip.record_group_join(uid, now=now + timedelta(seconds=4))
        check("ورود دوباره ثبت شد", rejoined["joined_group_at"] > joined["joined_group_at"])

        # Even transitions with identical second-resolution timestamps are ordered by event ID.
        same_second = now + timedelta(minutes=1)
        check("خروج هم‌ثانیه ثبت می‌شود",
              vip.record_group_leave(uid, now=same_second) is True)
        check("خروج هم‌ثانیه دوباره ثبت نمی‌شود",
              vip.record_group_leave(uid, now=same_second) is False)
        joined_same_second = vip.record_group_join(uid, now=same_second)
        check("ورود مجدد در همان ثانیه ثبت می‌شود",
              joined_same_second["joined_group_at"] == same_second.replace(microsecond=0).isoformat())
        check("callback ورود تکراری در همان ثانیه رویداد تازه نمی‌سازد",
              vip.record_group_join(uid, now=same_second)["joined_group_at"]
              == joined_same_second["joined_group_at"])

        conn = temporary_db()
        try:
            events = [
                row[0] for row in conn.execute(
                    "SELECT event FROM vip_events WHERE membership_id=? ORDER BY id",
                    (item["id"],),
                )
            ]
        finally:
            conn.close()
        check("تاریخچه شامل رویداد ورود مجدد است", "rejoined" in events)
        check("تاریخچه خروج داوطلبانه را نگه می‌دارد", "left" in events)

        admin_page = vip.list_admin_memberships(status="all", query=str(uid), page=1, page_size=10)
        check("فهرست مدیریتی با شناسه جست‌وجو می‌کند",
              admin_page["total"] == 1 and admin_page["items"][0]["telegram_id"] == uid)
        check("فهرست مدیریتی وضعیت گروه را نشان می‌دهد",
              admin_page["items"][0]["group_status"] == "member")

        for extra_id in range(uid + 1, uid + 11):
            vip.grant(extra_id, 30, granted_by=1)
        revoked_item = vip.grant(uid + 11, 30, granted_by=1)
        vip.revoke(uid + 11, granted_by=1, reason="pagination test")

        active_page = vip.list_admin_memberships(status="active", page=1, page_size=5)
        check("فیلتر فعال و تعداد کل کار می‌کند", active_page["total"] == 11)
        check("صفحه اول تعداد محدود رکورد دارد", len(active_page["items"]) == 5)
        check("خلاصه وضعیت‌ها تعداد فعال را برمی‌گرداند",
              active_page["summary"]["active"] == 11)
        check("تعداد صفحات برای فهرست بزرگ درست است",
              active_page["page"] == 1 and active_page["pages"] == 3)
        last_page = vip.list_admin_memberships(status="active", page=3, page_size=5)
        check("صفحه آخر رکورد باقی‌مانده را نشان می‌دهد",
              last_page["page"] == 3 and len(last_page["items"]) == 1)
        clamped_page = vip.list_admin_memberships(status="active", page=99, page_size=5)
        check("صفحه خارج از محدوده به آخرین صفحه معتبر برمی‌گردد",
              clamped_page["page"] == 3 and len(clamped_page["items"]) == 1)
        revoked_page = vip.list_admin_memberships(status="revoked", page=1, page_size=5)
        check("فیلتر لغوشده‌ها کار می‌کند", revoked_page["total"] == 1)
        check("خلاصه وضعیت، تعداد لغوشده را گزارش می‌کند",
              revoked_page["summary"]["revoked"] == 1 and revoked_page["summary"]["all"] == 12)
        event_history = vip.list_membership_events(item["id"], limit=20)
        check("API تاریخچه جدیدترین رویداد را اول برمی‌گرداند",
              bool(event_history) and event_history[0]["event"] == "rejoined")
        check("جست‌وجوی بدون نتیجه فهرست خالی می‌دهد",
              vip.list_admin_memberships(query="123123123123")["total"] == 0)
        try:
            vip.list_admin_memberships(status="unknown")
        except ValueError:
            invalid_status_rejected = True
        else:
            invalid_status_rejected = False
        check("وضعیت نامعتبر رد می‌شود", invalid_status_rejected)
    finally:
        vip.get_db = original_get_db
        vip_group._configured_group_id = original_group_id
        TEMP.cleanup()


if __name__ == "__main__":
    main()
