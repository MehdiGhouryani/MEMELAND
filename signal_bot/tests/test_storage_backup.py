#!/usr/bin/env python3
"""Full backup test: temporary DBs, PicklePersistence file and current/legacy uploads only."""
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


def run(command: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        command, cwd=SIGNAL_BOT_ROOT, env=env, text=True, capture_output=True, timeout=30
    )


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

        state_file = source / "bot_state.pkl"
        state_payload = b"pickle-persistence-test-data-not-deserialized"
        state_file.write_bytes(state_payload)

        current_uploads = source / "uploads-current"
        legacy_uploads = source / "uploads-legacy"
        (current_uploads / "nested").mkdir(parents=True)
        legacy_uploads.mkdir()
        current_upload = current_uploads / "nested" / "current.jpg"
        legacy_upload = legacy_uploads / "legacy.webp"
        current_upload.write_bytes(b"current-user-upload-bytes")
        legacy_upload.write_bytes(b"legacy-user-upload-bytes")

        backup_root = root / "backups"
        env = os.environ.copy()
        env.update({
            "BOT_TOKEN": "123456:LOCAL-TEST-TOKEN",
            "ADMIN_IDS": "1",
            **{key: str(path) for key, path in paths.items()},
            "PERSISTENCE_FILE": str(state_file),
            "UPLOAD_STORAGE_DIR": str(current_uploads),
            "MEMELAND_LEGACY_UPLOAD_DIR": str(legacy_uploads),
        })

        created = run([
            sys.executable, str(BACKUP_SCRIPT), "backup",
            "--destination", str(backup_root), "--service-stopped",
        ], env)
        if created.returncode != 0:
            print(created.stdout)
            print(created.stderr, file=sys.stderr)
            return 1

        backups = list(backup_root.glob("memeland-*"))
        if len(backups) != 1:
            print(f"Expected one backup directory; found {len(backups)}", file=sys.stderr)
            return 1
        backup = backups[0]

        verified = run([
            sys.executable, str(BACKUP_SCRIPT), "verify", "--backup-dir", str(backup),
        ], env)
        if verified.returncode != 0:
            print(verified.stdout)
            print(verified.stderr, file=sys.stderr)
            return 1

        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        expected = {"signals.sqlite3", "site.sqlite3", "notify.sqlite3"}
        if {item["name"] for item in manifest["files"]} != expected:
            print("Backup manifest is incomplete", file=sys.stderr)
            return 1
        if manifest.get("format_version") != 2:
            print("Expected full backup manifest format_version=2", file=sys.stderr)
            return 1

        for key, backup_name in [
            ("DB_FILE", "signals.sqlite3"),
            ("SITE_DB_FILE", "site.sqlite3"),
            ("NOTIFY_DB_FILE", "notify.sqlite3"),
        ]:
            table = key.lower()
            with sqlite3.connect(backup / backup_name) as conn:
                value = conn.execute(f"SELECT value FROM {table}").fetchone()[0]
            if value != f"{table}-preserved":
                print(f"Unexpected restored content in {backup_name}", file=sys.stderr)
                return 1

        expected_files = {
            "state/bot_state.pkl": state_payload,
            "uploads/current/nested/current.jpg": b"current-user-upload-bytes",
            "uploads/legacy/legacy.webp": b"legacy-user-upload-bytes",
        }
        for relative, payload in expected_files.items():
            artifact = backup / relative
            if not artifact.is_file() or artifact.read_bytes() != payload:
                print(f"Backup artifact missing or changed: {relative}", file=sys.stderr)
                return 1

        kinds = [item.get("kind") for item in manifest["artifacts"]]
        if kinds.count("upload_directory") != 2 or kinds.count("upload_file") != 2 or kinds.count("state_file") != 1:
            print(f"Unexpected artifact inventory: {kinds}", file=sys.stderr)
            return 1

        # A damaged upload must be noticed by restore verification.
        damaged = backup / "uploads/current/nested/current.jpg"
        damaged.write_bytes(b"tampered")
        rejected = run([
            sys.executable, str(BACKUP_SCRIPT), "verify", "--backup-dir", str(backup),
        ], env)
        if rejected.returncode == 0:
            print("Tampered upload unexpectedly passed backup verification", file=sys.stderr)
            return 1

        # Backup creation must not mutate the original operational source files.
        if state_file.read_bytes() != state_payload or current_upload.read_bytes() != b"current-user-upload-bytes":
            print("Backup creation changed an original source file", file=sys.stderr)
            return 1

        print("PASS: 3 SQLite DBs + bot_state.pkl + current/legacy uploads; hashes and restore simulation verified")
        print("PASS: tampered upload rejected; original sources untouched")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
