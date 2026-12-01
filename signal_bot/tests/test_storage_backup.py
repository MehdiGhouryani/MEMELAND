#!/usr/bin/env python3
"""Full backup test: temporary DBs, PicklePersistence file and current/legacy uploads only."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
            "SITE_SUPABASE_URL": "",
            "SITE_SUPABASE_SERVICE_KEY": "",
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
        if manifest.get("format_version") != 3:
            print("Expected full backup manifest format_version=3", file=sys.stderr)
            return 1

        # Extract the archive into a new isolated directory; never write to configured live paths.
        restore_stage = root / "restore-stage"
        restored_result = run([
            sys.executable, str(BACKUP_SCRIPT), "restore",
            "--backup-dir", str(backup), "--destination", str(restore_stage),
        ], env)
        if restored_result.returncode != 0:
            print(restored_result.stdout)
            print(restored_result.stderr, file=sys.stderr)
            return 1
        report_path = restore_stage / "RESTORE_REPORT.json"
        if not report_path.is_file():
            print("Restore report was not created", file=sys.stderr)
            return 1
        restore_report = json.loads(report_path.read_text(encoding="utf-8"))
        if restore_report.get("restore_mode") != "isolated-staging-only" or restore_report.get("operational_paths_modified") is not False:
            print("Restore report does not prove isolated, non-destructive mode", file=sys.stderr)
            return 1
        for backup_name, table in [
            ("signals.sqlite3", "db_file"),
            ("site.sqlite3", "site_db_file"),
            ("notify.sqlite3", "notify_db_file"),
        ]:
            with sqlite3.connect(restore_stage / "db" / backup_name) as conn:
                value = conn.execute(f"SELECT value FROM {table}").fetchone()[0]
            if value != f"{table}-preserved":
                print(f"Staged restore data mismatch: {backup_name}", file=sys.stderr)
                return 1
        for relative, payload in {
            "state/bot_state.pkl": state_payload,
            "uploads/current/nested/current.jpg": b"current-user-upload-bytes",
            "uploads/legacy/legacy.webp": b"legacy-user-upload-bytes",
        }.items():
            restored_file = restore_stage / relative
            if not restored_file.is_file() or restored_file.read_bytes() != payload:
                print(f"Staged restore artifact mismatch: {relative}", file=sys.stderr)
                return 1

        # Existing destination is never merged or overwritten by restore.
        repeated_restore = run([
            sys.executable, str(BACKUP_SCRIPT), "restore",
            "--backup-dir", str(backup), "--destination", str(restore_stage),
        ], env)
        if repeated_restore.returncode == 0:
            print("Restore unexpectedly accepted an existing destination", file=sys.stderr)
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
        if kinds.count("upload_directory") != 3 or kinds.count("upload_file") != 2 or kinds.count("state_file") != 1:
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

        # Exercise Supabase bucket pagination/list+download against a local fake API.
        remote_payload = b"supabase-storage-object-test-payload"

        class StorageHandler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                if self.headers.get("Authorization") != "Bearer local-test-service-key":
                    self.send_response(401); self.end_headers(); return
                length = int(self.headers.get("Content-Length", "0"))
                request_body = json.loads(self.rfile.read(length) or b"{}")
                if self.path != "/storage/v1/object/list/signal-images":
                    self.send_response(404); self.end_headers(); return
                entries = []
                if request_body.get("prefix", "") == "":
                    entries = [
                        {
                            "name": "remote.jpg",
                            "id": "object-id-1",
                            "metadata": {"mimetype": "image/jpeg"},
                        },
                        {"name": "nested", "id": None, "metadata": None},
                    ]
                elif request_body.get("prefix") == "nested/":
                    entries = [{
                        "name": "inner.webp",
                        "id": "object-id-2",
                        "metadata": {"mimetype": "image/webp"},
                    }]
                data = json.dumps(entries).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer local-test-service-key":
                    self.send_response(401); self.end_headers(); return
                payloads = {
                    "/storage/v1/object/signal-images/remote.jpg": remote_payload,
                    "/storage/v1/object/signal-images/nested/inner.webp": b"nested-supabase-object",
                }
                payload = payloads.get(self.path)
                if payload is None:
                    self.send_response(404); self.end_headers(); return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), StorageHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            remote_env = env.copy()
            remote_env.update({
                "SITE_SUPABASE_URL": f"http://127.0.0.1:{server.server_address[1]}",
                "SITE_SUPABASE_SERVICE_KEY": "local-test-service-key",
            })
            remote_root = root / "supabase-backups"
            remote_backup_result = run([
                sys.executable, str(BACKUP_SCRIPT), "backup",
                "--destination", str(remote_root), "--service-stopped",
            ], remote_env)
            if remote_backup_result.returncode != 0:
                print(remote_backup_result.stdout)
                print(remote_backup_result.stderr, file=sys.stderr)
                return 1
            remote_backups = list(remote_root.glob("memeland-*"))
            if len(remote_backups) != 1:
                print("Expected one Supabase-inclusive backup", file=sys.stderr)
                return 1
            remote_backup = remote_backups[0]
            remote_manifest = json.loads((remote_backup / "manifest.json").read_text(encoding="utf-8"))
            remote_file = remote_backup / "uploads" / "supabase" / "remote.jpg"
            nested_remote_file = remote_backup / "uploads" / "supabase" / "nested" / "inner.webp"
            remote_verify = run([
                sys.executable, str(BACKUP_SCRIPT), "verify",
                "--backup-dir", str(remote_backup),
            ], remote_env)
            if remote_verify.returncode != 0:
                print(remote_verify.stdout)
                print(remote_verify.stderr, file=sys.stderr)
                return 1
            if remote_manifest.get("supabase_objects") != 2 or not remote_file.is_file() or not nested_remote_file.is_file():
                print("Supabase object was not included in full backup", file=sys.stderr)
                return 1
            if remote_file.read_bytes() != remote_payload or nested_remote_file.read_bytes() != b"nested-supabase-object":
                print("Supabase object payload changed during backup", file=sys.stderr)
                return 1

            remote_restore = root / "remote-restore-stage"
            remote_restore_result = run([
                sys.executable, str(BACKUP_SCRIPT), "restore",
                "--backup-dir", str(remote_backup), "--destination", str(remote_restore),
            ], remote_env)
            if remote_restore_result.returncode != 0:
                print(remote_restore_result.stdout)
                print(remote_restore_result.stderr, file=sys.stderr)
                return 1
            if (
                (remote_restore / "uploads/supabase/remote.jpg").read_bytes() != remote_payload
                or (remote_restore / "uploads/supabase/nested/inner.webp").read_bytes() != b"nested-supabase-object"
            ):
                print("Supabase objects were not included in staged restore", file=sys.stderr)
                return 1
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        # Backup creation must not mutate the original operational source files.
        if state_file.read_bytes() != state_payload or current_upload.read_bytes() != b"current-user-upload-bytes":
            print("Backup creation changed an original source file", file=sys.stderr)
            return 1

        print("PASS: 3 SQLite DBs + bot_state.pkl + current/legacy uploads; hash verification and isolated staging restore")
        print("PASS: Supabase Storage bucket export + isolated staging restore against local fake API")
        print("PASS: tampered upload rejected; original sources untouched")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
