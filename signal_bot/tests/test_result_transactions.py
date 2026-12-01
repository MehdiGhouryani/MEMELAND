#!/usr/bin/env python3
"""Atomic result/score consistency under injected failures and concurrent updates."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="memeland-result-atomic-")
os.environ.update({
    "BOT_TOKEN": "123456:LOCAL-RESULT-TEST",
    "ADMIN_IDS": "1",
    "DB_FILE": str(Path(TMP) / "signals.db"),
    "SITE_DB_FILE": str(Path(TMP) / "site.db"),
    "NOTIFY_DB_FILE": str(Path(TMP) / "notify.db"),
})
sys.path.insert(0, ".")
from signal_bot.config import settings
from signal_bot.db import connection as bot_db, signals_repo, users_repo
from signal_bot.services import results

bot_db.init_db()
USER_ID = 9201
users_repo.register_user(USER_ID, "atomic", "Atomic Test")
SIGNAL_ID = signals_repo.insert_signal(USER_ID, "$ATOMIC", description="atomic result test")
signals_repo.set_signal_status(SIGNAL_ID, "approved")
BASE_POINTS = int(settings.POINT_TABLE["win_2x"])
BONUS_AT_FIRST_STREAK = int(settings.STREAK_BONUS.get(1, 0))

checks = []


def check(name: str, condition: bool, detail: str = "") -> None:
    checks.append((name, bool(condition)))
    print(("PASS " if condition else "FAIL ") + name + (f" [{detail}]" if detail else ""))


# Inject an abort in the users update. The signal result must roll back with it.
conn = bot_db.get_db()
try:
    conn.execute(
        f"""CREATE TRIGGER fail_atomic_user_update
            BEFORE UPDATE OF total_pts ON users
            WHEN OLD.user_id={USER_ID}
            BEGIN SELECT RAISE(ABORT, 'injected result transaction failure'); END"""
    )
    conn.commit()
finally:
    conn.close()

failed_as_expected = False
try:
    results.apply_result(SIGNAL_ID, "win_2x", set_by_user_id=1)
except sqlite3.DatabaseError:
    failed_as_expected = True

check("خطای نوشتن کاربر باعث rollback نتیجه هم می‌شود",
      failed_as_expected and signals_repo.get_signal_for_result(SIGNAL_ID)[4] == "open",
      str(signals_repo.get_signal_for_result(SIGNAL_ID)))

conn = bot_db.get_db()
try:
    conn.execute("DROP TRIGGER fail_atomic_user_update")
    conn.commit()
finally:
    conn.close()

# Concurrent retries of the same first result must award points/streak exactly once.
def apply_same_result(_):
    return results.apply_result(SIGNAL_ID, "win_2x", set_by_user_id=1)

with ThreadPoolExecutor(max_workers=12) as pool:
    outcomes = list(pool.map(apply_same_result, range(24)))

profile = users_repo.get_profile_fields(USER_ID)
signal = signals_repo.get_signal_for_result(SIGNAL_ID)
first_time_count = sum(1 for item in outcomes if item.get("is_first_time"))
expected_total = BASE_POINTS + BONUS_AT_FIRST_STREAK
check("درخواست‌های هم‌زمان همگی موفق می‌شوند", all(item.get("ok") for item in outcomes))
check("نتیجه‌ی اولیه فقط یک‌بار امتیاز پایه می‌دهد",
      users_repo.get_total_pts(USER_ID) == expected_total,
      f"expected={expected_total}, actual={users_repo.get_total_pts(USER_ID)}")
check("فقط یک درخواست اولین ثبت نتیجه بوده است", first_time_count == 1, str(first_time_count))
check("استریک اولین نتیجه فقط یک‌بار افزایش یافته است",
      profile and profile[2] == 1, str(profile))
check("سیگنال با امتیاز نهایی سازگار است",
      signal and signal[4] == "win_2x" and signal[5] == BASE_POINTS, str(signal))

# A later result update applies only the difference and does not repeat streak/bonus.
upgrade_points = int(settings.POINT_TABLE["win_5x"])
upgrade = results.apply_result(SIGNAL_ID, "win_5x", set_by_user_id=1)
expected_after_upgrade = expected_total + upgrade_points - BASE_POINTS
check("ارتقای نتیجه فقط اختلاف امتیاز را اعمال می‌کند",
      upgrade.get("ok") and upgrade.get("delta_points") == upgrade_points - BASE_POINTS
      and users_repo.get_total_pts(USER_ID) == expected_after_upgrade,
      f"expected={expected_after_upgrade}, actual={users_repo.get_total_pts(USER_ID)}")
check("ارتقای نتیجه استریک را دوباره تغییر نمی‌دهد",
      users_repo.get_profile_fields(USER_ID)[2] == 1)

failed = [name for name, passed in checks if not passed]
print(f"\nTotal: {len(checks)} | Passed: {len(checks)-len(failed)} | Failed: {len(failed)}")
for name in failed:
    print(" -", name)
sys.exit(1 if failed else 0)
