#!/usr/bin/env python3
"""Full, offline-consistent backup of MEMELAND databases, bot state and local uploads."""
from __future__ import annotations

import argparse
import configparser
import re
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import quote

APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parent
sys.path.insert(0, str(APP_ROOT))
from signal_bot.config import settings  # noqa: E402

DATABASES = {
    "signals": Path(settings.DB_FILE),
    "site": Path(settings.SITE_DB_FILE),
    "notify": Path(settings.NOTIFY_DB_FILE),
}
PERSISTENCE_FILE = Path(settings.PERSISTENCE_FILE)
SUPABASE_BUCKET = "signal-images"
SUPABASE_URL = str(settings.SITE_SUPABASE_URL or "").rstrip("/")
SUPABASE_SERVICE_KEY = str(settings.SITE_SUPABASE_SERVICE_KEY or "")
UPLOAD_DIRECTORIES = {
    "current": Path(settings.UPLOAD_STORAGE_DIR),
    "legacy": Path(os.environ.get(
        "MEMELAND_LEGACY_UPLOAD_DIR",
        str(REPO_ROOT / "memeland_site" / "static" / "uploads"),
    )),
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def integrity(path: Path) -> dict:
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as conn:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"SQLite integrity_check failed for {path.name}: {result}")
        tables = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0]
        user_version = conn.execute("PRAGMA user_version").fetchone()[0]
    return {"integrity_check": result, "table_count": tables, "user_version": user_version}


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def ensure_external_destination(path: Path) -> Path:
    raw_path = Path(path).expanduser()
    if raw_path.is_symlink():
        raise ValueError(f"Backup destination must not be a symlink: {raw_path}")
    resolved = raw_path.resolve()
    if _is_within(resolved, REPO_ROOT):
        raise ValueError(f"Backup destination must be outside source tree {REPO_ROOT}: {resolved}")
    for name, source in UPLOAD_DIRECTORIES.items():
        if _is_within(resolved, source):
            raise ValueError(f"Backup destination must not be inside {name} upload storage: {source}")
    for source in (*DATABASES.values(), PERSISTENCE_FILE):
        if resolved == source.expanduser().resolve():
            raise ValueError(f"Backup destination conflicts with source file: {source}")
    return resolved


def _safe_manifest_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative:
        raise ValueError("Backup manifest contains an empty artifact path")
    posix = PurePosixPath(relative)
    if posix.is_absolute() or any(part in ("", ".", "..") for part in posix.parts):
        raise ValueError(f"Unsafe artifact path in backup manifest: {relative!r}")
    target = root.joinpath(*posix.parts)
    current = root
    for part in posix.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Symlink in backup artifact path: {relative!r}")
    try:
        target.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"Artifact path escapes backup directory: {relative!r}") from exc
    return target


def _verify_v1(backup_dir: Path, manifest: dict) -> dict:
    """Read old database-only backups for backwards-compatible verification."""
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
        for item in files:
            name = item["name"]
            source = _safe_manifest_path(backup_dir, name)
            if name not in required or source.is_symlink() or not source.is_file():
                raise FileNotFoundError(f"Backup database missing or unsafe: {name}")
            digest = sha256_file(source)
            if digest != item.get("sha256"):
                raise ValueError(f"Checksum mismatch: {name}")
            restored = Path(temp) / name
            shutil.copy2(source, restored)
            verified.append({"name": name, "sha256": digest, **integrity(restored)})
    return {"format_version": 1, "verified_databases": verified, "verified_artifacts": 0}


