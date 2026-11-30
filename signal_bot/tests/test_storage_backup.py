#!/usr/bin/env python3
"""آزمون مستقل snapshot آنلاین و بازیابی آزمایشی، فقط روی دیتابیس‌های موقت."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

SIGNAL_BOT_ROOT = Path(__file__).resolve().parents[1]
BACKUP_SCRIPT = SIGNAL_BOT_ROOT / "tools" / "backup_sqlite.py"


def create_db(path: Path, table: str) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(f"INSERT INTO {table}(value) VALUES (?)", (f"{table}-preserved",))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="memeland-backup-test-") as temporary:
        root = Path(temporary)
        source = root / "source"
        source.mkdir()
        paths = {
            "DB_FILE": source / "signals.db",
            "SITE_DB_FILE": source / "site.db",
            "NOTIFY_DB_FILE": source / "notify.db",
        }
        for key, path in paths.items():
            create_db(path, key.lower())

        backup_root = root / "backups"
        env = os.environ.copy()
        env.update({
            "BOT_TOKEN": "123456:LOCAL-TEST-TOKEN",
            "ADMIN_IDS": "1",
            **{key: str(path) for key, path in paths.items()},
        })

        created = subprocess.run(
            [sys.executable, str(BACKUP_SCRIPT), "backup", "--destination", str(backup_root)],
            cwd=SIGNAL_BOT_ROOT, env=env, text=True, capture_output=True,
        )
        if created.returncode != 0:
            print(created.stdout)
            print(created.stderr, file=sys.stderr)
            return 1

        backups = list(backup_root.glob("memeland-*"))
        if len(backups) != 1:
            print(f"Expected one backup directory; found {len(backups)}", file=sys.stderr)
            return 1

        verified = subprocess.run(
            [sys.executable, str(BACKUP_SCRIPT), "verify", "--backup-dir", str(backups[0])],
            cwd=SIGNAL_BOT_ROOT, env=env, text=True, capture_output=True,
        )
        if verified.returncode != 0:
            print(verified.stdout)
            print(verified.stderr, file=sys.stderr)
            return 1

        manifest = json.loads((backups[0] / "manifest.json").read_text(encoding="utf-8"))
        expected = {"signals.sqlite3", "site.sqlite3", "notify.sqlite3"}
        if {item["name"] for item in manifest["files"]} != expected:
            print("Backup manifest is incomplete", file=sys.stderr)
            return 1

        for key, backup_name in [
            ("DB_FILE", "signals.sqlite3"),
            ("SITE_DB_FILE", "site.sqlite3"),
            ("NOTIFY_DB_FILE", "notify.sqlite3"),
        ]:
            table = key.lower()
            with sqlite3.connect(backups[0] / backup_name) as conn:
                value = conn.execute(f"SELECT value FROM {table}").fetchone()[0]
            if value != f"{table}-preserved":
                print(f"Unexpected restored content in {backup_name}", file=sys.stderr)
                return 1

        print("PASS: three SQLite databases snapshotted and restored into a temporary directory")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
