"""
نام کاربری بات از Telegram Bot API دریافت و فقط در حافظه‌ی همین فرایند نگه‌داری می‌شود.
این مقدار برای ساخت لینک مستقیم به بات در رابط وب‌اپ استفاده می‌شود.
"""
from signal_bot.logger import logger

_bot_username = ""


async def ensure_bot_username(bot) -> str:
    """نام کاربری بات را یک بار از Telegram می‌خواند و در cache فرایند نگه می‌دارد."""
    global _bot_username
    if _bot_username:
        return _bot_username

    try:
        me = await bot.get_me()
        _bot_username = (getattr(me, "username", "") or "").strip().lstrip("@")
    except Exception as e:  # noqa: BLE001 — شکست این درخواست فقط لینک مستقیم بات را پنهان می‌کند
        logger.warning(f"BotNameErr: err={e}")
        return ""

    if _bot_username:
        logger.info(f"BotName: detected @{_bot_username}")
    return _bot_username


def get_bot_username() -> str:
    """نام کاربری cache‌شده‌ی بات را برمی‌گرداند؛ در صورت نبود، رشته‌ی خالی."""
    return _bot_username