def verify_backup(backup_dir: Path) -> dict:
    backup_input = Path(backup_dir).expanduser()
    if backup_input.is_symlink():
        raise ValueError("Backup directory must not be a symlink")
    backup_dir = backup_input.resolve()
    if not backup_dir.is_dir():
        raise ValueError("Backup directory must be a real directory, not a symlink")
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise FileNotFoundError(f"manifest.json not found or unsafe in {backup_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = manifest.get("format_version")
    if version == 1:
        return {"backup_dir": str(backup_dir), **_verify_v1(backup_dir, manifest)}
    if version not in {2, 3}:
        raise ValueError(f"Unsupported backup format version: {version!r}")

    files = manifest.get("files")
    required = {"signals.sqlite3", "site.sqlite3", "notify.sqlite3"}
    if (
        not isinstance(files, list)
        or len(files) != 3
        or any(not isinstance(item, dict) for item in files)
        or {item.get("name") for item in files} != required
    ):
        raise ValueError("Full backup manifest must contain exactly three SQLite databases")

    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list):
        raise ValueError("Full backup manifest has no artifact list")

    verified_db = []
    verified_artifacts = []
    seen_paths = set()
    expected_upload_roots = {"uploads/current", "uploads/legacy"}
    if version >= 3:
        expected_upload_roots.add("uploads/supabase")
    actual_upload_roots = set()

    with tempfile.TemporaryDirectory(prefix="memeland-full-restore-check-") as temp:
        restore_root = Path(temp)

        for item in files:
            name = item["name"]
            source = _safe_manifest_path(backup_dir, name)
            if name not in required or source.is_symlink() or not source.is_file():
                raise FileNotFoundError(f"Backup database missing or unsafe: {name}")
            digest = sha256_file(source)
            if digest != item.get("sha256"):
                raise ValueError(f"Checksum mismatch: {name}")
            restored = restore_root / name
            shutil.copy2(source, restored)
            verified_db.append({"name": name, "sha256": digest, **integrity(restored)})

        for item in artifacts:
            if not isinstance(item, dict):
                raise ValueError("Invalid artifact entry in backup manifest")
            kind = item.get("kind")
            relative = item.get("relative_path")
            target = _safe_manifest_path(backup_dir, relative)
            if relative in seen_paths:
                raise ValueError(f"Duplicate artifact path: {relative}")
            seen_paths.add(relative)

            if kind == "upload_directory":
                if relative not in expected_upload_roots:
                    raise ValueError(f"Unexpected upload directory: {relative}")
                actual_upload_roots.add(relative)
                if target.is_symlink() or not target.is_dir():
                    raise ValueError(f"Upload directory missing or unsafe: {relative}")
                (restore_root / relative).mkdir(parents=True, exist_ok=True)
                continue

            allowed_kinds = {"state_file", "upload_file"} | ({"supabase_object"} if version >= 3 else set())
            if kind not in allowed_kinds:
                raise ValueError(f"Unknown artifact kind: {kind!r}")
            if kind == "state_file" and relative != "state/bot_state.pkl":
                raise ValueError("State artifact path is not the expected bot_state.pkl path")
            if kind == "upload_file" and not relative.startswith(("uploads/current/", "uploads/legacy/")):
                raise ValueError(f"Local upload artifact has an unexpected path: {relative}")
            if kind == "supabase_object" and not relative.startswith("uploads/supabase/"):
                raise ValueError(f"Supabase object has an unexpected path: {relative}")
            present = item.get("present")
            if kind == "state_file" and present is False:
                if target.exists() or target.is_symlink():
                    raise ValueError("Manifest marks state file absent but backup contains it")
                verified_artifacts.append({"kind": kind, "present": False})
                continue
            if present is not True or target.is_symlink() or not target.is_file():
                raise FileNotFoundError(f"Backup artifact missing or unsafe: {relative}")

            digest = sha256_file(target)
            size = target.stat().st_size
            if digest != item.get("sha256") or size != item.get("size"):
                raise ValueError(f"Artifact checksum/size mismatch: {relative}")
            restored = restore_root / relative
            restored.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, restored)
            if sha256_file(restored) != digest:
                raise ValueError(f"Restore simulation checksum mismatch: {relative}")
            verified_artifacts.append({
                "kind": kind,
                "relative_path": relative,
                "sha256": digest,
                "size": size,
            })

        if actual_upload_roots != expected_upload_roots:
            raise ValueError("Full backup is missing an expected upload directory record")
        if version >= 3:
            actual_supabase_objects = sum(
                1 for item in artifacts if item.get("kind") == "supabase_object"
            )
            if manifest.get("supabase_objects") != actual_supabase_objects:
                raise ValueError("Supabase object count does not match the artifact manifest")

    return {
        "backup_dir": str(backup_dir),
        "format_version": version,
        "verified_databases": verified_db,
        "verified_artifacts": verified_artifacts,
    }


