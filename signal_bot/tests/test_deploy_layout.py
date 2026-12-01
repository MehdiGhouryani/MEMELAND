#!/usr/bin/env python3
"""Static contracts for the deployment helper and systemd unit; never touches a host."""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "deploy" / "scripts" / "activate_release.sh"
UNIT = REPO_ROOT / "deploy" / "systemd" / "memeland.service"
RUNBOOK = REPO_ROOT / "deploy" / "README.md"

def main() -> int:
    script = SCRIPT.read_text(encoding="utf-8")
    unit = UNIT.read_text(encoding="utf-8")
    runbook = RUNBOOK.read_text(encoding="utf-8")
    checks: list[tuple[str, bool]] = [
        ("release activator is fail-fast Bash", "set -Eeuo pipefail" in script),
        ("release activator has no escaped Bash expansions", r"\${" not in script),
        ("release root matches systemd working directory", 'ROOT="/opt/memeland"' in script and "WorkingDirectory=/opt/memeland/current/signal_bot" in unit),
        ("release current symlink path matches unit", 'CURRENT_LINK="$ROOT/current"' in script and "/opt/memeland/current/.venv/bin/python" in unit),
        ("service unit uses external environment file", "EnvironmentFile=/etc/memeland/memeland.env" in unit and 'ENV_FILE="/etc/memeland/memeland.env"' in script),
        ("service unit and activator agree on service identity", "User=memeland" in unit and 'SERVICE_USER="memeland"' in script and 'SERVICE="memeland.service"' in script),
        ("both legacy upload locations are migrated", '"$OLD_RELEASE/signal_bot/uploads"' in script and '"$OLD_RELEASE/memeland_site/static/uploads"' in script),
        ("migration runs as service user", 'runuser -u "$SERVICE_USER"' in script),
        ("backup command requires offline attestation", "--service-stopped --service-name \"$SERVICE\"" in script),
        ("backup happens before release pointer swap", script.index("backup --destination") < script.index('mv -Tf "$NEXT_LINK" "$CURRENT_LINK"')),
        ("health check happens after successful service start",
         script.index('if systemctl start "$SERVICE"; then') < script.index("for ((attempt=1; attempt<=HEALTH_RETRIES; attempt++))") < script.index("/healthz")),
        ("code rollback pointer is retained", 'ln -s "$OLD_RELEASE" "$ROLLBACK_LINK"' in script),
        ("runbook distinguishes first install and release activation", "اولین نصب" in runbook and "فعال‌سازی Release بعدی" in runbook),
        ("runbook documents that persistent data is not auto-restored", "Restore عملیاتی خودکار نیست" in runbook),
    ]
    failed = []
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
        if not ok:
            failed.append(name)
    print(f"Deployment layout tests: {len(checks) - len(failed)}/{len(checks)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
