#!/bin/zsh
# Install SSHush 1.1.11 with pipx from a wheel, sdist, or this source tree.
# Usage:
#   ./scripts/install.sh                         # install from the repo root
#   ./scripts/install.sh /path/to/sshush-1.1.11-py3-none-any.whl
# 1.1.4: an existing sshush pipx venv is moved aside first, not uninstalled; if the new install fails it is put back
# (ROLLBACK), so a failed install never leaves you without sshush.
set -e -o pipefail
PY=${PYTHON:-python3.13}
PIPX=$(command -v pipx || true)
[[ -n $PIPX ]] || PIPX=/opt/homebrew/bin/pipx
[[ -x $PIPX ]] || { echo "pipx not found: brew install pipx"; exit 1; }
command -v "$PY" >/dev/null || { echo "$PY not found: brew install python@3.13"; exit 1; }
SRC=${1:-.}
# 1.1.1: ops-core and huddy-theme come from the wheels next to SSHush (the release zip's dist/), never from PyPI.
DIR=${SRC:A:h}; [[ -d $SRC ]] && DIR=${SRC:A}/dist
PRE=()
for spec in "ops-core ops_core-0.1.1" "huddy-theme huddy_theme-0.2.0"; do
  name=${spec%% *}; whl=$DIR/${spec##* }-py3-none-any.whl
  [[ -f $whl ]] && PRE+=(--preinstall "$name @ file://$whl")
done
BIN=$("$PIPX" environment --value PIPX_BIN_DIR)
VENVS=$("$PIPX" environment --value PIPX_LOCAL_VENVS)
BK=${VENVS%/}/../sshush-before-1.1.11; BK=${BK:a}
if [[ -d $BK && -d $VENVS/sshush ]]; then /bin/rm -rf "$BK"; fi
if [[ -d $BK ]]; then /bin/mv "$BK" "$VENVS/sshush"; /bin/ln -sfn "$VENVS/sshush/bin/sshush" "$BIN/sshush"; fi
if [[ -x $VENVS/sshush/bin/sshush ]]; then
  echo "moving sshush $("$VENVS/sshush/bin/sshush" --version 2>/dev/null || echo unknown) aside (pipx only; your state directory is kept)"
  /bin/mv "$VENVS/sshush" "$BK"
  [[ -L $BIN/sshush ]] && /bin/rm -f "$BIN/sshush"
fi
rollback() {
  echo "ROLLBACK: the install did not finish; removing it"
  "$PIPX" uninstall sshush >/dev/null 2>&1 || true
  /bin/rm -rf "$VENVS/sshush"
  if [[ -d $BK ]]; then
    /bin/mv "$BK" "$VENVS/sshush"; /bin/ln -sfn "$VENVS/sshush/bin/sshush" "$BIN/sshush"
    echo "ROLLBACK: sshush $("$BIN/sshush" --version 2>/dev/null || echo unknown) is back in place"
  fi
  exit 1
}
echo "Installing SSHush from $SRC with $PY"
if "$PIPX" install --python "$PY" "${PRE[@]}" "$SRC" && "$BIN/sshush" --version >/dev/null 2>&1; then :; else rollback; fi
/bin/rm -rf "$BK"
echo "sshush $($BIN/sshush --version)"
echo "interpreter: $(head -1 "$BIN/sshush")"
echo "Open it with: sshush tui   (nothing contacts the network at startup)"