def _copy_regular_file(source: Path, target: Path, kind: str, relative: str) -> dict:
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Refusing symlink or non-regular source file: {source}")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.copy2(source, target)
    source_hash = sha256_file(source)
    if sha256_file(target) != source_hash or target.stat().st_size != source.stat().st_size:
        raise IOError(f"Checksum/size mismatch while copying {source.name}")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return {
        "kind": kind,
        "name": source.name,
        "relative_path": relative,
        "sha256": source_hash,
        "size": source.stat().st_size,
        "present": True,
    }


def _copy_upload_tree(source: Path, target: Path, label: str, artifacts: list[dict]) -> None:
    if source.is_symlink():
        raise ValueError(f"Upload directory must not be a symlink: {source}")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    artifacts.append({
        "kind": "upload_directory",
        "name": label,
        "relative_path": target.relative_to(target.parents[1]).as_posix(),
        "present": source.is_dir(),
    })
    if not source.exists():
        return
    if not source.is_dir():
        raise ValueError(f"Upload storage path is not a directory: {source}")

    for current, dirs, filenames in os.walk(source, topdown=True, followlinks=False):
        current_path = Path(current)
        dirs.sort()
        filenames.sort()
        for directory in list(dirs):
            entry = current_path / directory
            if entry.is_symlink():
                raise ValueError(f"Symlink directory in upload storage: {entry}")
        relative_dir = current_path.relative_to(source)
        output_dir = target / relative_dir
        output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        for filename in filenames:
            entry = current_path / filename
            if entry.is_symlink() or not entry.is_file():
                raise ValueError(f"Non-regular file in upload storage: {entry}")
            relative_file = entry.relative_to(source)
            destination = target / relative_file
            backup_relative = destination.relative_to(target.parents[1]).as_posix()
            artifacts.append(
                _copy_regular_file(entry, destination, "upload_file", backup_relative)
            )


def _safe_supabase_key(key: str) -> str:
    if not isinstance(key, str) or not key:
        raise ValueError("Supabase returned an empty object key")
    candidate = PurePosixPath(key)
    if candidate.is_absolute() or any(part in ("", ".", "..") for part in candidate.parts):
        raise ValueError(f"Unsafe Supabase object key: {key!r}")
    if "\\" in key or "\x00" in key:
        raise ValueError("Supabase object key contains an invalid character")
    return candidate.as_posix()


