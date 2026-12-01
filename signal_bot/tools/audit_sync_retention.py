#!/usr/bin/env python3
"""Read-only inventory of MEMELAND durable-sync retention and archive candidates.

There is deliberately no delete, update, migration, or archive operation here.
Both SQLite databases are opened in read-only mode; the script never calls
ensure_tables() or any application synchronization function.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

SYNC_TABLES = (
    "sync_outbox",
    "sync_inbox",
    "signal_tombstones",
    "sync_field_versions",
    "sync_schema_meta",
)


def _parse_time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        normalized = str(value).strip()
        if not normalized:
            return None
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value is not None else None


def _age_summary(rows: list[dict], field: str, now: datetime) -> dict:
    buckets = {
        "under_1_day": 0,
        "1_to_7_days": 0,
        "7_to_30_days": 0,
        "over_30_days": 0,
        "unknown_timestamp": 0,
    }
    parsed: list[datetime] = []
    for row in rows:
        stamp = _parse_time(row.get(field))
        if stamp is None:
            buckets["unknown_timestamp"] += 1
            continue
        parsed.append(stamp)
        age_days = max(0.0, (now - stamp).total_seconds() / 86400)
        if age_days < 1:
            buckets["under_1_day"] += 1
        elif age_days < 7:
            buckets["1_to_7_days"] += 1
        elif age_days < 30:
            buckets["7_to_30_days"] += 1
        else:
            buckets["over_30_days"] += 1
    return {
        "total": len(rows),
        "known_timestamp": len(parsed),
        "oldest": _iso(min(parsed)) if parsed else None,
        "newest": _iso(max(parsed)) if parsed else None,
        "age_buckets": buckets,
    }


def _numeric(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _read_only_connection(path: Path) -> sqlite3.Connection:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Database does not exist: {resolved}")
    connection = sqlite3.connect(
        resolved.as_uri() + "?mode=ro",
        uri=True,
        timeout=10,
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row["name"])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }


def _rows(connection: sqlite3.Connection, query: str) -> list[dict]:
    return [dict(row) for row in connection.execute(query).fetchall()]


def _inspect_one(
    name: str,
    connection: sqlite3.Connection,
    peer_inbox_ids: set[str] | None,
    peer_outbox_ids: set[str] | None,
    candidate_age_days: int,
    now: datetime,
) -> dict:
    tables = _table_names(connection)
    missing = [table for table in SYNC_TABLES if table not in tables]

    outbox_rows = (
        _rows(
            connection,
            """SELECT event_id, signal_id, event_type, status, attempts,
                      next_attempt_at, locked_until, created_at, delivered_at
               FROM sync_outbox ORDER BY id""",
        )
        if "sync_outbox" in tables
        else []
    )
    status_counts = dict(sorted(Counter(
        str(row.get("status") or "unknown") for row in outbox_rows
    ).items()))
    pending_rows = [row for row in outbox_rows if row.get("status") == "pending"]
    processing_rows = [row for row in outbox_rows if row.get("status") == "processing"]
    delivered_rows = [row for row in outbox_rows if row.get("status") == "delivered"]
    in_flight_signal_ids = {
        row.get("signal_id") for row in pending_rows + processing_rows
    }
    now_epoch = now.timestamp()
    pending_due = sum(
        1 for row in pending_rows
        if _numeric(row.get("next_attempt_at")) <= now_epoch
    )
    expired_leases = sum(
        1 for row in processing_rows
        if row.get("locked_until") is None
        or _numeric(row.get("locked_until"), float("inf")) <= now_epoch
    )

    receipt_check_available = peer_inbox_ids is not None
    delivered_with_receipt = (
        sum(1 for row in delivered_rows if str(row["event_id"]) in peer_inbox_ids)
        if receipt_check_available else None
    )
    delivered_without_receipt = (
        len(delivered_rows) - delivered_with_receipt
        if receipt_check_available else None
    )

    cutoff = now - timedelta(days=candidate_age_days)
    review_candidates = []
    if receipt_check_available:
        for row in delivered_rows:
            delivered_at = _parse_time(row.get("delivered_at"))
            if (
                str(row["event_id"]) in peer_inbox_ids
                and delivered_at is not None
                and delivered_at <= cutoff
                and row.get("signal_id") not in in_flight_signal_ids
            ):
                review_candidates.append(row)

    outbox_report = {
        "available": "sync_outbox" in tables,
        "total": len(outbox_rows) if "sync_outbox" in tables else None,
        "status_counts": status_counts,
        "pending": len(pending_rows),
        "pending_due_now": pending_due,
        "processing": len(processing_rows),
        "processing_with_expired_or_missing_lease": expired_leases,
        "delivered": len(delivered_rows),
        "delivered_age": _age_summary(delivered_rows, "delivered_at", now),
        "peer_inbox_receipt_check_available": receipt_check_available,
        "delivered_with_peer_receipt": delivered_with_receipt,
        "delivered_without_peer_receipt": delivered_without_receipt,
        "old_delivered_with_peer_receipt_and_no_inflight_signal_events_review_only": len(
            review_candidates
        ),
        "review_candidates_by_event_type": dict(sorted(Counter(
            str(row.get("event_type") or "unknown") for row in review_candidates
        ).items())),
    }

    inbox_rows = (
        _rows(
            connection,
            "SELECT event_id, source, signal_id, event_type, processed_at FROM sync_inbox",
        )
        if "sync_inbox" in tables
        else []
    )
    inbox_report = {
        "available": "sync_inbox" in tables,
        "total": len(inbox_rows) if "sync_inbox" in tables else None,
        "processed_age": _age_summary(inbox_rows, "processed_at", now),
        "source_outbox_cross_check_available": peer_outbox_ids is not None,
        "receipts_without_matching_peer_outbox": (
            sum(1 for row in inbox_rows if str(row["event_id"]) not in peer_outbox_ids)
            if peer_outbox_ids is not None else None
        ),
        "retention_action": "retain; no safe global replay watermark is implemented",
    }

    tombstone_rows = (
        _rows(
            connection,
            "SELECT origin, signal_id, event_id, deleted_at FROM signal_tombstones",
        )
        if "signal_tombstones" in tables
        else []
    )
    tombstone_report = {
        "available": "signal_tombstones" in tables,
        "total": len(tombstone_rows) if "signal_tombstones" in tables else None,
        "by_origin": dict(sorted(Counter(
            str(row.get("origin") or "unknown") for row in tombstone_rows
        ).items())),
        "deleted_age": _age_summary(tombstone_rows, "deleted_at", now),
        "retention_action": "retain indefinitely until a proven generation/watermark compaction protocol exists",
    }

    if "sync_field_versions" in tables:
        version_row = connection.execute(
            """SELECT COUNT(*) AS total,
                      MIN(version_at) AS oldest_version,
                      MAX(version_at) AS newest_version
               FROM sync_field_versions"""
        ).fetchone()
        field_versions = {
            "available": True,
            "total": int(version_row["total"] or 0),
            "oldest_version": version_row["oldest_version"],
            "newest_version": version_row["newest_version"],
            "retention_action": "retain; versions prevent stale cross-database writes",
        }
    else:
        field_versions = {
            "available": False,
            "total": None,
            "retention_action": "unknown; table is missing",
        }

    schema_meta = {}
    if "sync_schema_meta" in tables:
        schema_meta = {
            str(row["key"]): str(row["value"])
            for row in connection.execute(
                "SELECT key, value FROM sync_schema_meta ORDER BY key"
            ).fetchall()
        }

    return {
        "database": name,
        "tables_present": [table for table in SYNC_TABLES if table in tables],
        "missing_sync_tables": missing,
        "outbox": outbox_report,
        "inbox": inbox_report,
        "tombstones": tombstone_report,
        "field_versions": field_versions,
        "schema_meta": schema_meta,
    }


def audit_pair(
    bot_db_path: Path | str,
    site_db_path: Path | str,
    candidate_age_days: int = 30,
    now: datetime | None = None,
) -> dict:
    """Audit the two databases without changing either file."""
    if candidate_age_days < 1:
        raise ValueError("candidate_age_days must be at least 1")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    paths = {"bot": Path(bot_db_path), "site": Path(site_db_path)}
    connections: dict[str, sqlite3.Connection] = {}
    try:
        for name, path in paths.items():
            connections[name] = _read_only_connection(path)

        tables = {name: _table_names(conn) for name, conn in connections.items()}
        outbox_ids: dict[str, set[str] | None] = {}
        inbox_ids: dict[str, set[str] | None] = {}
        for name, conn in connections.items():
            outbox_ids[name] = (
                {str(row[0]) for row in conn.execute(
                    "SELECT event_id FROM sync_outbox"
                ).fetchall()}
                if "sync_outbox" in tables[name] else None
            )
            inbox_ids[name] = (
                {str(row[0]) for row in conn.execute(
                    "SELECT event_id FROM sync_inbox"
                ).fetchall()}
                if "sync_inbox" in tables[name] else None
            )

        report = {}
        for name in ("bot", "site"):
            peer = "site" if name == "bot" else "bot"
            report[name] = _inspect_one(
                name=name,
                connection=connections[name],
                peer_inbox_ids=inbox_ids[peer],
                peer_outbox_ids=outbox_ids[peer],
                candidate_age_days=candidate_age_days,
                now=now,
            )
    finally:
        for conn in connections.values():
            conn.close()

    missing = {
        name: details["missing_sync_tables"]
        for name, details in report.items()
        if details["missing_sync_tables"]
    }
    return {
        "report_version": 1,
        "mode": "read-only; no schema migration, archive, update, or deletion",
        "generated_at": _iso(now),
        "candidate_age_days": candidate_age_days,
        "candidate_semantics": (
            "Review-only inventory: delivered_at is old enough, a matching receipt "
            "exists in the peer Inbox, and the source signal has no pending/processing "
            "events. This is not authorization to delete or archive."
        ),
        "databases": report,
        "schema_warnings": missing,
        "policy": {
            "outbox": "Do not delete. Archive only after an independently verified archive is included in backup and restore tests.",
            "inbox": "Retain. No global replay watermark or safe compaction protocol exists.",
            "tombstones": "Retain indefinitely until a generation/watermark protocol proves old creates cannot resurrect deleted signals.",
            "field_versions": "Retain. They are required to reject stale edits/results.",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only MEMELAND Outbox/Inbox/Tombstone retention audit"
    )
    parser.add_argument("--bot-db", help="Path to signals.db; defaults to DB_FILE")
    parser.add_argument("--site-db", help="Path to site.db; defaults to SITE_DB_FILE")
    parser.add_argument(
        "--candidate-age-days",
        type=int,
        default=30,
        help="Exploratory review threshold only; it does not enable cleanup (default: 30)",
    )
    parser.add_argument("--json", action="store_true", help="Print the full JSON report")
    args = parser.parse_args(argv)

    try:
        if args.bot_db and args.site_db:
            bot_path, site_path = Path(args.bot_db), Path(args.site_db)
        else:
            from signal_bot.config import settings
            bot_path = Path(args.bot_db or settings.DB_FILE)
            site_path = Path(args.site_db or settings.SITE_DB_FILE)

        report = audit_pair(
            bot_path,
            site_path,
            candidate_age_days=args.candidate_age_days,
        )
    except Exception as error:
        print(f"Retention audit failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("MEMELAND durable-sync retention audit (READ ONLY)")
        print(f"Generated: {report['generated_at']}")
        print(f"Review threshold: {report['candidate_age_days']} days (not a deletion policy)")
        for name in ("bot", "site"):
            details = report["databases"][name]
            outbox = details["outbox"]
            print(
                f"\n{name}: Outbox={outbox['total']} "
                f"pending={outbox['pending']} due={outbox['pending_due_now']} "
                f"processing={outbox['processing']} expired_lease={outbox['processing_with_expired_or_missing_lease']} "
                f"delivered={outbox['delivered']}"
            )
            print(
                "  delivered receipts: "
                f"matched={outbox['delivered_with_peer_receipt']} "
                f"missing={outbox['delivered_without_peer_receipt']}"
            )
            print(
                "  old delivered + receipt + no in-flight events "
                f"(review only): {outbox['old_delivered_with_peer_receipt_and_no_inflight_signal_events_review_only']}"
            )
            print(
                f"  Inbox={details['inbox']['total']} "
                f"receipts_without_peer_outbox={details['inbox']['receipts_without_matching_peer_outbox']}"
            )
            print(
                f"  Tombstones={details['tombstones']['total']} "
                f"FieldVersions={details['field_versions']['total']}"
            )
            if details["missing_sync_tables"]:
                print("  Missing tables: " + ", ".join(details["missing_sync_tables"]))
        print("\nNo rows were changed. No archive or deletion operation exists in this tool.")
        if report["schema_warnings"]:
            print("WARNING: one or more sync tables are missing; inspect before any maintenance.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
