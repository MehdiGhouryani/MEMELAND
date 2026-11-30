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
    env.update({
        "BOT_TOKEN": "123456:LOCAL-SECURITY-TEST-TOKEN",
        "MEMELAND_ENV": "production",
        "ADMIN_IDS": "123456789",
        "SITE_URL": "https://memeland.example",
        "TRUSTED_PROXY_IPS": "127.0.0.1,::1",
        "WEBAPP_AUTH_MAX_AGE_SECONDS": "3600",
        **overrides,
    })
    with tempfile.TemporaryDirectory(prefix="memeland-settings-cwd-") as cwd:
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
        ("production accepts valid HTTPS and required admin", {}, True),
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