def _copy_supabase_bucket(target: Path, artifacts: list[dict]) -> int:
    """Export every object in the configured private Storage bucket; fail closed."""
    configured = bool(SUPABASE_URL and SUPABASE_SERVICE_KEY)
    if bool(SUPABASE_URL) != bool(SUPABASE_SERVICE_KEY):
        raise ValueError("Supabase Storage is partially configured; URL and Service Key must both be set.")

    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    artifacts.append({
        "kind": "upload_directory",
        "name": "supabase",
        "relative_path": "uploads/supabase",
        "present": configured,
    })
    if not configured:
        return 0

    try:
        import requests
    except ImportError as exc:
        raise RuntimeError("requests is required to back up configured Supabase Storage") from exc

    base = f"{SUPABASE_URL}/storage/v1"
    headers = {
        "apikey": SUPABASE_SERVICE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_KEY}",
        "Content-Type": "application/json",
    }
    pending_prefixes = [""]
    visited_prefixes = set()
    object_keys = set()
    page_size = 100

    while pending_prefixes:
        prefix = pending_prefixes.pop()
        if prefix in visited_prefixes:
            continue
        visited_prefixes.add(prefix)
        offset = 0
        while True:
            try:
                response = requests.post(
                    f"{base}/object/list/{quote(SUPABASE_BUCKET, safe='')}",
                    headers=headers,
                    json={
                        "prefix": prefix,
                        "limit": page_size,
                        "offset": offset,
                        "sortBy": {"column": "name", "order": "asc"},
                    },
                    timeout=(10, 45),
                )
                response.raise_for_status()
                entries = response.json()
            except Exception as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                suffix = f" (HTTP {status})" if status else ""
                raise RuntimeError(f"Could not list Supabase bucket {SUPABASE_BUCKET}{suffix}") from exc
            if not isinstance(entries, list):
                raise RuntimeError("Supabase Storage list API returned an unexpected response.")
            for entry in entries:
                if not isinstance(entry, dict):
                    raise RuntimeError("Supabase Storage list API returned a malformed object entry.")
                name = _safe_supabase_key(entry.get("name"))
                key = f"{prefix}/{name}" if prefix else name
                key = _safe_supabase_key(key)
                is_folder = entry.get("id") is None and entry.get("metadata") is None
                if is_folder:
                    pending_prefixes.append(key.rstrip("/") + "/")
                else:
                    object_keys.add(key)
            if len(entries) < page_size:
                break
            offset += page_size

    count = 0
    for key in sorted(object_keys):
        relative = f"uploads/supabase/{key}"
        destination = target.joinpath(*PurePosixPath(key).parts)
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            response = requests.get(
                f"{base}/object/{quote(SUPABASE_BUCKET, safe='')}/{quote(key, safe='/')}",
                headers={
                    "apikey": SUPABASE_SERVICE_KEY,
                    "Authorization": f"Bearer {SUPABASE_SERVICE_KEY}",
                },
                stream=True,
                timeout=(10, 120),
            )
            response.raise_for_status()
            digest = hashlib.sha256()
            size = 0
            with destination.open("xb") as output:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    output.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                output.flush()
                os.fsync(output.fileno())
            response.close()
        except Exception as exc:
            try:
                destination.unlink()
            except FileNotFoundError:
                pass
            status = getattr(getattr(exc, "response", None), "status_code", None)
            suffix = f" (HTTP {status})" if status else ""
            raise RuntimeError(f"Could not download Supabase object {key!r}{suffix}") from exc
        try:
            os.chmod(destination, 0o600)
        except OSError:
            pass
        artifacts.append({
            "kind": "supabase_object",
            "name": key,
            "relative_path": relative,
            "sha256": digest.hexdigest(),
            "size": size,
            "present": True,
        })
        count += 1
    return count


