#!/usr/bin/env python3
"""پیش‌نمایش/انتقال غیرمخرب آپلودهای محلی از static/uploads به UPLOAD_STORAGE_DIR."""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image

APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parent
sys.path.insert(0, str(APP_ROOT))
from signal_bot.config import settings  # noqa: E402

DEFAULT_SOURCE = REPO_ROOT / "memeland_site" / "static" / "uploads"
DEFAULT_DESTINATION = Path(settings.UPLOAD_STORAGE_DIR)
MAX_PIXELS = 25_000_000
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\.(?:jpg|jpeg|png|webp)$", re.IGNORECASE)


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def valid_image(path: Path) -> tuple[bool, str]:
    try:
        with Image.open(path) as image:
            if image.width * image.height > MAX_PIXELS:
                return False, "image exceeds pixel limit"
            if image.format not in {"JPEG", "PNG", "WEBP"}:
                return False, f"unsupported image format: {image.format}"
            image.verify()
        return True, "valid image"
    except Exception as exc:
        return False, type(exc).__name__


def migrate(source_dir: Path, destination_dir: Path, apply: bool) -> int:
    source_dir = source_dir.expanduser().resolve()
    destination_dir = destination_dir.expanduser().resolve()
    static_root = (REPO_ROOT / "memeland_site" / "static").resolve()
    try:
        destination_dir.relative_to(static_root)
    except ValueError:
        pass
    else:
        raise ValueError("Upload destination must be outside memeland_site/static")

    if not source_dir.is_dir():
        print(f"Legacy upload directory not found; nothing to migrate: {source_dir}")
        return 0

    copied = existing = invalid = conflicts = scanned = 0
    if apply:
        destination_dir.mkdir(parents=True, exist_ok=True, mode=0o750)

    for source in sorted(source_dir.iterdir()):
        if source.name.startswith(".") or source.is_dir():
            continue
        scanned += 1
        if source.is_symlink() or not source.is_file() or not SAFE_NAME.fullmatch(source.name):
            invalid += 1
            print(f"SKIP unsafe/non-regular file: {source.name}")
            continue

        valid, detail = valid_image(source)
        if not valid:
            invalid += 1
            print(f"SKIP invalid image: {source.name} ({detail})")
            continue

        target = destination_dir / source.name
        source_hash = digest(source)
        if target.exists():
            if target.is_file() and digest(target) == source_hash:
                existing += 1
                print(f"ALREADY PRESENT: {source.name}")
            else:
                conflicts += 1
                print(f"CONFLICT (not overwritten): {source.name}")
            continue

        if not apply:
            print(f"WOULD COPY: {source.name}")
            continue

        fd, temp_name = tempfile.mkstemp(prefix=".migrate-", dir=destination_dir)
        try:
            with os.fdopen(fd, "wb") as output, source.open("rb") as input_file:
                shutil.copyfileobj(input_file, output)
                output.flush()
                os.fsync(output.fileno())
            temp_path = Path(temp_name)
            if digest(temp_path) != source_hash:
                raise IOError(f"Checksum mismatch while copying {source.name}")
            try:
                os.link(temp_path, target)
                copied += 1
                print(f"COPIED: {source.name}")
            except FileExistsError:
                if target.is_file() and digest(target) == source_hash:
                    existing += 1
                else:
                    conflicts += 1
                    print(f"CONFLICT (not overwritten): {source.name}")
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    print(
        f"Scanned: {scanned} | copied: {copied} | already present: {existing} | "
        f"invalid: {invalid} | conflicts: {conflicts}"
    )
    if not apply:
        print("Preview only. Add --apply to copy validated files; source files are never deleted.")
    return 1 if invalid or conflicts else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate legacy local uploads without deleting originals")
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--destination", default=str(DEFAULT_DESTINATION))
    parser.add_argument("--apply", action="store_true", help="perform the copy; default is preview only")
    args = parser.parse_args()
    try:
        return migrate(Path(args.source), Path(args.destination), args.apply)
    except Exception as exc:
        print(f"Migration error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
