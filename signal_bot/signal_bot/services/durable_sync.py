"""Durable, idempotent cross-database signal synchronization.

Each source database stores its own outbox event in the same SQLite transaction
as the source mutation. The destination commits the business mutation and an
inbox receipt together. A retry therefore either applies the event once or
repairs the source-side reverse link after a previously committed delivery.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

LEASE_SECONDS = 60
MAX_BACKOFF_SECONDS = 300


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_tables(conn) -> None:
    """Create durable queue, receipt and tombstone tables on either SQLite DB."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS sync_outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL UNIQUE,
            signal_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_at REAL NOT NULL DEFAULT 0,
            locked_until REAL,
            lease_token TEXT,
            last_error TEXT,
            created_at TEXT NOT NULL,
            delivered_at TEXT
        )"""
    )
    # A lease token fences off workers whose lease expired and was reclaimed.
    # This migration is safe for databases created by earlier durable-sync builds.
    columns = {row[1] for row in conn.execute("PRAGMA table_info(sync_outbox)").fetchall()}
    if "lease_token" not in columns:
        conn.execute("ALTER TABLE sync_outbox ADD COLUMN lease_token TEXT")
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_sync_outbox_ready
           ON sync_outbox(status, next_attempt_at, id)"""
    )
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_sync_outbox_signal
           ON sync_outbox(signal_id, event_type, id)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS sync_inbox (
            event_id TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            signal_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            target_id INTEGER,
            processed_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS signal_tombstones (
            origin TEXT NOT NULL,
            signal_id INTEGER NOT NULL,
            event_id TEXT NOT NULL,
            deleted_at TEXT NOT NULL,
            PRIMARY KEY(origin, signal_id)
        )"""
    )

    conn.execute(
        """CREATE TABLE IF NOT EXISTS sync_field_versions (
            signal_id INTEGER NOT NULL,
            field_name TEXT NOT NULL,
            version_at TEXT NOT NULL,
            event_id TEXT NOT NULL,
            PRIMARY KEY(signal_id, field_name)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS sync_schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )"""
    )
    # Keep the migration marker and its backfill in one transaction. If a
    # process stops after creating the tables but before completing the scan,
    # the missing marker causes the next startup to safely retry the backfill.
    owns_migration_transaction = not conn.in_transaction
    if owns_migration_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        migrated = conn.execute(
            "SELECT 1 FROM sync_schema_meta WHERE key='field_versions_backfilled_v1'"
        ).fetchone()
        if not migrated:
            legacy_events = conn.execute(
                """SELECT event_id, signal_id, event_type, payload_json, created_at
                   FROM sync_outbox
                   WHERE event_type IN ('signal.edited', 'signal.result')
                   ORDER BY created_at, id"""
            ).fetchall()
            for event_id, signal_id, event_type, payload_json, created_at in legacy_events:
                try:
                    payload = json.loads(payload_json or "{}")
                    for field_name in _event_version_fields(event_type, payload):
                        _store_field_version(
                            conn, signal_id, field_name, created_at, event_id
                        )
                except (TypeError, ValueError, json.JSONDecodeError):
                    logger.warning(
                        "DurableSyncVersionBackfillSkipped event=%s", event_id
                    )
            conn.execute(
                "INSERT INTO sync_schema_meta(key, value) VALUES ('field_versions_backfilled_v1', 'done')"
            )
        if owns_migration_transaction:
            conn.commit()
    except Exception:
        if owns_migration_transaction:
            conn.rollback()
        raise


def _event_version_fields(event_type: str, payload: dict) -> list[str]:
    if event_type == "signal.result":
        return ["result"]
    if event_type == "signal.edited":
        fields = payload.get("fields") or {}
        return [str(name) for name in fields if isinstance(name, str)]
    return []


def _store_field_version(
    conn, signal_id: int, field_name: str, version_at: str, event_id: str
) -> bool:
    """Store a field version iff it is newer (timestamp, then stable event-id tie-break)."""
    cursor = conn.execute(
        """INSERT INTO sync_field_versions(signal_id, field_name, version_at, event_id)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(signal_id, field_name) DO UPDATE SET
               version_at=excluded.version_at,
               event_id=excluded.event_id
           WHERE excluded.version_at > sync_field_versions.version_at
              OR (excluded.version_at = sync_field_versions.version_at
                  AND excluded.event_id > sync_field_versions.event_id)""",
        (int(signal_id), str(field_name), str(version_at), str(event_id)),
    )
    return cursor.rowcount == 1


def enqueue_event(conn, signal_id: int, event_type: str, payload: dict) -> str:
    """Append an event and its source-side field versions in the caller's transaction."""
    ensure_tables(conn)
    event_id = uuid.uuid4().hex
    created_at = _utc_now()
    encoded = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":"))
    conn.execute(
        """INSERT INTO sync_outbox
           (event_id, signal_id, event_type, payload_json, status, created_at)
           VALUES (?, ?, ?, ?, 'pending', ?)""",
        (event_id, int(signal_id), str(event_type), encoded, created_at),
    )
    for field_name in _event_version_fields(str(event_type), payload or {}):
        _store_field_version(conn, signal_id, field_name, created_at, event_id)
    return event_id