def _assert_service_stopped(service_name: str) -> None:
    systemctl = shutil.which("systemctl")
    if not systemctl:
        print("WARNING: systemctl not available; relying on --service-stopped operator attestation.")
        return
    try:
        result = subprocess.run(
            [systemctl, "is-active", "--quiet", service_name],
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Could not verify service state for {service_name}: {exc}") from exc
    if result.returncode == 0:
        raise RuntimeError(
            f"{service_name} is active. Stop it before making a consistent full backup."
        )
    print(
        f"WARNING: systemctl did not report {service_name} as active; "
        "operator attestation --service-stopped is still required."
    )


def create_backup(destination: Path, service_name: str = "memeland.service") -> Path:
    destination = ensure_external_destination(destination)
    missing = [str(path) for path in DATABASES.values() if not path.is_file()]
    if missing:
        raise FileNotFoundError("Required database(s) missing: " + ", ".join(missing))
    for path in DATABASES.values():
        if path.is_symlink():
            raise ValueError(f"Database path must not be a symlink: {path}")
    _assert_service_stopped(service_name)

    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(destination, 0o700)
    except OSError:
        pass
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    final_dir = destination / f"memeland-{stamp}"
    temp_dir = Path(tempfile.mkdtemp(prefix=".memeland-backup-", dir=destination))
    artifacts: list[dict] = []
    manifest = {
        "format_version": 3,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "consistency": "offline; operator attested service stopped and systemd checked when available",
        "method": "sqlite3.Connection.backup + verified file copies",
        "files": [],
        "artifacts": artifacts,
    }

    try:
        for logical_name, source_path in DATABASES.items():
            target_name = f"{logical_name}.sqlite3"
            target_path = temp_dir / target_name
            source_uri = source_path.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(source_uri, uri=True, timeout=30)) as source:
                with closing(sqlite3.connect(str(target_path), timeout=30)) as target:
                    source.backup(target, pages=256, sleep=0.1)
                    target.commit()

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
                "size": target_path.stat().st_size,
                **health,
            })

        state_relative = "state/bot_state.pkl"
        if PERSISTENCE_FILE.exists() or PERSISTENCE_FILE.is_symlink():
            artifacts.append(_copy_regular_file(
                PERSISTENCE_FILE, temp_dir / state_relative, "state_file", state_relative
            ))
        else:
            artifacts.append({
                "kind": "state_file",
                "name": PERSISTENCE_FILE.name,
                "relative_path": state_relative,
                "present": False,
            })

        upload_root = temp_dir / "uploads"
        for label, source_dir in UPLOAD_DIRECTORIES.items():
            _copy_upload_tree(
                source_dir,
                upload_root / label,
                label,
                artifacts,
            )
        supabase_count = _copy_supabase_bucket(upload_root / "supabase", artifacts)
        manifest["supabase_bucket"] = SUPABASE_BUCKET if SUPABASE_URL and SUPABASE_SERVICE_KEY else None
        manifest["supabase_objects"] = supabase_count

        manifest_path = temp_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + chr(10),
            encoding="utf-8",
        )
        try:
            os.chmod(manifest_path, 0o600)
            for directory in (temp_dir, temp_dir / "state", temp_dir / "uploads",
                              temp_dir / "uploads" / "current", temp_dir / "uploads" / "legacy"):
                if directory.exists():
                    os.chmod(directory, 0o700)
        except OSError:
            pass

        verify_backup(temp_dir)
        if final_dir.exists():
            raise FileExistsError(f"Backup destination already exists: {final_dir}")
        temp_dir.rename(final_dir)
        return final_dir
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise



