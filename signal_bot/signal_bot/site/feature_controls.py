"""Registry and durable controls for bot/web features.

Visibility controls affect presentation only. Capability enforcement must call
is_enabled() at every server-side entry point; hiding a button is never an
authorization boundary.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from signal_bot.site.db import get_db


AUDIENCES = (
    "all",
    "member",
    "signal_giver",
    "vip",
    "vip_helper",
    "staff_admin",
    "super_admin",
)

FEATURE_CATALOG = (
    # Telegram bot: main menu.
    {"key": "bot.main.active_signals", "title": "سیگنال‌های فعال", "surface": "bot",
     "group": "منوی اصلی", "callback": "menu_activesignals", "default_visible": True,
     "default_enabled": True, "description": "نمایش فهرست سیگنال‌های فعال."},
    {"key": "bot.main.ranking", "title": "رتبه‌بندی و جوایز", "surface": "bot",
     "group": "منوی اصلی", "callback": "menu_leader", "default_visible": True,
     "default_enabled": True, "description": "ورود به هاب رتبه‌بندی و جوایز."},
    {"key": "bot.main.webapp", "title": "ورود به Memeland Hub", "surface": "bot",
     "group": "منوی اصلی", "callback": None, "default_visible": True,
     "default_enabled": True, "description": "دکمه WebApp ربات؛ نمایش آن به تنظیم بودن SITE_URL هم وابسته است."},
    {"key": "bot.main.profile", "title": "پروفایل و آمار", "surface": "bot",
     "group": "منوی اصلی", "callback": "menu_profile", "default_visible": True,
     "default_enabled": True, "description": "نمایش پروفایل و آمار کاربر."},
    {"key": "bot.main.submit_signal", "title": "ثبت سیگنال", "surface": "bot",
     "group": "منوی اصلی", "callback": "menu_signal", "default_visible": True,
     "default_enabled": True, "description": "شروع فرایند ثبت سیگنال."},
    {"key": "bot.main.support", "title": "پشتیبانی", "surface": "bot",
     "group": "منوی اصلی", "callback": "menu_support", "default_visible": True,
     "default_enabled": True, "description": "نمایش مسیر ارتباط با پشتیبانی."},
    {"key": "bot.main.notifications", "title": "اعلان‌ها", "surface": "bot",
     "group": "منوی اصلی", "callback": "menu_notifications", "default_visible": True,
     "default_enabled": True, "description": "مدیریت اعلان‌های کاربر."},
    {"key": "bot.main.caller_hub", "title": "منوی سیگنال‌دهنده", "surface": "bot",
     "group": "منوی اصلی", "callback": "menu_caller_hub", "default_visible": True,
     "default_enabled": True, "description": "منوی ابزارهای کاربران سیگنال‌دهنده."},
    {"key": "bot.main.admin_panel", "title": "پنل ادمین", "surface": "bot",
     "group": "منوی اصلی", "callback": "menu_admin", "default_visible": True,
     "default_enabled": True, "protected": True,
     "description": "مسیر ورود سوپرادمین به پنل؛ همیشه باید در دسترس بماند."},

    # Telegram bot: caller and ranking hubs.
    {"key": "bot.caller.my_signals", "title": "سیگنال‌های من", "surface": "bot",
     "group": "منوی سیگنال‌دهنده", "callback": "menu_mysignals", "default_visible": True,
     "default_enabled": True, "description": "فهرست سیگنال‌های ثبت‌شده توسط کاربر."},
    {"key": "bot.caller.report_result", "title": "ثبت نتیجه سیگنال", "surface": "bot",
     "group": "منوی سیگنال‌دهنده", "callback": "menu_myresults", "default_visible": True,
     "default_enabled": True, "description": "ثبت نتیجه توسط صاحب سیگنال."},
    {"key": "bot.caller.prize_pool", "title": "استخر جایزه", "surface": "bot",
     "group": "منوی سیگنال‌دهنده", "callback": "menu_prize", "default_visible": True,
     "default_enabled": True, "description": "نمایش وضعیت استخر جایزه."},
    {"key": "bot.ranking.leaderboard", "title": "لیدربورد", "surface": "bot",
     "group": "هاب رتبه‌بندی", "callback": "menu_leader", "default_visible": True,
     "default_enabled": True, "description": "نمایش رتبه‌بندی کاربران."},
    {"key": "bot.ranking.hall_of_fame", "title": "تابلوی افتخار", "surface": "bot",
     "group": "هاب رتبه‌بندی", "callback": "menu_halloffame", "default_visible": True,
     "default_enabled": True, "description": "نمایش برگزیدگان و سوابق افتخار."},
    {"key": "bot.ranking.my_rewards", "title": "پاداش‌های من", "surface": "bot",
     "group": "هاب رتبه‌بندی", "callback": "menu_myrewards", "default_visible": True,
     "default_enabled": True, "description": "نمایش پاداش‌های شخصی کاربر."},
    {"key": "bot.ranking.prize_pool", "title": "استخر جایزه در هاب", "surface": "bot",
     "group": "هاب رتبه‌بندی", "callback": "menu_prize", "default_visible": True,
     "default_enabled": True, "description": "تب استخر جایزه در هاب رتبه‌بندی."},

    # Telegram bot: admin panel. The access path itself is protected above.
    {"key": "bot.admin.pending_signals", "title": "سیگنال‌های در انتظار", "surface": "bot",
     "group": "پنل ادمین", "callback": "adm_pending", "default_visible": True,
     "default_enabled": True, "description": "صف بازبینی سیگنال‌ها."},
    {"key": "bot.admin.manage_users", "title": "مدیریت کاربران", "surface": "bot",
     "group": "پنل ادمین", "callback": "adm_users", "default_visible": True,
     "default_enabled": True, "description": "جست‌وجو و مدیریت کاربران."},
    {"key": "bot.admin.vip", "title": "مدیریت اشتراک VIP", "surface": "bot",
     "group": "پنل ادمین", "callback": "adm_vip", "default_visible": True,
     "default_enabled": True, "description": "مدیریت دوره‌های اشتراک VIP."},
    {"key": "bot.admin.reports", "title": "گزارش‌ها و مالی", "surface": "bot",
     "group": "پنل ادمین", "callback": "adm_stats", "default_visible": True,
     "default_enabled": True, "description": "گزارش‌های مدیریتی و مالی."},
    {"key": "bot.admin.export", "title": "خروجی داده‌ها", "surface": "bot",
     "group": "پنل ادمین", "callback": "adm_export", "default_visible": True,
     "default_enabled": True, "description": "خروجی CSV گزارش‌ها."},
    {"key": "bot.admin.broadcast", "title": "پیام همگانی", "surface": "bot",
     "group": "پنل ادمین", "callback": "adm_broadcast", "default_visible": True,
     "default_enabled": True, "description": "ارسال پیام همگانی پس از پیش‌نمایش و تأیید."},
    {"key": "bot.admin.season_controls", "title": "مدیریت فصل و جوایز", "surface": "bot",
     "group": "پنل ادمین", "callback": "adm_endseason", "default_visible": True,
     "default_enabled": True, "description": "کنترل دوره‌ها و تقسیم جوایز."},
    {"key": "bot.admin.help", "title": "راهنمای پنل", "surface": "bot",
     "group": "پنل ادمین", "callback": "adm_help", "default_visible": True,
     "default_enabled": True, "description": "راهنمای ابزارهای مدیریتی."},

    # Web app navigation.
    {"key": "web.nav.signals", "title": "سیگنال‌ها", "surface": "web",
     "group": "نوار پیمایش وب", "callback": "signals", "default_visible": True,
     "default_enabled": True, "description": "تب سیگنال‌ها در نوار پیمایش."},
    {"key": "web.nav.leaderboard", "title": "رتبه‌بندی", "surface": "web",
     "group": "نوار پیمایش وب", "callback": "leaderboard", "default_visible": True,
     "default_enabled": True, "description": "تب رتبه‌بندی در نوار پیمایش."},
    {"key": "web.nav.academy", "title": "آکادمی", "surface": "web",
     "group": "نوار پیمایش وب", "callback": "academy", "default_visible": True,
     "default_enabled": True, "description": "تب محتوای آموزشی."},
    {"key": "web.nav.profile", "title": "پروفایل", "surface": "web",
     "group": "نوار پیمایش وب", "callback": "profile", "default_visible": True,
     "default_enabled": True, "description": "تب پروفایل کاربر."},

    # Recovery and authorization paths are deliberately immutable.
    {"key": "bot.system.start", "title": "شروع و بازیابی منو", "surface": "bot",
     "group": "مسیرهای محافظت‌شده", "callback": "/start", "default_visible": True,
     "default_enabled": True, "protected": True,
     "description": "ورودی اصلی و مسیر بازیابی تجربه کاربر."},
    {"key": "bot.system.back", "title": "بازگشت", "surface": "bot",
     "group": "مسیرهای محافظت‌شده", "callback": "back_main", "default_visible": True,
     "default_enabled": True, "protected": True,
     "description": "مسیر بازگشت به منوی اصلی."},
    {"key": "bot.system.cancel", "title": "لغو عملیات", "surface": "bot",
     "group": "مسیرهای محافظت‌شده", "callback": "cancel", "default_visible": True,
     "default_enabled": True, "protected": True,
     "description": "خروج امن از فرم‌ها و مراحل نیمه‌تمام."},
)

FEATURE_BY_KEY = {item["key"]: item for item in FEATURE_CATALOG}
_MAX_SQLITE_INT = 2**63 - 1


class FeatureControlError(Exception):
    """Base error for invalid feature-control operations."""


class FeatureControlValidationError(FeatureControlError, ValueError):
    pass


class FeatureControlConflict(FeatureControlError):
    pass


class FeatureControlUnavailable(FeatureControlError):
    pass


def _validate_audience(audience: Any) -> str:
    value = str(audience or "all").strip().lower()
    if value not in AUDIENCES:
        raise FeatureControlValidationError("مخاطب تنظیمات نامعتبر است.")
    return value


def _feature(feature_key: Any) -> dict:
    key = str(feature_key or "").strip()
    item = FEATURE_BY_KEY.get(key)
    if item is None:
        raise FeatureControlValidationError("قابلیت ناشناخته است.")
    return item


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _bool_value(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise FeatureControlValidationError(f"{field} باید مقدار بولی باشد.")
    return value


def _read_records(conn, feature_key: str, audience: str):
    rows = conn.execute(
        """
        SELECT feature_key, audience, visible, enabled, version, updated_at, updated_by
          FROM feature_controls
         WHERE feature_key = ? AND audience IN (?, 'all')
        """,
        (feature_key, audience),
    ).fetchall()
    return {row[1]: row for row in rows}


def _effective_state(item: dict, records: dict, audience: str) -> dict:
    record = records.get(audience) if audience != "all" else None
    source_audience = audience if record else "all"
    if record is None:
        record = records.get("all")
    if record is None:
        return {
            "visible": bool(item.get("default_visible", True)),
            "enabled": bool(item.get("default_enabled", True)),
            "source_audience": "default",
        }
    return {
        "visible": bool(record[2]),
        "enabled": bool(record[3]),
        "source_audience": source_audience,
        "updated_at": record[5],
        "updated_by": record[6],
    }


def list_features(audience: str = "all") -> list[dict]:
    """Return catalog metadata and effective settings for one audience.

    Database errors deliberately propagate; callers must not silently fall
    back to permissive defaults when a persisted kill switch cannot be read.
    """
    audience = _validate_audience(audience)
    conn = get_db()
    try:
        result = []
        for item in FEATURE_CATALOG:
            records = _read_records(conn, item["key"], audience)
            effective = _effective_state(item, records, audience)
            scoped = records.get(audience) if audience != "all" else records.get("all")
            result.append({
                **item,
                "protected": bool(item.get("protected", False)),
                **effective,
                "version": int(scoped[4]) if scoped else 0,
            })
        return result
    except sqlite3.Error as exc:
        raise FeatureControlUnavailable("خواندن تنظیمات قابلیت‌ها ممکن نیست.") from exc
    finally:
        conn.close()


def get_feature_state(feature_key: str, audience: str = "all") -> dict:
    item = _feature(feature_key)
    audience = _validate_audience(audience)
    conn = get_db()
    try:
        records = _read_records(conn, item["key"], audience)
        effective = _effective_state(item, records, audience)
        scoped = records.get(audience) if audience != "all" else records.get("all")
        return {
            "key": item["key"],
            **effective,
            "version": int(scoped[4]) if scoped else 0,
            "protected": bool(item.get("protected", False)),
        }
    except sqlite3.Error as exc:
        raise FeatureControlUnavailable("خواندن وضعیت قابلیت ممکن نیست.") from exc
    finally:
        conn.close()


def is_enabled(feature_key: str, audience: str = "all") -> bool:
    """Fail closed for ordinary features; protected recovery routes stay on."""
    item = _feature(feature_key)
    if item.get("protected"):
        return True
    try:
        return bool(get_feature_state(feature_key, audience).get("enabled"))
    except (FeatureControlUnavailable, sqlite3.Error):
        return False


def update_feature_control(
    feature_key: str,
    *,
    audience: str = "all",
    visible: bool | None = None,
    enabled: bool | None = None,
    updated_by: int,
    expected_version: int,
) -> dict:
    """Atomically update a feature and append its before/after audit record."""
    item = _feature(feature_key)
    audience = _validate_audience(audience)
    if item.get("protected"):
        raise FeatureControlValidationError("این مسیر سیستمی محافظت‌شده و غیرقابل‌تغییر است.")
    if visible is None and enabled is None:
        raise FeatureControlValidationError("حداقل یکی از visible یا enabled باید ارسال شود.")
    if visible is not None:
        visible = _bool_value(visible, "visible")
    if enabled is not None:
        enabled = _bool_value(enabled, "enabled")
    if isinstance(updated_by, bool):
        raise FeatureControlValidationError("شناسه مدیر نامعتبر است.")
    try:
        actor = int(updated_by)
        version_expected = int(expected_version)
    except (TypeError, ValueError, OverflowError) as exc:
        raise FeatureControlValidationError("شناسه مدیر یا نسخه نامعتبر است.") from exc
    if actor <= 0 or actor > _MAX_SQLITE_INT or version_expected < 0:
        raise FeatureControlValidationError("شناسه مدیر یا نسخه خارج از محدوده است.")

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        scoped = conn.execute(
            """
            SELECT visible, enabled, version
              FROM feature_controls
             WHERE feature_key = ? AND audience = ?
            """,
            (item["key"], audience),
        ).fetchone()
        current_version = int(scoped[2]) if scoped else 0
        if current_version != version_expected:
            raise FeatureControlConflict("تنظیم توسط مدیر دیگری تغییر کرده است؛ فهرست را تازه‌سازی کن.")

        records = _read_records(conn, item["key"], audience)
        before = _effective_state(item, records, audience)
        next_visible = before["visible"] if visible is None else visible
        next_enabled = before["enabled"] if enabled is None else enabled
        next_version = current_version + 1
        now = _now()

        conn.execute(
            """
            INSERT INTO feature_controls(
                feature_key, audience, visible, enabled, version, updated_at, updated_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(feature_key, audience) DO UPDATE SET
                visible = excluded.visible,
                enabled = excluded.enabled,
                version = excluded.version,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (item["key"], audience, int(next_visible), int(next_enabled),
             next_version, now, actor),
        )

        after = {
            "visible": bool(next_visible),
            "enabled": bool(next_enabled),
            "source_audience": audience,
            "updated_at": now,
            "updated_by": actor,
        }
        details = {
            "surface": item["surface"],
            "audience": audience,
            "before": {
                "visible": bool(before["visible"]),
                "enabled": bool(before["enabled"]),
                "source_audience": before.get("source_audience", "default"),
            },
            "after": after,
            "version": next_version,
        }
        conn.execute(
            """
            INSERT INTO admin_action_log(
                admin_telegram_id, action, target, details, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                actor,
                "feature_control.updated",
                item["key"],
                json.dumps(details, ensure_ascii=False, separators=(",", ":")),
                now,
            ),
        )
        conn.commit()
        return {
            "key": item["key"],
            "audience": audience,
            **after,
            "version": next_version,
        }
    except FeatureControlError:
        conn.rollback()
        raise
    except sqlite3.Error as exc:
        conn.rollback()
        raise FeatureControlUnavailable("ذخیره تنظیم قابلیت ناموفق بود؛ هیچ تغییری اعمال نشد.") from exc
    finally:
        conn.close()


def list_feature_history(limit: int = 50) -> list[dict]:
    if isinstance(limit, bool):
        raise FeatureControlValidationError("تعداد ردیف‌های تاریخچه نامعتبر است.")
    try:
        size = int(limit)
    except (TypeError, ValueError, OverflowError) as exc:
        raise FeatureControlValidationError("تعداد ردیف‌های تاریخچه نامعتبر است.") from exc
    if size < 1 or size > 100:
        raise FeatureControlValidationError("تعداد ردیف‌های تاریخچه باید بین ۱ تا ۱۰۰ باشد.")

    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT id, admin_telegram_id, target, details, created_at
              FROM admin_action_log
             WHERE action = 'feature_control.updated'
             ORDER BY id DESC
             LIMIT ?
            """,
            (size,),
        ).fetchall()
        items = []
        for row in rows:
            try:
                details = json.loads(row[3] or "{}")
            except (TypeError, json.JSONDecodeError):
                details = {}
            items.append({
                "id": int(row[0]),
                "updated_by": int(row[1]),
                "key": row[2],
                "details": details,
                "created_at": row[4],
            })
        return items
    except sqlite3.Error as exc:
        raise FeatureControlUnavailable("خواندن تاریخچه تغییرات ممکن نیست.") from exc
    finally:
        conn.close()