def ensure_event(conn, signal_id: int, event_type: str, payload: dict, *, requeue_delivered: bool = False) -> str:
    """Return a matching existing event or enqueue one for legacy records."""
    ensure_tables(conn)
    encoded = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":"))
    row = conn.execute(
        """SELECT event_id, payload_json, status FROM sync_outbox
           WHERE signal_id=? AND event_type=? ORDER BY id DESC LIMIT 1""",
        (int(signal_id), str(event_type)),
    ).fetchone()
    if row and row[1] == encoded:
        if row[2] == "delivered" and requeue_delivered:
            # Create events may be replayed solely to repair a lost reverse link.
            conn.execute(
                """UPDATE sync_outbox SET status='pending', next_attempt_at=0,
                   locked_until=NULL, last_error=NULL
                   WHERE event_id=?""",
                (row[0],),
            )
        return row[0]
    return enqueue_event(conn, signal_id, event_type, payload)


def update_pending_payload(conn, signal_id: int, event_type: str, extra: dict) -> str | None:
    """Enrich a not-yet-delivered create event (e.g. attach uploaded photo URL)."""
    ensure_tables(conn)
    row = conn.execute(
        """SELECT event_id, payload_json FROM sync_outbox
           WHERE signal_id=? AND event_type=? AND status IN ('pending','processing')
           ORDER BY id DESC LIMIT 1""",
        (int(signal_id), str(event_type)),
    ).fetchone()
    if not row:
        return None
    payload = json.loads(row[1] or "{}")
    payload.update(extra or {})
    conn.execute(
        "UPDATE sync_outbox SET payload_json=? WHERE event_id=?",
        (json.dumps(payload, ensure_ascii=False, separators=(",", ":")), row[0]),
    )
    return row[0]


def event_status(source: str, signal_id: int, event_type: str) -> str | None:
    conn = _get_db(source)
    try:
        row = conn.execute(
            """SELECT status FROM sync_outbox
               WHERE signal_id=? AND event_type=? ORDER BY id DESC LIMIT 1""",
            (int(signal_id), str(event_type)),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _get_db(source: str):
    if source == "bot":
        from signal_bot.db.connection import get_db
    elif source == "site":
        from signal_bot.site.db import get_db
    else:
        raise ValueError(f"Unknown sync source: {source}")
    return get_db()


def _inbox_row(conn, event_id: str):
    return conn.execute(
        "SELECT target_id FROM sync_inbox WHERE event_id=?",
        (event_id,),
    ).fetchone()


def _record_inbox(conn, event: dict, source: str, target_id=None) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO sync_inbox
           (event_id, source, signal_id, event_type, target_id, processed_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            event["event_id"], source, int(event["signal_id"]),
            event["event_type"], target_id, _utc_now(),
        ),
    )


def _store_tombstone(conn, origin: str, signal_id, event_id: str) -> None:
    if signal_id is None:
        return
    conn.execute(
        """INSERT OR IGNORE INTO signal_tombstones(origin, signal_id, event_id, deleted_at)
           VALUES (?, ?, ?, ?)""",
        (origin, int(signal_id), event_id, _utc_now()),
    )


def _has_tombstone(conn, origin: str, signal_id) -> bool:
    if signal_id is None:
        return False
    return conn.execute(
        "SELECT 1 FROM signal_tombstones WHERE origin=? AND signal_id=?",
        (origin, int(signal_id)),
    ).fetchone() is not None


