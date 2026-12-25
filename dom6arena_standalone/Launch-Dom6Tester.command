#!/bin/zsh
set -eu
cd -- "${0:A:h}"
backend=${DOM6_DESKTOP_PYTHON:-$(command -v python3 || true)}
if [[ -x /opt/homebrew/bin/python3 ]] && ! "$backend" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
  backend=/opt/homebrew/bin/python3
fi
if [[ -z "$backend" ]] || ! "$backend" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  print -u2 'Dom6Tester 需要 Python 3.10 或更新版本。'
  exit 1
fi
export DOM6_DESKTOP_PYTHON="$backend"
if [[ ${TERM_PROGRAM:-} != Apple_Terminal || ! -t 0 || ! -t 1 ]]; then
  exec "$backend" -B -X utf8 -m dom6arena "$@"
fi

# Finder's .command invocation exits its login shell after this script.
# A script run from a user's existing shell must leave that shell alone.
shell_pid=$PPID
device=$(/usr/bin/tty)
"$backend" -B -X utf8 -m dom6arena "$@"
# Bind to this window while the script still owns the TTY. A finished
# terminal device number can later be assigned to a different window.
helper=dom6arena/platforms/close_terminal.js
window_id=$(/usr/bin/osascript -l JavaScript "$helper" "$device" 2>/dev/null) || exit 0
[[ "$window_id" == <-> ]] || exit 0
(
  trap '' HUP
  for attempt in {1..20}; do
    /bin/sleep 0.15
    if ! kill -0 "$shell_pid" 2>/dev/null; then
      exec /usr/bin/osascript -l JavaScript "$helper" "$device" "$window_id"
    fi
  done
) </dev/null >/dev/null 2>&1 &!
