"""Telegram account summary; no ranking or rewards."""
from telegram import Update
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from signal_bot.formatters.texts import profile_headline_text
from signal_bot.keyboards.keyboards import back_main_kb
from signal_bot.handlers.common import guard_callback


def profile_headline_kb():
    return back_main_kb()


async def profile_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    guard = await guard_callback(update, context)
    if guard is None:
        return
    q, user, _, _ = guard
    if q.data in ("menu_stats", "menu_profile", "menu_profile_details"):
        await q.edit_message_text(
            profile_headline_text(user.id),
            reply_markup=profile_headline_kb(),
            parse_mode=ParseMode.HTML,
        )
