( set -e -o pipefail
  cd ~
  stop() { print -r -- "STOP: $*"; exit 1; }
  print -r -- "== SSHush 1.1.9 · pre-check, $(TZ=America/New_York /bin/date '+%Y-%m-%d %H:%M ET')"
  TB=$( { /sbin/ifconfig bridge0 2>/dev/null || true; } | /usr/bin/awk '/status:/ {print $2}')
  if [[ $TB == active ]]; then print -r -- "docked: yes (Thunderbolt Bridge active)"; else print -r -- "docked: no (Thunderbolt Bridge ${TB:-absent}; fine for this step)"; fi
  OLLAMA=${OPS_OLLAMA_URL:-http://127.0.0.1:11434}
  if /usr/bin/curl -fsS -m 2 "$OLLAMA/api/version" >/dev/null 2>&1; then print -r -- "Ollama: answering (not used by SSHush)"; else print -r -- "Ollama: not answering (not used by SSHush; fine for this step)"; fi
  if SWAPLINE=${OPS_TEST_SWAPUSAGE:-$(/usr/sbin/sysctl -n vm.swapusage)}; then :; else SWAPLINE=; fi
  if [[ -n $SWAPLINE ]]; then print -r -- "swap: $SWAPLINE (info only; this install or update does not stop on swap)"; else print -r -- "swap: could not read (sysctl vm.swapusage failed; info only, this install or update does not stop on swap)"; fi
  here=${OPS_TEST_HOST:-${(L)$(/usr/sbin/scutil --get LocalHostName 2>/dev/null || /bin/hostname -s)}}
  case $here in
    airhub*) MAC=AirHub ;;
    alphapro*) MAC=AlphaPro ;;
    airclient*) MAC=AirClient ;;
    *) print -r -- "STOP: this block is for AirHub, AlphaPro or AirClient, and this Mac is '$here'. Nothing changed."; exit 2 ;;
  esac
  print -r -- "this Mac: $MAC"
  V=1.1.9
  ZIP=sshush-s4-$V
  NAME=sshush-$V
  WHEEL=sshush-$V-py3-none-any.whl
  WHEEL_SHA=52a7b16301fa726527e66049436a8f9bbafff1a39aa96f133039d87652ddb991
  OPS_CORE=ops_core-0.1.1-py3-none-any.whl
  OPS_CORE_SHA=1a21b2e516378fd34afa989372cded387f6199f325c18bd806f52ca302b82bb3
  HUDDY=huddy_theme-0.2.0-py3-none-any.whl
  HUDDY_SHA=f100c91f34898ae66b10705e28df248bc0efa20e4bcc6ce5de8fb37d787c53f2
  BMH=david@botmachine
  BMH=$BMH.local
  SRC=$BMH:/Users/Shared/GrokProjects/ops-centre/releases
  TMPB=${TMPDIR:-/tmp}; TMPB=${TMPB%/}
  WORK=$TMPB/ops-s29-sshush-$V
  /bin/mkdir -p "$WORK"
  print -r -- "working folder: $WORK"
  print -r -- "== copy and check"
  cd "$WORK"
  /bin/rm -f "$ZIP.zip" "$ZIP.zip.sha256"
  if /usr/bin/scp -q "$SRC/$ZIP.zip" "$SRC/$ZIP.zip.sha256" . && [[ -s $ZIP.zip && -s $ZIP.zip.sha256 ]]; then :; else
    print -r -- "STOP: $ZIP.zip (or its .sha256) is not available from BotMachine."
    print -r -- "Hint: check that BotMachine is awake and reachable as botmachine.local, and that ops-centre/releases/$ZIP.zip exists there. Nothing was installed."
    exit 1
  fi
  /usr/bin/shasum -a 256 -c "$ZIP.zip.sha256"
  /bin/rm -rf "$NAME"
  /usr/bin/unzip -q -o "$ZIP.zip"
  D=$WORK/$NAME/dist
  print -r -- "$WHEEL_SHA  $NAME/dist/$WHEEL" | /usr/bin/shasum -a 256 -c -
  print -r -- "$OPS_CORE_SHA  $NAME/dist/$OPS_CORE" | /usr/bin/shasum -a 256 -c -
  print -r -- "$HUDDY_SHA  $NAME/dist/$HUDDY" | /usr/bin/shasum -a 256 -c -
  WH=$WORK/$NAME/wheelhouse
  MAN=$WH/WHEELHOUSE.sha256
  if [[ -s $MAN ]]; then :; else stop "the zip has no wheelhouse manifest. Nothing was installed."; fi
  N=$(/usr/bin/awk 'NF && $1 ~ /^[0-9a-f]{64}$/ {n++} END {print n+0}' "$MAN")
  if [[ $N -gt 0 ]]; then :; else stop "the wheelhouse manifest is empty. Nothing was installed."; fi
  if (cd "$WH" && /usr/bin/shasum -a 256 -c WHEELHOUSE.sha256); then :; else stop "a wheelhouse wheel is missing or does not match its sha256. Nothing was installed."; fi
  print -r -- "offline: all $N wheels in the zip"
  print -r -- "== install (replaces the pipx app; your state and settings are kept)"
  PIPX=$(command -v pipx || true)
  [[ -n $PIPX ]] || PIPX=/opt/homebrew/bin/pipx
  [[ -x $PIPX ]] || stop "pipx not found (brew install pipx). Nothing was installed."
  command -v python3.13 >/dev/null || stop "python3.13 not found (brew install python@3.13). Nothing was installed."
  BIN=$("$PIPX" environment --value PIPX_BIN_DIR)
  VENVS=$("$PIPX" environment --value PIPX_LOCAL_VENVS)
  BK=${VENVS%/}/../sshush-before-$V
  BK=${BK:a}
  if [[ -d $BK ]]; then
    if [[ -d $VENVS/sshush ]]; then /bin/rm -rf "$BK"; else
      print -r -- "found the previous sshush from an interrupted run; putting it back first"
      /bin/mv "$BK" "$VENVS/sshush"
      /bin/ln -sfn "$VENVS/sshush/bin/sshush" "$BIN/sshush"
    fi
  fi
  PREV=none
  if [[ -x $VENVS/sshush/bin/sshush ]]; then
    PREV=$("$VENVS/sshush/bin/sshush" --version 2>/dev/null || print -r -- unknown)
    print -r -- "moving sshush $PREV aside (pipx venv only; your state directory is kept)"
    /bin/mv "$VENVS/sshush" "$BK"
    if [[ -L $BIN/sshush ]]; then /bin/rm -f "$BIN/sshush"; fi
  fi
  rollback() {
    print -r -- "ROLLBACK: the $V install did not finish; removing it"
    "$PIPX" uninstall sshush >/dev/null 2>&1 || true
    /bin/rm -rf "$VENVS/sshush"
    if [[ -d $BK ]]; then
      /bin/mv "$BK" "$VENVS/sshush"
      /bin/ln -sfn "$VENVS/sshush/bin/sshush" "$BIN/sshush"
      print -r -- "ROLLBACK: sshush $("$BIN/sshush" --version 2>/dev/null || print -r -- unknown) is back in place"
    else
      print -r -- "ROLLBACK: there was no earlier sshush to put back"
    fi
    stop "the $V install failed and was rolled back (see the pipx messages above)."
  }
  if "$PIPX" install --python python3.13 --pip-args "--no-index --find-links $WH" --preinstall "ops-core @ file://$D/$OPS_CORE" --preinstall "huddy-theme @ file://$D/$HUDDY" "$D/$WHEEL" \
    && "$PIPX" runpip sshush install -q --no-index --find-links "$WH" --no-deps --force-reinstall ops-core==0.1.1 huddy-theme==0.2.0 \
    && [[ $("$BIN/sshush" --version 2>/dev/null) == $V ]]; then :; else rollback; fi
  /bin/rm -rf "$BK"
  print -r -- "before: $PREV"
  print -r -- "sshush $("$BIN/sshush" --version)"
  "$VENVS/sshush/bin/python" -c 'from importlib.metadata import PackageNotFoundError, version
print("ops-core " + version("ops-core") + " · huddy-theme " + version("huddy-theme"))
found = []
for name in ("ops-agent", "ops-collector", "ops-tui"):
    try:
        version(name)
        found.append(name)
    except PackageNotFoundError:
        pass
print("other Ops Centre packages: " + (", ".join(found) if found else "none (SSHush is standalone)"))'
  THEME=$("$VENVS/sshush/bin/python" -c 'from sshush.paths import default_root
from sshush.settings import Settings
from sshush.themes import get
s = Settings(default_root(False) / "settings.json")
if not s.exists():
    print("HUDdy (the default)")
elif s.load()["theme_migrated_101"]:
    print(get(s.load()["theme"]).name + " (your saved choice)")
else:
    print("HUDdy (switched once from 1.0.0; press T or use the Themes menu to change)")')
  print -r -- "theme after first launch: $THEME"
  print -r -- "Open it with: sshush tui   (nothing contacts the network at startup)"
  print -r -- "Optional Ops Centre: sshush health --json · sshush keys --json · sshush mesh ops-keys (see PASTE-BLOCKS.md)"
)
