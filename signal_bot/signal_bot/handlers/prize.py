"""نمایش استخر جایزه؛ بدون مسیر دریافت وجه یا ساخت فاکتور."""
from telegram import Update
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from signal_bot.formatters.texts import prize_pool_text
from signal_bot.keyboards.keyboards import ranking_hub_kb
from signal_bot.handlers.common import guard_callback


async def prize_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """نمایش وضعیت استخر جایزه و فصل فعال."""
    guard = await guard_callback(update, context)
    if guard is None:
        return
    query, _, _, _ = guard
    if query.data == "menu_prize":
        await query.edit_message_text(
            prize_pool_text(),
            reply_markup=ranking_hub_kb("prize"),
            parse_mode=ParseMode.HTML,
        )
