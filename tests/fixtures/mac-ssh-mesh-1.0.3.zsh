#!/bin/zsh
# =============================================================================
#  mac-ssh-mesh.zsh  -  passwordless SSH among your Macs
#
#  Run this from any one of your Macs. It turns on Remote Login if needed,
#  shares every machine's public key with every other machine, and writes a
#  clearly marked block in ~/.ssh/config and ~/.ssh/authorized_keys so you
#  can SSH as yourself without a password. Re-running is safe: the marked
#  blocks are replaced, not appended, so renames and removals never pile up.
#
#  Host-R is receive-only by default: only authorized_keys is updated
#  there (for you and botuser). sshd, BotBridge and Tailscale are never
#  touched, and botuser's bot@box key is never removed.
#
#  Quick start (from any work Mac, in zsh):
#      zsh ~/Downloads/mac-ssh-mesh.zsh --hosts host-c,host-a,host-b,host-r
#
#  Run with --help for every option, or --dry-run to see the plan first.
# =============================================================================
set -u
setopt pipefail
# A bare "local x" on a name that already exists in the scope prints x=value
# in zsh; typeset_silent stops that (v1.0 leaked rc=1 / msg=... lines).
setopt typeset_silent

SCRIPT_VERSION="1.0.3"

# ----------------------------- defaults --------------------------------------
DEF_USER="you"
DEF_BOT_USER="botuser"
DEF_RECEIVE_ONLY="host-r"
BEGIN_MARK="# >>> mac-ssh-mesh >>>"
END_MARK="# <<< mac-ssh-mesh <<<"
# Example bot-box ssh-ed25519 public key; the installer never removes this authorized_keys entry.
BOX_KEY_BLOB="AAAAC3NzaC1lZDI1NTE5AAAAIII6nojWHkPZnSjDh6A6vicdOKS9y9nyF8A9GzaSx+qZ"
BOX_KEY_COMMENT="bot@box"
KEY_REGEX='(^|[ ,])(ssh-(ed25519|rsa|dss)|ecdsa-sha2-nistp[0-9]+|sk-ssh-ed25519@openssh.com|sk-ecdsa-sha2-nistp256@openssh.com) AAAA'
SSH_ACL_GROUP="com.apple.access_ssh"
CONNECT_TIMEOUT=8
PHASES=(preflight local-access bootstrap collect distribute persist verify)

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SCRIPT_PATH="$SCRIPT_DIR/$(basename "$0")"

