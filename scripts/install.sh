#!/bin/zsh
# Install SSHush 1.0.3 with pipx from a wheel, sdist, or this source tree.
# Usage:
#   ./scripts/install.sh                         # install from the repo root
#   ./scripts/install.sh /path/to/sshush-1.0.3-py3-none-any.whl
set -e -o pipefail
PY=${PYTHON:-python3.13}
PIPX=$(command -v pipx || true)
[ -n "$PIPX" ] || PIPX=/opt/homebrew/bin/pipx
[ -x "$PIPX" ] || { echo "pipx not found: brew install pipx"; exit 1; }
command -v "$PY" >/dev/null || { echo "$PY not found: brew install python@3.13"; exit 1; }
SRC=${1:-.}
echo "Installing SSHush from $SRC with $PY"
"$PIPX" install --force --python "$PY" "$SRC"
BIN=$("$PIPX" environment --value PIPX_BIN_DIR)
echo "sshush $($BIN/sshush --version)"
echo "interpreter: $(head -1 "$(command -v sshush)")"
echo "Open it with: sshush tui   (nothing contacts the network at startup)"
