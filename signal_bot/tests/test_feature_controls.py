#!/usr/bin/env python3
"""Regression tests for durable, audited, role-scoped feature controls."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

TMP = tempfile.TemporaryDirectory(prefix="memeland-feature-controls-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("BOT_TOKEN", "123456:FEATURE-CONTROLS-TEST")
os.environ["ADMIN_IDS"] = "990000001"
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
sys.path.insert(0, str(ROOT))

from signal_bot.site import db as site_db
from signal_bot.site import feature_controls as controls


ADMIN_ID = 990000001


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


def expect_error(error_type, callback, name: str) -> None:
    try:
        callback()
    except error_type:
        print(f"PASS: {name}")
        return
    raise AssertionError(name)


def main() -> None:
    original_get_db = controls.get_db
    try:
        # Simulate the first registry schema so the in-place upgrade is covered.
        conn = site_db.get_db()
        try:
            conn.execute("""CREATE TABLE feature_controls(
                feature_key TEXT NOT NULL,
                audience TEXT NOT NULL DEFAULT 'all',
                visible INTEGER NOT NULL CHECK(visible IN (0, 1)),
                enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
                version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
                updated_at TEXT NOT NULL,
                updated_by INTEGER NOT NULL,
                PRIMARY KEY(feature_key, audience)
            )""")
            conn.execute(
                "INSERT INTO feature_controls VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("web.nav.profile", "all", 0, 1, 1, "2026-12-03T00:00:00+00:00", ADMIN_ID),
            )
            conn.commit()
        finally:
            conn.close()
        site_db.init_db()
        conn = site_db.get_db()
        try:
            columns = {
                row[1]: row for row in conn.execute("PRAGMA table_info(feature_controls)")
            }
            preserved = conn.execute(
                "SELECT visible, enabled FROM feature_controls WHERE feature_key='web.nav.profile'"
            ).fetchone()
            check("مهاجرت جدول قدیمی ستون‌های قابل‌ارث‌بری را فعال می‌کند",
                  columns["visible"][3] == 0 and columns["enabled"][3] == 0)
            check("مهاجرت مقادیر موجود را حفظ می‌کند", preserved == (0, 1))
        finally:
            conn.close()
        check("کاتالوگ کلید یکتا دارد",
              len(controls.FEATURE_BY_KEY) == len(controls.FEATURE_CATALOG))
        check("callbackهای زیرمنو هم به قابلیت صحیح وصل هستند",
              controls.feature_key_for_callback("myresult_123") == "bot.caller.report_result"
              and controls.feature_key_for_callback("notif_email") == "bot.main.notifications"
              and controls.feature_key_for_callback("role_1_vip") == "bot.admin.season_controls"
              and not controls.is_enabled("bot.admin.season_controls"))
        check("فرم‌های متنی و دستورهای مستقیم به قابلیت متصل هستند",
              controls.feature_key_for_step("broadcast_confirm") == "bot.admin.broadcast"
              and controls.feature_key_for_step("full_content") == "bot.main.submit_signal"
              and controls.feature_key_for_command("/fastcall@MemelandBot") == "bot.main.submit_signal"
              and controls.feature_key_for_command("vip_grant") == "bot.admin.vip"
              and controls.feature_key_for_command("/notifications") == "bot.main.notifications"
              and controls.feature_key_for_callback("adm_newseason") == "bot.admin.season_controls")

        defaults = controls.list_features("all")
        active = next(x for x in defaults if x["key"] == "bot.main.active_signals")
        check("قابلیت عادی به‌صورت پیش‌فرض فعال و قابل‌نمایش است",
              active["visible"] is True and active["enabled"] is True and active["version"] == 0)

        updated = controls.update_feature_control(
            "bot.main.active_signals",
            audience="all",
            visible=False,
            updated_by=ADMIN_ID,
            expected_version=0,
        )
        check("تغییر فقط وضعیت نمایش را تغییر می‌دهد",
              updated["visible"] is False and updated["enabled"] is True)
        check("وضعیت بعد از خواندن مجدد از دیتابیس باقی می‌ماند",
              controls.get_feature_state("bot.main.active_signals")["visible"] is False)
        check("پنهان‌کردن دکمه مجوز اجرای قابلیت را فعال باقی می‌گذارد",
              controls.is_enabled("bot.main.active_signals") is True)

        member_state = controls.get_feature_state("bot.main.active_signals", "member")
        check("مخاطب عضو مقدار سراسری را به ارث می‌برد",
              member_state["visible"] is False and member_state["version"] == 0)
        scoped = controls.update_feature_control(
            "bot.main.active_signals",
            audience="member",
            visible=None,
            enabled=False,
            updated_by=ADMIN_ID,
            expected_version=0,
        )
        check("مخاطب فقط فیلد اجرا را override کرده و نمایش را از سراسری می‌گیرد",
              scoped["visible"] is False and scoped["enabled"] is False)
        check("غیرفعال‌سازی قابلیت از گیت سرویس قابل‌خواندن است",
              controls.is_enabled("bot.main.active_signals", "member") is False)
        global_update = controls.update_feature_control(
            "bot.main.active_signals", audience="all", visible=True,
            updated_by=ADMIN_ID, expected_version=1,
        )
        member_after_global_change = controls.get_feature_state(
            "bot.main.active_signals", "member"
        )
        check("تغییر بعدی سراسری به فیلد بدون override مخاطب هم منتقل می‌شود",
              global_update["visible"] is True
              and member_after_global_change["visible"] is True
              and member_after_global_change["enabled"] is False)

        expect_error(
            controls.FeatureControlConflict,
            lambda: controls.update_feature_control(
                "bot.main.active_signals", audience="all", enabled=False,
                updated_by=ADMIN_ID, expected_version=0,
            ),
            "نسخه قدیمی با خطای تعارض رد می‌شود",
        )
        expect_error(
            controls.FeatureControlValidationError,
            lambda: controls.update_feature_control(
                "bot.main.admin_panel", audience="all", visible=False,
                updated_by=ADMIN_ID, expected_version=0,
            ),
            "ورودی حیاتی پنل ادمین قابل‌غیرفعال‌سازی نیست",
        )
        check("مسیر پنل ادمین محافظت‌شده همیشه فعال می‌ماند",
              controls.is_enabled("bot.main.admin_panel") is True)
        check("مسیرهای شروع/بازگشت/لغو نیز محافظت‌شده هستند",
              all(controls.is_enabled(k) for k in (
                  "bot.system.start", "bot.system.back", "bot.system.cancel")))

        expect_error(
            controls.FeatureControlValidationError,
            lambda: controls.update_feature_control(
                "bot.main.profile", enabled=False,
                updated_by=990000002, expected_version=0,
            ),
            "ادمین دیتابیسی/غیرسوپرادمین اجازه تغییر قابلیت ندارد",
        )
        expect_error(
            controls.FeatureControlValidationError,
            lambda: controls.update_feature_control(
                "bot.unknown.button", visible=False,
                updated_by=ADMIN_ID, expected_version=0,
            ),
            "کلید دلخواه و خارج از کاتالوگ رد می‌شود",
        )
        expect_error(
            controls.FeatureControlValidationError,
            lambda: controls.update_feature_control(
                "bot.main.profile", audience="root",
                visible=False, updated_by=ADMIN_ID, expected_version=0,
            ),
            "نقش مخاطب خارج از فهرست مجاز رد می‌شود",
        )
        expect_error(
            controls.FeatureControlValidationError,
            lambda: controls.update_feature_control(
                "bot.main.profile", visible="false",
                updated_by=ADMIN_ID, expected_version=0,
            ),
            "مقادیر رشته‌ای به‌جای بولین پذیرفته نمی‌شوند",
        )

        history = controls.list_feature_history(10)
        member_history = next(
            (item for item in history if item["details"].get("audience") == "member"),
            {},
        )
        check("برای هر تغییر موفق سابقه با actor و before/after ذخیره می‌شود",
              len(history) == 3
              and member_history.get("updated_by") == ADMIN_ID
              and member_history.get("details", {}).get("before", {}).get("enabled") is True
              and member_history.get("details", {}).get("after", {}).get("enabled") is False)

        # The web navigation must always retain at least one reachable destination.
        controls.update_feature_control(
            "web.nav.leaderboard", visible=False, updated_by=ADMIN_ID,
            expected_version=0,
        )
        controls.update_feature_control(
            "web.nav.academy", enabled=False, updated_by=ADMIN_ID,
            expected_version=0,
        )
        controls.update_feature_control(
            "web.nav.profile", enabled=False, updated_by=ADMIN_ID,
            expected_version=1,
        )
        check("پنهان‌کردن تب لیدربورد، API آن را فعال باقی می‌گذارد",
              controls.is_enabled("web.nav.leaderboard") is True)
        expect_error(
            controls.FeatureControlValidationError,
            lambda: controls.update_feature_control(
                "web.nav.signals", enabled=False,
                updated_by=ADMIN_ID, expected_version=0,
            ),
            "آخرین تب قابل‌دسترسی وب‌اپ قابل‌غیرفعال‌سازی نیست",
        )
        check("پس از رد تغییر، آخرین تب همچنان فعال است",
              controls.is_enabled("web.nav.signals") is True)

        # The feature write and audit insert must share one transaction.
        conn = site_db.get_db()
        try:
            conn.execute("DROP TABLE admin_action_log")
            conn.commit()
        finally:
            conn.close()
        expect_error(
            controls.FeatureControlUnavailable,
            lambda: controls.update_feature_control(
                "bot.main.profile", enabled=False,
                updated_by=ADMIN_ID, expected_version=0,
            ),
            "شکست ثبت تاریخچه کل تغییر را rollback می‌کند",
        )
        check("در صورت شکست audit هیچ فلگ نیمه‌ثبت‌شده باقی نمی‌ماند",
              controls.get_feature_state("bot.main.profile")["enabled"] is True)

        # A database outage must never turn an ordinary feature back on.
        def broken_db():
            raise sqlite3.OperationalError("database unavailable")
        controls.get_db = broken_db
        check("در زمان قطعی دیتابیس، قابلیت عادی fail-closed می‌شود",
              controls.is_enabled("bot.main.profile") is False)
        expect_error(
            controls.FeatureControlUnavailable,
            lambda: controls.list_features("all"),
            "API list به‌جای برگشت پیش‌فرض باز، خطای سرویس در دسترس نیست می‌دهد",
        )
        expect_error(
            controls.FeatureControlUnavailable,
            lambda: controls.update_feature_control(
                "bot.main.profile", enabled=False,
                updated_by=ADMIN_ID, expected_version=0,
            ),
            "خطای ایجاد اتصال در مسیر نوشتن هم fail-safe مدیریت می‌شود",
        )
        expect_error(
            controls.FeatureControlUnavailable,
            lambda: controls.list_feature_history(10),
            "خطای ایجاد اتصال در تاریخچه نیز به FeatureControlUnavailable تبدیل می‌شود",
        )
        check("مسیر بازیابی محافظت‌شده هنگام قطعی دیتابیس روشن می‌ماند",
              controls.is_enabled("bot.system.back") is True)
    finally:
        controls.get_db = original_get_db
        TMP.cleanup()


if __name__ == "__main__":
    main()