def restore_to_staging(backup_dir: Path, destination: Path) -> Path:
    """Extract a verified backup into a brand-new isolated directory; never touch live paths."""
    backup_input = Path(backup_dir).expanduser()
    if backup_input.is_symlink():
        raise ValueError("Backup directory must not be a symlink")
    backup_root = backup_input.resolve()
    verification = verify_backup(backup_root)

    destination_input = Path(destination).expanduser()
    if destination_input.is_symlink() or destination_input.exists():
        raise FileExistsError(f"Restore destination must not already exist: {destination_input}")
    target = ensure_external_destination(destination_input)
    if _is_within(target, backup_root) or _is_within(backup_root, target):
        raise ValueError("Restore destination and source backup must be separate, non-overlapping paths")

    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.restore-", dir=target.parent))
    manifest = json.loads((backup_root / "manifest.json").read_text(encoding="utf-8"))
    try:
        db_root = staging / "db"
        db_root.mkdir(mode=0o700)
        restored_databases = []
        for item in manifest["files"]:
            name = item["name"]
            source = _safe_manifest_path(backup_root, name)
            restored = db_root / name
            shutil.copy2(source, restored)
            try:
                os.chmod(restored, 0o600)
            except OSError:
                pass
            digest = sha256_file(restored)
            if digest != item.get("sha256"):
                raise ValueError(f"Restored database checksum mismatch: {name}")
            restored_databases.append({
                "name": name,
                "sha256": digest,
                **integrity(restored),
            })

        restored_artifacts = []
        for item in manifest.get("artifacts", []):
            relative = item["relative_path"]
            kind = item.get("kind")
            destination_path = _safe_manifest_path(staging, relative)

            if kind == "upload_directory":
                destination_path.mkdir(parents=True, exist_ok=True, mode=0o700)
                continue
            if item.get("present") is False:
                restored_artifacts.append({
                    "kind": kind, "relative_path": relative, "present": False,
                })
                continue

            source = _safe_manifest_path(backup_root, relative)
            destination_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copy2(source, destination_path)
            try:
                os.chmod(destination_path, 0o600)
            except OSError:
                pass
            digest = sha256_file(destination_path)
            size = destination_path.stat().st_size
            if digest != item.get("sha256") or size != item.get("size"):
                raise ValueError(f"Restored artifact checksum/size mismatch: {relative}")
            restored_artifacts.append({
                "kind": kind,
                "relative_path": relative,
                "sha256": digest,
                "size": size,
                "present": True,
            })

        shutil.copy2(backup_root / "manifest.json", staging / "manifest.json")
        report = {
            "restore_mode": "isolated-staging-only",
            "operational_paths_modified": False,
            "source_backup": str(backup_root),
            "format_version": manifest.get("format_version"),
            "restored_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "verified_databases": restored_databases,
            "restored_artifacts": restored_artifacts,
            "verification": {
                "verified_databases": len(verification["verified_databases"]),
                "verified_artifacts": len(verification["verified_artifacts"]),
            },
            "next_step": "Configure a separate test environment to point only to this staging directory before boot rehearsal.",
        }
        report_path = staging / "RESTORE_REPORT.json"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + chr(10),
            encoding="utf-8",
        )
        try:
            os.chmod(report_path, 0o600)
            for current, dirs, _files in os.walk(staging):
                try:
                    os.chmod(current, 0o700)
                except OSError:
                    pass
                for directory in dirs:
                    try:
                        os.chmod(Path(current) / directory, 0o700)
                    except OSError:
                        pass
        except OSError:
            pass

        if target.exists() or target.is_symlink():
            raise FileExistsError(f"Restore destination appeared during extraction: {target}")
        staging.rename(target)
        return target
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def publish_backup(backup_dir: Path, remote: str) -> str:
    """Publish a verified archive to an rclone crypt remote, then verify by download."""
    backup_input = Path(backup_dir).expanduser()
    if backup_input.is_symlink():
        raise ValueError("Backup directory must not be a symlink")
    backup_root = backup_input.resolve()
    verify_backup(backup_root)

    rclone = shutil.which("rclone")
    if not rclone:
        raise RuntimeError("rclone executable not found; install/configure rclone before publishing")

    # The crypt remote encrypts backup objects, but its config file also contains
    # storage credentials and crypt keys. Require rclone's own config encryption.
    config_password_available = bool(
        os.environ.get("RCLONE_CONFIG_PASS")
        or os.environ.get("RCLONE_PASSWORD_COMMAND")
    )
    if not config_password_available:
        raise ValueError(
            "Encrypted rclone.conf is required; provide RCLONE_CONFIG_PASS "
            "or RCLONE_PASSWORD_COMMAND from a protected secret source"
        )
    rclone_env = os.environ.copy()
    try:
        config_check = subprocess.run(
            [rclone, "config", "encryption", "check"],
            text=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env=rclone_env,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Could not verify rclone config-file encryption") from exc
    if config_check.returncode != 0:
        raise ValueError(
            "rclone config file is not encrypted or its encryption password could not be verified"
        )

    remote_value = str(remote or "").strip()
    if not remote_value or any(char in remote_value for char in ("\n", "\r", "\x00")):
        raise ValueError("Remote must use the safe rclone remote:path form")
    if ":" not in remote_value:
        raise ValueError("Remote must include a named rclone remote and a non-empty path")
    remote_name, remote_path = remote_value.split(":", 1)
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", remote_name):
        raise ValueError("Invalid rclone remote name")
    remote_path = remote_path.strip("/")
    parts = remote_path.split("/")
    if not remote_path or any(part in ("", ".", "..") for part in parts):
        raise ValueError("Remote path must be a non-empty relative path without dot segments")
    if backup_root.name in ("", ".", ".."):
        raise ValueError("Backup directory has an invalid name")

    try:
        config_result = subprocess.run(
            [rclone, "config", "show", remote_name],
            text=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env=rclone_env,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Could not inspect rclone remote configuration") from exc
    if config_result.returncode != 0:
        raise RuntimeError("Could not read the configured rclone remote")
    config = configparser.RawConfigParser()
    try:
        config.read_string(config_result.stdout)
    except configparser.Error as exc:
        raise ValueError("rclone remote configuration could not be parsed") from exc
    if not config.has_section(remote_name):
        raise ValueError("The requested rclone remote is not configured")
    remote_config = config[remote_name]
    if remote_config.get("type", "").strip().lower() != "crypt":
        raise ValueError("Offsite backup publication requires an rclone crypt remote")
    if remote_config.get("filename_encryption", "standard").strip().lower() == "off":
        raise ValueError("rclone crypt filename encryption must not be disabled")
    try:
        directory_encryption = remote_config.getboolean(
            "directory_name_encryption", fallback=True
        )
    except ValueError as exc:
        raise ValueError("Invalid rclone crypt directory-name encryption setting") from exc
    if not directory_encryption:
        raise ValueError("rclone crypt directory-name encryption must be enabled")
    if not remote_config.get("password", "").strip():
        raise ValueError("rclone crypt remote has no configured encryption password")

    remote_target = f"{remote_name}:{remote_path}/{backup_root.name}"
    copy_command = [
        rclone, "copy", "--immutable", "--checksum",
        "--transfers", "4", "--checkers", "8", "--log-level", "ERROR",
        str(backup_root), remote_target,
    ]
    try:
        copied = subprocess.run(
            copy_command,
            text=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env=rclone_env,
            timeout=6 * 60 * 60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("rclone copy did not complete") from exc
    if copied.returncode != 0:
        raise RuntimeError(f"rclone copy failed with exit code {copied.returncode}")

    check_command = [rclone, "check", "--download", str(backup_root), remote_target]
    try:
        checked = subprocess.run(
            check_command,
            text=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env=rclone_env,
            timeout=6 * 60 * 60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("rclone remote content verification did not complete") from exc
    if checked.returncode != 0:
        raise RuntimeError(f"rclone remote content verification failed with exit code {checked.returncode}")
    return remote_target

def main() -> int:
    parser = argparse.ArgumentParser(
        description="MEMELAND full offline backup and non-destructive restore verification"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    backup_parser = sub.add_parser("backup", help="create a full backup while the service is stopped")
    backup_parser.add_argument("--destination", required=True, help="backup root outside source and upload trees")
    backup_parser.add_argument(
        "--service-stopped",
        action="store_true",
        required=True,
        help="operator attestation: memeland.service is stopped",
    )
    backup_parser.add_argument(
        "--service-name", default="memeland.service",
        help="systemd unit to check when systemctl is available",
    )
    verify_parser = sub.add_parser("verify", help="verify hashes and simulate restore in a temporary directory")
    verify_parser.add_argument("--backup-dir", required=True)
    restore_parser = sub.add_parser(
        "restore", help="extract a verified backup into a new isolated staging directory (never overwrites live files)"
    )
    restore_parser.add_argument("--backup-dir", required=True)
    restore_parser.add_argument("--destination", required=True, help="new, empty directory outside the source tree")
    publish_parser = sub.add_parser(
        "publish", help="publish a verified archive to an encrypted rclone crypt remote"
    )
    publish_parser.add_argument("--backup-dir", required=True)
    publish_parser.add_argument("--remote", required=True, help="rclone crypt remote:path")
    args = parser.parse_args()
    try:
        if args.command == "backup":
            path = create_backup(Path(args.destination), service_name=args.service_name)
            result = verify_backup(path)
            print(f"Full backup created and restore-tested: {path}")
            print(f"Verified databases: {len(result['verified_databases'])}")
            print(f"Verified artifacts: {len(result['verified_artifacts'])}")
        elif args.command == "verify":
            result = verify_backup(Path(args.backup_dir))
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif args.command == "restore":
            path = restore_to_staging(Path(args.backup_dir), Path(args.destination))
            print(f"Isolated restore staging created: {path}")
            print(f"Report: {path / 'RESTORE_REPORT.json'}")
        else:
            remote_target = publish_backup(Path(args.backup_dir), args.remote)
            print(f"Encrypted offsite backup copied and content-verified: {remote_target}")
        return 0
    except Exception as exc:
        print(f"Backup error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
