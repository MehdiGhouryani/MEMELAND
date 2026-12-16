#!/usr/bin/env python3
"""Manual Call terms and VIP price redaction after retiring token quote workers."""
import os
import sys
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(prefix="memeland-manual-terms-") as tmp:
    os.environ.update(
        BOT_TOKEN="123456:LOCAL-TERMS",
        ADMIN_IDS="777",
        DB_FILE=str(Path(tmp) / "bot.db"),
        SITE_DB_FILE=str(Path(tmp) / "site.db"),
        NOTIFY_DB_FILE=str(Path(tmp) / "notify.db"),
    )
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from signal_bot.db import connection
    from signal_bot.site import db, signals
    from signal_bot.services import worker_monitor

    connection.init_db()
    db.init_db()
    sid = signals.create_signal(owner_telegram_id=777, coin="$TEST",
                                channel="alt", contract_address="0x" + "ab" * 20)
    assert signals.get_by_id_full(sid)["entry_price"] is None
    conn = db.get_db()
    try:
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='entry_price_jobs'"
        ).fetchone()
    finally:
        conn.close()
    assert "entry_price" not in worker_monitor.REQUIRED_WORKERS
    assert signals.edit_signal(sid, entry_price=1.25, chain="eth")
    assert signals.get_by_id_full(sid)["entry_price"] == 1.25
    assert signals.edit_signal(sid, contract_address="0x" + "cd" * 20)
    changed = signals.get_by_id_full(sid)
    assert changed["entry_price"] is None and changed["chain"] is None
    assert signals.edit_signal(sid, contract_address="0x" + "ef" * 20,
                               entry_price=2.5, chain="eth")
    assert signals.get_by_id_full(sid)["entry_price"] == 2.5
    vip_id = signals.create_signal(owner_telegram_id=777, coin="$PRIVATE",
                                   channel="alt", tier="vip", entry_price=7.5)
    conn = db.get_db()
    try:
        conn.execute("UPDATE signals SET current_price=?, price_updated_at=? WHERE id=?",
                     (8.5, "2026-01-01T00:00:00", vip_id))
        conn.commit()
    finally:
        conn.close()
    guest = next(row for row in signals.get_feed(limit=200)["items"] if row["id"] == vip_id)
    assert guest["locked"] and guest["entry_price"] is None
    assert guest["current_price"] is None and guest["price_updated_at"] is None
    assert guest["price_tracking_active"] is False
    assert all(not row["price_tracking_active"] for row in signals.get_feed(limit=200)["items"])
    print("PASS: manual terms, contract resets, no automatic quote queue, VIP price privacy")
