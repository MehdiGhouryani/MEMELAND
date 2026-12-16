#!/usr/bin/env python3
"""Regression coverage for the reduced Telegram surface."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

with tempfile.TemporaryDirectory(prefix="memeland-bot-policy-") as tmp:
    os.environ["BOT_TOKEN"] = "123456:LOCAL-BOT-POLICY"
    os.environ["ADMIN_IDS"] = "990001"
    os.environ["DB_FILE"] = str(Path(tmp) / "signals.db")
    os.environ["SITE_DB_FILE"] = str(Path(tmp) / "site.db")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from signal_bot.db import connection
    from signal_bot.site import db as site_db, feature_controls
    from signal_bot.handlers import common, signals, text_router
    from signal_bot.services import bot_policy
    from signal_bot.keyboards.keyboards import main_menu_kb, caller_menu_kb, admin_section_kb

    connection.init_db()
    site_db.init_db()

    def callbacks(menu):
        return {b.callback_data for row in menu.inline_keyboard for b in row}

    async def check():
        member = SimpleNamespace(id=990002, username="member", full_name="Member")
        assert bot_policy.can_submit_signal(990001)
        assert not bot_policy.can_submit_signal(member.id)
        assert "menu_signal" not in callbacks(main_menu_kb())
        assert "menu_signal" not in callbacks(main_menu_kb(is_vip_helper=True, is_signal_giver=True))
        assert "menu_caller_hub" not in callbacks(main_menu_kb(is_signal_giver=True))
        assert "menu_signal" in callbacks(main_menu_kb(is_admin=True))
        assert "menu_leader" not in callbacks(main_menu_kb(is_admin=True))
        assert "menu_prize" not in callbacks(caller_menu_kb())
        assert "adm_endseason" not in callbacks(admin_section_kb("operations"))
        from signal_bot.keyboards.keyboards import signal_result_kb
        assert all("pt)" not in button.text for row in signal_result_kb(1).inline_keyboard for button in row)
        for key in bot_policy.RETIRED_FEATURES:
            state = feature_controls.get_feature_state(key)
            assert not state["visible"] and not state["enabled"], key
            try:
                feature_controls.update_feature_control(key, enabled=True, updated_by=990001, expected_version=0)
            except feature_controls.FeatureControlValidationError:
                pass
            else:
                raise AssertionError("retired feature enabled: " + key)

        context = SimpleNamespace(chat_data={})
        for callback in ("menu_signal", "sigtype_fast", "fastcall_skipdir", "risk_low", "menu_leader", "menu_prize", "menu_caller_hub", "menu_mysignals", "menu_myresults", "selfresult_1_win_2x"):
            query = SimpleNamespace(data=callback, from_user=member, answer=AsyncMock())
            update = SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(type="private"))
            assert await common.guard_callback(update, context) is None, callback

        msg = SimpleNamespace(text="/fastcall PEPE", caption="", photo=[], reply_text=AsyncMock())
        update = SimpleNamespace(effective_user=member, message=msg, effective_chat=SimpleNamespace(type="private"))
        with patch.object(signals.signals_repo, "insert_signal") as insert:
            await signals.cmd_fastcall(update, context)
            await signals.cmd_fullsignal(update, context)
            await signals.photo_handler(update, context)
            await signals._submit_signal(SimpleNamespace(reply_text=AsyncMock()), context, member, "fast")
            insert.assert_not_called()

        context.chat_data["signal_step"] = "fast_coin"
        with patch.dict(text_router.STEP_HANDLERS, {"fast_coin": AsyncMock()}) as handlers:
            await text_router.text_handler(update, context)
            handlers["fast_coin"].assert_not_called()
        assert "signal_step" not in context.chat_data
        print("PASS: retired ranking and restricted signal entrypoints")

    asyncio.run(check())
