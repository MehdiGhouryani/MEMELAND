"""تنها لایه‌ی دسترسی به تنظیمات قابل‌مدیریت اپلیکیشن سایت."""
import re
import sqlite3
from datetime import datetime, timezone

from signal_bot.config import settings
from signal_bot.site.db import get_db

SETTING_DEFAULTS = {
    "support_username": "",
    "support_telegram_id": "",
    "support_message": "برای خرید اشتراک VIP یا پشتیبانی، به پیوی ادمین پیام بده.",
    "vip_group_id": "",
}

_ENV_ATTRIBUTES = {
    "support_username": "SUPPORT_USERNAME",
    "support_telegram_id": "SUPPORT_TELEGRAM_ID",
    "support_message": "SUPPORT_MESSAGE",
    "vip_group_id": "VIP_GROUP_ID",
}

_MAX_SQLITE_INT = 2**63 - 1


def _validate_key(key):
    key = str(key or "").strip()
    if key not in SETTING_DEFAULTS:
        raise ValueError(f"Unknown app setting: {key}")
    return key


def _effective_value(key, stored_value=None, default=None):
    if stored_value is not None and str(stored_value).strip():
        return str(stored_value)

    env_value = getattr(settings, _ENV_ATTRIBUTES[key], "")
    if env_value is not None and str(env_value).strip():
        return str(env_value).strip()

    if default is not None:
        return default
    return SETTING_DEFAULTS[key]


def get(key, default=None):
    """مقدار مؤثر: override غیرخالی دیتابیس، سپس env و در نهایت پیش‌فرض امن."""
    key = _validate_key(key)
    stored = None
    try:
        conn = get_db()
        try:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?", (key,)
            ).fetchone()
            if row:
                stored = row[0]
        finally:
            conn.close()
    except sqlite3.Error:
        stored = None
    return _effective_value(key, stored, default)


def get_many(keys):
    """دریافت چند تنظیم با یک اتصال؛ خروجی شامل مقادیر مؤثر است."""
    requested = list(dict.fromkeys(_validate_key(key) for key in keys))
    if not requested:
        return {}

    stored = {}
    try:
        conn = get_db()
        try:
            placeholders = ",".join("?" for _ in requested)
            rows = conn.execute(
                f"SELECT key, value FROM app_settings WHERE key IN ({placeholders})",
                requested,
            ).fetchall()
            stored = {row[0]: row[1] for row in rows}
        finally:
            conn.close()
    except sqlite3.Error:
        stored = {}

    return {key: _effective_value(key, stored.get(key)) for key in requested}


def set_many(values, updated_by=None):
    """ثبت اتمیک چند override؛ مقدار خالی به env/default برمی‌گردد."""
    if not isinstance(values, dict):
        raise ValueError("Settings must be a mapping")

    clean = {}
    for raw_key, value in values.items():
        key = _validate_key(raw_key)
        clean[key] = "" if value is None else str(value)

    actor = None
    if updated_by is not None:
        actor = int(updated_by)
        if actor <= 0 or actor > _MAX_SQLITE_INT:
            raise ValueError("Invalid updated_by")

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = get_db()
    try:
        with conn:
            conn.executemany(
                """
                INSERT INTO app_settings(key, value, updated_at, updated_by)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at,
                    updated_by = excluded.updated_by
                """,
                [(key, value, now, actor) for key, value in clean.items()],
            )
    finally:
        conn.close()


def set(key, value, updated_by=None):
    """ثبت یک override؛ مقدار خالی باعث fallback به env یا default می‌شود."""
    key = _validate_key(key)
    set_many({key: "" if value is None else str(value)}, updated_by)
    return get(key)


def get_support_url():
    """ساخت لینک تماس بر اساس تنظیمات مؤثر و سپس اولین ادمین پیکربندی‌شده."""
    username = str(get("support_username", "") or "").strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", username):
        return f"https://t.me/{username}"

    support_id = str(get("support_telegram_id", "") or "").strip()
    for candidate in [support_id, *getattr(settings, "ADMIN_IDS", [])]:
        raw = str(candidate or "").strip()
        if raw.isdecimal():
            try:
                value = int(raw)
            except (ValueError, OverflowError):
                continue
            if 0 < value <= _MAX_SQLITE_INT:
                return f"tg://user?id={value}"
    return None
