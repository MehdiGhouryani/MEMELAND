#!/usr/bin/env python3
"""Snapshot امن سه دیتابیس SQLite با Online Backup API و آزمون بازیابی غیرمخرب."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_ROOT))
from signal_bot.config import settings  # noqa: E402

DATABASES = {
    "signals": Path(settings.DB_FILE),
    "site": Path(settings.SITE_DB_FILE),
    "notify": Path(settings.NOTIFY_DB_FILE),
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def integrity(path: Path) -> dict:
    uri = path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=30) as conn:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"SQLite integrity_check failed for {path.name}: {result}")
        tables = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0]
        user_version = conn.execute("PRAGMA user_version").fetchone()[0]
    return {"integrity_check": result, "table_count": tables, "user_version": user_version}


def ensure_external_destination(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    try:
        resolved.relative_to(APP_ROOT.resolve())
    except ValueError:
        return resolved
    raise ValueError(f"Backup destination must be outside source tree {APP_ROOT}: {resolved}")


def verify_backup(backup_dir: Path) -> dict:
    backup_dir = backup_dir.expanduser().resolve()
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"manifest.json not found in {backup_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files")
    required = {"signals.sqlite3", "site.sqlite3", "notify.sqlite3"}
    if (
        not isinstance(files, list)
        or len(files) != 3
        or any(not isinstance(item, dict) for item in files)
        or {item.get("name") for item in files} != required
    ):
        raise ValueError("Backup manifest does not contain exactly three databases")

    verified = []
    with tempfile.TemporaryDirectory(prefix="memeland-restore-check-") as temp:
        restore_dir = Path(temp)
        for item in files:
            name = item["name"]
            if Path(name).name != name or name not in required:
                raise ValueError(f"Unsafe filename in backup manifest: {name!r}")
            source = backup_dir / name
            if not source.is_file():
                raise FileNotFoundError(f"Backup file missing: {name}")
            digest = sha256_file(source)
            if digest != item.get("sha256"):
                raise ValueError(f"Checksum mismatch: {name}")
            restored = restore_dir / name
            shutil.copy2(source, restored)
            health = integrity(restored)
            verified.append({"name": name, "sha256": digest, **health})
    return {"backup_dir": str(backup_dir), "verified": verified}


def create_backup(destination: Path) -> Path:
    destination = ensure_external_destination(destination)
    missing = [str(path) for path in DATABASES.values() if not path.is_file()]
    if missing:
        raise FileNotFoundError("Required database(s) missing: " + ", ".join(missing))

    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    final_dir = destination / f"memeland-{stamp}"
    temp_dir = Path(tempfile.mkdtemp(prefix=".memeland-backup-", dir=destination))
    manifest = {
        "format_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "method": "sqlite3.Connection.backup",
        "files": [],
        "excluded": ["bot_state.pkl (copy separately only while the bot is stopped)"],
    }

    try:
        for logical_name, source_path in DATABASES.items():
            target_name = f"{logical_name}.sqlite3"
            target_path = temp_dir / target_name
            source_uri = source_path.resolve().as_uri() + "?mode=ro"
            source = sqlite3.connect(source_uri, uri=True, timeout=30)
            target = sqlite3.connect(str(target_path), timeout=30)
            try:
                source.backup(target, pages=256, sleep=0.1)
                target.commit()
            finally:
                target.close()
                source.close()

            health = integrity(target_path)
            digest = sha256_file(target_path)
            try:
                os.chmod(target_path, 0o600)
            except OSError:
                pass
            manifest["files"].append({
                "name": target_name,
                "source_name": source_path.name,
                "sha256": digest,
                **health,
            })

        manifest_path = temp_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + chr(10),
            encoding="utf-8",
        )
        try:
            os.chmod(manifest_path, 0o600)
            os.chmod(temp_dir, 0o700)
        except OSError:
            pass

        verify_backup(temp_dir)
        temp_dir.rename(final_dir)
        return final_dir
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="MEMELAND SQLite backup and restore verification")
    sub = parser.add_subparsers(dest="command", required=True)
    backup_parser = sub.add_parser("backup", help="create online snapshots of SQLite databases")
    backup_parser.add_argument("--destination", required=True, help="backup root outside the source tree")
    verify_parser = sub.add_parser("verify", help="verify hashes and simulate restore in a temporary directory")
    verify_parser.add_argument("--backup-dir", required=True)
    args = parser.parse_args()
    try:
        if args.command == "backup":
            path = create_backup(Path(args.destination))
            print(f"Backup created and restore-tested: {path}")
            print("Verified databases: 3")
        else:
            result = verify_backup(Path(args.backup_dir))
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"Backup error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
