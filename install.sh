#!/bin/sh
# Installs ccm and walks through its setup:
#   curl -fsSL https://raw.githubusercontent.com/Jekins/claude-code-accounts/main/install.sh | sh
set -eu

url="${CCM_URL:-https://raw.githubusercontent.com/Jekins/claude-code-accounts/main/ccm}"
bin="${CCM_BIN_DIR:-$HOME/.local/bin}"

if [ -t 1 ] && [ "${TERM:-}" != dumb ] && [ -z "${NO_COLOR+x}" ]; then
  ok=$(printf '\033[32m') err=$(printf '\033[31m') dim=$(printf '\033[2m')
  accent=$(printf '\033[38;5;173m') reset=$(printf '\033[0m')
else
  ok='' err='' dim='' accent='' reset=''
fi

fail() {
  printf '\n  %s✗%s %s\n    %s%s%s\n\n' "$err" "$reset" "$1" "$dim" "$2" "$reset" >&2
  exit 1
}

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1; then
  fail "Python 3.8 or newer is needed." "On a Mac, install it with: xcode-select --install"
fi
if [ -z "${CCM_CLAUDE_BIN:-}" ] && ! command -v claude >/dev/null 2>&1; then
  fail "Install Claude Code first." "How to install it: https://code.claude.com/docs/en/setup"
fi

printf '\n  %s↓%s %sDownloading ccm…%s' "$accent" "$reset" "$dim" "$reset"
mkdir -p "$bin"
if ! curl -fsSL "$url" -o "$bin/.ccm.download"; then
  rm -f "$bin/.ccm.download"
  fail "Could not download ccm." "Check your internet connection and run the command again."
fi
chmod 755 "$bin/.ccm.download"
mv "$bin/.ccm.download" "$bin/ccm"
if [ -t 1 ]; then
  printf '\r\033[2K  %s✓%s ccm downloaded\n' "$ok" "$reset"
else
  printf '\n'
fi

# Piped into sh, this script reads itself from stdin; the setup questions need the keyboard.
if (exec </dev/tty) 2>/dev/null; then
  exec python3 "$bin/ccm" setup "$@" </dev/tty
fi
exec python3 "$bin/ccm" setup "$@"
