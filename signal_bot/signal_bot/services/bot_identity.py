"""
نام کاربری بات (U3): اگر TELEGRAM_BOT_USERNAME در .env خالی است، یک بار از Telegram خوانده می‌شود.
بدون آن، دکمه‌ی «ثبت از ربات» در وب‌اپ هرگز نشان داده نمی‌شود.
"""
from signal_bot.config import settings
from signal_bot.logger import logger


async def ensure_bot_username(bot) -> str:
    current = (getattr(settings, "TELEGRAM_BOT_USERNAME", "") or "").strip().lstrip("@")
    if current:
        return current
    try:
        me = await bot.get_me()
        name = (getattr(me, "username", "") or "").strip().lstrip("@")
    except Exception as e:  # noqa: BLE001 — نبودن نام بات فقط یک دکمه را پنهان می‌کند
        logger.warning(f"BotNameErr: err={e}")
        return ""
    if name:
        settings.TELEGRAM_BOT_USERNAME = name
        logger.info(f"BotName: detected @{name}")
    return name
