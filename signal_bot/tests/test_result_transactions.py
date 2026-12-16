#!/usr/bin/env python3
"""Atomic result/outbox consistency without ranking side effects."""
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
from signal_bot.db import connection as bot_db, signals_repo, users_repo
from signal_bot.services import results

bot_db.init_db()
USER_ID = 9201
users_repo.register_user(USER_ID, "atomic", "Atomic Test")
SIGNAL_ID = signals_repo.insert_signal(USER_ID, "$ATOMIC", description="atomic result test")
signals_repo.set_signal_status(SIGNAL_ID, "approved")
initial_profile = users_repo.get_profile_fields(USER_ID)

def result_events():
    conn = bot_db.get_db()
    try:
        return conn.execute("SELECT COUNT(*) FROM sync_outbox WHERE signal_id=? AND event_type=?", (SIGNAL_ID, "signal.result")).fetchone()[0]
    finally:
        conn.close()

initial_events = result_events()

checks = []


def check(name: str, condition: bool, detail: str = "") -> None:
    checks.append((name, bool(condition)))
    print(("PASS " if condition else "FAIL ") + name + (f" [{detail}]" if detail else ""))


# Inject an outbox failure: neither the result nor its event may commit.
conn = bot_db.get_db()
try:
    conn.execute(
        f"""CREATE TRIGGER fail_atomic_result_event
            BEFORE INSERT ON sync_outbox
            WHEN NEW.signal_id={SIGNAL_ID} AND NEW.event_type=\'signal.result\'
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

check("Outbox failure rolls back the result",
      failed_as_expected and signals_repo.get_signal_for_result(SIGNAL_ID)[4] == "open"
      and result_events() == initial_events,
      str(signals_repo.get_signal_for_result(SIGNAL_ID)))

conn = bot_db.get_db()
try:
    conn.execute("DROP TRIGGER fail_atomic_result_event")
    conn.commit()
finally:
    conn.close()

# Concurrent submissions commit exactly one result event.
def apply_same_result(_):
    return results.apply_result(SIGNAL_ID, "win_2x", set_by_user_id=1)

with ThreadPoolExecutor(max_workers=12) as pool:
    outcomes = list(pool.map(apply_same_result, range(24)))

signal = signals_repo.get_signal_for_result(SIGNAL_ID)
check("Concurrent submissions succeed", all(item.get("ok") for item in outcomes))
check("Only one first result", sum(bool(item.get("is_first_time")) for item in outcomes) == 1)
check("One durable result event", result_events() == initial_events + 1)
check("Result saved without points", signal[4] == "win_2x" and signal[5] == 0)
check("No profile or ranking mutation", users_repo.get_profile_fields(USER_ID) == initial_profile)

upgrade = results.apply_result(SIGNAL_ID, "win_5x", set_by_user_id=1)
check("Correction saved with a new event",
      upgrade.get("ok") and upgrade.get("changed")
      and signals_repo.get_signal_for_result(SIGNAL_ID)[4] == "win_5x"
      and result_events() == initial_events + 2)
check("Correction leaves profile unchanged", users_repo.get_profile_fields(USER_ID) == initial_profile)
invalid = results.apply_result(SIGNAL_ID, "unknown_result", set_by_user_id=1)
check("Invalid result rejected", not invalid.get("ok")
      and signals_repo.get_signal_for_result(SIGNAL_ID)[4] == "win_5x"
      and result_events() == initial_events + 2)

failed = [name for name, passed in checks if not passed]
print(f"\nTotal: {len(checks)} | Passed: {len(checks)-len(failed)} | Failed: {len(failed)}")
for name in failed:
    print(" -", name)
sys.exit(1 if failed else 0)
