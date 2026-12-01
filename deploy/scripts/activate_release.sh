#!/usr/bin/env bash
# Activate one immutable MEMELAND release. Run as root on the production host only.
set -Eeuo pipefail

# Fixed paths: keep in sync with deploy/systemd/memeland.service and deploy/README.md.
ROOT="/opt/memeland"
SERVICE="memeland.service"
ENV_FILE="/etc/memeland/memeland.env"
BACKUP_ROOT="/var/backups/memeland"
SERVICE_USER="memeland"
HEALTH_HOST="127.0.0.1"
HEALTH_RETRIES=30

usage() {
  echo "Usage: $0 /opt/memeland/releases/<release-id> --confirm" >&2
}

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

[[ $# -eq 2 && "$2" == "--confirm" ]] || { usage; exit 2; }
[[ "${EUID}" -eq 0 ]] || fail "Run as root."
command -v systemctl >/dev/null 2>&1 || fail "systemctl is required."
command -v realpath >/dev/null 2>&1 || fail "realpath is required."
command -v curl >/dev/null 2>&1 || fail "curl is required."
command -v runuser >/dev/null 2>&1 || fail "runuser is required to preserve service-user upload ownership."
[[ -f "$ENV_FILE" ]] || fail "Environment file not found: $ENV_FILE"
getent passwd "$SERVICE_USER" >/dev/null || fail "Service user not found: $SERVICE_USER"

ROOT="$(realpath -m "$ROOT")"
RELEASES_ROOT="$(realpath -m "$ROOT/releases")"
NEW_RELEASE="$(realpath "$1")"
CURRENT_LINK="$ROOT/current"
[[ "$NEW_RELEASE" == "$RELEASES_ROOT/"* ]] || fail "Release must be inside $RELEASES_ROOT."
[[ -d "$NEW_RELEASE" ]] || fail "Release directory not found."
[[ -f "$NEW_RELEASE/signal_bot/main.py" ]] || fail "signal_bot/main.py is missing."
[[ -f "$NEW_RELEASE/signal_bot/requirements.txt" ]] || fail "requirements.txt is missing."
[[ -f "$NEW_RELEASE/memeland_site/index.html" ]] || fail "memeland_site/index.html is missing."
[[ -f "$NEW_RELEASE/deploy/systemd/memeland.service" ]] || fail "systemd unit template is missing."

[[ -L "$CURRENT_LINK" ]] || fail "$CURRENT_LINK must already be a symlink; use the documented first-install procedure."
OLD_RELEASE="$(readlink -f "$CURRENT_LINK")"
[[ -d "$OLD_RELEASE" ]] || fail "Current release target is missing."
[[ "$OLD_RELEASE" == "$RELEASES_ROOT/"* ]] || fail "Current release points outside releases directory."
[[ "$OLD_RELEASE" != "$NEW_RELEASE" ]] || fail "Requested release is already active."
[[ -x "$OLD_RELEASE/.venv/bin/python" ]] || fail "Current release has no usable virtual environment."

if ! systemctl is-active --quiet "$SERVICE"; then
  fail "$SERVICE must be active before an automated release activation."
fi

# Build and validate the new release before interrupting the current service.
if [[ -e "$NEW_RELEASE/.venv" ]]; then
  fail "A fresh release must not contain .venv; remove the build artifact and retry."
fi
python3 -m venv "$NEW_RELEASE/.venv"
"$NEW_RELEASE/.venv/bin/python" -m pip install --disable-pip-version-check --upgrade pip
"$NEW_RELEASE/.venv/bin/python" -m pip install --disable-pip-version-check -r "$NEW_RELEASE/signal_bot/requirements.txt"

export MEMELAND_ENV_FILE="$ENV_FILE"
export MEMELAND_LOG_DIR="/var/log/memeland"
export PYTHONDONTWRITEBYTECODE=1
PYTHONPATH="$NEW_RELEASE/signal_bot" "$NEW_RELEASE/.venv/bin/python" -c \
  "from signal_bot.config import settings; settings.validate()"

readarray -t APP_SETTINGS < <(
  PYTHONPATH="$NEW_RELEASE/signal_bot" "$NEW_RELEASE/.venv/bin/python" - <<'PY'
from signal_bot.config import settings
print(settings.IPN_WEBHOOK_HOST)
print(settings.IPN_WEBHOOK_PORT)
print(settings.DB_FILE)
print(settings.SITE_DB_FILE)
print(settings.NOTIFY_DB_FILE)
print(settings.PERSISTENCE_FILE)
print(settings.UPLOAD_STORAGE_DIR)
PY
)
[[ "${#APP_SETTINGS[@]}" -eq 7 ]] || fail "Could not read validated runtime settings."
[[ "${APP_SETTINGS[0]}" == "$HEALTH_HOST" ]] || fail "This release helper requires IPN_WEBHOOK_HOST=127.0.0.1."
PORT="${APP_SETTINGS[1]}"
[[ "$PORT" =~ ^[0-9]+$ ]] || fail "Invalid IPN_WEBHOOK_PORT."

# Ensure state parents exist and can be written by the service account.
for state_file in "${APP_SETTINGS[@]:2:4}"; do
  state_dir="$(dirname "$state_file")"
  install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_USER" "$state_dir"
done
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_USER" "${APP_SETTINGS[6]}"
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_USER" /var/log/memeland
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_USER" "$BACKUP_ROOT"
chown -R "$SERVICE_USER:$SERVICE_USER" /var/log/memeland

# Stop, migrate both historical local upload locations without deleting source files.
systemctl stop "$SERVICE"
for legacy_source in \
    "$OLD_RELEASE/signal_bot/uploads" \
    "$OLD_RELEASE/memeland_site/static/uploads"; do
  if ! runuser -u "$SERVICE_USER" -- env \
      MEMELAND_ENV_FILE="$ENV_FILE" \
      "$NEW_RELEASE/.venv/bin/python" \
      "$NEW_RELEASE/signal_bot/tools/migrate_upload_storage.py" \
        --source "$legacy_source" \
        --destination "${APP_SETTINGS[6]}" --apply; then
    echo "Legacy upload migration failed for $legacy_source; keeping the old release active." >&2
    systemctl start "$SERVICE" || echo "CRITICAL: could not restart old service." >&2
    exit 1
  fi
done

if ! runuser -u "$SERVICE_USER" -- env \
     MEMELAND_ENV_FILE="$ENV_FILE" \
     MEMELAND_LEGACY_UPLOAD_DIR="$OLD_RELEASE/memeland_site/static/uploads" \
     MEMELAND_LOG_DIR="/var/log/memeland" \
     "$NEW_RELEASE/.venv/bin/python" "$NEW_RELEASE/signal_bot/tools/backup_sqlite.py" \
       backup --destination "$BACKUP_ROOT" --service-stopped --service-name "$SERVICE"; then
  echo "Backup failed; keeping the old release active." >&2
  systemctl start "$SERVICE" || echo "CRITICAL: could not restart old service." >&2
  exit 1
fi

# Atomic symlink replacement: readers see either the old or the new release.
NEXT_LINK="$ROOT/.current.next.$BASHPID"
cleanup() { rm -f "$NEXT_LINK"; }
trap cleanup EXIT
if ! ln -s "$NEW_RELEASE" "$NEXT_LINK"; then
  systemctl start "$SERVICE" || echo "CRITICAL: could not restart old service." >&2
  fail "Could not create the new release symlink; old release remains selected."
fi
if ! mv -Tf "$NEXT_LINK" "$CURRENT_LINK"; then
  rm -f "$NEXT_LINK"
  systemctl start "$SERVICE" || echo "CRITICAL: could not restart old service." >&2
  fail "Atomic symlink replacement failed; old release remains selected."
fi
trap - EXIT

if systemctl start "$SERVICE"; then
  for ((attempt=1; attempt<=HEALTH_RETRIES; attempt++)); do
    if curl --fail --silent --show-error --max-time 3 \
        "http://$HEALTH_HOST:$PORT/healthz" >/dev/null; then
      echo "Release activated successfully: $NEW_RELEASE"
      echo "Previous release retained for manual rollback: $OLD_RELEASE"
      exit 0
    fi
    sleep 1
  done
fi

echo "New release failed health check; rolling code pointer back." >&2
systemctl stop "$SERVICE" || true
ROLLBACK_LINK="$ROOT/.current.rollback.$BASHPID"
if ! ln -s "$OLD_RELEASE" "$ROLLBACK_LINK"; then
  echo "CRITICAL: could not create rollback symlink; attempting to restart the currently selected release." >&2
  systemctl start "$SERVICE" || echo "CRITICAL: currently selected release could not be restarted." >&2
  exit 1
fi
if ! mv -Tf "$ROLLBACK_LINK" "$CURRENT_LINK"; then
  rm -f "$ROLLBACK_LINK"
  echo "CRITICAL: could not atomically restore the old release pointer; attempting to restart the currently selected release." >&2
  systemctl start "$SERVICE" || echo "CRITICAL: currently selected release could not be restarted." >&2
  exit 1
fi
if systemctl start "$SERVICE"; then
  echo "Old code release restored: $OLD_RELEASE" >&2
  echo "Persistent data was NOT restored automatically. Inspect DB/schema compatibility and backup before any data restore." >&2
else
  echo "CRITICAL: automatic code rollback completed, but old service did not start." >&2
fi
exit 1
