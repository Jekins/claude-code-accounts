#!/bin/sh
# Installs ccm and walks through its setup:
#   curl -fsSL https://raw.githubusercontent.com/Jekins/claude-code-accounts/main/install.sh | sh
set -eu

url="${CCM_URL:-https://raw.githubusercontent.com/Jekins/claude-code-accounts/main/ccm}"
bin="${CCM_BIN_DIR:-$HOME/.local/bin}"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1; then
  echo "Нужен Python 3.8 или новее. На Mac установите его командой: xcode-select --install" >&2
  exit 1
fi
if [ -z "${CCM_CLAUDE_BIN:-}" ] && ! command -v claude >/dev/null 2>&1; then
  echo "Сначала установите Claude Code: https://code.claude.com/docs/en/setup" >&2
  exit 1
fi

mkdir -p "$bin"
curl -fsSL "$url" -o "$bin/.ccm.download"
chmod 755 "$bin/.ccm.download"
mv "$bin/.ccm.download" "$bin/ccm"

# Piped into sh, this script reads itself from stdin; the setup questions need the keyboard.
if (exec </dev/tty) 2>/dev/null; then
  exec python3 "$bin/ccm" setup "$@" </dev/tty
fi
exec python3 "$bin/ccm" setup "$@"
