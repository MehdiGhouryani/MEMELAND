#!/usr/bin/env bash
# پیش‌بررسی امن سورس MEMELAND؛ بدون Deploy، تغییر دیتابیس یا Restart سرویس.
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SIGNAL_BOT_DIR="$ROOT_DIR/signal_bot"

usage() {
  echo "استفاده: $0 [--syntax-only|--integration]" >&2
}

MODE="${1:---syntax-only}"
if [[ $# -gt 1 ]]; then usage; exit 2; fi
case "$MODE" in
  --syntax-only) ;;
  --integration) ;;
  *) usage; exit 2 ;;
esac

fail() { echo "❌ $*" >&2; exit 1; }

[[ -f "$SIGNAL_BOT_DIR/main.py" ]] || fail "signal_bot/main.py پیدا نشد"
command -v python3 >/dev/null 2>&1 || fail "python3 نصب نیست"

echo "🔎 بررسی Syntax پایتون..."
python3 - "$ROOT_DIR" <<'PY'
import ast
import sys
from pathlib import Path

root = Path(sys.argv[1])
excluded = {".venv", "venv", "__pycache__", "node_modules", ".git"}
files = []
for path in (root / "signal_bot").rglob("*.py"):
    if any(part in excluded for part in path.parts):
        continue
    files.append(path)

errors = []
for path in sorted(files):
    try:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeError, SyntaxError) as exc:
        errors.append((path, exc))

if errors:
    for path, exc in errors:
        print(f"❌ {path.relative_to(root)}: {exc}")
    raise SystemExit(1)

print(f"✅ Syntax پایتون: {len(files)} فایل")
PY

bash -n "$ROOT_DIR/APPLY.sh"
echo "✅ اسکریپت قدیمی APPLY از نظر Syntax معتبر است"

if [[ -f "$ROOT_DIR/deploy/scripts/activate_release.sh" ]]; then
  bash -n "$ROOT_DIR/deploy/scripts/activate_release.sh"
  echo "✅ اسکریپت فعال‌سازی Release از نظر Syntax معتبر است"
fi

if [[ "$MODE" == "--integration" ]]; then
  echo "🧪 اجرای تست یکپارچه روی دیتابیس موقت..."
  (
    cd "$SIGNAL_BOT_DIR"
    python3 tests/test_integration.py
    python3 tests/test_storage_backup.py
    python3 tests/test_security_config.py
    python3 tests/test_vip_lifecycle.py
    python3 tests/test_healthz.py
  )
fi

echo
echo "✅ Preflight با موفقیت تمام شد."
echo "ℹ️ هیچ فایلی Deploy نشد؛ هیچ دیتابیسی تغییر نکرد و سرویسی Restart نشد."