def _apply_bot_create_to_site(event: dict, payload: dict) -> None:
    from signal_bot.site.db import get_db as get_site_db
    from signal_bot.db import signals_repo

    bot_id = int(event["signal_id"])
    conn = get_site_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        inbox = _inbox_row(conn, event["event_id"])
        if inbox is not None:
            site_id = inbox[0]
        elif _has_tombstone(conn, "bot", bot_id):
            site_id = None
            _record_inbox(conn, event, "bot", None)
        else:
            existing = conn.execute(
                "SELECT id FROM signals WHERE bot_signal_id=?", (bot_id,)
            ).fetchone()
            if existing:
                site_id = existing[0]
            else:
                cursor = conn.execute(
                    """INSERT INTO signals
                       (source, bot_signal_id, owner_telegram_id, caller_name, channel,
                        coin, direction, tier, entry_open, review_status, outcome_status,
                        note, before_img, risk_level, created_at)
                       VALUES ('bot', ?, ?, ?, ?, ?, ?, ?, 1, 'approved', 'open',
                               ?, ?, ?, ?)""",
                    (
                        bot_id, payload.get("owner_telegram_id"), payload.get("caller_name"),
                        payload.get("channel") or "alt", payload.get("coin") or "",
                        payload.get("direction"), payload.get("tier") or "free",
                        payload.get("note") or "", payload.get("photo_url"),
                        payload.get("risk_level") or "low",
                        payload.get("created_at") or _utc_now(),
                    ),
                )
                site_id = cursor.lastrowid
            # Replayed/enriched create can add an image without duplicating a row.
            _record_inbox(conn, event, "bot", site_id)
        # Image upload happens after approval in the Telegram handler. A create
        # event can therefore be replayed after its inbox receipt; enrich the
        # already-created site row without creating a duplicate signal.
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if site_id is not None:
        # A concurrent delete may have committed after the destination receipt.
        check = get_site_db()
        try:
            deleted = _has_tombstone(check, "bot", bot_id)
            still_exists = check.execute("SELECT 1 FROM signals WHERE id=?", (site_id,)).fetchone()
        finally:
            check.close()
        if deleted or not still_exists:
            return
        if not signals_repo.repair_site_signal_link(bot_id, site_id):
            raise RuntimeError(f"Could not repair bot#{bot_id} -> site#{site_id} link")


