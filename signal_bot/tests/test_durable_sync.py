#!/usr/bin/env python3
"""Crash/retry integration tests for the durable signal synchronization outbox."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(tempfile.mkdtemp(prefix="memeland-durable-sync-"))
os.environ.update({
    "BOT_TOKEN": "123456:LOCAL-DURABLE-SYNC-TEST",
    "ADMIN_IDS": "1",
    "DB_FILE": str(ROOT / "signals.db"),
    "SITE_DB_FILE": str(ROOT / "site.db"),
    "NOTIFY_DB_FILE": str(ROOT / "notify.db"),
})
sys.path.insert(0, ".")
from signal_bot.config import settings
from signal_bot.db import connection as bot_db, signals_repo, users_repo
from signal_bot.site import db as site_db, signals as site_signals
from signal_bot.services import durable_sync, results, site_sync

settings.setup_logging()
bot_db.init_db()
site_db.init_db()

checks = []


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f" [{detail}]" if detail else ""))


def retry_now(source: str, signal_id: int, event_type: str) -> None:
    conn = durable_sync._get_db(source)
    try:
        conn.execute(
            """UPDATE sync_outbox SET status='pending', next_attempt_at=0,
               locked_until=NULL WHERE signal_id=? AND event_type=?""",
            (signal_id, event_type),
        )
        conn.commit()
    finally:
        conn.close()


def scalar(source: str, query: str, params=()):
    conn = durable_sync._get_db(source)
    try:
        row = conn.execute(query, params).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


USER_ID = 982001
users_repo.register_user(USER_ID, "durable", "Durable User")
BOT_ID = signals_repo.insert_signal(USER_ID, "$DURABLE", description="created from bot")
signals_repo.set_signal_status(BOT_ID, "approved")
check(
    "تأیید تکراری یک رویداد Create دوم ایجاد نمی‌کند",
    scalar("bot", "SELECT COUNT(*) FROM sync_outbox WHERE signal_id=? AND event_type='signal.created'", (BOT_ID,)) == 1,
)

# Failure after source commit but before the destination insert.
original_bot_create = durable_sync._apply_bot_create_to_site
durable_sync._apply_bot_create_to_site = lambda *_args: (_ for _ in ()).throw(
    RuntimeError("injected crash before site insert")
)
try:
    first = durable_sync.process_pending_events(10)
finally:
    durable_sync._apply_bot_create_to_site = original_bot_create
check(
    "خطای ایجاد مقصد، رویداد منبع را از بین نمی‌برد",
    first["failed"] == 1
    and scalar("bot", "SELECT status FROM sync_outbox WHERE signal_id=? AND event_type='signal.created'", (BOT_ID,)) == "pending"
    and site_signals.get_id_by_bot_signal_id(BOT_ID) is None,
    str(first),
)

retry_now("bot", BOT_ID, "signal.created")
second = durable_sync.process_pending_events(10)
SITE_ID = site_signals.get_id_by_bot_signal_id(BOT_ID)
check(
    "retry ایجاد را انجام می‌دهد و لینک دوطرفه می‌سازد",
    second["delivered"] >= 1 and SITE_ID is not None
    and signals_repo.get_by_site_id(SITE_ID) == BOT_ID,
    str(second),
)
durable_sync.process_pending_events(10)
check(
    "اجرای دوباره رویداد ایجاد، ردیف تکراری نمی‌سازد",
    scalar("site", "SELECT COUNT(*) FROM signals WHERE bot_signal_id=?", (BOT_ID,)) == 1,
)

# A single source queue must drain several events even when the other queue is empty.
conn = durable_sync._get_db("site")
try:
    conn.execute("BEGIN IMMEDIATE")
    for number in range(3):
        durable_sync.enqueue_event(
            conn, SITE_ID, "signal.edited",
            {"fields": {"coin": f"$SERIAL{number}"}},
        )
    conn.commit()
except Exception:
    conn.rollback()
    raise
finally:
    conn.close()
drained = durable_sync.process_pending_events(10)
check(
    "worker بیش از دو رویداد یک Outbox را در یک sweep تخلیه می‌کند",
    drained["processed"] == 3 and drained["delivered"] == 3
    and drained["site_pending"] == 0,
    str(drained),
)

# The Telegram image upload may finish after the create event was delivered.
# Its independent event must update the existing row and remain retryable.
original_image = durable_sync._apply_bot_image_to_site
durable_sync._apply_bot_image_to_site = lambda *_args: (_ for _ in ()).throw(
    RuntimeError("injected image destination failure")
)
try:
    image_first = asyncio.run(site_sync.push_signal_created(
        BOT_ID, USER_ID, "$DURABLE", None, "full",
        note="created from bot", photo_url="/static/uploads/durable.jpg",
        channel="alt", caller_name="Durable User",
    ))
finally:
    durable_sync._apply_bot_image_to_site = original_image
check(
    "شکست تحویل تصویر، رسید Create را خراب نمی‌کند و تصویر در صف می‌ماند",
    not image_first
    and scalar("bot", "SELECT status FROM sync_outbox WHERE signal_id=? AND event_type='signal.image'", (BOT_ID,)) == "pending",
)
retry_now("bot", BOT_ID, "signal.image")
image_retry = durable_sync.process_pending_events(10)
check(
    "retry تصویر را روی همان رکورد موجود تحویل می‌دهد",
    image_retry["delivered"] >= 1
    and scalar("site", "SELECT before_img FROM signals WHERE id=?", (SITE_ID,)) == "/static/uploads/durable.jpg"
    and scalar("site", "SELECT COUNT(*) FROM signals WHERE bot_signal_id=?", (BOT_ID,)) == 1,
    str(image_retry),
)

# A bot result and its outbox event commit atomically, with no scoring.
original_bot_result = durable_sync._apply_bot_result_to_site
result = results.apply_result(BOT_ID, "win_2x", set_by_user_id=1)
durable_sync._apply_bot_result_to_site = lambda *_args: (_ for _ in ()).throw(
    RuntimeError("injected failure before site result")
)
try:
    failed_result = durable_sync.process_pending_events(10)
finally:
    durable_sync._apply_bot_result_to_site = original_bot_result
check(
    "نتیجه در مبدأ commit شده، ولی رویداد مقصد منتظر retry است",
    result.get("ok") and failed_result["failed"] == 1
    and signals_repo.get_signal_for_result(BOT_ID)[4] == "win_2x"
    and signals_repo.get_signal_for_result(BOT_ID)[5] == 0
    and site_signals.get_by_id_full(SITE_ID)["outcome_status"] == "open",
    str(failed_result),
)
points_after_first_result = users_repo.get_total_pts(USER_ID)
retry_now("bot", BOT_ID, "signal.result")
delivered_result = durable_sync.process_pending_events(10)
check(
    "retry نتیجه را به سایت می‌رساند",
    delivered_result["delivered"] >= 1
    and site_signals.get_by_id_full(SITE_ID)["outcome_status"] == "win"
    and site_sync.site_result_to_bot_key(
        site_signals.get_by_id_full(SITE_ID)["result"], "win"
    ) == "win_2x",
    str(delivered_result),
)
durable_sync.process_pending_events(10)
check(
    "تکرار رسید نتیجه امتیاز ربات را دوباره افزایش نمی‌دهد",
    users_repo.get_total_pts(USER_ID) == points_after_first_result,
)

# Site edits are durable and do not echo back as a new bot event.
site_signals.edit_signal(SITE_ID, coin="$EDITED", risk_level="high")
original_site_edit = durable_sync._apply_site_edit_to_bot
durable_sync._apply_site_edit_to_bot = lambda *_args: (_ for _ in ()).throw(
    RuntimeError("injected site edit delivery failure")
)
try:
    failed_edit = durable_sync.process_pending_events(10)
finally:
    durable_sync._apply_site_edit_to_bot = original_site_edit
check("ویرایش سایت در Outbox باقی می‌ماند", failed_edit["failed"] == 1)
retry_now("site", SITE_ID, "signal.edited")
delivered_edit = durable_sync.process_pending_events(10)
bot_fields = signals_repo.get_signal_owner(BOT_ID)
check(
    "retry ویرایش فقط یک‌بار به سیگنال ربات اعمال می‌شود",
    delivered_edit["delivered"] >= 1 and bot_fields[1] == "$EDITED" and bot_fields[7] == "high",
    str(bot_fields),
)

# A site-side result uses the same atomic result/score transaction in bot.db.
site_signals.set_result(SITE_ID, "+50%", "win")
original_site_result = durable_sync._apply_site_result_to_bot
durable_sync._apply_site_result_to_bot = lambda *_args: (_ for _ in ()).throw(
    RuntimeError("injected site result delivery failure")
)
try:
    failed_site_result = durable_sync.process_pending_events(10)
finally:
    durable_sync._apply_site_result_to_bot = original_site_result
check("نتیجه‌ی وب‌اپ در صف پایدار باقی می‌ماند", failed_site_result["failed"] == 1)
retry_now("site", SITE_ID, "signal.result")
delivered_site_result = durable_sync.process_pending_events(10)
check(
    "retry نتیجه‌ی وب‌اپ را به ربات منتقل می‌کند",
    delivered_site_result["delivered"] >= 1
    and signals_repo.get_signal_for_result(BOT_ID)[4] == "win_sl",
    str(delivered_site_result),
)

# Cross-database result conflicts use last-write-wins by UTC event version.
# First, the bot's later result must defeat an older site result.
site_signals.set_result(SITE_ID, "older site decision", "loss")
time.sleep(0.003)
newer_bot_result = results.apply_result(BOT_ID, "win_2x", set_by_user_id=1)
points_after_newer_bot_result = users_repo.get_total_pts(USER_ID)
conflict_one = durable_sync.process_pending_events(10)
site_after_bot_wins = site_signals.get_by_id_full(SITE_ID)
check(
    "نتیجه جدیدتر ربات بر نتیجه قدیمی‌تر وب‌اپ غالب می‌شود",
    newer_bot_result.get("ok")
    and conflict_one["failed"] == 0
    and signals_repo.get_signal_for_result(BOT_ID)[4] == "win_2x"
    and site_after_bot_wins["outcome_status"] == "win"
    and site_after_bot_wins["result"] == "✅ ۲ تا ۵ایکس"
    and users_repo.get_total_pts(USER_ID) == points_after_newer_bot_result,
    str(conflict_one),
)

# Then reverse the direction: a later site result must replace an older bot result.
older_bot_result = results.apply_result(BOT_ID, "loss", set_by_user_id=1)
time.sleep(0.003)
site_signals.set_result(SITE_ID, "+240%", "win")
conflict_two = durable_sync.process_pending_events(10)
site_after_site_wins = site_signals.get_by_id_full(SITE_ID)
bot_after_site_wins = signals_repo.get_signal_for_result(BOT_ID)
points_after_site_wins = users_repo.get_total_pts(USER_ID)
check(
    "نتیجه جدیدتر وب‌اپ بر نتیجه قدیمی‌تر ربات غالب می‌شود",
    older_bot_result.get("ok")
    and conflict_two["failed"] == 0
    and bot_after_site_wins[4] == "win_2x"
    and site_after_site_wins["result"] == "+240%"
    and site_after_site_wins["outcome_status"] == "win",
    str(conflict_two),
)
durable_sync.process_pending_events(10)
check(
    "تکرار رویدادهای برنده امتیاز نهایی را دوباره تغییر نمی‌دهد",
    users_repo.get_total_pts(USER_ID) == points_after_site_wins,
)

# Deletion commits locally with a tombstone, then destination delivery may retry.
before_delete_outbox = scalar(
    "site",
    "SELECT COUNT(*) FROM sync_outbox WHERE signal_id=? AND event_type='signal.deleted'",
    (SITE_ID,),
)
deleted = site_signals.delete_signal(SITE_ID)
original_site_delete = durable_sync._apply_site_delete_to_bot
durable_sync._apply_site_delete_to_bot = lambda *_args: (_ for _ in ()).throw(
    RuntimeError("injected tombstone delivery failure")
)
try:
    failed_delete = durable_sync.process_pending_events(10)
finally:
    durable_sync._apply_site_delete_to_bot = original_site_delete
check(
    "حذف محلی به Tombstone و رویداد پایدار تبدیل می‌شود",
    deleted and before_delete_outbox == 0
    and site_signals.get_by_id_full(SITE_ID) is None
    and scalar("site", "SELECT COUNT(*) FROM signal_tombstones WHERE origin='site' AND signal_id=?", (SITE_ID,)) == 1
    and failed_delete["failed"] == 1
    and signals_repo.get_signal_for_result(BOT_ID) is not None,
    str(failed_delete),
)
retry_now("site", SITE_ID, "signal.deleted")
delivered_delete = durable_sync.process_pending_events(10)
check(
    "retry حذف را به ربات می‌رساند و Tombstone مقصد را ثبت می‌کند",
    delivered_delete["delivered"] >= 1
    and signals_repo.get_signal_for_result(BOT_ID) is None
    and scalar("bot", "SELECT COUNT(*) FROM signal_tombstones WHERE origin='site' AND signal_id=?", (SITE_ID,)) == 1
    and scalar("bot", "SELECT COUNT(*) FROM signal_tombstones WHERE origin='bot' AND signal_id=?", (BOT_ID,)) == 1,
    str(delivered_delete),
)

# Even a replayed old create event cannot resurrect a tombstoned signal.
retry_now("site", SITE_ID, "signal.created")
durable_sync.process_pending_events(10)
check(
    "رویداد ایجاد قدیمی پس از Tombstone قادر به زنده‌کردن سیگنال نیست",
    signals_repo.get_signal_for_result(BOT_ID) is None
    and scalar("bot", "SELECT COUNT(*) FROM signals WHERE site_signal_id=?", (SITE_ID,)) == 0,
)

# Legacy site edits predate the durable create event; the edit must self-heal first.
LEGACY_SITE_USER = USER_ID + 1
LEGACY_SITE_ID = site_signals.create_signal(
    owner_telegram_id=LEGACY_SITE_USER, caller_name="Legacy Site", coin="$LEGACY",
)
site_signals.edit_signal(LEGACY_SITE_ID, coin="$LEGACY-EDITED", risk_level="high")
legacy_site_stats = durable_sync.process_pending_events(10)
legacy_site_bot_id = signals_repo.get_by_site_id(LEGACY_SITE_ID)
legacy_site_bot = signals_repo.get_signal_owner(legacy_site_bot_id) if legacy_site_bot_id else None
check(
    "ویرایش رکورد Legacy سایت، counterpart ربات را خودکار ایجاد می‌کند",
    legacy_site_stats["delivered"] >= 1 and legacy_site_bot_id is not None
    and legacy_site_bot is not None
    and legacy_site_bot[1] == "$LEGACY-EDITED" and legacy_site_bot[7] == "high",
    str(legacy_site_stats),
)

# Legacy bot approvals may predate any durable create event; result delivery self-heals.
LEGACY_BOT_USER = USER_ID + 2
users_repo.register_user(LEGACY_BOT_USER, "legacybot", "Legacy Bot")
LEGACY_BOT_ID = signals_repo.insert_signal(
    LEGACY_BOT_USER, "$LEGACY-BOT", description="created before durable outbox"
)
conn = bot_db.get_db()
try:
    conn.execute(
        "UPDATE signals SET status='approved' WHERE id=?",
        (LEGACY_BOT_ID,),
    )
    conn.commit()
finally:
    conn.close()
legacy_result = results.apply_result(LEGACY_BOT_ID, "win_2x", set_by_user_id=1)
legacy_bot_stats = durable_sync.process_pending_events(10)
legacy_site_id = site_signals.get_id_by_bot_signal_id(LEGACY_BOT_ID)
legacy_site_row = site_signals.get_by_id_full(legacy_site_id) if legacy_site_id else None
check(
    "نتیجه‌ی Legacy بات، سیگنال سایت را خودکار ایجاد و نتیجه را منتقل می‌کند",
    legacy_result.get("ok") and legacy_bot_stats["delivered"] >= 1
    and legacy_site_id is not None and legacy_site_row is not None
    and site_sync.site_result_to_bot_key(
        legacy_site_row.get("result") or "", legacy_site_row.get("outcome_status") or "open"
    ) == "win_2x",
    str(legacy_bot_stats),
)

pending = durable_sync.pending_counts()
check("پس از بازیابی، هر دو Outbox خالی‌اند", pending == {"bot": 0, "site": 0}, str(pending))

# Queue-age observability is diagnostic only and must not alter pending_counts semantics.
probe_now = datetime.now(timezone.utc)
probe_created = (probe_now - timedelta(seconds=120)).isoformat()
probe_ids = {"bot": "diag-age-bot", "site": "diag-age-site"}
for source, event_id in probe_ids.items():
    probe_conn = durable_sync._get_db(source)
    try:
        probe_conn.execute(
            """INSERT INTO sync_outbox
               (event_id, signal_id, event_type, payload_json, status, attempts,
                next_attempt_at, last_error, created_at)
               VALUES (?, ?, 'test.diag', '{}', 'pending', 2, 0, 'transient failure', ?)""",
            (event_id, 990100 if source == "bot" else 990101, probe_created),
        )
        probe_conn.commit()
    finally:
        probe_conn.close()

queue_health = durable_sync.pending_health(now=probe_now)
check(
    "queue health سن قدیمی‌ترین رویداد و شمارنده Retry را برای هر دو DB گزارش می‌کند",
    all(
        queue_health[source]["pending"] == 1
        and queue_health[source]["active"] == 1
        and queue_health[source]["retrying"] == 1
        and queue_health[source]["max_attempts"] == 2
        and 119 <= queue_health[source]["oldest_active_age_sec"] <= 120
        and queue_health[source]["last_error"] == "transient failure"
        for source in ("bot", "site")
    ),
    str(queue_health),
)
check(
    "pending_counts قرارداد قبلی عددی خود را حفظ می‌کند",
    durable_sync.pending_counts() == {"bot": 1, "site": 1},
    str(durable_sync.pending_counts()),
)
for source, event_id in probe_ids.items():
    cleanup_conn = durable_sync._get_db(source)
    try:
        cleanup_conn.execute("DELETE FROM sync_outbox WHERE event_id=?", (event_id,))
        cleanup_conn.commit()
    finally:
        cleanup_conn.close()
check(
    "پاک‌سازی fixture گزارش صف‌ها را به وضعیت قبلی برمی‌گرداند",
    durable_sync.pending_counts() == {"bot": 0, "site": 0},
    str(durable_sync.pending_counts()),
)

# A worker whose lease has been reclaimed must not overwrite the newer owner's state.
lease_source_id = 987654321
lease_conn = durable_sync._get_db("site")
try:
    lease_conn.execute("BEGIN IMMEDIATE")
    durable_sync.enqueue_event(
        lease_conn, lease_source_id, "test.lease", {"probe": True}
    )
    lease_conn.commit()
except Exception:
    lease_conn.rollback()
    raise
finally:
    lease_conn.close()

old_owner = durable_sync._claim_next("site")
if old_owner is None:
    raise AssertionError("lease test expected one claimable event")
lease_conn = durable_sync._get_db("site")
try:
    lease_conn.execute(
        "UPDATE sync_outbox SET locked_until=0 WHERE event_id=?",
        (old_owner["event_id"],),
    )
    lease_conn.commit()
finally:
    lease_conn.close()

new_owner = durable_sync._claim_next("site")
if new_owner is None:
    raise AssertionError("expired lease should be reclaimable")
stale_failure = durable_sync._mark_failed(
    "site", old_owner, RuntimeError("late failure from stale worker")
)
stale_success = durable_sync._mark_delivered(
    "site", old_owner["event_id"], old_owner["lease_token"]
)
lease_status = scalar(
    "site", "SELECT status FROM sync_outbox WHERE event_id=?",
    (old_owner["event_id"],),
)
lease_token_now = scalar(
    "site", "SELECT lease_token FROM sync_outbox WHERE event_id=?",
    (old_owner["event_id"],),
)
check(
    "worker قدیمی پس از واگذاری lease نمی‌تواند وضعیت worker جدید را بازنویسی کند",
    old_owner is not None and new_owner is not None
    and old_owner["lease_token"] != new_owner["lease_token"]
    and not stale_failure and not stale_success
    and lease_status == "processing"
    and lease_token_now == new_owner["lease_token"],
)
check(
    "مالک جدید lease می‌تواند رویداد را نهایی کند",
    durable_sync._mark_delivered(
        "site", new_owner["event_id"], new_owner["lease_token"]
    )
    and scalar(
        "site", "SELECT status FROM sync_outbox WHERE event_id=?",
        (new_owner["event_id"],),
    ) == "delivered",
)

# Upgrade a pre-lease Outbox database and backfill existing result/edit versions once.
legacy_path = ROOT / "legacy-outbox.sqlite3"
legacy_conn = sqlite3.connect(legacy_path)
legacy_conn.execute(
    """CREATE TABLE sync_outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id TEXT NOT NULL UNIQUE,
        signal_id INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt_at REAL NOT NULL DEFAULT 0,
        locked_until REAL,
        last_error TEXT,
        created_at TEXT NOT NULL,
        delivered_at TEXT
    )"""
)
legacy_conn.executemany(
    """INSERT INTO sync_outbox
       (event_id, signal_id, event_type, payload_json, status, created_at)
       VALUES (?, ?, ?, ?, 'delivered', ?)""",
    [
        (
            "legacy-edit-old", 990001, "signal.edited",
            '{"fields":{"coin":"$OLD","risk_level":"low"}}',
            "2026-01-01T10:00:00+00:00",
        ),
        (
            "legacy-edit-new", 990001, "signal.edited",
            '{"fields":{"coin":"$NEW"}}',
            "2026-01-01T10:00:01+00:00",
        ),
        (
            "legacy-result-old", 990002, "signal.result",
            '{"result_key":"loss"}',
            "2026-01-01T10:00:00+00:00",
        ),
        (
            "legacy-result-new", 990002, "signal.result",
            '{"result_key":"win_2x"}',
            "2026-01-01T10:00:02+00:00",
        ),
    ],
)
legacy_conn.commit()
durable_sync.ensure_tables(legacy_conn)
legacy_conn.commit()
legacy_columns = {
    row[1] for row in legacy_conn.execute("PRAGMA table_info(sync_outbox)").fetchall()
}
legacy_versions = {
    (row[0], row[1]): (row[2], row[3])
    for row in legacy_conn.execute(
        "SELECT signal_id, field_name, version_at, event_id FROM sync_field_versions"
    ).fetchall()
}
check(
    "مهاجرت Outbox قدیمی ستون lease و آخرین نسخه فیلدها را می‌سازد",
    "lease_token" in legacy_columns
    and legacy_versions.get((990001, "coin"))
        == ("2026-01-01T10:00:01+00:00", "legacy-edit-new")
    and legacy_versions.get((990001, "risk_level"))
        == ("2026-01-01T10:00:00+00:00", "legacy-edit-old")
    and legacy_versions.get((990002, "result"))
        == ("2026-01-01T10:00:02+00:00", "legacy-result-new"),
)
durable_sync.ensure_tables(legacy_conn)
legacy_conn.commit()
legacy_version_count = legacy_conn.execute(
    "SELECT COUNT(*) FROM sync_field_versions"
).fetchone()[0]
check(
    "اجرای دوباره مهاجرت نسخه‌ها داده‌ی تکراری یا بازنویسی ایجاد نمی‌کند",
    legacy_version_count == 3
    and legacy_conn.execute(
        "SELECT value FROM sync_schema_meta WHERE key='field_versions_backfilled_v1'"
    ).fetchone()[0] == "done",
)
legacy_conn.close()

failed = [name for name, passed in checks if not passed]
print(f"\nTotal: {len(checks)} | Passed: {len(checks)-len(failed)} | Failed: {len(failed)}")
for name in failed:
    print(" -", name)
sys.exit(1 if failed else 0)