# ----------------------------- help ------------------------------------------
usage() {
  cat <<EOF
mac-ssh-mesh.zsh v$SCRIPT_VERSION - passwordless SSH among your Macs

USAGE
  zsh mac-ssh-mesh.zsh [options]
  zsh mac-ssh-mesh.zsh --add NAME | --remove NAME | --rename OLD=NEW
  zsh mac-ssh-mesh.zsh help | -h | --help

DESCRIPTION
  Sets up and maintains key-only SSH between the Macs you name, so you can
  connect as $DEF_USER without a password. Run it from any one of those Macs.
  Unless you pass --yes, it explains each phase (what it checks, what it
  changes, how to undo it, the risks) and asks before it changes anything.
  Re-running is safe: it rewrites its own marked blocks in ~/.ssh/config and
  ~/.ssh/authorized_keys and leaves everything else alone.

  ${DEF_RECEIVE_ONLY:u} is receive-only by default if it is in the list: the
  script only updates authorized_keys there (yours and ${DEF_BOT_USER}'s) and
  never writes ~/.ssh/config, never touches sshd, BotBridge or Tailscale, and
  never removes the ${BOX_KEY_COMMENT} key. Hostnames are always
  name.local (host-c.local, host-a.local, host-b.local, host-r.local).

  Every full Mac connects to ${DEF_RECEIVE_ONLY}.local (and '${DEF_RECEIVE_ONLY}') as
  $DEF_USER. A hand-written Host block for ${DEF_RECEIVE_ONLY} in ~/.ssh/config is
  shown and removed only if you agree (typed yes, or --yes), after a backup.
  ${DEF_BOT_USER} keeps every Mac's key: ssh ${DEF_BOT_USER}@${DEF_RECEIVE_ONLY}.local

MESH
  --hosts NAMES            Comma-separated computer names (no domain). Saved
                           in ~/.config/mac-ssh-mesh/hosts and reused later.
                           Names are stored lowercase; SSH uses name.local
                           (default: the saved list, or you are asked)
  --receive-only NAMES     Comma-separated receive-only members. They accept
                           SSH but are never given a config to connect out.
                           Use --receive-only none to override the default.
                           (default: $DEF_RECEIVE_ONLY, if it is in the list)
  --add NAME               Add a Mac to the saved list, then update everyone
  --remove NAME            Remove a Mac from the list and from every member's
                           marked blocks (typed yes, unless --force)
  --rename OLD=NEW         Rename a member on every Mac; drop stale
                           known_hosts entries for the old name (typed yes)
  --set-local-name NEW     Also change this Mac's ComputerName, LocalHostName
                           and HostName with scutil (sudo; typed yes)

IDENTITY
  --user NAME              Account used for SSH between work Macs  (default: $DEF_USER)
  --bot-user NAME          Extra account on receive-only Macs whose
                           authorized_keys is also updated         (default: $DEF_BOT_USER)
  --key FILE               Private key this Mac should use to connect out
                           (default: ~/.ssh/User-<ComputerName>-id_ed25519,
                           else the only ~/.ssh/*id_ed25519 file, else you
                           are offered a new key with that name)

BEHAVIOR
  --yes, -y                Don't ask before each phase; take the defaults
  --force                  Also skip the typed 'yes' for destructive actions
                           (removing a Mac, renaming, changing this Mac's
                           name). Use with care.
  --dry-run                Print the full plan (every phase, every change on
                           every Mac) and change nothing
  --verify-only            Test the mesh, change nothing
  --repair                 Fix Macs this Mac can no longer log into by key:
                           one password login each restores an empty
                           ~/.ssh/authorized_keys from its newest non-empty
                           .bak.<timestamp> and re-adds this Mac's key, then
                           tests the mesh. (A normal run does this too.)
  help, -h, --help         This help

EXAMPLES
  First run, from any work Mac:
    zsh ~/Downloads/mac-ssh-mesh.zsh --hosts host-c,host-a,host-b,host-r

  See the plan first:
    zsh ~/Downloads/mac-ssh-mesh.zsh --dry-run --hosts host-c,host-a,host-b,host-r

  Later, using the saved list:
    zsh ~/Downloads/mac-ssh-mesh.zsh

  Add a Mac:
    zsh ~/Downloads/mac-ssh-mesh.zsh --add studio

  Remove a Mac:
    zsh ~/Downloads/mac-ssh-mesh.zsh --remove studio

  Rename a Mac in the mesh (and, if you are on it, change its computer name):
    zsh ~/Downloads/mac-ssh-mesh.zsh --rename host-a=studio --set-local-name Studio

  Check everything:
    zsh ~/Downloads/mac-ssh-mesh.zsh --verify-only

EXIT CODES
  0 done / all checks pass (WARN allowed, every member reachable)
  1 an error, a FAIL in verification, or a member could not be reached
  2 bad command line
  3 stopped by you (q, or a cancelled confirmation)
  130 / 143 interrupted (Ctrl-C / TERM)

FILES
  ~/.config/mac-ssh-mesh/hosts         saved member list (pushed to every Mac)
  ~/.config/mac-ssh-mesh/local-key     path of this Mac's private key
  ~/.config/mac-ssh-mesh/mac-ssh-mesh.log
  ~/.config/mac-ssh-mesh/reports/      verification reports
  ~/.ssh/config                        marked block only (not on receive-only)
  ~/.ssh/authorized_keys               marked block of mesh keys
  ~/.ssh/User-<ComputerName>-id_ed25519
  ~/.ssh/admin_authorized_keys         optional seed of your public keys

  Marked blocks use:
    $BEGIN_MARK
    ...
    $END_MARK

Phases: ${PHASES[*]}
EOF
}

# ----------------------------- arguments -------------------------------------
MODE="apply"
ASSUME_YES=0
FORCE=0
DRY_RUN=0
CLI_HOSTS=""
CLI_RECEIVE=""
CLI_RECEIVE_SET=0
CLI_ADD=""
CLI_REMOVE=""
CLI_RENAME_OLD=""
CLI_RENAME_NEW=""
CLI_SET_LOCAL=""
CLI_USER=""
CLI_BOT_USER=""
CLI_KEY=""
ORIG_ARGS=("$@")

if [[ "${1:-}" == help ]]; then usage; exit 0; fi

opt_val() {
  if [[ -z "${2:-}" || "$2" == --* ]]; then
    printf 'Option %s needs a value. See --help.\n' "$1" >&2; exit 2
  fi
}

while (( $# > 0 )); do
  case "$1" in
    --hosts=*) CLI_HOSTS="${1#*=}" ;;
    --hosts) opt_val "$1" "${2:-}"; CLI_HOSTS="$2"; shift ;;
    --receive-only=*) CLI_RECEIVE="${1#*=}"; CLI_RECEIVE_SET=1 ;;
    --receive-only) opt_val "$1" "${2:-}"; CLI_RECEIVE="$2"; CLI_RECEIVE_SET=1; shift ;;
    --add=*) CLI_ADD="${1#*=}" ;;
    --add) opt_val "$1" "${2:-}"; CLI_ADD="$2"; shift ;;
    --remove=*) CLI_REMOVE="${1#*=}" ;;
    --remove) opt_val "$1" "${2:-}"; CLI_REMOVE="$2"; shift ;;
    --rename=*)
      if [[ "${1#*=}" != *=* ]]; then printf -- '--rename needs OLD=NEW. See --help.\n' >&2; exit 2; fi
      CLI_RENAME_OLD="${1#*=}"; CLI_RENAME_OLD="${CLI_RENAME_OLD%%=*}"; CLI_RENAME_NEW="${1#*=}"; CLI_RENAME_NEW="${CLI_RENAME_NEW#*=}" ;;
    --rename)
      opt_val "$1" "${2:-}"
      if [[ "$2" != *=* ]]; then printf -- '--rename needs OLD=NEW. See --help.\n' >&2; exit 2; fi
      CLI_RENAME_OLD="${2%%=*}"; CLI_RENAME_NEW="${2#*=}"; shift ;;
    --set-local-name=*) CLI_SET_LOCAL="${1#*=}" ;;
    --set-local-name) opt_val "$1" "${2:-}"; CLI_SET_LOCAL="$2"; shift ;;
    --user=*) CLI_USER="${1#*=}" ;;
    --user) opt_val "$1" "${2:-}"; CLI_USER="$2"; shift ;;
    --bot-user=*) CLI_BOT_USER="${1#*=}" ;;
    --bot-user) opt_val "$1" "${2:-}"; CLI_BOT_USER="$2"; shift ;;
    --key=*) CLI_KEY="${1#*=}" ;;
    --key) opt_val "$1" "${2:-}"; CLI_KEY="$2"; shift ;;
    --force) FORCE=1 ;;
    --dry-run) DRY_RUN=1; MODE="dryrun" ;;
    --yes|-y) ASSUME_YES=1 ;;
    --verify-only) MODE="verify" ;;
    --repair) MODE="repair" ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'Unknown option: %s (see --help)\n' "$1" >&2; exit 2 ;;
  esac
  shift
done

contains_word() { local hay=" $1 " w; shift; for w in "$@"; do [[ "$hay" == *" $w "* ]] && return 0; done; return 1; }
if contains_word "${ORIG_ARGS[*]}" --dry-run && contains_word "${ORIG_ARGS[*]}" --repair; then
  printf -- '--dry-run and --repair are separate modes; use one.\n' >&2; exit 2
fi
if contains_word "${ORIG_ARGS[*]}" --dry-run && contains_word "${ORIG_ARGS[*]}" --verify-only; then
  printf -- '--dry-run and --verify-only are separate modes; use one.\n' >&2; exit 2
fi
if [[ "$MODE" == "repair" && ( "$DRY_RUN" == 1 || -n "$CLI_ADD" || -n "$CLI_REMOVE" || -n "$CLI_RENAME_OLD" || -n "$CLI_SET_LOCAL" ) ]]; then
  printf -- '--repair runs on its own (no --dry-run, --add, --remove, --rename or --set-local-name).\n' >&2; exit 2
fi
if [[ "$MODE" == "verify" && ( -n "$CLI_ADD" || -n "$CLI_REMOVE" || -n "$CLI_RENAME_OLD" || -n "$CLI_SET_LOCAL" ) ]]; then
  printf -- '--verify-only cannot be combined with --add, --remove, --rename or --set-local-name.\n' >&2; exit 2
fi

MESH_USER="${CLI_USER:-$DEF_USER}"
BOT_USER="${CLI_BOT_USER:-$DEF_BOT_USER}"

# ----------------------------- colors ----------------------------------------
if [[ -t 1 ]]; then
  C_RED=$'\e[31m'; C_GREEN=$'\e[32m'; C_YELLOW=$'\e[33m'; C_BLUE=$'\e[34m'
  C_DIM=$'\e[2m'; C_BOLD=$'\e[1m'; C_RESET=$'\e[0m'
else
  C_RED=""; C_GREEN=""; C_YELLOW=""; C_BLUE=""; C_DIM=""; C_BOLD=""; C_RESET=""
fi

# ----------------------------- paths + logging --------------------------------
CONFIG_DIR="${MAC_SSH_MESH_HOME:-$HOME}/.config/mac-ssh-mesh"
HOSTS_FILE="$CONFIG_DIR/hosts"
LOCAL_KEY_FILE="$CONFIG_DIR/local-key"
LOG_FILE="$CONFIG_DIR/mac-ssh-mesh.log"
REPORT_DIR="$CONFIG_DIR/reports"
SSH_DIR="${MAC_SSH_MESH_HOME:-$HOME}/.ssh"

# MESH_TEST=1 lets the suite run on Linux with stubbed macOS commands.
MESH_TEST="${MESH_TEST:-0}"

has_tty() { [[ -r /dev/tty && -w /dev/tty ]] && { : < /dev/tty; } 2>/dev/null; }
interactive() { (( ! ASSUME_YES )) && has_tty; }

TMPD=""
CUR_PHASE="startup"
CUR_CMD=""
LAST_OUTPUT=""
STEP_WARNINGS=0
UNREACHABLE=0
VERIFY_FAILS=0
VERIFY_WARNS=0
VERIFY_PLANS=0

_log_line() {
  local l="$1" t esc=$'\e'
  [[ -n "${LOG_FILE:-}" ]] || return 0
  if (( DRY_RUN )); then return 0; fi
  [[ -f "$LOG_FILE" ]] || return 0
  t="$(date '+%Y-%m-%d %H:%M:%S')"
  l="${l//${esc}\[[0-9;]#m/}"
  print -r -- "$t $l" >> "$LOG_FILE"
}

section() { printf '\n%s%s=== %s ===%s\n' "$C_BOLD" "$C_BLUE" "$1" "$C_RESET"; _log_line "=== $1 ==="; }
info()    { printf '    %s\n' "$*"; _log_line "    $*"; }
ok()      { printf '  %s[ok]%s   %s\n' "$C_GREEN" "$C_RESET" "$*"; _log_line "[ok] $*"; }
skip()    { printf '  %s[skip]%s %s\n' "$C_DIM" "$C_RESET" "$*"; _log_line "[skip] $*"; }
warn()    { printf '  %s[warn]%s %s\n' "$C_YELLOW" "$C_RESET" "$*"; STEP_WARNINGS=$((STEP_WARNINGS+1)); _log_line "[warn] $*"; }
err()     { printf '  %s[fail]%s %s\n' "$C_RED" "$C_RESET" "$*"; _log_line "[fail] $*"; }

error_report() {
  printf '\n%s%s' "$C_RED" "$C_BOLD"
  printf '+------------------------------------------------------------------------------\n'
  printf '| ERROR: %s\n' "$1"
  printf '+------------------------------------------------------------------------------%s\n' "$C_RESET"
  printf '%s|%s Phase:     %s\n' "$C_RED" "$C_RESET" "$CUR_PHASE"
  [[ -n "${2:-}" ]] && printf '%s|%s Command:   %s\n' "$C_RED" "$C_RESET" "$2"
  [[ -n "${3:-}" ]] && printf '%s|%s Exit code: %s\n' "$C_RED" "$C_RESET" "$3"
  printf '%s|%s Log:       %s\n' "$C_RED" "$C_RESET" "${LOG_FILE:-"(not yet)"}"
  if [[ -n "$LAST_OUTPUT" ]]; then
    printf '%s|%s Last output:\n' "$C_RED" "$C_RESET"
    printf '%s\n' "$LAST_OUTPUT" | tail -n 12 | sed "s/^/${C_RED}|${C_RESET}     /"
  fi
  printf '%s+------------------------------------------------------------------------------%s\n' "$C_RED" "$C_RESET"
}
die() { error_report "$1" "${2:-}" "${3:-}"; exit 1; }

on_signal() {
  error_report "Interrupted by $1" "$CUR_CMD" ""
  [[ "$1" == INT ]] && exit 130
  exit 143
}

setup_runtime() {
  TMPD="$(mktemp -d "${TMPDIR:-/tmp}/mac-ssh-mesh.XXXXXX")" || exit 1
  if (( DRY_RUN )); then
    LOG_FILE="$TMPD/dry-run.log"
  else
    mkdir -p "$CONFIG_DIR" "$REPORT_DIR" 2>/dev/null || true
    touch "$LOG_FILE" 2>/dev/null || LOG_FILE="$TMPD/mac-ssh-mesh.log"
    touch "$LOG_FILE" || true
  fi
  _log_line "===== mac-ssh-mesh v$SCRIPT_VERSION  $(date '+%Y-%m-%d %H:%M:%S %Z')  mode=$MODE  args: ${ORIG_ARGS[*]:-none} ====="
}

run() {
  CUR_CMD="$*"
  printf '  %s$ %s%s\n' "$C_DIM" "$*" "$C_RESET"
  local out rc
  out="$("$@" 2>&1)"; rc=$?
  [[ -n "$out" ]] && printf '%s\n' "$out" | sed 's/^/      /'
  LAST_OUTPUT="$out"
  (( rc == 0 )) || printf '  %s-> exit %d%s\n' "$C_DIM" "$rc" "$C_RESET"
  return $rc
}

# ----------------------------- confirmations ---------------------------------
confirm_typed() {   # $1 action, $2 what happens / risk / undo
  if (( DRY_RUN )); then info "[dry-run] would ask you to type yes to $1"; return 1; fi
  if (( FORCE )); then info "--force: $1 (no typed confirmation)"; return 0; fi
  if ! has_tty; then
    warn "Not done: '$1' needs a typed 'yes' and there is no terminal. Run it in Terminal, or add --force."
    return 1
  fi
  local line ans
  printf '\n%s%s+-- CONFIRM: %s\n' "$C_RED" "$C_BOLD" "$1"
  while IFS= read -r line; do printf '|%s  %s\n' "$C_RESET$C_RED" "$line"; done <<< "$2"
  printf '+------------------------------------------------------------------------------%s\n' "$C_RESET"
  printf '  Type yes to %s (anything else cancels): ' "$1"
  read -r ans < /dev/tty || ans=""
  if [[ "$ans" == yes ]]; then return 0; fi
  warn "Cancelled: $1"
  return 1
}

ask_yes_no() {   # $1 question, $2 default y|n. --yes answers the default.
  local ans="" def="${2:-n}" hint="[y/N]"
  [[ "$def" == "y" ]] && hint="[Y/n]"
  if ! interactive; then [[ "$def" == "y" ]]; return; fi
  printf '  %s%s?%s %s ' "$C_BOLD" "$1" "$C_RESET" "$hint"
  read -r ans < /dev/tty || ans=""
  [[ -z "$ans" ]] && ans="$def"
  [[ "$ans" == [Yy]* ]]
}

print_box() {   # $1 title, $2 multi-line text
  local line
  printf '\n%s%s+==============================================================================\n' "$C_YELLOW" "$C_BOLD"
  printf '| MANUAL STEP: %s\n' "$1"
  printf '+==============================================================================%s\n' "$C_RESET"
  while IFS= read -r line; do printf '%s|%s  %s\n' "$C_YELLOW" "$C_RESET" "$line"; done <<< "$2"
  printf '%s+==============================================================================%s\n' "$C_YELLOW" "$C_RESET"
}

manual_step() {   # ID TITLE CHECK_FN TEXT
  local title=$2 checkfn=$3 text=$4 key
  if "$checkfn"; then ok "$title: done"; return 0; fi
  if (( DRY_RUN )); then info "[dry-run] would stop for manual step: $title"; return 1; fi
  print_box "$title" "$text"
  if ! has_tty; then
    warn "No one at the keyboard: skipped manual step '$title'"
    return 1
  fi
  while true; do
    printf '  %s[Enter]%s re-check   %s[s]%s skip (WARN)   %s[q]%s quit > ' \
      "$C_BOLD" "$C_RESET" "$C_BOLD" "$C_RESET" "$C_BOLD" "$C_RESET"
    read -r key < /dev/tty || key="q"
    case "$key" in
      ""|r|R)
        if "$checkfn"; then ok "$title: done"; return 0; fi
        printf '  %sNot done yet.%s Follow the steps above, then press Enter.\n' "$C_YELLOW" "$C_RESET" ;;
      s|S) warn "Skipped manual step: $title"; return 1 ;;
      q|Q)
        printf '\n  Stopped at "%s" (phase %s).\n  Fix it, then run the script again.\n' "$title" "$CUR_PHASE"
        exit 3 ;;
      *) ;;
    esac
  done
}

phase_title() {
  case "$1" in
    preflight)    print -r -- "Preflight checks" ;;
    local-access) print -r -- "Remote Login and this Mac's key" ;;
    bootstrap)    print -r -- "Reach every Mac and install this key" ;;
    collect)      print -r -- "Collect every Mac's public key" ;;
    distribute)   print -r -- "Write config and authorized_keys on every Mac" ;;
    persist)      print -r -- "Save and push the member list" ;;
    verify)       print -r -- "Verification (full mesh test)" ;;
    *)            print -r -- "$1" ;;
  esac
}
phase_readonly() { [[ "$1" == preflight || "$1" == collect || "$1" == verify ]]; }

phase_plan() {
  local c="" ch="" u="" r="none"
  case "$1" in
    preflight)
      c="this Mac's name, your account ($MESH_USER), the member list, the private key, that we are not about to rewrite Host-R's sshd or bridge"
      ch="nothing (read-only)"; u="-" ;;
    local-access)
      c="Remote Login, ~/.ssh permissions, this Mac's key, SSH allow-list ($SSH_ACL_GROUP) if it exists"
      ch="turns on Remote Login if it is off (sudo systemsetup, or a MANUAL STEP if Full Disk Access is required); chmod 700 ~/.ssh and 600 key files; may generate ~/.ssh/User-<ComputerName>-id_ed25519 if you agree; adds $MESH_USER to $SSH_ACL_GROUP if that group exists (sudo)"
      u="System Settings > General > Sharing > Remote Login; delete a key only if the script created it"
      r="none, unless you ask it to generate a new key" ;;
    bootstrap)
      c="BatchMode SSH to each member as $MESH_USER"
      ch="for any Mac that rejects the key: a one-time password login to append this Mac's public key to that account's authorized_keys (ssh-copy-id style). Receive-only Macs are included."
      u="remove the key line from authorized_keys"
      r="you will be prompted for ${MESH_USER}'s login password on each Mac that does not yet trust this key" ;;
    collect)
      c="this Mac's public key; each reachable full member's public key; optional ~/.ssh/admin_authorized_keys"
      ch="nothing is written yet (keys are only gathered)"; u="-" ;;
    distribute)
      c="existing marked blocks, hand-written Host blocks for Host-R in ~/.ssh/config (shown, then removed only if you agree, after a backup), unprotected and protected keys"
      ch="on every reachable full member: replace the marked block in ~/.ssh/config and ~/.ssh/authorized_keys (backup first). On receive-only members: authorized_keys only, for $MESH_USER and $BOT_USER; never write ~/.ssh/config; never remove a $BOX_KEY_COMMENT key. Adds $MESH_USER to $SSH_ACL_GROUP if the group exists."
      u="restore the .bak.<timestamp> next to each file, or delete the marked block"
      r="a bad key would not lock you out of a local session; password SSH is left as the Mac already had it (this script does not change sshd)" ;;
    persist)
      c="~/.config/mac-ssh-mesh/hosts"
      ch="writes the member list here and copies it to every reachable member"
      u="edit the file or run --add / --remove / --rename"; r="none" ;;
    verify)
      c="from this Mac to every member; from each reachable full member to every other member (SSH hop, BatchMode)"
      ch="writes a report under $REPORT_DIR (not in --dry-run)"; u="-" ;;
  esac
  printf '%s\n' "CHECKS:  $c" "CHANGES: $ch" "UNDO:    $u" "RISK:    $r"
}

phase_details() {
  case "$1" in
    bootstrap)
      info "Each remote is tried first with: ssh -o BatchMode=yes -o IdentitiesOnly=yes -i \$KEY $MESH_USER@name.local true"
      info "If that fails, a password login installs this Mac's public key, then BatchMode is retried."
      info "Unreachable Macs are skipped with a WARN and listed at the end (the run exits 1)." ;;
    distribute)
      info "Marked blocks are $BEGIN_MARK ... $END_MARK."
      info "Every full Mac connects to host-r.local (and 'host-r') as $MESH_USER through the marked block. A hand-written Host block for host-r is shown and removed only if you agree (typed yes, or --yes), after a backup; otherwise it is kept with a WARN."
      info "$BOT_USER on Host-R keeps every Mac's key: ssh $BOT_USER@host-r.local still works."
      info "On Host-R (or any --receive-only host) ~/.ssh/config is not created or edited." ;;
    verify)
      info "A hop test looks like: ssh -o BatchMode=yes $MESH_USER@host-a.local 'ssh -o BatchMode=yes $MESH_USER@host-b.local hostname'"
      info "Receive-only Macs are only tested as destinations, never as sources." ;;
    *) if (( DRY_RUN )); then
         info "In the real run every command is shown as it runs (lines starting with \$) and logged to $CONFIG_DIR/mac-ssh-mesh.log."
       else
         info "Every command is shown as it runs (lines starting with \$). A full log is written to $LOG_FILE."
       fi ;;
  esac
}

print_plan_box() {
  local line
  printf '%s+-- Phase %s/%d: %s%s\n' "$C_BLUE$C_BOLD" "$2" "${#PHASES[@]}" "$(phase_title "$1")" "$C_RESET"
  while IFS= read -r line; do printf '%s|%s %s\n' "$C_BLUE" "$C_RESET" "$line"; done <<< "$(phase_plan "$1" | fold -s -w 96)"
  printf '%s+------------------------------------------------------------------------------%s\n' "$C_BLUE" "$C_RESET"
}

confirm_phase() {   # 0 = run, 1 = skip, 2 = verify only
  (( ASSUME_YES )) && return 0
  (( DRY_RUN )) && return 0
  has_tty || die "No terminal to confirm phase '$1'. Run it in Terminal, or pass --yes."
  print_plan_box "$1" "$2"
  local ro=0 ans hint=""
  phase_readonly "$1" && { ro=1; hint=" (Enter = yes, this phase only reads)"; }
  while true; do
    printf '  %sProceed?%s [Y]es / [n]o skip / [v]erify only this phase / [d]etails / [q]uit%s > ' "$C_BOLD" "$C_RESET" "$hint"
    read -r ans < /dev/tty || ans="q"
    case "$ans" in
      "") if (( ro )); then return 0; fi
          info "This phase changes things, so please type y, n, v, d or q." ;;
      y|Y|yes|Yes|YES) return 0 ;;
      n|N|no|No) return 1 ;;
      v|V) return 2 ;;
      d|D) phase_details "$1" ;;
      q|Q) printf '\n  Stopped before phase %s. Run the script again when you are ready.\n' "$1"; exit 3 ;;
      *) info "Please type y, n, v, d or q." ;;
    esac
  done
}

# ----------------------------- host names ------------------------------------
typeset -a HOSTS
typeset -A RECEIVE_ONLY
typeset -A HOST_PUBKEYS   # short name -> public key line
typeset -A HOST_STATE     # short name -> ok|unreachable|authfail
typeset -A REACH_AS       # logical name -> current (old) name still in mDNS
typeset -a WARN_NOTES
typeset -a DRY_CHANGES

normalize_name() {
  local n="${(L)1}"
  n="${n#"${n%%[![:space:]]*}"}"
  n="${n%"${n##*[![:space:]]}"}"
  n="${n%.local}"
  n="${n%%.*}"
  print -r -- "$n"
}
valid_name() {
  local n="$1"
  # Use =~: a POSIX class written inside [[ == ]] would close the test early.
  [[ -n "$n" && "$n" =~ ^[[:alnum:]][[:alnum:]-]*$ && "$n" != *- && "$n" != *--* ]]
}
fqdn() { print -r -- "$(normalize_name "$1").local"; }
# Name we actually SSH to (after --rename, the Mac may still answer at the old name).
connect_host() { print -r -- "$(normalize_name "${REACH_AS[$1]:-$1}")"; }
connect_fqdn() { fqdn "$(connect_host "$1")"; }

sanitize_localhostname() {
  local n="$1"
  n="${n// /-}"; n="${n//_/-}"
  n="${n//[^[:alnum:]-]/}"
  while [[ "$n" == *--* ]]; do n="${n//--/-}"; done
  n="${n#-}"; n="${n%-}"
  print -r -- "$n"
}

# Fills the global array _SPLIT_NAMES. Returns 1 on an invalid name (and prints why).
# Must not be called in a command substitution: a function "exit" would only end the subshell.
split_names() {
  local raw="$1" item n
  _SPLIT_NAMES=()
  for item in ${(s:,:)raw}; do
    n="$(normalize_name "$item")"
    [[ -z "$n" || "$n" == "none" ]] && continue
    if ! valid_name "$n"; then
      printf 'Invalid computer name: %s\nUse letters, digits and hyphens only.\n' "$item" >&2
      return 1
    fi
    _SPLIT_NAMES+="$n"
  done
  return 0
}

host_in_list() {
  local h="$1" x
  for x in "${HOSTS[@]}"; do [[ "$x" == "$h" ]] && return 0; done
  return 1
}
is_receive_only() { [[ -n "${RECEIVE_ONLY[$1]:-}" ]]; }

add_host() {
  local n; n="$(normalize_name "$1")"
  valid_name "$n" || { printf 'Invalid computer name: %s\n' "$1" >&2; exit 2; }
  host_in_list "$n" || HOSTS+="$n"
}

remove_host_from_list() {
  local n="$1" x
  typeset -a kept
  kept=()
  for x in "${HOSTS[@]}"; do [[ "$x" == "$n" ]] || kept+="$x"; done
  HOSTS=("${kept[@]}")
  unset "RECEIVE_ONLY[$n]"
}

load_hosts_file() {
  [[ -f "$HOSTS_FILE" ]] || return 1
  local line k v
  HOSTS=()
  RECEIVE_ONLY=()
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ -z "$line" || "$line" == \#* ]] && continue
    if [[ "$line" == user[[:space:]]* ]]; then
      k="${line#user }"
      k="${k#"${k%%[![:space:]]*}"}"
      [[ -z "$CLI_USER" && -n "$k" ]] && MESH_USER="$k"
      continue
    fi
    if [[ "$line" == bot-user[[:space:]]* ]]; then
      k="${line#bot-user }"
      k="${k#"${k%%[![:space:]]*}"}"
      [[ -z "$CLI_BOT_USER" && -n "$k" ]] && BOT_USER="$k"
      continue
    fi
    if [[ "$line" == host[[:space:]]* ]]; then
      k="${line#host }"
      k="${k#"${k%%[![:space:]]*}"}"
      if [[ "$k" == *receive-only* ]]; then
        v="${k% receive-only*}"; v="$(normalize_name "$v")"
        add_host "$v"; RECEIVE_ONLY[$v]=1
      else
        add_host "$(normalize_name "$k")"
      fi
    else
      if [[ "$line" == *receive-only* ]]; then
        v="$(normalize_name "${line%% *}")"; add_host "$v"; RECEIVE_ONLY[$v]=1
      else
        add_host "$(normalize_name "$line")"
      fi
    fi
  done < "$HOSTS_FILE"
  return 0
}

hosts_file_text() {
  local h
  printf '# mac-ssh-mesh %s\n' "$SCRIPT_VERSION"
  printf '# Rewritten by mac-ssh-mesh.zsh. Use --add / --remove / --rename to edit.\n'
  printf 'user %s\n' "$MESH_USER"
  printf 'bot-user %s\n' "$BOT_USER"
  for h in "${HOSTS[@]}"; do
    if is_receive_only "$h"; then
      printf 'host %s receive-only\n' "$h"
    else
      printf 'host %s\n' "$h"
    fi
  done
}

# ----------------------------- local identity --------------------------------
LOCAL_COMPUTER=""
LOCAL_HOSTNAME=""
LOCAL_SHORT=""
KEY=""
KEY_PUB=""
LOCAL_IS_RECEIVE=0

detect_local() {
  local cn lh
  cn=""; lh=""
  if command -v scutil >/dev/null 2>&1; then
    cn="$(scutil --get ComputerName 2>/dev/null || true)"
    lh="$(scutil --get LocalHostName 2>/dev/null || true)"
  fi
  [[ -z "$lh" ]] && lh="$(hostname -s 2>/dev/null || hostname 2>/dev/null || true)"
  LOCAL_COMPUTER="${cn:-$lh}"
  LOCAL_HOSTNAME="${lh:-$cn}"
  LOCAL_SHORT="$(normalize_name "$LOCAL_HOSTNAME")"
  [[ -n "$LOCAL_SHORT" ]] || die "Could not determine this Mac's LocalHostName."
}

# ----------------------------- key helpers -----------------------------------
is_protected_line() {
  local line="$1"
  [[ "$line" == *"$BOX_KEY_BLOB"* || "$line" == *"$BOX_KEY_COMMENT"* ]]
}
is_pubkey_line() {
  local line="$1"
  [[ "$line" == ssh-ed25519[[:space:]]AAAA* || "$line" == ssh-rsa[[:space:]]AAAA* || "$line" == ecdsa-sha2-* || "$line" == sk-ssh-* || "$line" == ssh-dss[[:space:]]AAAA* ]]
}
key_blob() {
  local line="$1"
  local -a f
  f=(${=line})
  print -r -- "${f[2]:-}"
}
fingerprint_of() {
  local src="$1" out
  if [[ -f "$src" ]]; then
    out="$(ssh-keygen -lf "$src" 2>/dev/null || true)"
  else
    out="$(printf '%s\n' "$src" | ssh-keygen -lf - 2>/dev/null || true)"
  fi
  print -r -- "${out:-unknown fingerprint}"
}

looks_like_private_key() {
  local f="$1" first
  [[ -f "$f" ]] || return 1
  IFS= read -r first < "$f" || true
  [[ "$first" == "-----BEGIN "* ]]
}

ensure_pub_for_key() {
  local k="$1"
  if [[ -f "$k.pub" ]]; then
    KEY_PUB="$k.pub"
    return 0
  fi
  if [[ -f "$k" ]]; then
    ssh-keygen -y -f "$k" > "$TMPD/derived.pub" 2>/dev/null || return 1
    KEY_PUB="$TMPD/derived.pub"
    return 0
  fi
  return 1
}

find_default_key() {
  local cand
  typeset -a matches
  cand="$SSH_DIR/User-${LOCAL_COMPUTER}-id_ed25519"
  if [[ -f "$cand" ]]; then print -r -- "$cand"; return 0; fi
  cand="$SSH_DIR/User-${LOCAL_HOSTNAME}-id_ed25519"
  if [[ -f "$cand" ]]; then print -r -- "$cand"; return 0; fi
  matches=()
  setopt localoptions nullglob
  for cand in "$SSH_DIR"/*id_ed25519(N); do
    [[ -f "$cand" && "$cand" != *.pub ]] && matches+="$cand"
  done
  if (( ${#matches} == 1 )); then
    print -r -- "${matches[1]}"
    return 0
  fi
  return 1
}

proposed_key_path() {
  print -r -- "$SSH_DIR/User-${LOCAL_COMPUTER}-id_ed25519"
}

# ----------------------------- managed files ---------------------------------
backup_file() {
  local f="$1" ts dest
  [[ -f "$f" ]] || return 0
  ts="$(date +%Y%m%d%H%M%S)"
  dest="$f.bak.$ts"
  cp -p "$f" "$dest" || return 1
  info "Backup: $dest"
}

file_would_change() {
  local dest="$1" new="$2"
  if [[ ! -f "$dest" ]]; then
    [[ -n "$new" ]] && return 0
    return 1
  fi
  local old; old="$(cat "$dest")"
  [[ "$old" != "$new" && "$old"$'\n' != "$new" && "$old" != "$new"$'\n' ]]
}

write_local_file() {  # $1 dest, $2 content, $3 mode
  local dest="$1" content="$2" mode="${3:-600}"
  local dir
  dir="$(dirname "$dest")"
  mkdir -p "$dir"
  chmod 700 "$dir" 2>/dev/null || true
  if [[ "$content" != *$'\n' ]]; then content="$content"$'\n'; fi
  if ! file_would_change "$dest" "$content"; then
    skip "$dest (already up to date)"
    return 0
  fi
  if (( DRY_RUN )); then
    DRY_CHANGES+="write $dest"
    info "[dry-run] would write $dest"
    printf '%s\n' "$content" | sed 's/^/      /'
    return 0
  fi
  backup_file "$dest"
  printf '%s' "$content" > "$dest.tmp.$$" || return 1
  mv "$dest.tmp.$$" "$dest" || return 1
  chmod "$mode" "$dest"
  ok "Wrote $dest"
}

# --- Host blocks for receive-only Macs that the user wrote by hand ---------
# rx_block_split TEXT MODE  (TEXT = unmanaged config, no marked block)
#   MODE blocks: print the Host blocks whose every pattern is a receive-only
#                name (host-r or host-r.local), exactly as written
#   MODE rest:   print TEXT without those blocks
#   MODE mixed:  print Host lines that name a receive-only Mac together with
#                other hosts (left alone; the user fixes those by hand)
# Wildcards such as "Host *" are never treated as a Host-R block.
rx_block_split() {
  local text="$1" mode="$2" line in_blk=0 pats p all any h
  typeset -A rxn
  for h in "${HOSTS[@]}"; do
    is_receive_only "$h" || continue
    rxn[${(L)h}]=1; rxn[${(L)h}.local]=1
  done
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" =~ '^[[:space:]]*([Hh][Oo][Ss][Tt]|[Mm][Aa][Tt][Cc][Hh])[[:space:]]' ]]; then
      in_blk=0
      if [[ "$line" =~ '^[[:space:]]*[Hh][Oo][Ss][Tt][[:space:]]' ]]; then
        pats="${line#"${line%%[![:space:]]*}"}"
        pats="${pats#????}"
        pats="${pats%%\#*}"
        all=1; any=0
        for p in ${=pats}; do
          if [[ -n "${rxn[${(L)p}]:-}" ]]; then any=1; else all=0; fi
        done
        if (( any && all )); then
          in_blk=1
        elif (( any )) && [[ "$mode" == mixed ]]; then
          print -r -- "$line"
        fi
      fi
    fi
    if (( in_blk )); then
      [[ "$mode" == blocks ]] && print -r -- "$line"
    else
      [[ "$mode" == rest ]] && print -r -- "$line"
    fi
  done <<< "$text"
  return 0
}

confirm_rx_removal() {  # $1 where, $2 path
  if (( ASSUME_YES || FORCE )); then
    info "--yes: removing it (a backup of $2 is made first)."
    return 0
  fi
  confirm_typed "remove the Host-R Host block from $1:$2" \
    "Host-R logins become uniform: every Mac connects as $MESH_USER through the marked block. The block shown above is removed from $2 and nothing else; a backup (.bak.<timestamp>) is made first. ${BOT_USER} still works with: ssh ${BOT_USER}@host-r.local. Undo: restore the backup."
}

# Shows any hand-written Host-R Host block, asks, and sets RX_UNMANAGED
# to the unmanaged text to keep (with or without that block).
RX_UNMANAGED=""
handle_rx_blocks() {  # $1 where (this Mac / host), $2 config path, $3 unmanaged text
  local where="$1" cpath="$2" um="$3" blocks mixed
  RX_UNMANAGED="$um"
  mixed="$(rx_block_split "$um" mixed)"
  if [[ -n "$mixed" ]]; then
    warn "$where:$cpath has a Host line that names Host-R together with other hosts, so it was left alone: ${mixed//$'\n'/; }. Take host-r out of that line by hand so Host-R logins use $MESH_USER."
  fi
  blocks="$(rx_block_split "$um" blocks)"
  [[ -n "${blocks//[[:space:]]/}" ]] || return 0
  info "$where: $cpath has its own Host block for Host-R:"
  printf '%s\n' "$blocks" | sed 's/^/        | /'
  if (( DRY_RUN )); then
    DRY_CHANGES+="remove the Host-R Host block above from $where:$cpath (asks first; backup first)"
    info "[dry-run] the real run would ask you (typed yes, or --yes), back up $cpath, and remove exactly the lines marked | above. Host-R then uses the marked block (User $MESH_USER). ${BOT_USER} still works with: ssh ${BOT_USER}@host-r.local"
    RX_UNMANAGED="$(rx_block_split "$um" rest)"
    return 0
  fi
  if confirm_rx_removal "$where" "$cpath"; then
    RX_UNMANAGED="$(rx_block_split "$um" rest)"
    ok "Removing that block from $where:$cpath"
  else
    warn "Kept the Host-R Host block in $where:$cpath. Its User line still applies there to 'ssh host-r.local'; use 'ssh $MESH_USER@host-r.local' to log in as $MESH_USER."
  fi
}

um_from_text() {
  local existing="$1" line in=0
  typeset -a lines
  lines=()
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" == "$BEGIN_MARK" ]]; then in=1; continue; fi
    if [[ "$line" == "$END_MARK" ]]; then in=0; continue; fi
    (( in )) && continue
    lines+="$line"
  done <<< "$existing"
  printf '%s\n' "${lines[@]}"
}

compose_managed_file() {  # $1 unmanaged, $2 block body (no marks)
  local unmanaged="$1" body="$2"
  if [[ -n "$unmanaged" ]]; then
    # strip trailing blank lines
    while [[ "$unmanaged" == *$'\n' ]]; do
      [[ "$unmanaged" == *$'\n\n' ]] || break
      unmanaged="${unmanaged%$'\n'}"
    done
    unmanaged="${unmanaged%$'\n'}"
    if [[ -n "$unmanaged" ]]; then
      printf '%s\n\n' "$unmanaged"
    fi
  fi
  printf '%s\n' "$BEGIN_MARK"
  if [[ -n "$body" ]]; then
    printf '%s\n' "$body"
  fi
  printf '%s\n' "$END_MARK"
}

# ----------------------------- ssh wrappers ----------------------------------
ssh_base_opts() {
  print -r -- -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="${HOME}/.ssh/known_hosts" -o ConnectTimeout=$CONNECT_TIMEOUT -o LogLevel=ERROR
}

mesh_ssh() {  # host command...  (BatchMode, identity)
  local host="$1"; shift
  local dest="$MESH_USER@$(fqdn "$host")"
  local -a opts
  opts=( $(ssh_base_opts) -o BatchMode=yes -o IdentitiesOnly=yes )
  # Don't let ssh read the terminal (it would eat what you type next).
  [[ -t 0 ]] && opts=( -n "${opts[@]}" )
  [[ -n "$KEY" ]] && opts+=( -i "$KEY" )
  if ssh "${opts[@]}" "$dest" "$@"; then
    return 0
  fi
  if [[ -n "${REACH_AS[$host]:-}" && "$(connect_fqdn "$host")" != "$(fqdn "$host")" ]]; then
    dest="$MESH_USER@$(connect_fqdn "$host")"
    ssh "${opts[@]}" "$dest" "$@"
    return $?
  fi
  return 1
}

# Password-capable ssh. ssh asks for the password on /dev/tty by itself, so
# stdin is left alone (v1.0 redirected stdin from /dev/tty, which starved
# "zsh -s" of its script). PW_TTY=1 is for remote sudo, which needs a terminal.
PW_TTY=0
_ssh_pw() {
  local dest="$1"; shift
  local -a opts
  opts=( $(ssh_base_opts) -o PreferredAuthentications=publickey,password,keyboard-interactive -o IdentitiesOnly=yes -o NumberOfPasswordPrompts=2 )
  [[ -n "$KEY" ]] && opts+=( -i "$KEY" )
  if (( PW_TTY )) && has_tty; then
    ssh -t "${opts[@]}" "$dest" "$@" < /dev/tty
  else
    ssh "${opts[@]}" "$dest" "$@"
  fi
}
mesh_ssh_pw() {
  local host="$1"; shift
  if _ssh_pw "$MESH_USER@$(fqdn "$host")" "$@"; then
    return 0
  fi
  if [[ -n "${REACH_AS[$host]:-}" && "$(connect_fqdn "$host")" != "$(fqdn "$host")" ]]; then
    _ssh_pw "$MESH_USER@$(connect_fqdn "$host")" "$@"
    return $?
  fi
  return 1
}

# Choose the hostname that currently answers, preferring the new name.
pick_dest() {
  local host="$1"
  local -a opts
  opts=( $(ssh_base_opts) -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=$CONNECT_TIMEOUT )
  [[ -n "$KEY" ]] && opts+=( -i "$KEY" )
  # -n and </dev/null: this probe runs inside "printf ... | mesh_ssh_in", and
  # without them ssh forwards (and so swallows) the piped file content to the
  # remote "true". That is how 1.0.2 wrote EMPTY authorized_keys files.
  if ssh -n "${opts[@]}" "$MESH_USER@$(fqdn "$host")" true >/dev/null 2>&1 < /dev/null; then
    print -r -- "$(fqdn "$host")"
    return 0
  fi
  if [[ -n "${REACH_AS[$host]:-}" ]]; then
    if ssh -n "${opts[@]}" "$MESH_USER@$(connect_fqdn "$host")" true >/dev/null 2>&1 < /dev/null; then
      print -r -- "$(connect_fqdn "$host")"
      return 0
    fi
  fi
  print -r -- "$(fqdn "$host")"
  return 1
}

mesh_ssh_in() {
  # stdin must be sent only once, so pick the live destination first.
  local host="$1"; shift
  local dest="$MESH_USER@$(pick_dest "$host")"
  local -a opts
  opts=( $(ssh_base_opts) -o BatchMode=yes -o IdentitiesOnly=yes )
  [[ -n "$KEY" ]] && opts+=( -i "$KEY" )
  ssh "${opts[@]}" "$dest" "$@"
}

host_reachable_key() {
  local host="$1"
  mesh_ssh "$host" true >/dev/null 2>&1
}

# BatchMode ssh as the bot account (receive-only Macs), with this Mac's key.
bot_ssh() {
  local host="$1"; shift
  local -a opts
  opts=( $(ssh_base_opts) -o BatchMode=yes -o IdentitiesOnly=yes )
  [[ -t 0 ]] && opts=( -n "${opts[@]}" )
  [[ -n "$KEY" ]] && opts+=( -i "$KEY" )
  ssh "${opts[@]}" "$BOT_USER@$(connect_fqdn "$host")" "$@"
}

# Run a remote command as: 0 = $MESH_USER, 1 = $MESH_USER with "sudo -n", 2 = $BOT_USER.
rexec() {
  local host="$1" how="$2"; shift 2
  if [[ "$how" == 2 ]]; then bot_ssh "$host" "$@"; else mesh_ssh "$host" "$@"; fi
}
rexec_in() {
  local host="$1" how="$2"; shift 2
  if [[ "$how" == 2 ]]; then bot_ssh "$host" "$@"; else mesh_ssh_in "$host" "$@"; fi
}

# Why ssh failed, in plain words. Prints a reason and returns 0 when the Mac
# could not be reached at all (as opposed to refusing the key).
unreachable_reason() {
  local host="$1" msg="$2" fq; fq="$(connect_fqdn "$host")"
  case "$msg" in
    *"Could not resolve"*|*"nodename nor servname"*|*"Name or service not known"*)
      print -r -- "$fq was not found on the network. Is it awake and on the same network, and is its Local Hostname '$host' (System Settings > General > Sharing)?" ;;
    *"Connection refused"*)
      print -r -- "$fq refused SSH on port 22, so Remote Login is off there. On that Mac: System Settings > General > Sharing > Remote Login: turn it on and allow $MESH_USER (or All users), then re-run." ;;
    *"timed out"*|*"No route to host"*|*"Host is down"*|*"Network is unreachable"*)
      print -r -- "$fq did not answer (asleep, switched off, or blocked by a firewall). Wake it and re-run." ;;
    *) return 1 ;;
  esac
  return 0
}

record_state() {
  local h="$1" s="$2"
  local prev="${HOST_STATE[$h]:-}"
  HOST_STATE[$h]="$s"
  if [[ "$s" == unreachable && "$prev" != unreachable ]]; then
    UNREACHABLE=$((UNREACHABLE+1))
  fi
}

# ----------------------------- Remote Login ----------------------------------
# remote_login_state: 0 = on, 1 = off, 2 = unknown. It never uses sudo.
# "systemsetup -getremotelogin" needs admin rights (and Full Disk Access on
# recent macOS); without them it errors, which v1.0 misread as "off". So check
# launchd and port 22 first.
RL_SRC=""
remote_login_state() {
  local out
  RL_SRC=""
  if command -v launchctl >/dev/null 2>&1; then
    if launchctl print system/com.openssh.sshd >/dev/null 2>&1; then
      RL_SRC="launchd job com.openssh.sshd is loaded"; return 0
    fi
    out="$(launchctl print-disabled system 2>/dev/null || true)"
    if [[ "$out" == *'"com.openssh.sshd" => enabled'* || "$out" == *'"com.openssh.sshd" => false'* ]]; then
      RL_SRC="launchd: com.openssh.sshd enabled"; return 0
    fi
  fi
  if command -v nc >/dev/null 2>&1 && nc -z -w 2 127.0.0.1 22 >/dev/null 2>&1; then
    RL_SRC="port 22 is listening"; return 0
  fi
  if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:22 -sTCP:LISTEN >/dev/null 2>&1; then
    RL_SRC="port 22 is listening"; return 0
  fi
  out="$(systemsetup -getremotelogin 2>&1 || true)"
  if [[ "$out" == *"Remote Login: On"* ]]; then RL_SRC="systemsetup"; return 0; fi
  if [[ "$out" == *"Remote Login: Off"* ]]; then RL_SRC="systemsetup"; return 1; fi
  if [[ "$(launchctl print-disabled system 2>/dev/null || true)" == *'"com.openssh.sshd" => '(disabled|true)* ]]; then
    RL_SRC="launchd: com.openssh.sshd disabled"; return 1
  fi
  return 2
}

remote_login_on() {
  remote_login_state && return 0
  (( DRY_RUN )) && return 1
  local out
  out="$(sudo -n systemsetup -getremotelogin 2>/dev/null || true)"
  if [[ "$out" == *"Remote Login: On"* ]]; then RL_SRC="sudo systemsetup"; return 0; fi
  return 1
}

remote_login_fda_blocked() {
  (( DRY_RUN )) && return 1
  local out
  out="$(sudo systemsetup -getremotelogin 2>&1 || true)"
  [[ "$out" == *"Full Disk Access"* ]]
}

try_enable_remote_login() {
  local out
  # Never called in --dry-run; refuse anyway so a dry run can't claim success.
  (( DRY_RUN )) && return 1
  out="$(sudo systemsetup -setremotelogin on 2>&1 || true)"
  LAST_OUTPUT="$out"
  if [[ "$out" == *"Full Disk Access"* ]]; then return 1; fi
  remote_login_on
}

check_remote_login_on() { remote_login_on; }

# ----------------------------- allow-list group ------------------------------
acl_group_exists() {
  dseditgroup -o read "$SSH_ACL_GROUP" >/dev/null 2>&1
}

acl_member_local() {
  local user="$1" out
  out="$(dseditgroup -o checkmember -m "$user" "$SSH_ACL_GROUP" 2>/dev/null || true)"
  [[ "$out" == yes* ]]
}

ensure_acl_member_local() {
  local user="$1"
  acl_group_exists || return 0
  acl_member_local "$user" && return 0
  if (( DRY_RUN )); then
    DRY_CHANGES+="add $user to $SSH_ACL_GROUP on $LOCAL_SHORT"
    info "[dry-run] would run: sudo dseditgroup -o edit -a $user -t user $SSH_ACL_GROUP"
    return 0
  fi
  if ! confirm_typed "add $user to $SSH_ACL_GROUP on this Mac" \
      "The SSH allow-list exists, and $user is not in it, so SSH as $user will be refused. The undo is: sudo dseditgroup -o edit -d $user -t user $SSH_ACL_GROUP"; then
    warn "Did not add $user to $SSH_ACL_GROUP on this Mac."
    return 1
  fi
  if run sudo dseditgroup -o edit -a "$user" -t user "$SSH_ACL_GROUP"; then
    ok "Added $user to $SSH_ACL_GROUP on this Mac"
    return 0
  fi
  warn "Could not add $user to $SSH_ACL_GROUP on this Mac."
  return 1
}

ensure_acl_member_remote() {
  local host="$1" user="$2" out
  out="$(mesh_ssh "$host" "dseditgroup -o read $SSH_ACL_GROUP >/dev/null 2>&1 && dseditgroup -o checkmember -m $user $SSH_ACL_GROUP 2>/dev/null || echo NOGROUP")" || return 1
  [[ "$out" == *NOGROUP* ]] && return 0
  [[ "$out" == yes* ]] && return 0
  if (( DRY_RUN )); then
    DRY_CHANGES+="add $user to $SSH_ACL_GROUP on $host"
    info "[dry-run] would add $user to $SSH_ACL_GROUP on $host"
    return 0
  fi
  if ! confirm_typed "add $user to $SSH_ACL_GROUP on $host" \
      "The SSH allow-list exists on $host, and $user is not in it, so SSH as $user will be refused. You will be asked for $user's password for sudo on $host if needed. Undo: ssh $user@$(fqdn "$host") 'sudo dseditgroup -o edit -d $user -t user $SSH_ACL_GROUP'"; then
    warn "Did not add $user to $SSH_ACL_GROUP on $host."
    return 1
  fi
  if PW_TTY=1 mesh_ssh_pw "$host" "sudo dseditgroup -o edit -a $user -t user $SSH_ACL_GROUP"; then
    ok "Added $user to $SSH_ACL_GROUP on $host"
    return 0
  fi
  warn "Could not add $user to $SSH_ACL_GROUP on $host. Run: ssh $user@$(fqdn "$host") 'sudo dseditgroup -o edit -a $user -t user $SSH_ACL_GROUP'"
  return 1
}

# ----------------------------- key install (bootstrap) -----------------------
pubkey_line() {
  if [[ -n "$KEY_PUB" && -f "$KEY_PUB" ]]; then
    head -n 1 "$KEY_PUB"
  else
    ssh-keygen -y -f "$KEY" 2>/dev/null
  fi
}

install_key_remote() {  # host  -- password-capable
  local host="$1" pub
  pub="$(pubkey_line)"
  [[ -n "$pub" ]] || return 1
  info "Installing this Mac's key ($(fingerprint_of "$pub")) on $host as $MESH_USER."
  info "You may be asked for ${MESH_USER}'s password on $(fqdn "$host")."
  local script
  script=$(cat <<'EOS'
set -e
umask 077
mkdir -p "$HOME/.ssh"
chmod 700 "$HOME/.ssh"
ak="$HOME/.ssh/authorized_keys"
# Repair: 1.0.2 could leave an EMPTY authorized_keys. Restore the newest
# non-empty backup (names sort by time) before adding this Mac's key.
if [ ! -s "$ak" ]; then
  for f in $(ls -1 "$ak".bak.* 2>/dev/null | sort -r); do
    if [ -s "$f" ]; then cp "$f" "$ak"; echo "RESTORED $f"; break; fi
  done
fi
touch "$ak"
chmod 600 "$ak"
keyline="$MESH_PUBKEY"
blob=$(printf '%s\n' "$keyline" | awk '{print $2}')
if awk -v b="$blob" '$2==b{found=1} END{exit found?0:1}' "$ak"; then
  echo ALREADY
  exit 0
fi
printf '%s\n' "$keyline" >> "$ak"
echo INSTALLED
EOS
)
  # The script goes on the command line, not stdin: ssh reads the password from
  # the terminal, and stdin must stay free.
  local out rc=0
  out="$(mesh_ssh_pw "$host" "MESH_PUBKEY=${(qq)pub} /bin/sh -c ${(qq)script}" < /dev/null)" || rc=$?
  [[ -n "$out" ]] && info "  $host: ${out//$'\r'/}"
  return $rc
}

# ----------------------------- collect keys ----------------------------------
remote_find_pubkey_script() {
  cat <<'EOS'
setopt nullglob
cn="$(scutil --get ComputerName 2>/dev/null || true)"
lh="$(scutil --get LocalHostName 2>/dev/null || true)"
if [[ -f "$HOME/.config/mac-ssh-mesh/local-key" ]]; then
  k="$(cat "$HOME/.config/mac-ssh-mesh/local-key")"
  if [[ -f "$k.pub" ]]; then cat "$k.pub"; exit 0; fi
  if [[ -f "$k" ]]; then ssh-keygen -y -f "$k" 2>/dev/null && exit 0; fi
fi
for c in "$cn" "$lh"; do
  [[ -z "$c" ]] && continue
  f="$HOME/.ssh/User-${c}-id_ed25519.pub"
  if [[ -f "$f" ]]; then cat "$f"; exit 0; fi
  f="$HOME/.ssh/User-${c}-id_ed25519"
  if [[ -f "$f" ]]; then ssh-keygen -y -f "$f" 2>/dev/null && exit 0; fi
done
pubs=("$HOME"/.ssh/*id_ed25519.pub)
if (( ${#pubs} == 1 )); then cat "${pubs[1]}"; exit 0; fi
exit 1
EOS
}

# Prints the ComputerName of the remote Mac (read-only).
remote_computer_name() {
  local out
  out="$(mesh_ssh "$1" 'scutil --get ComputerName 2>/dev/null || scutil --get LocalHostName 2>/dev/null || hostname -s' 2>/dev/null)" || return 1
  out="${out//$'\r'/}"
  out="$(printf '%s\n' "$out" | awk 'NF{p=$0} END{print p}')"
  [[ -n "$out" ]] || return 1
  print -r -- "$out"
}

# Creates ~/.ssh/User-<ComputerName>-id_ed25519 on the remote Mac if it has
# no key, records it in ~/.config/mac-ssh-mesh/local-key there, and prints the
# public key line. It never overwrites an existing private key.
remote_genkey_script() {
  cat <<'EOS'
cn="$(scutil --get ComputerName 2>/dev/null || scutil --get LocalHostName 2>/dev/null || hostname -s)"
f="$HOME/.ssh/User-${cn}-id_ed25519"
umask 077
mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
if [[ -e "$f" ]]; then
  [[ -f "$f.pub" ]] || ssh-keygen -y -f "$f" > "$f.pub" || exit 3
else
  ssh-keygen -q -t ed25519 -N '' -C "User-${cn}" -f "$f" < /dev/null >/dev/null || exit 4
fi
chmod 600 "$f"; chmod 644 "$f.pub"
mkdir -p "$HOME/.config/mac-ssh-mesh"
printf '%s\n' "$f" > "$HOME/.config/mac-ssh-mesh/local-key"
cat "$f.pub"
EOS
}

offer_remote_key() {  # host -> sets HOST_PUBKEYS[host] on success
  local h="$1" cn line
  cn="$(remote_computer_name "$h")" || cn="<ComputerName>"
  if (( DRY_RUN )); then
    DRY_CHANGES+="create ~/.ssh/User-${cn}-id_ed25519 on $h (it has no key; you are asked first)"
    info "[dry-run] $h has no SSH key yet; the real run would offer to create ~/.ssh/User-${cn}-id_ed25519 there (ed25519, asked first)"
    return 1
  fi
  info "$h has no SSH key of its own, so it could not connect to the other Macs."
  if ! ask_yes_no "Create a new ed25519 key on $h at ~/.ssh/User-${cn}-id_ed25519" y; then
    warn "No key created on $h. It can receive SSH, but not connect out, until it has one (re-run to be asked again)."
    return 1
  fi
  line="$(mesh_ssh "$h" zsh -s < <(remote_genkey_script) 2>/dev/null || true)"
  line="$(printf '%s\n' "${line//$'\r'/}" | awk 'NF{p=$0} END{print p}')"
  if is_pubkey_line "$line"; then
    HOST_PUBKEYS[$h]="$line"
    ok "Created a key on $h: $(fingerprint_of "$line")"
    return 0
  fi
  warn "Could not create a key on $h. On $h run: ssh-keygen -t ed25519 -f ~/.ssh/User-${cn}-id_ed25519 -C User-${cn}"
  return 1
}

collect_admin_authorized_keys() {
  local f="$SSH_DIR/admin_authorized_keys" line name comment
  [[ -f "$f" ]] || return 0
  info "Reading seed keys from $f"
  while IFS= read -r line || [[ -n "$line" ]]; do
    is_pubkey_line "$line" || continue
    is_protected_line "$line" && continue
    comment="${line##* }"
    name="$(normalize_name "${comment#User-}")"
    if host_in_list "$name" && ! is_receive_only "$name" && [[ -z "${HOST_PUBKEYS[$name]:-}" ]]; then
      HOST_PUBKEYS[$name]="$line"
      ok "Seeded $name key from admin_authorized_keys ($(fingerprint_of "$line"))"
    fi
  done < "$f"
}

# ----------------------------- build file bodies -----------------------------
ak_body_for() {
  local dest="$1" h line
  for h in "${HOSTS[@]}"; do
    is_receive_only "$h" && continue
    line="${HOST_PUBKEYS[$h]:-}"
    [[ -n "$line" ]] || continue
    is_protected_line "$line" && continue
    if [[ "$line" != *" # mac-ssh-mesh:"* ]]; then
      print -r -- "$line # mac-ssh-mesh:$h"
    else
      print -r -- "$line"
    fi
  done
}

build_ak_file() {
  local existing="$1" dest_host="$2" body unmanaged line blob
  typeset -A mesh_blobs
  typeset -A seen
  local h
  body="$(ak_body_for "$dest_host")"
  for h in "${HOSTS[@]}"; do
    [[ -n "${HOST_PUBKEYS[$h]:-}" ]] && mesh_blobs[$(key_blob "${HOST_PUBKEYS[$h]}")]=1
  done
  local in=0
  typeset -a keep
  keep=()
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" == "$BEGIN_MARK" ]]; then in=1; continue; fi
    if [[ "$line" == "$END_MARK" ]]; then in=0; continue; fi
    if (( in )); then
      is_protected_line "$line" && keep+="$line"
      continue
    fi
    if is_pubkey_line "$line"; then
      blob="$(key_blob "$line")"
      if is_protected_line "$line"; then
        keep+="$line"
        continue
      fi
      [[ -n "$blob" && -n "${mesh_blobs[$blob]:-}" ]] && continue
      keep+="$line"
    else
      keep+="$line"
    fi
  done <<< "$existing"
  typeset -a uniq
  uniq=()
  for line in "${keep[@]}"; do
    if is_pubkey_line "$line"; then
      blob="$(key_blob "$line")"
      [[ -n "$blob" && -n "${seen[$blob]:-}" ]] && continue
      [[ -n "$blob" ]] && seen[$blob]=1
    fi
    uniq+="$line"
  done
  unmanaged="$(printf '%s\n' "${uniq[@]}")"
  compose_managed_file "$unmanaged" "$body"
}

ssh_config_body() {  # src extra_fqdns idfile
  local src="$1" h
  typeset -a names aliases
  names=(); aliases=()
  for h in "${HOSTS[@]}"; do
    [[ "$h" == "$src" ]] && continue
    names+="$(fqdn "$h")"
    if [[ -n "${REACH_AS[$h]:-}" && "${REACH_AS[$h]}" != "$src" ]]; then
      names+="$(fqdn "${REACH_AS[$h]}")"
    fi
    # Receive-only Macs (Host-R) also answer to the short name.
    if is_receive_only "$h"; then
      names+="$h"
      aliases+="$h"
    fi
  done
  local extra="${2:-}"
  if [[ -n "$extra" ]]; then
    for h in ${=extra}; do
      names+="$h"
    done
  fi
  (( ${#names} )) || return 0
  for h in "${aliases[@]}"; do
    printf 'Host %s\n' "$h"
    printf '    HostName %s\n' "$(fqdn "$h")"
  done
  printf 'Host %s\n' "${names[*]}"
  printf '    User %s\n' "$MESH_USER"
  printf '    IdentityFile %s\n' "$3"
  printf '    IdentitiesOnly yes\n'
}

# $1 must already have any Host-R block removed (handle_rx_blocks).
build_config_file() {
  local existing="$1" src="$2" idfile="$3" unmanaged body
  unmanaged="$(um_from_text "$existing")"
  body="$(ssh_config_body "$src" "" "$idfile")"
  compose_managed_file "$unmanaged" "$body"
}

# ----------------------------- remote file read/write ------------------------
# Prints a remote file. Returns 0 if it was read (or does not exist) and 1 if
# it could not be read, so callers never rewrite a file they could not read.
# $3: 0 = as $MESH_USER, 1 = with sudo -n, 2 = as $BOT_USER.
remote_cat() {
  local host="$1" rpath="$2" how="${3:-0}" q pre="" out rc=0
  q="$(printf '%q' "$rpath")"
  [[ "$how" == 1 ]] && pre="sudo -n "
  out="$(rexec "$host" "$how" "if ${pre}test -e $q; then ${pre}cat $q && printf '\\n__MESH_EOF__\\n'; else echo __MESH_NOFILE__; fi" 2>/dev/null)" || rc=$?
  if (( rc == 0 )) && [[ "$out" == *$'\n'__MESH_EOF__ || "$out" == __MESH_EOF__ ]]; then
    out="${out%__MESH_EOF__}"; out="${out%$'\n'}"
    print -r -- "$out"
    return 0
  fi
  if (( rc == 0 )) && [[ "$out" == __MESH_NOFILE__ ]]; then
    return 0
  fi
  return 1
}

remote_home() {
  local host="$1" user="${2:-$MESH_USER}" out
  out="$(mesh_ssh "$host" "if [[ $(printf '%q' "$user") == \"\$USER\" || $(printf '%q' "$user") == \"\$(id -un)\" ]]; then printf '%s\\n' \"\$HOME\"; else dscl . -read /Users/$(printf '%q' "$user") NFSHomeDirectory 2>/dev/null | awk '{print \$2}'; fi")" || return 1
  out="$(printf '%s\n' "$out" | awk 'NF{p=$0} END{print p}')"
  print -r -- "$out"
}

# Writes a remote file atomically: content goes to a temp file next to it, the
# byte count is checked, mode 600 is set, the parent dir is 700, and only then
# is it moved into place. A short or empty transfer never replaces the file.
remote_write() {
  local host="$1" rpath="$2" content="$3" as_sudo="${4:-0}"
  if (( DRY_RUN )); then
    DRY_CHANGES+="write $host:$rpath"
    info "[dry-run] would write $host:$rpath"
    return 0
  fi
  if [[ "$content" != *$'\n' ]]; then content="$content"$'\n'; fi
  local rc=0 out q nbytes pre="" chown_cmd=""
  q="$(printf '%q' "$rpath")"
  nbytes="$(printf '%s' "$content" | wc -c | tr -d ' ')"
  if [[ "$as_sudo" == 1 ]]; then
    pre="sudo -n "
    chown_cmd="o=\$(ls -ld \"\$d\" | awk '{print \$3\":\"\$4}'); ${pre}chown \"\$o\" \"\$t\" &&"
  fi
  local rcmd="umask 077; p=$q; d=\$(dirname \"\$p\"); t=\"\$p.mesh-tmp.\$\$\"; ${pre}mkdir -p \"\$d\" && ${pre}chmod 700 \"\$d\" && ${pre}tee \"\$t\" >/dev/null && n=\$(${pre}wc -c \"\$t\" | awk '{print \$1}') && [ \"\$n\" = $nbytes ] && ${pre}chmod 600 \"\$t\" && $chown_cmd ${pre}mv -f \"\$t\" \"\$p\" || { ${pre}rm -f \"\$t\"; echo \"MESH_WRITE_FAILED got=\${n:-?} want=$nbytes\" >&2; exit 9; }"
  if [[ "$as_sudo" == 1 ]]; then
    out="$(printf '%s' "$content" | mesh_ssh_in "$host" "$rcmd" 2>&1)" || rc=$?
  else
    out="$(printf '%s' "$content" | rexec_in "$host" "$as_sudo" "$rcmd" 2>&1)" || rc=$?
  fi
  if (( rc != 0 )); then
    LAST_OUTPUT="$out"
    warn "write to $host:$rpath failed (exit $rc), so the old file was kept: ${out//$'\r'/}"
    return $rc
  fi
  return 0
}

LAST_BACKUP=""
remote_write_if_changed() {
  local host="$1" rpath="$2" content="$3" as_sudo="${4:-0}" existing
  if ! existing="$(remote_cat "$host" "$rpath" "$as_sudo")"; then
    err "Could not read $host:$rpath, so it was not rewritten (nothing in it was lost)."
    return 1
  fi
  if [[ "$content" != *$'\n' ]]; then content="$content"$'\n'; fi
  if [[ "$existing" == "$content" || "$existing"$'\n' == "$content" ]]; then
    skip "$host:$rpath (already up to date)"
    return 0
  fi
  if (( DRY_RUN )); then
    DRY_CHANGES+="write $host:$rpath"
    info "[dry-run] would write $host:$rpath"
    info "[dry-run] preview of $host:$rpath:"
    printf '%s\n' "$content" | sed 's/^/      /'
    return 0
  fi
  local bak="$rpath.bak.$(date +%Y%m%d%H%M%S)" pre=""
  [[ "$as_sudo" == 1 ]] && pre="sudo -n "
  LAST_BACKUP=""
  if [[ -n "$existing" ]]; then
    if rexec "$host" "$([[ "$as_sudo" == 2 ]] && print 2 || print 0)" "if ${pre}test -f $(printf '%q' "$rpath"); then ${pre}cp -p $(printf '%q' "$rpath") $(printf '%q' "$bak") && echo BACKED_UP; fi" < /dev/null 2>/dev/null | grep -q BACKED_UP; then
      LAST_BACKUP="$bak"
      info "Backup: $host:$bak"
    fi
  fi
  if remote_write "$host" "$rpath" "$content" "$as_sudo"; then
    ok "Wrote $host:$rpath"
    return 0
  fi
  err "Could not write $host:$rpath"
  return 1
}

drop_known_host() {
  local name="$1"
  local fq; fq="$(fqdn "$name")"
  if (( DRY_RUN )); then
    DRY_CHANGES+="ssh-keygen -R $fq (and $name) on this Mac and on reachable members"
    info "[dry-run] would run ssh-keygen -R $fq"
    return 0
  fi
  if [[ -f "$HOME/.ssh/known_hosts" ]]; then
    ssh-keygen -R "$fq" >/dev/null 2>&1 || true
    ssh-keygen -R "$name" >/dev/null 2>&1 || true
  fi
}

# ----------------------------- phases ----------------------------------------
phase_preflight() {
  if [[ "$MESH_TEST" != "1" && "$(uname -s)" != "Darwin" ]]; then
    die "This script only runs on macOS. (Testing uses MESH_TEST=1.)"
  fi
  detect_local
  info "This Mac: ComputerName='$LOCAL_COMPUTER'  LocalHostName='$LOCAL_HOSTNAME'  short='$LOCAL_SHORT'"
  info "SSH user: $MESH_USER    receive-only bot user: $BOT_USER"

  if [[ "${USER:-}" != "$MESH_USER" && "$(id -un 2>/dev/null || true)" != "$MESH_USER" ]]; then
    warn "You are logged in as '${USER:-unknown}', not $MESH_USER. The script will still use $MESH_USER for SSH."
  fi

  if (( ${#HOSTS} == 0 )); then
    if interactive; then
      local ans
      printf '  No saved member list. Enter comma-separated computer names\n  (for example host-c,host-a,host-b,host-r): '
      read -r ans < /dev/tty || ans=""
      CLI_HOSTS="$ans"
      apply_host_args
    fi
    (( ${#HOSTS} )) || die "No members. Pass --hosts host-c,host-a,host-b,host-r (see --help)."
  fi

  if ! host_in_list "$LOCAL_SHORT"; then
    info "This Mac ($LOCAL_SHORT) is not in the member list."
    if ask_yes_no "Add $LOCAL_SHORT to the mesh" y; then
      add_host "$LOCAL_SHORT"
      ok "Added $LOCAL_SHORT"
    else
      warn "Continuing without adding $LOCAL_SHORT. This Mac can still connect out once its config is written."
    fi
  fi
  is_receive_only "$LOCAL_SHORT" && LOCAL_IS_RECEIVE=1

  info "Members:"
  local h role
  for h in "${HOSTS[@]}"; do
    role="full"
    is_receive_only "$h" && role="receive-only"
    [[ "$h" == "$LOCAL_SHORT" ]] && role="$role, this Mac"
    info "  - $(fqdn "$h")  ($role)"
  done
}

resolve_key() {
  # Already resolved (dry run resolves once up front).
  [[ -n "$KEY" && -n "$KEY_PUB" && -f "$KEY" ]] && return 0
  if [[ -n "$CLI_KEY" ]]; then
    KEY="$CLI_KEY"
    [[ "$KEY" == ~* ]] && KEY="${KEY/#\~/$HOME}"
    [[ -f "$KEY" ]] || die "Key file not found: $CLI_KEY"
    if looks_like_private_key "$KEY"; then
      :
    elif is_pubkey_line "$(head -n 1 "$KEY")"; then
      die "$CLI_KEY looks like a public key. Pass the private key (no .pub) to --key."
    fi
    ensure_pub_for_key "$KEY" || die "Could not read the public key for $KEY"
    return 0
  fi
  local found
  if found="$(find_default_key)"; then
    KEY="$found"
    ensure_pub_for_key "$KEY" || die "Could not read the public key for $KEY"
    info "Using key $KEY ($(fingerprint_of "$KEY_PUB"))"
    return 0
  fi
  local dest; dest="$(proposed_key_path)"
  if (( DRY_RUN )); then
    DRY_CHANGES+="generate key $dest"
    info "[dry-run] no key found; would offer to generate $dest"
    KEY="$dest"
    return 0
  fi
  info "No private key found. Looked for $SSH_DIR/User-${LOCAL_COMPUTER}-id_ed25519 and any single ~/.ssh/*id_ed25519."
  if ask_yes_no "Generate a new ed25519 key at $dest" y; then
    mkdir -p "$SSH_DIR" && chmod 700 "$SSH_DIR"
    if run ssh-keygen -t ed25519 -f "$dest" -C "User-${LOCAL_COMPUTER}" -N ""; then
      chmod 600 "$dest" "$dest.pub"
      KEY="$dest"
      KEY_PUB="$dest.pub"
      ok "Created $dest ($(fingerprint_of "$KEY_PUB"))"
      return 0
    fi
    die "ssh-keygen failed"
  fi
  die "No key to use. Pass --key FILE, or put a key at $dest."
}

phase_local-access() {
  mkdir -p "$SSH_DIR"
  chmod 700 "$SSH_DIR" 2>/dev/null || true

  resolve_key
  if [[ -f "$KEY" ]]; then
    local kmode
    if [[ "$(uname -s 2>/dev/null || true)" == "Darwin" ]]; then
      kmode="$(stat -f %Lp "$KEY" 2>/dev/null || echo "")"
    else
      kmode="$(stat -c %a "$KEY" 2>/dev/null || echo "")"
    fi
    if [[ -n "$kmode" && "$kmode" != 600 && "$kmode" != 400 ]]; then
      if (( DRY_RUN )); then
        info "[dry-run] would chmod 600 $KEY (currently $kmode)"
      else
        chmod 600 "$KEY"
        info "Set permissions 600 on $KEY (were $kmode)"
      fi
    fi
  fi
  if [[ -f "$KEY.pub" ]]; then chmod 644 "$KEY.pub" 2>/dev/null || true; fi

  local rl=0
  remote_login_state || rl=$?
  if (( rl == 0 )); then
    ok "Remote Login is on ($RL_SRC)"
  elif (( DRY_RUN )); then
    if (( rl == 1 )); then
      DRY_CHANGES+="turn on Remote Login on $LOCAL_SHORT (sudo systemsetup -setremotelogin on, or System Settings)"
      info "[dry-run] Remote Login looks off ($RL_SRC). The real run would turn it on with: sudo systemsetup -setremotelogin on (asking for your password then, not now)."
    else
      info "[dry-run] Could not tell without sudo whether Remote Login is on. The real run checks with sudo and only turns it on if it is off."
    fi
  elif remote_login_on; then
    ok "Remote Login is on ($RL_SRC)"
  elif remote_login_fda_blocked; then
    manual_step rl "Turn on Remote Login in System Settings" check_remote_login_on \
      "$(printf '%s\n' \
        "Turning Remote Login on from the script needs Full Disk Access for Terminal (or Ghostty)." \
        "Do this instead:" \
        "  1. Open System Settings > General > Sharing." \
        "  2. Turn on Remote Login." \
        "  3. Allow the '$MESH_USER' account (or All users)." \
        "Then come back here and press Enter.")"
  else
    info "Remote Login is off. The script will try: sudo systemsetup -setremotelogin on"
    if try_enable_remote_login && remote_login_on; then
      ok "Remote Login is now on"
    else
      manual_step rl "Turn on Remote Login in System Settings" check_remote_login_on \
        "$(printf '%s\n' \
          "sudo systemsetup could not turn Remote Login on." \
          "Open System Settings > General > Sharing, turn on Remote Login," \
          "and allow the '$MESH_USER' account. Then press Enter.")"
    fi
  fi

  ensure_acl_member_local "$MESH_USER" || true

  if (( ! DRY_RUN )); then
    mkdir -p "$CONFIG_DIR"
    printf '%s\n' "$KEY" > "$LOCAL_KEY_FILE"
    chmod 600 "$LOCAL_KEY_FILE" 2>/dev/null || true
  fi
}

phase_bootstrap() {
  # Declared once, outside the loop (see typeset_silent above).
  local h errfile rc msg why
  for h in "${HOSTS[@]}"; do
    [[ "$h" == "$LOCAL_SHORT" ]] && { record_state "$h" ok; continue; }
    info "Checking $(fqdn "$h") ..."
    [[ -d "$TMPD" ]] || TMPD="$(mktemp -d "${TMPDIR:-/tmp}/mac-ssh-mesh.XXXXXX")"
    errfile="$TMPD/ssh-$h.err"
    rc=0
    mesh_ssh "$h" true >/dev/null 2>"$errfile" || rc=$?
    if (( rc == 0 )); then
      ok "Key login works on $(fqdn "$h")"
      record_state "$h" ok
      continue
    fi
    msg="$(tr -d '\r' < "$errfile" 2>/dev/null || true)"
    msg="${msg//$'\n'/ }"
    if why="$(unreachable_reason "$h" "$msg")"; then
      warn "Unreachable: $why"
      record_state "$h" unreachable
      continue
    fi
    if (( DRY_RUN )); then
      DRY_CHANGES+="password-bootstrap key onto $h (asks for ${MESH_USER}'s password on $h once)"
      info "[dry-run] key login is not set up yet on $h; the real run would ask for ${MESH_USER}'s password on $h once to install this Mac's public key"
      if [[ "$msg" == *"Permission denied (publickey)"* ]]; then
        info "[dry-run] note: $h only offered publickey login, so a password login may not work there."
      fi
      record_state "$h" authfail
      continue
    fi
    info "Key login was refused on $(fqdn "$h") (this Mac's key is not installed there yet)."
    info "The script will try a one-time password login to install this Mac's public key, then re-test."
    if install_key_remote "$h"; then
      if host_reachable_key "$h"; then
        ok "Key login now works on $(fqdn "$h")"
        record_state "$h" ok
      else
        warn "Installed a key on $h but BatchMode SSH still fails. Check Remote Login, the SSH allow-list, and that IdentityFile in ~/.ssh/config points at this key."
        record_state "$h" authfail
      fi
    else
      warn "Could not install this key on $h. Check ${MESH_USER}'s password there, and that Remote Login on $h allows $MESH_USER (System Settings > General > Sharing > Remote Login). You can also install it by hand:"
      info "  ssh-copy-id -i ${KEY}.pub $MESH_USER@$(fqdn "$h")"
      info "Or, on $h:  mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys  (paste the line in ${KEY}.pub) && chmod 600 ~/.ssh/authorized_keys"
      record_state "$h" authfail
    fi
  done
}

phase_collect() {
  local h line
  if (( DRY_RUN )) && [[ ! -f "$KEY" ]]; then
    info "[dry-run] skipping live key collection (no key file yet)"
    return 0
  fi
  line="$(pubkey_line)"
  if [[ -n "$line" ]] && ! is_receive_only "$LOCAL_SHORT"; then
    HOST_PUBKEYS[$LOCAL_SHORT]="$line"
    ok "This Mac ($LOCAL_SHORT): $(fingerprint_of "$line")"
  fi
  collect_admin_authorized_keys
  for h in "${HOSTS[@]}"; do
    is_receive_only "$h" && continue
    [[ "$h" == "$LOCAL_SHORT" ]] && continue
    if (( DRY_RUN )) && [[ "${HOST_STATE[$h]:-}" == authfail ]]; then
      if [[ -n "${HOST_PUBKEYS[$h]:-}" ]]; then
        info "[dry-run] after the password bootstrap, the real run reads $h's own public key; the preview below uses its key from admin_authorized_keys"
      else
        DRY_CHANGES+="after the bootstrap: read $h's public key, or offer to create ~/.ssh/User-<ComputerName>-id_ed25519 there"
        info "[dry-run] after the password bootstrap, the real run reads $h's public key (~/.ssh/User-<ComputerName>-id_ed25519), or offers to create one there if it has none. Until then the preview below leaves $h's key out."
      fi
      continue
    fi
    [[ "${HOST_STATE[$h]:-}" == ok ]] || {
      if [[ -n "${HOST_PUBKEYS[$h]:-}" ]]; then
        info "Using the key from admin_authorized_keys for $h (it could not be reached or logged into)"
      else
        warn "No public key for $h (it could not be reached or logged into, and it is not in admin_authorized_keys). It is left out of authorized_keys until you re-run."
      fi
      continue
    }
    line="$(mesh_ssh "$h" zsh -s < <(remote_find_pubkey_script) 2>/dev/null || true)"
    line="$(printf '%s\n' "$line" | awk 'NF{p=$0} END{print p}')"
    if is_pubkey_line "$line"; then
      if [[ -n "${HOST_PUBKEYS[$h]:-}" && "$(key_blob "${HOST_PUBKEYS[$h]}")" != "$(key_blob "$line")" ]]; then
        warn "$h's own key differs from its line in admin_authorized_keys; using the key read from $h."
      fi
      HOST_PUBKEYS[$h]="$line"
      ok "$h: read its key from $h ($(fingerprint_of "$line"))"
    elif [[ -n "${HOST_PUBKEYS[$h]:-}" ]]; then
      info "Could not read a key off $h; keeping the seeded key ($(fingerprint_of "${HOST_PUBKEYS[$h]}"))"
    else
      offer_remote_key "$h" || true
    fi
  done
  # After --rename, the machine may still answer at the old name.
  if [[ -n "$CLI_RENAME_OLD" ]]; then
    local oldn newn
    oldn="$(normalize_name "$CLI_RENAME_OLD")"
    newn="$(normalize_name "$CLI_RENAME_NEW")"
    if [[ -z "${HOST_PUBKEYS[$newn]:-}" ]]; then
      if host_reachable_key "$oldn"; then
        line="$(mesh_ssh "$oldn" zsh -s < <(remote_find_pubkey_script) 2>/dev/null || true)"
        line="$(printf '%s\n' "$line" | awk 'NF{p=$0} END{print p}')"
        if is_pubkey_line "$line"; then
          HOST_PUBKEYS[$newn]="$line"
          ok "$newn (via $oldn): $(fingerprint_of "$line")"
        fi
      elif [[ -n "${HOST_PUBKEYS[$oldn]:-}" ]]; then
        HOST_PUBKEYS[$newn]="${HOST_PUBKEYS[$oldn]}"
      fi
    fi
  fi
}

apply_local_files() {
  local ak_path="$SSH_DIR/authorized_keys" cfg_path="$SSH_DIR/config"
  local existing new

  mkdir -p "$SSH_DIR" && chmod 700 "$SSH_DIR"

  existing=""; [[ -f "$ak_path" ]] && existing="$(cat "$ak_path")"
  new="$(build_ak_file "$existing" "$LOCAL_SHORT")"
  write_local_file "$ak_path" "$new" 600

  if (( LOCAL_IS_RECEIVE )); then
    if [[ -f "$cfg_path" ]]; then
      info "This Mac is receive-only: leaving $cfg_path alone (not writing a marked block)."
    else
      info "This Mac is receive-only: not creating ~/.ssh/config."
    fi
    return 0
  fi
  existing=""; [[ -f "$cfg_path" ]] && existing="$(cat "$cfg_path")"
  handle_rx_blocks "this Mac" "$cfg_path" "$(um_from_text "$existing")"
  new="$(build_config_file "$RX_UNMANAGED" "$LOCAL_SHORT" "$KEY")"
  # write_local_file backs up the old file before replacing it.
  write_local_file "$cfg_path" "$new" 600
}

# Blob of the key this Mac logs in with.
own_blob() { key_blob "$(pubkey_line)"; }

# Refuses content that is empty or lacks this Mac's key, writes it, then
# checks that key login still works. If it doesn't, the backup is restored
# (over a key session if one still works, else one password login).
safe_write_login_ak() {  # host path content
  local h="$1" ak="$2" new="$3" blob
  blob="$(own_blob)"
  if [[ -z "${new//[[:space:]]/}" ]]; then
    err "Refusing to write an empty $h:$ak (it would lock this Mac out)."
    return 1
  fi
  if [[ -n "$blob" && "$new" != *"$blob"* ]]; then
    err "Refusing to write $h:$ak: the new file does not contain this Mac's key, so it would lock this Mac out."
    return 1
  fi
  remote_write_if_changed "$h" "$ak" "$new" 0 || return 1
  (( DRY_RUN )) && return 0
  if host_reachable_key "$h"; then
    ok "Key login still works on $(fqdn "$h") after the write"
    return 0
  fi
  err "Key login to $(fqdn "$h") stopped working after writing $ak. Restoring the backup."
  restore_remote_backup "$h" "$ak" "${LAST_BACKUP:-}"
  record_state "$h" authfail
  return 1
}

restore_remote_backup() {  # host path [backup]  - newest non-empty backup if none given
  local h="$1" ak="$2" bak="${3:-}" script out rc=0
  script="ak=${(qq)ak}; b=${(qq)bak}; "'
if [ -z "$b" ] || [ ! -s "$b" ]; then
  b=""
  for f in $(ls -1 "$ak".bak.* 2>/dev/null | sort -r); do
    if [ -s "$f" ]; then b="$f"; break; fi
  done
fi
[ -n "$b" ] || { echo NO_BACKUP; exit 3; }
chmod 700 "$(dirname "$ak")" && cp "$b" "$ak.mesh-tmp.$$" && chmod 600 "$ak.mesh-tmp.$$" && mv -f "$ak.mesh-tmp.$$" "$ak" && echo "RESTORED $b"'
  out="$(mesh_ssh_pw "$h" "/bin/sh -c ${(qq)script}" < /dev/null 2>&1)" || rc=$?
  out="${out//$'
'/}"
  if (( rc == 0 )) && [[ "$out" == *RESTORED* ]]; then
    ok "$h: ${out##*RESTORED }restored to $ak"
    return 0
  fi
  warn "Could not restore $h:$ak automatically ($out). Re-run the script: its password login repairs it, or see 'Recovery' in the guide."
  return 1
}

# Dry run only: what the real run writes on a Mac it can't log into yet,
# once the password bootstrap has installed this Mac's key there.
preview_after_bootstrap() {
  local h="$1" body
  info "[dry-run] after the password bootstrap on $h, the real run also writes there (marked blocks only; every other line is kept):"
  body="$(ak_body_for "$h")"
  DRY_CHANGES+="after the bootstrap: write $h:~/.ssh/authorized_keys"
  info "  $h:~/.ssh/authorized_keys, marked block:"
  printf '%s\n' "$BEGIN_MARK" "$body" "$END_MARK" | sed 's/^/        /'
  if is_receive_only "$h"; then
    DRY_CHANGES+="after the bootstrap: write $h:~$BOT_USER/.ssh/authorized_keys (if $BOT_USER or sudo -n access works)"
    info "  $h:~$BOT_USER/.ssh/authorized_keys gets the same block; ~/.ssh/config is not written ($h is receive-only)."
    return 0
  fi
  DRY_CHANGES+="after the bootstrap: write $h:~/.ssh/config"
  info "  $h:~/.ssh/config, marked block:"
  body="$(ssh_config_body "$h" "" "~/.ssh/User-<ComputerName>-id_ed25519")"
  printf '%s\n' "$BEGIN_MARK" "$body" "$END_MARK" | sed 's/^/        /'
  info "  If $h has its own Host block for host-r, the real run shows it and asks (typed yes, or --yes) before removing it, after a backup."
}

# How to reach the bot account's authorized_keys on a receive-only Mac:
# 2 = log in as the bot directly (no sudo), 1 = sudo -n as $MESH_USER, 9 = no way.
bot_access_mode() {
  local h="$1"
  if bot_ssh "$h" true >/dev/null 2>&1; then print -r -- 2; return 0; fi
  if (( ! DRY_RUN )) && mesh_ssh "$h" "sudo -n true" >/dev/null 2>&1; then print -r -- 1; return 0; fi
  print -r -- 9
}

apply_remote_host() {
  local h="$1" logical="${_mesh_alias_src:-$1}" home ak existing new bot_home bot_ak how
  if (( DRY_RUN )) && [[ "${HOST_STATE[$h]:-}" == authfail ]]; then
    preview_after_bootstrap "$logical"
    return 0
  fi
  [[ "${HOST_STATE[$h]:-}" == ok ]] || { info "Skipping $h (state=${HOST_STATE[$h]:-unknown})"; return 0; }
  home="$(remote_home "$h" "$MESH_USER")" || { warn "Could not resolve home on $h"; return 1; }
  [[ -n "$home" ]] || { warn "Empty home on $h"; return 1; }
  ak="$home/.ssh/authorized_keys"
  if ! existing="$(remote_cat "$h" "$ak")"; then
    warn "Could not read $h:$ak, so it was left alone."
    return 1
  fi
  new="$(build_ak_file "$existing" "$logical")"
  safe_write_login_ak "$h" "$ak" "$new" || return 1

  if is_receive_only "$logical"; then
    info "$logical is receive-only: not writing ~/.ssh/config."
    bot_home="$(remote_home "$h" "$BOT_USER")" || bot_home=""
    if [[ -z "$bot_home" ]]; then
      if mesh_ssh "$h" "id $BOT_USER >/dev/null 2>&1"; then
        warn "Could not resolve ${BOT_USER}'s home on $h; skipping that authorized_keys."
      else
        info "No $BOT_USER account on $h; skipping."
      fi
    else
      bot_ak="$bot_home/.ssh/authorized_keys"
      how="$(bot_access_mode "$h")"
      if [[ "$how" == 9 ]]; then
        if (( DRY_RUN )); then
          DRY_CHANGES+="update $h:$bot_ak if this Mac can log in as $BOT_USER, or sudo works without a password prompt"
          info "[dry-run] can't read $h:$bot_ak without sudo. The real run tries 'sudo -n' and, if that needs a password, leaves the file alone."
        else
          warn "Left $h:$bot_ak alone: this Mac can't log in as $BOT_USER and sudo on $h needs a password. Nothing in it was changed (the $BOX_KEY_COMMENT key is safe). Re-run after the other Macs are set up, or add this Mac's key to $BOT_USER by hand."
        fi
      elif ! existing="$(remote_cat "$h" "$bot_ak" "$how")"; then
        warn "Could not read $h:$bot_ak, so it was left alone (the $BOX_KEY_COMMENT key is safe)."
      else
        [[ "$how" == 2 ]] && info "Updating $h:$bot_ak by logging in as $BOT_USER (no sudo)."
        new="$(build_ak_file "$existing" "$logical")"
        remote_write_if_changed "$h" "$bot_ak" "$new" "$how" || warn "Could not update $h:$bot_ak. Nothing in it was changed; keep the $BOX_KEY_COMMENT line if you edit it by hand."
      fi
    fi
    ensure_acl_member_remote "$h" "$MESH_USER" || true
    return 0
  fi

  local rkey idfile cfg
  rkey="$(mesh_ssh "$h" "cat ~/.config/mac-ssh-mesh/local-key 2>/dev/null || true")"
  rkey="$(printf '%s\n' "$rkey" | awk 'NF{p=$0} END{print p}')"
  if [[ -z "$rkey" ]]; then
    rkey="$(mesh_ssh "$h" 'cn=$(scutil --get ComputerName 2>/dev/null); f="$HOME/.ssh/User-${cn}-id_ed25519"; [[ -f "$f" ]] && printf "%s\n" "$f"')"
    rkey="$(printf '%s\n' "$rkey" | awk 'NF{p=$0} END{print p}')"
  fi
  if [[ -z "$rkey" ]]; then
    if ! host_reachable_key "$h"; then
      warn "Lost key login to $h before its ~/.ssh/config could be written; skipped it. Re-run the script."
      return 1
    fi
    local rcn; rcn="$(remote_computer_name "$h")" || rcn="${h}"
    warn "$h has no key at ~/.ssh/User-${rcn}-id_ed25519, so its ~/.ssh/config was not written. Re-run and accept the offer to create one."
    ensure_acl_member_remote "$h" "$MESH_USER" || true
    return 0
  fi
  idfile="$rkey"
  cfg="$home/.ssh/config"
  if ! existing="$(remote_cat "$h" "$cfg")"; then
    warn "Could not read $h:$cfg, so it was left alone."
    return 1
  fi
  handle_rx_blocks "$h" "$cfg" "$(um_from_text "$existing")"
  new="$(build_config_file "$RX_UNMANAGED" "$logical" "$idfile")"
  # remote_write_if_changed backs up the old file before replacing it.
  remote_write_if_changed "$h" "$cfg" "$new" 0 || return 1
  ensure_acl_member_remote "$h" "$MESH_USER" || true
}

phase_distribute() {
  if [[ -n "$CLI_RENAME_OLD" ]]; then
    drop_known_host "$(normalize_name "$CLI_RENAME_OLD")"
  fi
  apply_local_files
  local h
  for h in "${HOSTS[@]}"; do
    [[ "$h" == "$LOCAL_SHORT" ]] && continue
    apply_remote_host "$h" || true
  done
  # The renamed Mac may still be reachable only at its old hostname.
  if [[ -n "$CLI_RENAME_OLD" ]]; then
    local oldn newn
    oldn="$(normalize_name "$CLI_RENAME_OLD")"
    newn="$(normalize_name "$CLI_RENAME_NEW")"
    if [[ "$oldn" != "$LOCAL_SHORT" && "$newn" != "$LOCAL_SHORT" ]]; then
      if host_reachable_key "$oldn"; then
        record_state "$oldn" ok
        # Write files as the new logical name, over an SSH session to the old name.
        # apply_remote_host uses $1 both to connect and as the config source name,
        # so temporarily alias via a wrapper: connect to oldn after swapping? We
        # connect by passing oldn but want bodies built for newn. Do it inline:
        info "Updating the renamed Mac at $(fqdn "$oldn") as $newn"
        _mesh_alias_src="$newn"
        apply_remote_host "$oldn" || true
        unset _mesh_alias_src
      fi
    fi
  fi
  if [[ -n "$CLI_RENAME_OLD" ]]; then
    local old; old="$(normalize_name "$CLI_RENAME_OLD")"
    for h in "${HOSTS[@]}"; do
      [[ "$h" == "$LOCAL_SHORT" ]] && continue
      [[ "${HOST_STATE[$h]:-}" == ok ]] || continue
      (( DRY_RUN )) && continue
      mesh_ssh "$h" "ssh-keygen -R $(printf '%q' "$(fqdn "$old")") >/dev/null 2>&1; ssh-keygen -R $(printf '%q' "$old") >/dev/null 2>&1; true" || true
    done
  fi
}

phase_persist() {
  local text; text="$(hosts_file_text)"
  write_local_file "$HOSTS_FILE" "$text" 644
  local h home dest
  for h in "${HOSTS[@]}"; do
    [[ "$h" == "$LOCAL_SHORT" ]] && continue
    if (( DRY_RUN )) && [[ "${HOST_STATE[$h]:-}" == authfail ]]; then
      DRY_CHANGES+="after the bootstrap: write $h:~/.config/mac-ssh-mesh/hosts"
      info "[dry-run] after the password bootstrap, would also write $h:~/.config/mac-ssh-mesh/hosts (same list)"
      continue
    fi
    [[ "${HOST_STATE[$h]:-}" == ok ]] || continue
    home="$(remote_home "$h" "$MESH_USER")" || continue
    dest="$home/.config/mac-ssh-mesh/hosts"
    remote_write_if_changed "$h" "$dest" "$text" 0 || warn "Could not push the member list to $h"
  done
}

# ----------------------------- verification ----------------------------------
typeset -a V_ROWS  # "from|to|STATUS|detail"

v_row() { V_ROWS+="$1|$2|$3|$4"; }

ssh_hop_cmd() {
  local from="$1" to="$2"
  local -a opts
  opts=( $(ssh_base_opts) -o BatchMode=yes -o IdentitiesOnly=yes )
  if [[ "$from" == "$LOCAL_SHORT" ]]; then
    [[ -n "$KEY" ]] && opts+=( -i "$KEY" )
    if ssh "${opts[@]}" "$MESH_USER@$(fqdn "$to")" hostname; then
      return 0
    elif [[ -n "${REACH_AS[$to]:-}" ]]; then
      ssh "${opts[@]}" "$MESH_USER@$(connect_fqdn "$to")" hostname
    else
      return 1
    fi
  else
    local inner
    inner="ssh $(ssh_base_opts) -o BatchMode=yes -o IdentitiesOnly=yes $MESH_USER@$(fqdn "$to") hostname"
    if [[ -n "${REACH_AS[$to]:-}" ]]; then
      inner="$inner || ssh $(ssh_base_opts) -o BatchMode=yes -o IdentitiesOnly=yes $MESH_USER@$(connect_fqdn "$to") hostname"
    fi
    mesh_ssh "$from" "$inner"
  fi
}

probe_host() {
  local from="$1"
  if [[ "$from" == "$LOCAL_SHORT" ]]; then
    record_state "$from" ok
    return 0
  fi
  if host_reachable_key "$from"; then
    record_state "$from" ok
    return 0
  fi
  local msg; msg="$(mesh_ssh "$from" true 2>&1 || true)"
  if [[ "$msg" == *"Could not resolve"* || "$msg" == *"timed out"* || "$msg" == *"No route"* || "$msg" == *"refused"* || "$msg" == *"unreachable"* ]]; then
    record_state "$from" unreachable
  else
    record_state "$from" authfail
  fi
  return 1
}

phase_verify() {
  V_ROWS=()
  VERIFY_FAILS=0
  VERIFY_WARNS=0
  VERIFY_PLANS=0
  local from to out rc detail st

  if [[ "$MODE" == "verify" ]]; then
    for from in "${HOSTS[@]}"; do
      probe_host "$from" || true
    done
  fi

  if (( DRY_RUN )); then
    # One row per pair, saying what the real run would do. Nothing is tested.
    for from in "${HOSTS[@]}"; do
      is_receive_only "$from" && continue
      [[ "${HOST_STATE[$from]:-}" == unreachable ]] && continue
      for to in "${HOSTS[@]}"; do
        [[ "$from" == "$to" ]] && continue
        st="${HOST_STATE[$to]:-}"
        [[ "$to" == "$LOCAL_SHORT" ]] && st=ok
        if [[ "$st" == unreachable ]]; then
          if [[ "$from" == "$LOCAL_SHORT" ]]; then
            v_row "$from" "$to" FAIL "unreachable now; fix that first (see above)"
            VERIFY_FAILS=$((VERIFY_FAILS+1))
          else
            v_row "$from" "$to" WARN "would be skipped: $to is unreachable"
            VERIFY_WARNS=$((VERIFY_WARNS+1))
          fi
          continue
        fi
        if [[ "$from" == "$LOCAL_SHORT" ]]; then
          if [[ "$st" == authfail ]]; then
            detail="would install this Mac's key (one password prompt), then test"
          else
            detail="key login already works; would test"
          fi
        elif [[ "${HOST_STATE[$from]:-}" == authfail ]]; then
          detail="would test after $from is bootstrapped and its files are written"
        else
          detail="would test after the keys are written"
        fi
        v_row "$from" "$to" PLAN "$detail"
        VERIFY_PLANS=$((VERIFY_PLANS+1))
      done
    done
  else
    for from in "${HOSTS[@]}"; do
      if [[ "${HOST_STATE[$from]:-}" == unreachable ]]; then
        v_row "$LOCAL_SHORT" "$from" FAIL "unreachable from this Mac"
        VERIFY_FAILS=$((VERIFY_FAILS+1))
      elif [[ "${HOST_STATE[$from]:-}" == authfail ]]; then
        v_row "$LOCAL_SHORT" "$from" FAIL "public key was not accepted, or the key is not yet installed"
        VERIFY_FAILS=$((VERIFY_FAILS+1))
      fi
    done

    for from in "${HOSTS[@]}"; do
      is_receive_only "$from" && continue
      [[ "$from" == "$LOCAL_SHORT" || "${HOST_STATE[$from]:-}" == ok ]] || continue
      for to in "${HOSTS[@]}"; do
        [[ "$from" == "$to" ]] && continue
        st="${HOST_STATE[$to]:-}"
        # Already reported once above; don't list the same pair twice.
        if [[ "$from" == "$LOCAL_SHORT" && ( "$st" == unreachable || "$st" == authfail ) ]]; then
          continue
        fi
        if [[ "$st" == unreachable ]]; then
          v_row "$from" "$to" WARN "skipped: $to is unreachable"
          VERIFY_WARNS=$((VERIFY_WARNS+1))
          continue
        fi
        [[ -d "$TMPD" ]] || TMPD="$(mktemp -d "${TMPDIR:-/tmp}/mac-ssh-mesh.XXXXXX")"
        : > "$TMPD/hop.err"
        rc=0
        out="$(ssh_hop_cmd "$from" "$to" 2>"$TMPD/hop.err")" || rc=$?
        out="${out//$'\r'/}"
        detail="$(tr -d '\r' < "$TMPD/hop.err" 2>/dev/null | tr '\n' ' ')"
        if (( rc == 0 )); then
          v_row "$from" "$to" PASS "${out:-ok}"
        else
          v_row "$from" "$to" FAIL "${detail:-exit $rc}"
          VERIFY_FAILS=$((VERIFY_FAILS+1))
        fi
      done
    done
  fi

  printf '\n  %-14s %-14s %-6s %s\n' "FROM" "TO" "STATUS" "DETAIL"
  printf '  %s\n' "----------------------------------------------------------------"
  local row a b st de
  for row in "${V_ROWS[@]}"; do
    IFS='|' read -r a b st de <<< "$row"
    case "$st" in
      PASS) printf '  %-14s %-14s %s%-6s%s %s\n' "$a" "$b" "$C_GREEN" "$st" "$C_RESET" "$de" ;;
      WARN) printf '  %-14s %-14s %s%-6s%s %s\n' "$a" "$b" "$C_YELLOW" "$st" "$C_RESET" "$de" ;;
      PLAN) printf '  %-14s %-14s %s%-6s%s %s\n' "$a" "$b" "$C_BLUE" "$st" "$C_RESET" "$de" ;;
      *)    printf '  %-14s %-14s %s%-6s%s %s\n' "$a" "$b" "$C_RED" "$st" "$C_RESET" "$de" ;;
    esac
  done
  if (( DRY_RUN )); then
    info "Dry run: $VERIFY_PLANS connections would be tested; nothing was tested. Problems found now: $VERIFY_FAILS unreachable. Other warnings: $STEP_WARNINGS."
  else
    info "Summary: $(( ${#V_ROWS} - VERIFY_FAILS - VERIFY_WARNS )) PASS, $VERIFY_WARNS WARN, $VERIFY_FAILS FAIL. Unreachable members: $UNREACHABLE. Other warnings: $STEP_WARNINGS."
  fi

  local note
  for note in "${WARN_NOTES[@]}"; do
    warn "$note"
  done

  if (( ! DRY_RUN )); then
    mkdir -p "$REPORT_DIR"
    local rf; rf="$REPORT_DIR/verify-$(date +%Y%m%d-%H%M%S).txt"
    {
      printf 'mac-ssh-mesh v%s  %s  %s\n' "$SCRIPT_VERSION" "$(date '+%Y-%m-%d %H:%M:%S %Z')" "$MODE"
      printf 'This Mac: %s (%s)\n' "$LOCAL_SHORT" "$LOCAL_COMPUTER"
      printf 'Members: %s\n\n' "${HOSTS[*]}"
      printf '%-14s %-14s %-6s %s\n' "FROM" "TO" "STATUS" "DETAIL"
      for row in "${V_ROWS[@]}"; do
        IFS='|' read -r a b st de <<< "$row"
        printf '%-14s %-14s %-6s %s\n' "$a" "$b" "$st" "$de"
      done
      printf '\nPASS/WARN/FAIL: %s / %s / %s   unreachable: %s\n' \
        "$(( ${#V_ROWS} - VERIFY_FAILS - VERIFY_WARNS ))" "$VERIFY_WARNS" "$VERIFY_FAILS" "$UNREACHABLE"
    } > "$rf"
    ok "Report: $rf"
  fi
}

# ----------------------------- set-local-name --------------------------------
must_scutil() {
  if run sudo scutil --set "$1" "$2"; then
    ok "scutil --set $1 $2"
    return 0
  fi
  die "scutil --set $1 failed"
}

do_set_local_name() {
  local new="$1"
  local pretty="$new"
  local lh hn
  lh="$(sanitize_localhostname "$new")"
  [[ -n "$lh" ]] || die "Cannot derive a LocalHostName from '$new'."
  hn="${(L)lh}"
  info "Would set ComputerName='$pretty'  LocalHostName='$lh'  HostName='$hn'"
  if (( DRY_RUN )); then
    DRY_CHANGES+="scutil --set ComputerName $pretty / LocalHostName $lh / HostName $hn"
    info "[dry-run] would run sudo scutil --set for ComputerName, LocalHostName and HostName"
    return 0
  fi
  if ! confirm_typed "change this Mac's computer name to $pretty" \
      "This runs: sudo scutil --set ComputerName '$pretty'; sudo scutil --set LocalHostName '$lh'; sudo scutil --set HostName '$hn'. Other devices will see $(normalize_name "$lh").local. Undo with the same commands and the old names ($LOCAL_COMPUTER / $LOCAL_HOSTNAME)."; then
    printf '\n  Cancelled the local rename.\n'
    exit 3
  fi
  must_scutil ComputerName "$pretty"
  must_scutil LocalHostName "$lh"
  must_scutil HostName "$hn"
  local newshort; newshort="$(normalize_name "$lh")"
  if host_in_list "$LOCAL_SHORT" && [[ "$LOCAL_SHORT" != "$newshort" ]]; then
    if [[ -z "$CLI_RENAME_OLD" ]]; then
      info "Updating the member list: $LOCAL_SHORT -> $newshort"
      if is_receive_only "$LOCAL_SHORT"; then
        remove_host_from_list "$LOCAL_SHORT"
        add_host "$newshort"
        RECEIVE_ONLY[$newshort]=1
      else
        remove_host_from_list "$LOCAL_SHORT"
        add_host "$newshort"
      fi
      drop_known_host "$LOCAL_SHORT"
      CLI_RENAME_OLD="$LOCAL_SHORT"
      CLI_RENAME_NEW="$newshort"
    fi
  fi
  detect_local
}

# ----------------------------- dry run ---------------------------------------
dry_run_main() {
  section "Dry run: the full plan (nothing is changed)"
  detect_local
  resolve_key 2>/dev/null || true
  info "This Mac: $LOCAL_SHORT ($LOCAL_COMPUTER). User: $MESH_USER. Key: ${KEY:-"(none yet)"}"
  info "Members: ${HOSTS[*]:-(none)}"
  local h
  for h in "${HOSTS[@]}"; do
    info "  $(fqdn "$h") $(is_receive_only "$h" && echo receive-only || echo full)$([[ "$h" == "$LOCAL_SHORT" ]] && echo "  [this Mac]")"
  done
  local p n=0
  for p in "${PHASES[@]}"; do
    n=$((n+1))
    print_plan_box "$p" "$n"
    phase_details "$p"
  done

  section "Per-host changes (preview)"
  CUR_PHASE="local-access"; phase_local-access || true
  CUR_PHASE="bootstrap";    phase_bootstrap || true
  CUR_PHASE="collect";      phase_collect || true
  CUR_PHASE="distribute";   phase_distribute || true
  CUR_PHASE="persist";      phase_persist || true
  CUR_PHASE="verify";       phase_verify || true

  if (( ${#DRY_CHANGES} )); then
    printf '\n  Planned changes:\n'
    local c
    for c in "${DRY_CHANGES[@]}"; do info "- $c"; done
  else
    info "No file changes planned (everything already matches, or members were not reachable)."
  fi
  printf '\n  %sDry run finished: nothing was changed.%s Run without --dry-run to do it (you confirm each phase).\n' "$C_GREEN" "$C_RESET"
}

# ----------------------------- host-arg application --------------------------
apply_host_args() {
  local n
  if [[ -n "$CLI_HOSTS" ]]; then
    HOSTS=()
    RECEIVE_ONLY=()
    split_names "$CLI_HOSTS" || exit 2
    for n in "${_SPLIT_NAMES[@]}"; do add_host "$n"; done
  fi
  if (( CLI_RECEIVE_SET )); then
    RECEIVE_ONLY=()
    if [[ "${(L)CLI_RECEIVE}" != "none" && -n "$CLI_RECEIVE" ]]; then
      split_names "$CLI_RECEIVE" || exit 2
      for n in "${_SPLIT_NAMES[@]}"; do
        host_in_list "$n" || add_host "$n"
        RECEIVE_ONLY[$n]=1
      done
    fi
  else
    split_names "$DEF_RECEIVE_ONLY" || exit 2
    for n in "${_SPLIT_NAMES[@]}"; do
      if host_in_list "$n"; then
        RECEIVE_ONLY[$n]=1
      fi
    done
  fi
  if [[ -n "$CLI_ADD" ]]; then
    n="$(normalize_name "$CLI_ADD")"
    valid_name "$n" || { printf 'Invalid name for --add: %s\n' "$CLI_ADD" >&2; exit 2; }
    add_host "$n"
  fi
  if [[ -n "$CLI_REMOVE" ]]; then
    n="$(normalize_name "$CLI_REMOVE")"
    host_in_list "$n" || { printf '%s is not in the member list.\n' "$n" >&2; exit 2; }
  fi
  if [[ -n "$CLI_RENAME_OLD" ]]; then
    CLI_RENAME_OLD="$(normalize_name "$CLI_RENAME_OLD")"
    CLI_RENAME_NEW="$(normalize_name "$CLI_RENAME_NEW")"
    valid_name "$CLI_RENAME_NEW" || { printf 'Invalid new name: %s\n' "$CLI_RENAME_NEW" >&2; exit 2; }
    host_in_list "$CLI_RENAME_OLD" || { printf '%s is not in the member list.\n' "$CLI_RENAME_OLD" >&2; exit 2; }
    if host_in_list "$CLI_RENAME_NEW"; then
      printf '%s is already in the member list.\n' "$CLI_RENAME_NEW" >&2; exit 2
    fi
  fi
}

commit_list_edits() {
  local n
  if [[ -n "$CLI_REMOVE" ]]; then
    n="$(normalize_name "$CLI_REMOVE")"
    if (( DRY_RUN )); then
      info "[dry-run] would remove $n from the list and from every member's marked blocks"
    else
      if ! confirm_typed "remove $n from the mesh" \
          "This deletes $n from the saved list and from the marked blocks in ~/.ssh/config and authorized_keys on every reachable member. Keys outside the marked blocks are left alone (including $BOX_KEY_COMMENT). Undo by running --add $n and updating keys again."; then
        exit 3
      fi
    fi
    remove_host_from_list "$n"
    drop_known_host "$n"
  fi
  if [[ -n "$CLI_RENAME_OLD" ]]; then
    if (( DRY_RUN )); then
      info "[dry-run] would rename $CLI_RENAME_OLD -> $CLI_RENAME_NEW on every member"
    else
      if ! confirm_typed "rename $CLI_RENAME_OLD to $CLI_RENAME_NEW in the mesh" \
          "The old name is dropped from every member's marked blocks and known_hosts; the new name is added. This does not change the Mac's own ComputerName unless you also pass --set-local-name."; then
        exit 3
      fi
    fi
    local was_ro=0
    is_receive_only "$CLI_RENAME_OLD" && was_ro=1
    remove_host_from_list "$CLI_RENAME_OLD"
    add_host "$CLI_RENAME_NEW"
    (( was_ro )) && RECEIVE_ONLY[$CLI_RENAME_NEW]=1
    REACH_AS[$CLI_RENAME_NEW]="$CLI_RENAME_OLD"
    drop_known_host "$CLI_RENAME_OLD"
    info "Will reach $CLI_RENAME_NEW at $(fqdn "$CLI_RENAME_OLD") until that Mac's own name is changed (use --set-local-name on it)."
  fi
}

remap_renamed_key() {
  [[ -n "$CLI_RENAME_OLD" ]] || return 0
  local old new
  old="$(normalize_name "$CLI_RENAME_OLD")"
  new="$(normalize_name "$CLI_RENAME_NEW")"
  if [[ -n "${HOST_PUBKEYS[$old]:-}" && -z "${HOST_PUBKEYS[$new]:-}" ]]; then
    HOST_PUBKEYS[$new]="${HOST_PUBKEYS[$old]}"
  fi
}

# ----------------------------- main ------------------------------------------
run_phase() {
  local p=$1 n=$2 rc=0
  CUR_PHASE=$p
  section "Phase $n/${#PHASES[@]}: $(phase_title "$p")"
  confirm_phase "$p" "$n" || rc=$?
  if (( rc == 1 )); then
    warn "Skipped phase $p (you chose n). Later phases may need it; run the script again to do it."
    return 0
  fi
  if (( rc == 2 )); then
    info "Verify-only for this phase: no changes."
    phase_details "$p"
    return 0
  fi
  "phase_${p}" || return 1
}

# --- start ---
setup_runtime
# Traps must be set in the main script. A zsh EXIT trap set inside a function
# runs when that function returns, which would delete $TMPD immediately.
trap 'on_signal INT' INT
trap 'on_signal TERM' TERM
trap '[[ -n "${TMPD:-}" && "${ZSH_SUBSHELL:-0}" -eq 0 ]] && rm -rf "$TMPD"' EXIT

load_hosts_file || true
apply_host_args

section "mac-ssh-mesh v$SCRIPT_VERSION ($MODE)"

case "$MODE" in
  dryrun)
    commit_list_edits
    detect_local
    [[ -n "$CLI_SET_LOCAL" ]] && do_set_local_name "$CLI_SET_LOCAL"
    dry_run_main
    exit 0
    ;;
  repair)
    detect_local
    resolve_key
    CUR_PHASE=preflight; phase_preflight
    section "Repair: restore key login where it was lost"
    CUR_PHASE=bootstrap; phase_bootstrap
    CUR_PHASE=verify;    phase_verify
    info "Repair done. Now run the script normally (without --repair) to finish writing every Mac's files."
    if (( VERIFY_FAILS > 0 || UNREACHABLE > 0 )); then exit 1; fi
    exit 0
    ;;
  verify)
    detect_local
    foundk="$(find_default_key 2>/dev/null || true)"
    if [[ -n "$CLI_KEY" || -n "$foundk" ]]; then
      resolve_key
    fi
    CUR_PHASE=preflight; phase_preflight
    CUR_PHASE=verify;    phase_verify
    if (( VERIFY_FAILS > 0 || UNREACHABLE > 0 )); then exit 1; fi
    exit 0
    ;;
esac

commit_list_edits
detect_local
if [[ -n "$CLI_SET_LOCAL" ]]; then
  do_set_local_name "$CLI_SET_LOCAL"
fi

idx=0
for p in "${PHASES[@]}"; do
  idx=$((idx+1))
  run_phase "$p" "$idx" || exit 1
  if [[ "$p" == collect ]]; then remap_renamed_key; fi
done

if (( VERIFY_FAILS > 0 || UNREACHABLE > 0 )); then
  err "Finished with failures (verification FAIL=$VERIFY_FAILS, unreachable=$UNREACHABLE). See the report and $LOG_FILE."
  exit 1
fi
if (( STEP_WARNINGS > 0 )); then
  warn "Finished with $STEP_WARNINGS warning(s). The mesh is usable; read the notes above."
fi
ok "Done. Try:  ssh $MESH_USER@$(fqdn "${HOSTS[1]:-$LOCAL_SHORT}") hostname"
exit 0