def _apply_site_create_to_bot(event: dict, payload: dict) -> None:
    from signal_bot.db.connection import get_db as get_bot_db
    from signal_bot.site import signals as site_signals

    site_id = int(event["signal_id"])
    conn = get_bot_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        inbox = _inbox_row(conn, event["event_id"])
        if inbox is not None:
            bot_id = inbox[0]
        elif _has_tombstone(conn, "site", site_id):
            bot_id = None
            _record_inbox(conn, event, "site", None)
        else:
            existing = conn.execute(
                "SELECT id FROM signals WHERE site_signal_id=?", (site_id,)
            ).fetchone()
            if existing:
                bot_id = existing[0]
            else:
                owner_id = payload.get("owner_telegram_id")
                if owner_id is None:
                    raise ValueError("Site-created signal has no owner_telegram_id")
                conn.execute(
                    """INSERT OR IGNORE INTO users(user_id, username, full_name, joined_at)
                       VALUES (?, ?, ?, ?)""",
                    (
                        int(owner_id), payload.get("username") or "",
                        payload.get("caller_name") or f"User_{owner_id}", _utc_now(),
                    ),
                )
                cursor = conn.execute(
                    """INSERT INTO signals
                       (user_id, coin, direction, description, signal_type, channel,
                        risk_level, status, result, points, site_signal_id, created_at)
                       VALUES (?, ?, ?, ?, 'full', ?, ?, 'approved', 'open', 0, ?, ?)""",
                    (
                        int(owner_id), payload.get("coin") or "", payload.get("direction"),
                        payload.get("note") or "", payload.get("channel") or "alt",
                        payload.get("risk_level") or "low", site_id,
                        payload.get("created_at") or _utc_now(),
                    ),
                )
                bot_id = cursor.lastrowid
            _record_inbox(conn, event, "site", bot_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if bot_id is not None:
        check = get_bot_db()
        try:
            deleted = _has_tombstone(check, "site", site_id)
            still_exists = check.execute("SELECT 1 FROM signals WHERE id=?", (bot_id,)).fetchone()
        finally:
            check.close()
        if deleted or not still_exists:
            return
        if not site_signals.repair_bot_signal_link(site_id, bot_id):
            raise RuntimeError(f"Could not repair site#{site_id} -> bot#{bot_id} link")


def _ensure_bot_counterpart_from_site(site_id: int, cause_event_id: str):
    """Self-heal legacy site records before a new edit/result event is applied."""
    from signal_bot.db.connection import get_db as get_bot_db
    from signal_bot.db import signals_repo
    from signal_bot.site.db import get_db as get_site_db
    from signal_bot.site import signals as site_signals

    source = get_site_db()
    try:
        if _has_tombstone(source, "site", site_id):
            return None
        row = site_signals.get_by_id_full(site_id)
        link = source.execute(
            "SELECT bot_signal_id FROM signals WHERE id=?", (site_id,)
        ).fetchone()
        linked_bot_id = link[0] if link else None
    finally:
        source.close()

    target = get_bot_db()
    try:
        if _has_tombstone(target, "site", site_id):
            return None
        existing = target.execute(
            "SELECT id FROM signals WHERE site_signal_id=?", (site_id,)
        ).fetchone()
        if existing:
            return existing[0]
        if linked_bot_id is not None:
            linked = target.execute(
                "SELECT id FROM signals WHERE id=?", (int(linked_bot_id),)
            ).fetchone()
            if linked:
                bot_id = linked[0]
                target.close()
                target = None
                if not signals_repo.repair_site_signal_link(bot_id, site_id):
                    raise RuntimeError(f"Could not repair site#{site_id} -> bot#{bot_id}")
                return bot_id
    finally:
        if target is not None:
            target.close()

    if row is None or row.get("owner_telegram_id") is None:
        return None

    synthetic = {
        "event_id": f"{cause_event_id}:legacy-create",
        "signal_id": site_id,
        "event_type": "signal.created",
    }
    payload = {
        "owner_telegram_id": row["owner_telegram_id"],
        "caller_name": row.get("caller_name"),
        "coin": row.get("coin") or "",
        "direction": row.get("direction"),
        "note": row.get("note") or "",
        "channel": row.get("channel") or "alt",
        "risk_level": row.get("risk_level") or "low",
        "created_at": row.get("created_at"),
    }
    _apply_site_create_to_bot(synthetic, payload)
    target = get_bot_db()
    try:
        linked = target.execute(
            "SELECT id FROM signals WHERE site_signal_id=?", (site_id,)
        ).fetchone()
        return linked[0] if linked else None
    finally:
        target.close()


def _ensure_site_counterpart_from_bot(bot_id: int, cause_event_id: str):
    """Self-heal approved legacy bot records before a new result event is applied."""
    from signal_bot.db.connection import get_db as get_bot_db
    from signal_bot.site.db import get_db as get_site_db
    from signal_bot.db import signals_repo

    source = get_bot_db()
    try:
        row = source.execute(
            """SELECT s.user_id, s.coin, s.direction, s.signal_type, s.description,
                      s.channel, s.risk_level, s.created_at, s.status, u.full_name
               FROM signals s LEFT JOIN users u ON u.user_id=s.user_id
               WHERE s.id=?""",
            (bot_id,),
        ).fetchone()
    finally:
        source.close()
    if row is None or row[8] != "approved":
        return None

    target = get_site_db()
    try:
        if _has_tombstone(target, "bot", bot_id):
            return None
        existing = target.execute(
            "SELECT id FROM signals WHERE bot_signal_id=?", (bot_id,)
        ).fetchone()
        if existing:
            site_id = existing[0]
            target.close()
            target = None
            if not signals_repo.repair_site_signal_link(bot_id, site_id):
                raise RuntimeError(f"Could not repair bot#{bot_id} -> site#{site_id}")
            return site_id
    finally:
        if target is not None:
            target.close()

    synthetic = {
        "event_id": f"{cause_event_id}:legacy-create",
        "signal_id": bot_id,
        "event_type": "signal.created",
    }
    payload = {
        "owner_telegram_id": row[0],
        "coin": row[1] or "",
        "direction": row[2],
        "signal_type": row[3] or "full",
        "note": row[4] or "",
        "channel": row[5] or "alt",
        "risk_level": row[6] or "low",
        "created_at": row[7],
        "caller_name": row[9],
    }
    _apply_bot_create_to_site(synthetic, payload)
    source = get_bot_db()
    try:
        linked = source.execute(
            "SELECT site_signal_id FROM signals WHERE id=?", (bot_id,)
        ).fetchone()
        return linked[0] if linked else None
    finally:
        source.close()


def _apply_site_edit_to_bot(event: dict, payload: dict) -> None:
    from signal_bot.db.connection import get_db as get_bot_db
    from signal_bot.site.db import get_db as get_site_db

    site_id = int(event["signal_id"])
    field_map = {
        "coin": "coin", "direction": "direction", "note": "description",
        "channel": "channel", "risk_level": "risk_level",
    }
    conn = get_bot_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if _inbox_row(conn, event["event_id"]) is not None:
            conn.commit()
            return
        row = conn.execute(
            "SELECT id FROM signals WHERE site_signal_id=?", (site_id,)
        ).fetchone()
        bot_id = row[0] if row else None
        deleted = _has_tombstone(conn, "site", site_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if deleted:
        conn = get_bot_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            _record_inbox(conn, event, "site", None)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return

    if bot_id is None:
        bot_id = _ensure_bot_counterpart_from_site(site_id, event["event_id"])
    if bot_id is None:
        source = get_site_db()
        try:
            source_deleted = _has_tombstone(source, "site", site_id)
        finally:
            source.close()
        if source_deleted:
            conn = get_bot_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                _record_inbox(conn, event, "site", None)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return
        raise RuntimeError(f"Bot counterpart for site#{site_id} does not exist yet")

    conn = get_bot_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if _inbox_row(conn, event["event_id"]) is not None:
            conn.commit()
            return
        version_at = event.get("created_at") or _utc_now()
        accepted_updates = []
        for field_name, column, value in (
            (key, field_map[key], payload.get("fields", {}).get(key))
            for key in payload.get("fields", {})
            if key in field_map
        ):
            if _store_field_version(
                conn, bot_id, field_name, version_at, event["event_id"]
            ):
                accepted_updates.append((column, value))
        if accepted_updates:
            sql = ", ".join(f"{column}=?" for column, _ in accepted_updates)
            conn.execute(
                f"UPDATE signals SET {sql} WHERE id=?",
                (*[value for _, value in accepted_updates], bot_id),
            )
        _record_inbox(conn, event, "site", bot_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _apply_site_result_to_bot(event: dict, payload: dict) -> None:
    from signal_bot.db.connection import get_db as get_bot_db
    from signal_bot.site.db import get_db as get_site_db
    from signal_bot.site import signals as site_signals
    from signal_bot.services import results
    from signal_bot.services.site_sync import site_result_to_bot_key

    site_id = int(event["signal_id"])
    key = site_result_to_bot_key(
        payload.get("result_text") or "", payload.get("outcome_status") or "open"
    )

    # A legacy/site-origin signal may predate the durable create event. Do not
    # recreate it when a source-side tombstone already records its deletion.
    source_conn = get_site_db()
    try:
        source_deleted = _has_tombstone(source_conn, "site", site_id)
        source_row = site_signals.get_by_id_full(site_id)
    finally:
        source_conn.close()

    conn = get_bot_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if _inbox_row(conn, event["event_id"]) is not None:
            conn.commit()
            return
        row = conn.execute(
            "SELECT id FROM signals WHERE site_signal_id=?", (site_id,)
        ).fetchone()
        bot_id = row[0] if row else None
        deleted = _has_tombstone(conn, "site", site_id)
    finally:
        conn.close()

    if source_deleted or deleted:
        conn = get_bot_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            _record_inbox(conn, event, "site", bot_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return

    if bot_id is None:
        if source_row is None or source_row.get("owner_telegram_id") is None:
            raise RuntimeError(f"Site source row for site#{site_id} is missing or has no owner")

        # Legacy self-heal: atomically create the bot counterpart + inbox receipt
        # before applying the result. The deterministic derived event id makes
        # concurrent retries idempotent and avoids an extra public create event.
        synthetic_create = {
            "event_id": f"{event['event_id']}:legacy-create",
            "signal_id": site_id,
            "event_type": "signal.created",
        }
        create_payload = {
            "owner_telegram_id": source_row["owner_telegram_id"],
            "caller_name": source_row.get("caller_name"),
            "coin": source_row.get("coin") or "",
            "direction": source_row.get("direction"),
            "note": source_row.get("note") or "",
            "channel": source_row.get("channel") or "alt",
            "risk_level": source_row.get("risk_level") or "low",
            "created_at": source_row.get("created_at"),
        }
        _apply_site_create_to_bot(synthetic_create, create_payload)

        conn = get_bot_db()
        try:
            row = conn.execute(
                "SELECT id FROM signals WHERE site_signal_id=?", (site_id,)
            ).fetchone()
            bot_id = row[0] if row else None
        finally:
            conn.close()
        if bot_id is None:
            raise RuntimeError(f"Could not self-heal bot counterpart for site#{site_id}")

    if key == "open":
        conn = get_bot_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if _inbox_row(conn, event["event_id"]) is None:
                _store_field_version(
                    conn, bot_id, "result",
                    event.get("created_at") or _utc_now(), event["event_id"],
                )
                _record_inbox(conn, event, "site", bot_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return

    outcome = results.apply_result(
        bot_id, key, set_by_user_id=0,
        sync_event_id=event["event_id"],
        sync_version_at=event.get("created_at") or _utc_now(),
    )
    if not outcome.get("ok"):
        if outcome.get("duplicate"):
            return
        raise RuntimeError(f"Applying site result event failed: {outcome.get('error')}")


def _apply_site_delete_to_bot(event: dict, payload: dict) -> None:
    from signal_bot.db.connection import get_db as get_bot_db

    site_id = int(event["signal_id"])
    bot_id = payload.get("bot_signal_id")
    conn = get_bot_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if _inbox_row(conn, event["event_id"]) is not None:
            conn.commit()
            return
        _store_tombstone(conn, "site", site_id, event["event_id"])
        if bot_id is not None:
            _store_tombstone(conn, "bot", bot_id, event["event_id"])
        if bot_id is not None:
            conn.execute("DELETE FROM signals WHERE id=?", (int(bot_id),))
        else:
            conn.execute("DELETE FROM signals WHERE site_signal_id=?", (site_id,))
        _record_inbox(conn, event, "site", int(bot_id) if bot_id is not None else None)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _apply_bot_image_to_site(event: dict, payload: dict) -> None:
    """Deliver/refresh a Telegram image independently from the signal-create event."""
    from signal_bot.site.db import get_db as get_site_db

    bot_id = int(event["signal_id"])
    photo_url = payload.get("photo_url")
    if not photo_url:
        raise ValueError("Image sync event has no photo_url")

    conn = get_site_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if _inbox_row(conn, event["event_id"]) is not None:
            conn.commit()
            return
        if _has_tombstone(conn, "bot", bot_id):
            _record_inbox(conn, event, "bot", None)
            conn.commit()
            return
        row = conn.execute(
            "SELECT id FROM signals WHERE bot_signal_id=?", (bot_id,)
        ).fetchone()
        if row is None:
            raise RuntimeError(f"Site counterpart for bot#{bot_id} does not exist yet")
        site_id = row[0]
        conn.execute("UPDATE signals SET before_img=? WHERE id=?", (photo_url, site_id))
        _record_inbox(conn, event, "bot", site_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _apply_bot_result_to_site(event: dict, payload: dict) -> None:
    from signal_bot.site.db import get_db as get_site_db
    from signal_bot.services.site_sync import RESULT_TO_SITE

    bot_id = int(event["signal_id"])
    result_key = payload.get("result_key")
    display, status = RESULT_TO_SITE.get(result_key, (result_key, "open"))

    conn = get_site_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if _inbox_row(conn, event["event_id"]) is not None:
            conn.commit()
            return
        row = conn.execute(
            "SELECT id FROM signals WHERE bot_signal_id=?", (bot_id,)
        ).fetchone()
        site_id = row[0] if row else None
        deleted = _has_tombstone(conn, "bot", bot_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if deleted:
        conn = get_site_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            _record_inbox(conn, event, "bot", None)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return

    if site_id is None:
        site_id = _ensure_site_counterpart_from_bot(bot_id, event["event_id"])
    if site_id is None:
        conn = get_site_db()
        try:
            deleted = _has_tombstone(conn, "bot", bot_id)
        finally:
            conn.close()
        if deleted:
            conn = get_site_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                _record_inbox(conn, event, "bot", None)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return
        raise RuntimeError(f"Site counterpart for bot#{bot_id} does not exist yet")

    conn = get_site_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if _inbox_row(conn, event["event_id"]) is not None:
            conn.commit()
            return
        if _store_field_version(
            conn, site_id, "result",
            event.get("created_at") or _utc_now(), event["event_id"],
        ):
            conn.execute(
                "UPDATE signals SET result=?, outcome_status=? WHERE id=?",
                (display, status, site_id),
            )
            conn.execute(
                """INSERT INTO signal_result_history
                   (signal_id, result, outcome_status, changed_at) VALUES (?, ?, ?, ?)""",
                (site_id, display, status, _utc_now().replace("+00:00", "")),
            )
        _record_inbox(conn, event, "bot", site_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()



def _refresh_create_payload(source: str, signal_id: int, payload: dict):
    """Refresh create payload from the live source row; skip deleted/rejected rows."""
    conn = _get_db(source)
    try:
        if source == "bot":
            row = conn.execute(
                """SELECT s.user_id, s.coin, s.direction, s.signal_type, s.description,
                          s.channel, s.risk_level, s.created_at, u.full_name, s.status
                   FROM signals s LEFT JOIN users u ON u.user_id=s.user_id
                   WHERE s.id=?""",
                (signal_id,),
            ).fetchone()
            if row is None or row[9] != "approved":
                return None
            refreshed = dict(payload)
            refreshed.update({
                "owner_telegram_id": row[0],
                "coin": row[1] or "",
                "direction": row[2],
                "signal_type": row[3] or "full",
                "note": row[4] or "",
                "channel": row[5] or "alt",
                "risk_level": row[6] or "low",
                "created_at": row[7],
                "caller_name": row[8],
            })
            return refreshed

        row = conn.execute(
            """SELECT owner_telegram_id, caller_name, coin, direction, note,
                      channel, risk_level, created_at
               FROM signals WHERE id=?""",
            (signal_id,),
        ).fetchone()
        if row is None:
            return None
        refreshed = dict(payload)
        refreshed.update({
            "owner_telegram_id": row[0],
            "caller_name": row[1],
            "coin": row[2] or "",
            "direction": row[3],
            "note": row[4] or "",
            "channel": row[5] or "alt",
            "risk_level": row[6] or "low",
            "created_at": row[7],
        })
        return refreshed
    finally:
        conn.close()


def _apply_event(source: str, event: dict) -> None:
    payload = json.loads(event["payload_json"] or "{}")
    event_type = event["event_type"]
    if source == "bot" and event_type in ("signal.created", "signal.image"):
        payload = _refresh_create_payload(source, int(event["signal_id"]), payload)
        if payload is None:
            logger.info(
                "DurableSyncSkipDeletedCreate source=%s signal=%s event=%s",
                source, event["signal_id"], event["event_id"],
            )
            return
    if source == "bot":
        if event_type == "signal.created":
            _apply_bot_create_to_site(event, payload)
        elif event_type == "signal.image":
            _apply_bot_image_to_site(event, payload)
        elif event_type == "signal.result":
            _apply_bot_result_to_site(event, payload)
        else:
            raise ValueError(f"Unsupported bot sync event: {event_type}")
    elif source == "site":
        if event_type == "signal.created":
            _apply_site_create_to_bot(event, payload)
        elif event_type == "signal.edited":
            _apply_site_edit_to_bot(event, payload)
        elif event_type == "signal.result":
            _apply_site_result_to_bot(event, payload)
        elif event_type == "signal.deleted":
            _apply_site_delete_to_bot(event, payload)
        else:
            raise ValueError(f"Unsupported site sync event: {event_type}")
    else:
        raise ValueError(f"Unknown sync source: {source}")


def _claim_next(source: str):
    conn = _get_db(source)
    now = time.time()
    lease_token = uuid.uuid4().hex
    try:
        ensure_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT id, event_id, signal_id, event_type, payload_json, attempts, created_at
               FROM sync_outbox AS item
               WHERE (
                    (item.status='pending' AND item.next_attempt_at<=?)
                    OR (item.status='processing' AND COALESCE(item.locked_until, 0)<=?)
               )
               AND NOT EXISTS (
                    SELECT 1 FROM sync_outbox AS older
                    WHERE older.signal_id=item.signal_id AND older.id<item.id
                      AND older.status!='delivered'
               )
               ORDER BY item.id LIMIT 1""",
            (now, now),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        conn.execute(
            """UPDATE sync_outbox SET status='processing', attempts=attempts+1,
               locked_until=?, lease_token=?, last_error=NULL WHERE id=?""",
            (now + LEASE_SECONDS, lease_token, row[0]),
        )
        conn.commit()
        return {
            "id": row[0], "event_id": row[1], "signal_id": row[2],
            "event_type": row[3], "payload_json": row[4], "attempts": row[5] + 1,
            "created_at": row[6], "lease_token": lease_token,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _mark_delivered(source: str, event_id: str, lease_token: str) -> bool:
    """Commit delivery only when this worker still owns the current lease."""
    conn = _get_db(source)
    try:
        cursor = conn.execute(
            """UPDATE sync_outbox SET status='delivered', delivered_at=?,
               locked_until=NULL, lease_token=NULL, last_error=NULL
               WHERE event_id=? AND status='processing' AND lease_token=?""",
            (_utc_now(), event_id, lease_token),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def _mark_failed(source: str, event: dict, error: Exception) -> bool:
    """Return an event to pending only if this worker still owns its lease."""
    conn = _get_db(source)
    delay = min(MAX_BACKOFF_SECONDS, 2 ** min(int(event.get("attempts", 1)), 8))
    try:
        cursor = conn.execute(
            """UPDATE sync_outbox SET status='pending', next_attempt_at=?,
               locked_until=NULL, lease_token=NULL, last_error=?
               WHERE event_id=? AND status='processing' AND lease_token=?""",
            (time.time() + delay, str(error)[:1000], event["event_id"], event.get("lease_token")),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def process_pending_events(limit: int = 20) -> dict:
    """Drain both source outboxes. Safe to run from a job or immediately after a write."""
    stats = {
        "processed": 0, "delivered": 0, "failed": 0,
        "bot_pending": 0, "site_pending": 0,
    }
    sources = ("bot", "site")
    idle_sources = 0
    turns = 0
    while stats["processed"] < max(1, int(limit)):
        source = sources[turns % len(sources)]
        turns += 1
        event = _claim_next(source)
        if event is None:
            idle_sources += 1
            if idle_sources >= len(sources):
                break
            continue
        idle_sources = 0
        stats["processed"] += 1
        try:
            _apply_event(source, event)
            if _mark_delivered(source, event["event_id"], event["lease_token"]):
                stats["delivered"] += 1
            else:
                logger.info(
                    "DurableSyncLeaseLost source=%s event=%s",
                    source, event["event_id"],
                )
        except Exception as error:
            logger.exception(
                "DurableSyncFailed source=%s event=%s type=%s signal=%s",
                source, event["event_id"], event["event_type"], event["signal_id"],
            )
            try:
                if _mark_failed(source, event, error):
                    stats["failed"] += 1
                else:
                    logger.info(
                        "DurableSyncFailureIgnoredStaleLease source=%s event=%s",
                        source, event["event_id"],
                    )
            except Exception:
                logger.exception("DurableSyncFailurePersistFailed event=%s", event["event_id"])

    for source in sources:
        conn = _get_db(source)
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM sync_outbox WHERE status IN ('pending','processing')"
            ).fetchone()
            stats[f"{source}_pending"] = int(row[0] or 0)
        finally:
            conn.close()
    return stats


async def sync_outbox_job(_context) -> None:
    """Periodic retry worker; a process restart recovers expired processing leases."""
    import asyncio
    try:
        stats = await asyncio.to_thread(process_pending_events, 30)
        if stats["processed"] or stats["failed"]:
            logger.info("DurableSyncSweep %s", stats)
    except Exception:
        logger.exception("DurableSyncSweepFailed")


def pending_health(now: datetime | None = None) -> dict:
    """Read-only queue age/retry snapshot, separate from the compatibility pending_counts API."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    else:
        current = current.astimezone(timezone.utc)

    result = {}
    for source in ("bot", "site"):
        conn = _get_db(source)
        try:
            counts = dict(conn.execute(
                """SELECT status, COUNT(*) FROM sync_outbox
                   WHERE status IN ('pending','processing') GROUP BY status"""
            ).fetchall())
            active = conn.execute(
                """SELECT COUNT(*),
                          COALESCE(SUM(CASE WHEN attempts>0 THEN 1 ELSE 0 END), 0),
                          COALESCE(MAX(attempts), 0),
                          MIN(created_at)
                   FROM sync_outbox WHERE status IN ('pending','processing')"""
            ).fetchone()
            last_error = conn.execute(
                """SELECT last_error FROM sync_outbox
                   WHERE last_error IS NOT NULL
                   ORDER BY created_at DESC, id DESC LIMIT 1"""
            ).fetchone()
        finally:
            conn.close()

        oldest_age = 0
        if active[3]:
            try:
                created = datetime.fromisoformat(str(active[3]))
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                else:
                    created = created.astimezone(timezone.utc)
                oldest_age = max(0, int((current - created).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                oldest_age = 0

        result[source] = {
            "pending": int(counts.get("pending", 0)),
            "processing": int(counts.get("processing", 0)),
            "active": int(active[0] or 0),
            "retrying": int(active[1] or 0),
            "max_attempts": int(active[2] or 0),
            "oldest_active_age_sec": oldest_age,
            "last_error": last_error[0] if last_error else None,
        }
    return result


def pending_counts() -> dict:
    result = {}
    for source in ("bot", "site"):
        conn = _get_db(source)
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM sync_outbox WHERE status IN ('pending','processing')"
            ).fetchone()
            result[source] = int(row[0] or 0)
        finally:
            conn.close()
    return result
