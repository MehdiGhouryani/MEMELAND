#!/usr/bin/env python3
"""Regression tests for the read-only durable-sync retention inventory."""
from __future__ import annotations

import hashlib
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import audit_sync_retention as audit


def check(name: str, condition: bool) -> None:
    print(("PASS " if condition else "FAIL ") + name)
    if not condition:
        raise AssertionError(name)


def stamp(now: datetime, days: int) -> str:
    return (now - timedelta(days=days)).isoformat(timespec="seconds")


def create_schema(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE sync_outbox (
                id INTEGER PRIMARY KEY,
                event_id TEXT NOT NULL UNIQUE,
                signal_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at REAL NOT NULL DEFAULT 0,
                locked_until REAL,
                lease_token TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL,
                delivered_at TEXT
            );
            CREATE TABLE sync_inbox (
                event_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                signal_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                target_id INTEGER,
                processed_at TEXT NOT NULL
            );
            CREATE TABLE signal_tombstones (
                origin TEXT NOT NULL,
                signal_id INTEGER NOT NULL,
                event_id TEXT NOT NULL,
                deleted_at TEXT NOT NULL,
                PRIMARY KEY(origin, signal_id)
            );
            CREATE TABLE sync_field_versions (
                signal_id INTEGER NOT NULL,
                field_name TEXT NOT NULL,
                version_at TEXT NOT NULL,
                event_id TEXT NOT NULL,
                PRIMARY KEY(signal_id, field_name)
            );
            CREATE TABLE sync_schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """
        )


def add_outbox(
    path: Path,
    event_id: str,
    signal_id: int,
    status: str,
    created_at: str,
    delivered_at: str | None = None,
    next_attempt_at: float = 0,
    locked_until: float | None = None,
    event_type: str = "signal.edited",
) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(
            """INSERT INTO sync_outbox
               (event_id, signal_id, event_type, status, created_at, delivered_at,
                next_attempt_at, locked_until)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                event_id, signal_id, event_type, status, created_at, delivered_at,
                next_attempt_at, locked_until,
            ),
        )


def add_inbox(path: Path, event_id: str, processed_at: str) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(
            """INSERT INTO sync_inbox
               (event_id, source, signal_id, event_type, target_id, processed_at)
               VALUES (?, 'bot', 1, 'signal.edited', 1, ?)""",
            (event_id, processed_at),
        )


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run() -> None:
    with tempfile.TemporaryDirectory(prefix="memeland-retention-audit-") as temp:
        root = Path(temp)
        bot = root / "signals.db"
        site = root / "site.db"
        create_schema(bot)
        create_schema(site)
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        now_epoch = now.timestamp()

        # Old delivered event with a matching destination receipt: review only.
        add_outbox(bot, "bot-old-safe-review", 1, "delivered", stamp(now, 46), stamp(now, 45))
        add_inbox(site, "bot-old-safe-review", stamp(now, 45))

        # Old delivered event without a destination receipt: never a review candidate.
        add_outbox(bot, "bot-old-no-receipt", 2, "delivered", stamp(now, 46), stamp(now, 45))

        # Receipt exists, but another event for this signal is still in flight.
        add_outbox(bot, "bot-old-inflight", 3, "delivered", stamp(now, 46), stamp(now, 45))
        add_inbox(site, "bot-old-inflight", stamp(now, 45))
        add_outbox(
            bot, "bot-pending-same-signal", 3, "pending", stamp(now, 1),
            next_attempt_at=now_epoch - 10,
        )

        # Recent delivered event is below the exploratory age threshold.
        add_outbox(bot, "bot-recent", 4, "delivered", stamp(now, 4), stamp(now, 3))
        add_inbox(site, "bot-recent", stamp(now, 3))

        # Due pending event and expired processing lease are reported separately.
        add_outbox(
            bot, "bot-due", 5, "pending", stamp(now, 2),
            next_attempt_at=now_epoch - 60,
        )
        add_outbox(
            bot, "bot-expired-lease", 6, "processing", stamp(now, 2),
            locked_until=now_epoch - 5,
        )

        # Peer Outbox receipt demonstrates the reverse direction check.
        add_outbox(site, "site-old-matched", 10, "delivered", stamp(now, 50), stamp(now, 45))
        add_inbox(bot, "site-old-matched", stamp(now, 45))
        add_inbox(site, "legacy-receipt-without-outbox", stamp(now, 2))

        with sqlite3.connect(bot) as conn:
            conn.execute(
                "INSERT INTO signal_tombstones VALUES ('bot', 700, 'delete-700', ?)",
                (stamp(now, 500),),
            )
            conn.execute(
                "INSERT INTO sync_field_versions VALUES (1, 'coin', ?, 'version-1')",
                (stamp(now, 10),),
            )

        before_bot = digest(bot)
        before_site = digest(site)
        report = audit.audit_pair(bot, site, candidate_age_days=30, now=now)
        bot_report = report["databases"]["bot"]
        site_report = report["databases"]["site"]

        check(
            "فقط Outbox تحویل‌شده با رسید مقصد برای بازبینی شمرده می‌شود",
            bot_report["outbox"]["old_delivered_with_peer_receipt_and_no_inflight_signal_events_review_only"] == 1,
        )
        check(
            "رویداد قدیمی بدون Inbox receipt کاندید بازبینی نمی‌شود",
            bot_report["outbox"]["delivered_without_peer_receipt"] == 1,
        )
        check(
            "رویداد pending برای همان سیگنال، آن را از کاندیدها خارج می‌کند",
            bot_report["outbox"]["old_delivered_with_peer_receipt_and_no_inflight_signal_events_review_only"] == 1,
        )
        check(
            "رویدادهای آماده و Lease منقضی جداگانه شمرده می‌شوند",
            bot_report["outbox"]["pending_due_now"] == 2
            and bot_report["outbox"]["processing_with_expired_or_missing_lease"] == 1,
        )
        check(
            "رسید Inbox بدون رویداد متناظر در Outbox گزارش می‌شود",
            site_report["inbox"]["receipts_without_matching_peer_outbox"] == 1,
        )
        check(
            "Tombstone و FieldVersion فقط شمارش می‌شوند و سیاست حفظ دارند",
            bot_report["tombstones"]["total"] == 1
            and bot_report["field_versions"]["total"] == 1
            and "indefinitely" in bot_report["tombstones"]["retention_action"],
        )
        check(
            "ممیزی هیچ بایتی از دو دیتابیس را تغییر نمی‌دهد",
            digest(bot) == before_bot and digest(site) == before_site,
        )
        check(
            "گزارش فقط‌خواندنی است و مجوز حذف/آرشیو نمی‌دهد",
            report["mode"].startswith("read-only")
            and "not authorization" in report["candidate_semantics"],
        )

        # Missing sync tables are reported, not created or migrated.
        empty_bot = root / "empty-bot.db"
        empty_site = root / "empty-site.db"
        sqlite3.connect(empty_bot).close()
        sqlite3.connect(empty_site).close()
        empty_report = audit.audit_pair(empty_bot, empty_site, now=now)
        check(
            "جدول‌های مفقود بدون ساخت Schema یا Migration گزارش می‌شوند",
            len(empty_report["schema_warnings"]) == 2
            and not empty_report["databases"]["bot"]["outbox"]["available"],
        )

    print("All retention-audit checks passed.")


if __name__ == "__main__":
    run()
