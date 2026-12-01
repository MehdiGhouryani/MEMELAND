#!/usr/bin/env python3
"""آزمون مستقل قواعد تنظیمات Production با subprocess و بدون دسترسی به داده‌های واقعی."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

SIGNAL_BOT_ROOT = Path(__file__).resolve().parents[1]
CODE = "from signal_bot.config import settings; settings.validate()"


def run_case(name: str, overrides: dict[str, str], should_pass: bool) -> bool:
    env = os.environ.copy()
    for key in ("DB_FILE", "SITE_DB_FILE", "NOTIFY_DB_FILE", "PERSISTENCE_FILE", "UPLOAD_STORAGE_DIR"):
        env.pop(key, None)
    env.update({
        "BOT_TOKEN": "123456:LOCAL-SECURITY-TEST-TOKEN",
        "MEMELAND_ENV": "production",
        "ADMIN_IDS": "123456789",
        "SITE_URL": "https://memeland.example",
        "TRUSTED_PROXY_IPS": "127.0.0.1,::1",
        "WEBAPP_AUTH_MAX_AGE_SECONDS": "3600",
        "IPN_WEBHOOK_HOST": "127.0.0.1",
        **overrides,
    })
    with tempfile.TemporaryDirectory(prefix="memeland-settings-cwd-") as cwd:
        persistent_root = Path(cwd) / "persistent"
        env.setdefault("DB_FILE", str(persistent_root / "signals.db"))
        env.setdefault("SITE_DB_FILE", str(persistent_root / "site.db"))
        env.setdefault("NOTIFY_DB_FILE", str(persistent_root / "notify.db"))
        env.setdefault("PERSISTENCE_FILE", str(persistent_root / "bot_state.pkl"))
        env.setdefault("UPLOAD_STORAGE_DIR", str(Path(cwd) / "uploads"))
        result = subprocess.run(
            [sys.executable, "-c", CODE],
            cwd=cwd,
            env={**env, "PYTHONPATH": str(SIGNAL_BOT_ROOT)},
            text=True,
            capture_output=True,
            timeout=15,
        )
    passed = (result.returncode == 0) == should_pass
    print(("PASS" if passed else "FAIL") + f" {name}")
    if not passed:
        print(f"  exit={result.returncode}")
        if result.stdout:
            print("  stdout:", result.stdout[-1200:])
        if result.stderr:
            print("  stderr:", result.stderr[-1200:])
    return passed


def main() -> int:
    cases = [
        ("production accepts valid HTTPS, loopback bind and external storage", {}, True),
        ("production accepts explicit loopback IPN bind",
         {"IPN_WEBHOOK_HOST": "127.0.0.1"}, True),
        ("production rejects wildcard IPv4 bind",
         {"IPN_WEBHOOK_HOST": "0.0.0.0"}, False),
        ("production rejects wildcard IPv6 bind",
         {"IPN_WEBHOOK_HOST": "::"}, False),
        ("production rejects empty IPN bind",
         {"IPN_WEBHOOK_HOST": ""}, False),
        ("production rejects database path inside release",
         {"DB_FILE": str(SIGNAL_BOT_ROOT.parent / "signal_bot" / "unsafe.db")}, False),
        ("production rejects relative database path",
         {"DB_FILE": "relative-data/signals.db"}, False),
        ("production rejects relative upload directory",
         {"UPLOAD_STORAGE_DIR": "relative-uploads"}, False),
        ("production rejects upload path inside release",
         {"UPLOAD_STORAGE_DIR": str(SIGNAL_BOT_ROOT.parent / "signal_bot" / "uploads")}, False),
        ("production rejects database nested inside upload directory",
         {"DB_FILE": str(Path(tempfile.gettempdir()) / "memeland-test-uploads" / "signals.db"),
          "UPLOAD_STORAGE_DIR": str(Path(tempfile.gettempdir()) / "memeland-test-uploads")}, False),
        ("production rejects duplicate database paths",
         {"SITE_DB_FILE": str(Path(tempfile.gettempdir()) / "memeland-test-duplicate.db"),
          "DB_FILE": str(Path(tempfile.gettempdir()) / "memeland-test-duplicate.db")}, False),
        ("production rejects missing ADMIN_IDS", {"ADMIN_IDS": ""}, False),
        ("production rejects malformed ADMIN_IDS", {"ADMIN_IDS": "123456789,not-a-number"}, False),
        ("production rejects HTTP SITE_URL", {"SITE_URL": "http://memeland.example"}, False),
        ("production rejects malformed trusted proxy", {"TRUSTED_PROXY_IPS": "not-an-ip"}, False),
        ("production rejects too-short initData max age", {"WEBAPP_AUTH_MAX_AGE_SECONDS": "10"}, False),
        ("development tolerates missing admin with warning",
         {"MEMELAND_ENV": "development", "ADMIN_IDS": ""}, True),
    ]
    results = [run_case(*case) for case in cases]
    print(f"Security config tests: {sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
