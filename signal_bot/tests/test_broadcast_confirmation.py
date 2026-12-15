#!/usr/bin/env python3
"""Regression tests for the superadmin broadcast preview/confirmation workflow."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

TMP = tempfile.TemporaryDirectory(prefix="memeland-broadcast-confirm-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("BOT_TOKEN", "123456:LOCAL-BROADCAST-CONFIRM-TEST")
os.environ["ADMIN_IDS"] = "981000001"
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
sys.path.insert(0, str(ROOT))

from signal_bot.handlers import admin as admin_handlers
from signal_bot.db import connection as bot_db, broadcast_repo


SUPERADMIN_ID = 981000001
DB_STAFF_ADMIN_ID = 981000002
RECIPIENTS = [982000001, 982000002, 982000003]


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


class FakeQuery:
    def __init__(self, data: str, *, chat_id: int = SUPERADMIN_ID):
        self.data = data
        self.from_user = SimpleNamespace(id=SUPERADMIN_ID)
        self.message = SimpleNamespace(chat_id=chat_id)
        self.edits = []

    async def edit_message_text(self, text, **kwargs):
        self.edits.append((text, kwargs))


class FakeMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


class FakeContext:
    def __init__(self):
        self.chat_data = {}
        self.bot = SimpleNamespace()


def callback_update(query: FakeQuery):
    return SimpleNamespace(
        callback_query=query,
        effective_chat=SimpleNamespace(type="private"),
    )


def text_update():
    message = FakeMessage()
    return SimpleNamespace(message=message), message


async def main_async() -> None:
    originals = {
        "admin_ids": admin_handlers.ADMIN_IDS,
        "guard": admin_handlers.guard_callback,
        "recipients": admin_handlers.users_repo.list_unblocked_user_ids,
        "send": admin_handlers.safe_send_message,
        "insert": admin_handlers.broadcast_repo.insert_broadcast,
    }

    sent_messages = []
    broadcast_rows = []
    authorization = {"allowed": True}

    async def fake_guard(update, context):
        query = update.callback_query
        user = SimpleNamespace(id=query.from_user.id)
        return query, user, authorization["allowed"], False

    def list_recipients():
        return list(RECIPIENTS)

    async def safe_send(_bot, *, chat_id, text, **kwargs):
        sent_messages.append({"chat_id": chat_id, "text": text, **kwargs})
        return True

    def insert_broadcast(user_id, text, sent):
        broadcast_rows.append((user_id, text, sent))

    try:
        bot_db.init_db()
        admin_handlers.ADMIN_IDS = [SUPERADMIN_ID]
        admin_handlers.guard_callback = fake_guard
        admin_handlers.users_repo.list_unblocked_user_ids = list_recipients
        admin_handlers.safe_send_message = safe_send
        admin_handlers.broadcast_repo.insert_broadcast = insert_broadcast

        context = FakeContext()

        # A database staff admin is not a superadmin and cannot open the flow.
        authorization["allowed"] = False
        q = FakeQuery("adm_broadcast")
        await admin_handlers.admin_callback(callback_update(q), context)
        check(
            "ادمین دیتابیسی بدون مجوز سوپرادمین نمی‌تواند فرم همگانی را باز کند",
            "step" not in context.chat_data and not q.edits,
        )
        check("بازکردن غیرمجاز فرم هیچ پیامی ارسال نمی‌کند", not sent_messages)

        authorization["allowed"] = True
        q = FakeQuery("adm_broadcast")
        await admin_handlers.admin_callback(callback_update(q), context)
        check("ورود مجاز فقط مرحله دریافت پیش‌نویس را فعال می‌کند",
              context.chat_data.get("step") == "broadcast")
        check("هنگام بازکردن فرم هنوز ارسال انجام نمی‌شود", not sent_messages)

        draft = "هشدار مهم & اطلاعیه <نسخه آزمایشی>"
        update, message = text_update()
        await admin_handlers.handle_step_broadcast(
            update, context, SimpleNamespace(id=SUPERADMIN_ID), draft
        )
        check("متن فقط به‌عنوان پیش‌نویس ذخیره می‌شود",
              context.chat_data.get("step") == "broadcast_confirm"
              and context.chat_data.get("broadcast_draft") == draft)
        check("پیش‌نمایش تعداد گیرندگان فعلی را نشان می‌دهد",
              len(message.replies) == 1
              and "گیرندگان فعلی: 3 کاربر" in message.replies[0][0])
        preview_markup = message.replies[0][1]["reply_markup"]
        preview_callbacks = [
            button.callback_data
            for row in preview_markup.inline_keyboard
            for button in row
        ]
        first_preview_token = context.chat_data.get("broadcast_token")
        check("پیش‌نمایش دکمه تأیید و لغو توکن‌دار و جداگانه دارد",
              bool(first_preview_token)
              and preview_callbacks == [
                  f"adm_broadcast_confirm_{first_preview_token}",
                  f"adm_broadcast_cancel_{first_preview_token}",
              ])
        check("ساخت پیش‌نمایش به هیچ کاربری پیام نمی‌فرستد", not sent_messages)

        # Cancel discards the draft and cannot send it.
        q = FakeQuery(f"adm_broadcast_cancel_{first_preview_token}")
        await admin_handlers.admin_callback(callback_update(q), context)
        check("لغو پیش‌نویس state و متن را پاک می‌کند",
              "step" not in context.chat_data
              and "broadcast_draft" not in context.chat_data)
        check("لغو هیچ ارسال یا رکوردی ثبت نمی‌کند",
              not sent_messages and not broadcast_rows)

        # Recreate the preview and explicitly confirm it.
        q = FakeQuery("adm_broadcast")
        await admin_handlers.admin_callback(callback_update(q), context)
        update, message = text_update()
        await admin_handlers.handle_step_broadcast(
            update, context, SimpleNamespace(id=SUPERADMIN_ID), draft
        )

        confirm_token = context.chat_data.get("broadcast_token")
        check("هر پیش‌نویس توکن متفاوت از پیش‌نویس قبلی دارد",
              bool(confirm_token) and confirm_token != first_preview_token)

        stale = FakeQuery(f"adm_broadcast_confirm_{first_preview_token}")
        await admin_handlers.admin_callback(callback_update(stale), context)
        check("دکمه قدیمی نمی‌تواند پیش‌نویس جدید را تأیید کند",
              context.chat_data.get("step") == "broadcast_confirm"
              and context.chat_data.get("broadcast_draft") == draft
              and not sent_messages)

        q = FakeQuery(f"adm_broadcast_confirm_{confirm_token}")
        await admin_handlers.admin_callback(callback_update(q), context)
        check("تأیید صریح پیام را به همه گیرندگان واجدشرایط می‌فرستد",
              [item["chat_id"] for item in sent_messages] == RECIPIENTS)
        check("متن ارسالی به‌صورت HTML امن escape شده است",
              "&amp;" in sent_messages[0]["text"]
              and "&lt;نسخه آزمایشی&gt;" in sent_messages[0]["text"])
        check("ارسال موفق در تاریخچه broadcast ثبت می‌شود",
              broadcast_rows == [(SUPERADMIN_ID, draft, len(RECIPIENTS))])
        attempt = broadcast_repo.get_attempt(confirm_token)
        check("توکن تأیید پیش از ارسال در SQLite به‌صورت durable قفل و تکمیل شده است",
              attempt is not None
              and attempt["status"] == "completed"
              and attempt["recipient_count"] == len(RECIPIENTS)
              and attempt["sent_count"] == len(RECIPIENTS))
        check("پس از تکمیل ارسال، state موقت پاک می‌شود",
              "step" not in context.chat_data
              and "broadcast_draft" not in context.chat_data)

        # A repeated callback is stale and must be idempotently ignored.
        duplicate = FakeQuery(f"adm_broadcast_confirm_{confirm_token}")
        await admin_handlers.admin_callback(callback_update(duplicate), context)
        check("callback تکراری پس از پایان، دوباره ارسال نمی‌کند",
              len(sent_messages) == len(RECIPIENTS)
              and len(broadcast_rows) == 1)

        # Simulate stale PicklePersistence state after a process restart.
        context.chat_data.update({
            "step": "broadcast_confirm",
            "broadcast_draft": draft,
            "broadcast_token": confirm_token,
        })
        replay = FakeQuery(f"adm_broadcast_confirm_{confirm_token}")
        await admin_handlers.admin_callback(callback_update(replay), context)
        check("قفل SQLite حتی با state قدیمی پس از ری‌استارت از ارسال دوباره جلوگیری می‌کند",
              len(sent_messages) == len(RECIPIENTS)
              and len(broadcast_rows) == 1
              and "step" not in context.chat_data)

        # The preview itself must fit Telegram's message length ceiling.
        context.chat_data["step"] = "broadcast"
        update, message = text_update()
        await admin_handlers.handle_step_broadcast(
            update, context, SimpleNamespace(id=SUPERADMIN_ID), "x" * 4000
        )
        check("پیش‌نمایش طولانی قبل از ذخیره state رد می‌شود",
              len(message.replies) == 1
              and "پیش‌نمایش طولانی" in message.replies[0][0]
              and context.chat_data.get("step") == "broadcast"
              and "broadcast_draft" not in context.chat_data)

        # HTML expansion is validated before a preview can be confirmed.
        context.chat_data["step"] = "broadcast"
        update, message = text_update()
        await admin_handlers.handle_step_broadcast(
            update, context, SimpleNamespace(id=SUPERADMIN_ID), "&" * 1000
        )
        check("متن بیش‌ازحد پس از escape رد می‌شود و نیاز به کوتاه‌سازی دارد",
              len(message.replies) == 1
              and "کوتاه‌ترش کن" in message.replies[0][0]
              and context.chat_data.get("step") == "broadcast"
              and "broadcast_draft" not in context.chat_data)
        check("متن نامعتبر به مرحله تأیید یا ارسال نمی‌رسد",
              len(sent_messages) == len(RECIPIENTS)
              and len(broadcast_rows) == 1)

        # Text entry is also superadmin-only, independent of callback UI.
        update, message = text_update()
        await admin_handlers.handle_step_broadcast(
            update, context, SimpleNamespace(id=DB_STAFF_ADMIN_ID), "متن غیرمجاز"
        )
        check("ادمین دیتابیسی نمی‌تواند با ارسال متن از مسیر همگانی عبور کند",
              context.chat_data.get("step") == "broadcast"
              and not message.replies
              and len(sent_messages) == len(RECIPIENTS))
    finally:
        admin_handlers.ADMIN_IDS = originals["admin_ids"]
        admin_handlers.guard_callback = originals["guard"]
        admin_handlers.users_repo.list_unblocked_user_ids = originals["recipients"]
        admin_handlers.safe_send_message = originals["send"]
        admin_handlers.broadcast_repo.insert_broadcast = originals["insert"]


def main() -> None:
    import asyncio
    try:
        asyncio.run(main_async())
    finally:
        TMP.cleanup()


if __name__ == "__main__":
    main()
