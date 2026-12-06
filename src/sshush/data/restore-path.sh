#!/bin/bash
# shellcheck disable=SC2088,SC2016,SC2012
# restore-path.sh — bring back the PATH (and, with --all-env, the tool set-up
# such as pyenv/nvm/cargo/GOPATH/JAVA_HOME) that your earlier zsh and fish
# configs had, after setup-terminal.sh replaced or bypassed them.
#
# Safe: it only READS your old files (it never runs them), previews with
# --dry-run, backs up every file before changing it, and is idempotent.
# Bash 3.2 compatible (macOS /bin/bash); needs /bin/zsh.
set -euo pipefail

RP_VERSION="1.3.0"
RP_NAME="${RP_DISPLAY_NAME:-$(basename "$0")}"

rp_usage() {
  cat <<EOF
restore-path.sh ${RP_VERSION} — restore PATH settings from your earlier zsh and fish configs

USAGE
  ${RP_NAME} [--dry-run] [--all-env] [--backup NAME|DIR] [--yes]
  ${RP_NAME} --list | --check | --help

WHAT IT DOES
  1. Picks the newest backup in ~/.config/terminal-setup/backups/*/ whose .zshrc
     still has your own PATH/env lines (or the one given with --backup), plus the
     other shell files saved there (.zshenv, .zprofile, .zlogin, .profile,
     .bash_profile) and every file the old .zshrc sourced. It also reads your fish
     config: ~/.config/fish/config.fish, conf.d/*.fish and fish_variables
     (fish_user_paths, exported universal variables).
  2. Extracts PATH changes: export PATH=..., PATH=...:\$PATH, path=(...),
     path+=..., brew shellenv, ~/.cargo/env, pyenv/rbenv/... shims; for fish:
     fish_add_path, set -gx PATH ..., set -U fish_user_paths ...,
     'contains ...; or set PATH ...'. Their order and prepend/append are kept.
  3. Writes ~/.config/terminal-setup/path.zsh: duplicates removed, only
     directories that exist (missing ones are listed, commented out), entries
     already set by your current ~/.zshenv/.zprofile/.zshrc skipped.
     It is sourced from a managed block at the end of ~/.zshenv (every zsh,
     including 'ssh host command') and again at the end of ~/.zprofile, because
     macOS's path_helper (/etc/zprofile) reorders PATH after ~/.zshenv.
  4. Shows the environment and tool-init lines it found (exports such as
     GOPATH/JAVA_HOME/NVM_DIR, eval "\$(pyenv init -)", nvm.sh, mise, direnv,
     conda, ...; fish versions translated to zsh). With --all-env they are
     written to ~/.config/terminal-setup/env.zsh, sourced from ~/.zshrc.
  5. Compares the PATH of a fresh login shell before and after.

OPTIONS
  --dry-run        Show everything it would do (incl. the new PATH), change nothing.
  --all-env        Also restore the exports and tool-init lines (env.zsh).
  --backup X       Use this backup (a folder name from --list, or a path).
  --yes, -y        Don't ask for confirmation.
  --list           List the backups and which ones contain PATH settings.
  --check          Check that every directory from the old PATH that exists on
                   this Mac is on a new login shell's PATH (exit 1 if not).
  --no-color       Plain output.
  -h, --help       This help.

UNDO
  Every changed file is saved first in ~/.config/terminal-setup/backups/<time>-restore-path/.
  Or delete the 'terminal-setup:path' block from ~/.zshenv and ~/.zprofile
  (and 'terminal-setup:env' from ~/.zshrc).
EOF
}

RP_DRY=0; RP_YES=0; RP_ALLENV=0; RP_PICK=""; RP_LIST=0; RP_CHECK=0; RP_EXPECT=0
RP_SETUP=""; RP_EMB=0; RP_NOZSHRC=0; RP_BKRUN=""; RP_EXCL=""; RP_EMIT=""; RP_LOG=""; RP_COLOR=auto
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) RP_DRY=1 ;;
    --yes|-y) RP_YES=1 ;;
    --all-env) RP_ALLENV=1 ;;
    --backup) shift; [ $# -gt 0 ] || { echo "--backup needs a backup name or folder" >&2; exit 2; }; RP_PICK="$1" ;;
    --backup=*) RP_PICK="${1#--backup=}" ;;
    --list) RP_LIST=1 ;;
    --check) RP_CHECK=1 ;;
    --no-color) RP_COLOR=never ;;
    -h|--help) rp_usage; exit 0 ;;
    # internal (used by setup-terminal.sh)
    --expect) RP_EXPECT=1 ;;
    --setup) shift; RP_SETUP="${1:-}" ;;
    --embedded) RP_EMB=1 ;;
    --no-zshrc) RP_NOZSHRC=1 ;;
    --backup-dir) shift; RP_BKRUN="${1:-}" ;;
    --exclude-backup) shift; RP_EXCL="${1:-}" ;;
    --emit) shift; RP_EMIT="${1:-}" ;;
    --log) shift; RP_LOG="${1:-}" ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done
case "$RP_SETUP" in ""|merge|replace) ;; *) echo "--setup must be merge or replace" >&2; exit 2 ;; esac

if [ "$RP_COLOR" = auto ] && [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  R_G=$'\033[38;5;77m'; R_Y=$'\033[38;5;178m'; R_R=$'\033[38;5;203m'; R_B=$'\033[38;5;75m'; R_P=$'\033[38;5;183m'; R_D=$'\033[2m'; R_0=$'\033[0m'; R_BOLD=$'\033[1m'
else
  R_G=''; R_Y=''; R_R=''; R_B=''; R_P=''; R_D=''; R_0=''; R_BOLD=''
fi
rlog() { if [ -n "$RP_LOG" ]; then printf '%s\n' "$*" >>"$RP_LOG" 2>/dev/null || true; fi; }
r_ok()   { printf '   %s✓%s %s\n' "$R_G" "$R_0" "$*"; rlog "ok: $*"; }
r_warn() { printf '   %s!%s %s\n' "$R_Y" "$R_0" "$*"; rlog "warn: $*"; }
r_err()  { printf '   %s✗%s %s\n' "$R_R" "$R_0" "$*" >&2; rlog "error: $*"; }
r_info() { printf '   %s•%s %s\n' "$R_B" "$R_0" "$*"; rlog "info: $*"; }
r_dry()  { printf '   %s~ [dry-run]%s %s\n' "$R_P" "$R_0" "$*"; rlog "dry: $*"; }
r_head() { if [ "$RP_EMB" -eq 0 ]; then printf '\n%s%s%s\n' "$R_BOLD" "$*" "$R_0"; fi; }
r_die()  { r_err "$*"; exit 1; }
r_short() { case "$1" in "$HOME"/*) printf '~/%s' "${1#"$HOME"/}" ;; *) printf '%s' "$1" ;; esac; }

[ -x /bin/zsh ] || r_die "/bin/zsh is missing"
if [ -z "${HOME:-}" ] || [ ! -d "$HOME" ]; then r_die "HOME is not set"; fi
if [ "$(id -u)" -eq 0 ] && [ "$RP_EMB" -eq 0 ]; then r_die "Run this as yourself, not with sudo."; fi

ME="$(id -un)"
ZD="${ZDOTDIR:-$HOME}"
ZREL=""; case "$ZD" in "$HOME") ZREL="" ;; "$HOME"/*) ZREL="${ZD#"$HOME"/}/" ;; *) ZREL="_abs${ZD}/" ;; esac
ST="$HOME/.config/terminal-setup"
BKROOT="$ST/backups"
PATHF="$ST/path.zsh"
ENVF="$ST/env.zsh"
FISHD="${XDG_CONFIG_HOME:-$HOME/.config}/fish"
RTS="$(date +%Y%m%d-%H%M%S)"
RTMP="$(mktemp -d "${TMPDIR:-/tmp}/restore-path.XXXXXX")"
trap 'rm -rf "$RTMP"' EXIT
R_CHANGES=0; R_BACKUPS=0; R_BKDIR="${RP_BKRUN:-$BKROOT/$RTS-restore-path}"

# --- helpers --------------------------------------------------------------------
# strip_managed <file>: the file without terminal-setup blocks and disabled lines
strip_managed() {
  awk '
    skip { if (index($0, "# <<< terminal-setup:") == 1) skip = 0; next }
    index($0, "# >>> terminal-setup:") == 1 { skip = 1; next }
    index($0, "#[terminal-setup]") == 1 { next }
    { print }' "$1" 2>/dev/null || true
}
# has_pathish <file>: does it still contain user PATH / env / tool-init lines?
has_pathish() {
  [ -f "$1" ] || return 1
  strip_managed "$1" | grep -v '^[[:space:]]*#' | \
    grep -Eq '(^|[^A-Za-z0-9_])(PATH|path)\+?=|fish_add_path|eval[[:space:]]|(^|[;&[:space:]])(source|\.)[[:space:]]|export[[:space:]]+[A-Z_][A-Z0-9_]*='
}
backups_newest_first() {
  [ -d "$BKROOT" ] || return 0
  ls -1 "$BKROOT" 2>/dev/null | sort -r || true
}
pick_backup() { # -> prints the backup dir (or nothing)
  local n d
  for n in $(backups_newest_first); do
    case "$n" in *-restore-path) continue ;; esac
    if [ -n "$RP_EXCL" ] && [ "$n" = "$RP_EXCL" ]; then continue; fi
    d="$BKROOT/$n"
    if has_pathish "$d/${ZREL}.zshrc"; then printf '%s\n' "$d"; return 0; fi
  done
  return 0
}
tmo() { perl -e 'alarm shift; exec @ARGV or exit 127' "$@"; }
# login_path [zdotdir]: PATH of a brand-new login+interactive zsh (clean environment)
login_path() {
  local -a e
  e=(HOME="$HOME" USER="$ME" LOGNAME="$ME" SHELL=/bin/zsh TERM="${TERM:-xterm-256color}" PATH=/usr/bin:/bin:/usr/sbin:/sbin TMPDIR="${TMPDIR:-/tmp}" LANG="${LANG:-en_US.UTF-8}")
  if [ -n "${1:-}" ]; then e+=(ZDOTDIR="$1"); fi
  (cd "$HOME" && tmo 40 env -i "${e[@]}" /bin/zsh -lic 'print -r -- "@@TSPATH@@${(j.:.)path}"' </dev/null 2>/dev/null) | \
    sed -n 's/^@@TSPATH@@//p' | tail -n 1 || true
}
# noninteractive_path: PATH of 'ssh host command' (zsh -c: only ~/.zshenv)
noninteractive_path() {
  (cd "$HOME" && tmo 20 env -i HOME="$HOME" USER="$ME" LOGNAME="$ME" SHELL=/bin/zsh PATH=/usr/bin:/bin:/usr/sbin:/sbin /bin/zsh -c 'print -r -- "@@TSPATH@@${(j.:.)path}"' </dev/null 2>/dev/null) | \
    sed -n 's/^@@TSPATH@@//p' | tail -n 1 || true
}
rp_backup() { # <file>
  local f="$1" rel dest
  case "$f" in "$HOME"/*) rel="${f#"$HOME"/}" ;; *) rel="_abs${f}" ;; esac
  dest="$R_BKDIR/$rel"
  if [ -e "$dest" ]; then return 0; fi
  mkdir -p "$(dirname "$dest")"
  cp -p "$f" "$dest"
  R_BACKUPS=$((R_BACKUPS + 1))
  rlog "backup: $f -> $dest"
}
rp_real() { # resolve symlinks
  local p="$1" t n=0
  while [ -L "$p" ]; do
    t="$(readlink "$p")"; case "$t" in /*) p="$t" ;; *) p="$(dirname "$p")/$t" ;; esac
    n=$((n + 1)); [ "$n" -lt 40 ] || return 1
  done
  printf '%s\n' "$p"
}
# rp_install <label> <dest> <new>: write if different, backing up first
rp_install() {
  local label="$1" dest="$2" new="$3" real mode tmp
  real="$(rp_real "$dest")" || r_die "$label: too many symlinks at $dest"
  if [ -f "$real" ] && cmp -s "$new" "$real"; then r_ok "$label is up to date ($(r_short "$dest"))"; return 0; fi
  if [ "$RP_DRY" -eq 1 ]; then
    if [ -f "$real" ]; then
      r_dry "$label would be updated ($(r_short "$dest")):"
      diff -u "$real" "$new" | sed -n '3,60p' | sed 's/^/        /' || true
    else
      r_dry "$label would be created ($(r_short "$dest"))"
    fi
    return 0
  fi
  mode=644
  if [ -f "$real" ]; then if [ "$(uname -s)" = Darwin ]; then mode="$(stat -f '%Lp' "$real")"; else mode="$(stat -c '%a' "$real")"; fi; rp_backup "$real"; fi
  mkdir -p "$(dirname "$real")"
  tmp="$(dirname "$real")/.$(basename "$real").restore-path.$$"
  cp "$new" "$tmp"; chmod "$mode" "$tmp"; mv -f "$tmp" "$real"
  R_CHANGES=$((R_CHANGES + 1))
  r_ok "$label written ($(r_short "$dest"))"
}
# block text for a sourced managed file
block_text() { # <name> <file-expr> <comment>
  printf '# >>> terminal-setup:%s >>> (managed by setup-terminal.sh / restore-path.sh)\n' "$1"
  printf '# %s\n' "$3"
  printf 'if [[ -r "%s" ]]; then source "%s"; fi\n' "$2" "$2"
  printf '# <<< terminal-setup:%s <<<\n' "$1"
}
# put_block <file> <name> <blockfile|''> <mode bottom|after-main> <out>
put_block() {
  local f="$1" name="$2" blk="$3" where="$4" out="$5" rest="$RTMP/rest.$$"
  if [ -f "$f" ]; then
    awk -v s="# >>> terminal-setup:${name} >>>" -v e="# <<< terminal-setup:${name} <<<" '
      skip { if (index($0, e) == 1) skip = 0; next }
      index($0, s) == 1 { if (held) held = 0; skip = 1; next }
      { if (held) print ""; held = 0
        if ($0 == "") { held = 1; next }
        print }
      END { if (held) print "" }' "$f" >"$rest"
  else
    : >"$rest"
  fi
  if [ -z "$blk" ]; then cp "$rest" "$out"; return 0; fi
  if [ "$where" = after-main ] && grep -q '^# <<< terminal-setup:main <<<' "$rest"; then
    awk -v blk="$blk" '
      { print }
      index($0, "# <<< terminal-setup:main <<<") == 1 { print ""; while ((getline l < blk) > 0) print l; close(blk) }' "$rest" >"$out"
  else
    { cat "$rest"
      if [ -s "$rest" ] && [ -n "$(tail -n 1 "$rest" | tr -d '[:space:]')" ]; then echo; fi
      cat "$blk"; } >"$out"
  fi
}

write_engine() {
  cat >"$1" <<'PATHX_ENGINE_EOF'
# pathx: read-only extraction of PATH, environment and tool-init settings from
# old zsh/sh and fish configs. It never runs user code: files are tokenised with
# zsh's own lexer (${(z)...}) and only recognised forms are carried over.
# usage: zsh -f pathx.zsh <home> <sources-list> <outdir> <bkdir-or-empty>
#   sources-list lines: role<TAB>kind<TAB>file<TAB>label
#   role = old (carry over) | live (already loaded: don't duplicate)
#   kind = zsh | fish | fishvars
emulate -R zsh
setopt extendedglob
H=$1 LIST=$2 OUT=$3 BKDIR=${4:-}
typeset -gA VARS LIVE_DIR LIVE_ENV LIVE_HOOK LIVE_SRC SEEN_FILE ORIGIN IGN
typeset -ga ZL FUP FL ENVL NOTES REP SYSD
typeset -g ROLE STREAM DEPTH=0
VARS[HOME]=$H
BREWP=/usr/local; [[ -d /opt/homebrew ]] && BREWP=/opt/homebrew
[[ -n ${TERMINAL_SETUP_BREW_PREFIX:-} ]] && BREWP=$TERMINAL_SETUP_BREW_PREFIX
ZL=(@BASE@); FL=(@BASE@); FUP=()
# macOS's base directories (/etc/paths): never carried, they're always there.
# (/etc/paths.d entries such as Homebrew's are kept: path_helper appends them
# after the system directories, so the old order has to be restored.)
local f d
for f in /etc/paths; do
  [[ -r $f ]] || continue
  while IFS= read -r d || [[ -n $d ]]; do [[ -n ${d// /} ]] && SYSD+=("$d"); done <"$f"
done
SYSD+=(/usr/bin /bin /usr/sbin /sbin)
if [[ -r $H/.config/terminal-setup/path-ignore ]]; then
  while IFS= read -r d || [[ -n $d ]]; do
    d=${d%%[[:space:]]#}; d=${d##[[:space:]]#}
    [[ -z $d || $d == \#* ]] && continue
    d=${d/#\~/$H}; d=${d/#\$HOME/$H}; IGN[$d]=1
  done <"$H/.config/terminal-setup/path-ignore"
fi

rep() { REP+=("${(pj:\t:)@}"); }

# ---- expansion ---------------------------------------------------------------
# xp <string>: REPLY = expanded value; returns 1 if it can't be resolved statically
xp() {
  local s=$1 n v
  s=${s//\$\{HOME\}/$H}; s=${s//\$HOME/$H}
  [[ $s == \~ ]] && s=$H
  [[ $s == \~/* ]] && s=$H/${s#\~/}
  s=${s//\$\(go env GOPATH\)/${VARS[GOPATH]:-$H/go}}
  s=${s//\`go env GOPATH\`/${VARS[GOPATH]:-$H/go}}
  if [[ $s == (#b)(*)\$\((/[^\)]#/|)brew\ --prefix\ ([A-Za-z0-9@._+-]##)\)(*) ]]; then s=$match[1]$BREWP/opt/$match[3]$match[4]; fi
  if [[ $s == (#b)(*)\$\((/[^\)]#/|)brew\ --prefix\)(*) ]]; then s=$match[1]$BREWP$match[3]; fi
  if [[ $s == (#b)(*)\((/[^\)]#/|)brew\ --prefix\)(*) ]]; then s=$match[1]$BREWP$match[3]; fi
  local guard=0
  while [[ $s == (#b)(*)\$\{([A-Za-z_][A-Za-z0-9_]#)(:-([^\}]#)|)\}(*) ]] && (( guard++ < 20 )); do
    n=$match[2]; v=${VARS[$n]-}
    if [[ -z $v && -n $match[3] ]]; then v=$match[4]; v=${v/#\~/$H}; v=${v//\$HOME/$H}; fi
    [[ -z $v ]] && { REPLY=$1; return 1 }
    s=$match[1]$v$match[5]
  done
  guard=0
  while [[ $s == (#b)(*)\$([A-Za-z_][A-Za-z0-9_]#)(*) ]] && (( guard++ < 20 )); do
    n=$match[2]; v=${VARS[$n]-}
    [[ -z $v ]] && { REPLY=$1; return 1 }
    s=$match[1]$v$match[3]
  done
  REPLY=$s
  [[ $s == *(\$|\`|\(|\))* ]] && return 1
  return 0
}
# hx <expanded>: REPLY = shell expression ("$HOME/..." when under the home folder)
hx() {
  local s=$1
  s=${s//\\/\\\\}; s=${s//\"/\\\"}; s=${s//\`/\\\`}; s=${s//\$/\\\$}
  if [[ $1 == $H ]]; then REPLY='"$HOME"'
  elif [[ $1 == $H/* ]]; then REPLY="\"\$HOME/${s#$H/}\""
  else REPLY="\"$s\""; fi
}
sp() { if [[ $1 == $H/* ]]; then REPLY="~/${1#$H/}"; else REPLY=$1; fi }

# ---- PATH operations on the current stream -------------------------------------
# padd <mode pre|post|set> <origin> <entries...> (expanded; @BASE@ = existing PATH)
padd() {
  local mode=$1 o=$2 e; shift 2
  local -a xs=() ; for e in "$@"; do [[ -n $e ]] && xs+=("${e%/}"); [[ $e == / ]] && xs[-1]=/; done
  for e in $xs; do [[ $e == @BASE@ ]] || : ${ORIGIN[$e]:=$o}; done
  if [[ $ROLE == live ]]; then for e in $xs; do [[ $e == @BASE@ ]] || LIVE_DIR[$e]=$o; done; return; fi
  case $STREAM:$mode in
    zsh:pre)  ZL=($xs $ZL) ;;
    zsh:post) ZL=($ZL $xs) ;;
    zsh:mid)  ;;
    fish:pre) FL=($xs $FL) ;;
    fish:post) FL=($FL $xs) ;;
    fup:pre)  FUP=($xs $FUP) ;;
    fup:post) FUP=($FUP $xs) ;;
  esac
}
# pathval <origin> <list-of-items>: an assignment PATH=items (items may contain @BASE@)
pathval() {
  local o=$1; shift
  local -a it=("$@") pre=() post=() ; local seen=0 e
  for e in $it; do
    if [[ $e == @BASE@ ]]; then seen=1; continue; fi
    if (( seen )); then post+=("$e"); else pre+=("$e"); fi
  done
  if (( ! seen )); then
    local -a keep=(); for e in $pre; do (( ${SYSD[(Ie)$e]} )) || keep+=("$e"); done
    pre=($keep)
    (( $#pre )) && [[ $ROLE == old ]] && rep NOTE "sets PATH without \$PATH; its own entries are kept in front of the system PATH" "$o"
  fi
  (( $#pre )) && padd pre "$o" $pre
  (( $#post )) && padd post "$o" $post
}
# pitem <raw-item> <origin>: REPLY = expanded entry or @BASE@; return 1 if dynamic
pitem() {
  local r=$1
  if [[ $r == (\$PATH|\$\{PATH\}|\$path|\$\{path\}|\$\{path\[@\]\}|\"\$path\[@\]\"|\$fish_user_paths) ]]; then REPLY=@BASE@; return 0; fi
  if xp "$r"; then REPLY=$REPLY; return 0; fi
  [[ $ROLE == old ]] && rep DYN "$r" "$2"
  return 1
}

# ---- environment and hooks ---------------------------------------------------------
envok() { # name -> 0 if it is worth carrying
  [[ $1 == [A-Z_][A-Z0-9_]# ]] || return 1
  [[ $1 == (PATH|MANPATH|INFOPATH|FPATH|ZSH|ZSH_*|ZDOTDIR|POWERLEVEL9K_*|P9K_*|PS[1-4]|PROMPT*|RPROMPT|RPS1|TERM|COLORTERM|LSCOLORS|LS_COLORS|CLICOLOR*|HIST*|SAVEHIST|DISABLE_*|ENABLE_CORRECTION|COMPLETION_WAITING_DOTS|HYPHEN_INSENSITIVE|CASE_SENSITIVE|UPDATE_ZSH_DAYS|SHELL|HOME|USER|LOGNAME|PWD|OLDPWD|STARSHIP_*|SPACESHIP_*|TERMINAL_SETUP_*|HOMEBREW_PREFIX|HOMEBREW_CELLAR|HOMEBREW_REPOSITORY|fish_*|__*) ]] && return 1
  return 0
}
# envline <name> <zsh-assignment-line> <origin> [exported 0|1]
envline() {
  local n=$1 l=$2 o=$3
  if [[ $ROLE == live ]]; then LIVE_ENV[$n]=$o; return; fi
  ENVL+=("E	$n	$l	$o")
}
# hook <key> <zsh-line> <origin>
hook() {
  if [[ $ROLE == live ]]; then LIVE_HOOK[$1]=$3; return; fi
  ENVL+=("H	$1	$2	$3")
}
envnote() { [[ $ROLE == old ]] && ENVL+=("N	-	$1	$2"); }
shims() { # <tool> <default-root>  add <root>/shims (and asdf's bin) to PATH
  local root=${VARS[${(U)1}_ROOT]:-$2} o=$3
  [[ $1 == asdf ]] && root=${VARS[ASDF_DATA_DIR]:-$2}
  padd pre "$o" "$root/shims"
}
guardcmd() { # <cmd> -> REPLY = condition
  if [[ $1 == /* ]]; then REPLY="[[ -x ${(qq)1} ]]"; else REPLY="(( \$+commands[$1] ))"; fi
}

# A tool's init command (as zsh words, already translated to zsh).
inithook() { # <origin> <words...>
  local o=$1; shift
  local -a c=("$@"); local cmd=${(Q)c[1]} base=${${(Q)c[1]}:t} line
  [[ $cmd == \\* ]] && cmd=${cmd#\\}
  case $base in
    brew)
      if (( ${c[(I)shellenv]} )); then
        local p=$BREWP; [[ $cmd == /* ]] && p=${cmd:h:h}
        padd pre "$o" "$p/bin" "$p/sbin"; return 0
      fi ;;
    path_helper) return 0 ;;
    (starship|oh-my-posh|spaceship|pure)
      [[ $ROLE == old ]] && rep SKIP "$base prompt (Powerlevel10k is the prompt now)" "$o"; return 0 ;;
  esac
  line="eval \"\$(${(j: :)c})\""
  guardcmd "$cmd"
  case $base in
    pyenv|rbenv|nodenv|goenv|jenv|plenv|phpenv)
      if (( ${c[(I)init]} )); then
        shims $base "$H/.$base" "$o"
        (( ${c[(I)--path]} )) && return 0
      fi
      hook "$base${c[2]:+-${c[2]}}" "if $REPLY; then $line; fi" "$o" ;;
    direnv|zoxide|mise|rtx|fnm|atuin|mcfly|thefuck|fzf|conda|micromamba|mamba|frum|rbenv-*)
      if [[ $base == mise && -d $H/.local/share/mise/shims ]]; then padd post "$o" "$H/.local/share/mise/shims"; fi
      hook "$base" "if $REPLY; then $line; fi" "$o" ;;
    *) envnote "$line" "$o: unknown eval hook, not copied automatically" ;;
  esac
  return 0
}

# A sourced file (expanded path p, raw r).
srcfile() { # <origin> <raw> <kind zsh|fish>
  local o=$1 r=$2 k=$3 p e
  if ! xp "$r"; then
    [[ $ROLE == old ]] && envnote "source $r" "$o: sourced file with a dynamic name, not copied automatically"; return 0
  fi
  p=$REPLY
  [[ $ROLE == live ]] && LIVE_SRC[$p]=1
  hx "$p"; e=$REPLY
  case $p in
    */.cargo/env|*/.cargo/env.fish) padd pre "$o" "${p:h}/bin"; return 0 ;;
    */.local/bin/env|*/.local/bin/env.fish) padd pre "$o" "${p:h}"; return 0 ;;
    */nvm.sh) hook nvm "if [[ -s $e ]]; then source $e; fi" "$o"; return 0 ;;
    */nvm/bash_completion|*/.nvm/bash_completion) hook nvm-completion "if [[ -s $e ]]; then source $e; fi" "$o"; return 0 ;;
    */asdf.sh|*/asdf.fish)
      local sh=${p%.fish}; [[ $sh == *.sh ]] || sh=$sh.sh
      padd pre "$o" "${VARS[ASDF_DATA_DIR]:-$H/.asdf}/shims" "${sh:h}/bin"
      hx "$sh"; hook asdf "if [[ -r $REPLY ]]; then source $REPLY; fi" "$o"; return 0 ;;
    */sdkman-init.sh) hook sdkman "if [[ -s $e ]]; then source $e; fi" "$o"; return 0 ;;
    */.orbstack/shell/init*)
      hx "${p:h}/init.zsh"; hook orbstack "if [[ -r $REPLY ]]; then source $REPLY; fi" "$o"; return 0 ;;
    */.ghcup/env) padd pre "$o" "${p:h}/bin"; return 0 ;;
    */chruby.sh|*/chruby/auto.sh) hook "chruby-${p:t:r}" "if [[ -r $e ]]; then source $e; fi" "$o"; return 0 ;;
    */google-cloud-sdk/path.*.inc)
      padd pre "$o" "${p:h}/bin"; return 0 ;;
    */google-cloud-sdk/completion.*.inc)
      hx "${p:h}/completion.zsh.inc"; hook gcloud-completion "if [[ -r $REPLY ]]; then source $REPLY; fi" "$o"; return 0 ;;
    */.fzf.zsh|*/.fzf.bash) hx "${p:h}/.fzf.zsh"; hook fzf "if [[ -r $REPLY ]]; then source $REPLY; fi" "$o"; return 0 ;;
    */conda.fish|*/conda.sh)
      local cb=${p:h:h}/bin/conda; guardcmd "$cb"
      hook conda "if $REPLY; then eval \"\$(${(q)cb} shell.zsh hook)\"; fi" "$o"; return 0 ;;
    */oh-my-zsh.sh|*powerlevel*|*p10k*|*zsh-autosuggestions*|*zsh-syntax-highlighting*|*/.config/terminal-setup/*|*iterm2_shell_integration*|*/omf/init.fish|*/.zsh_aliases|*/.aliases) return 0 ;;
  esac
  [[ -f $p ]] || { [[ $ROLE == old ]] && rep MISSINGSRC "$p" "$o"; return 0; }
  (( DEPTH >= 3 )) && return 0
  # a prefer-backup copy when this is an old file
  local f=$p
  if [[ $ROLE == old && -n $BKDIR && $p == $H/* && -f $BKDIR/${p#$H/} ]]; then f=$BKDIR/${p#$H/}; fi
  sp "$p"
  if [[ $k == fish || $p == *.fish ]]; then
    (( DEPTH++ )); scan_fish "$f" "$REPLY"; (( DEPTH-- ))
  else
    (( DEPTH++ )); scan_zsh "$f" "$REPLY"; (( DEPTH-- ))
    [[ $ROLE == old && -z ${LIVE_SRC[$p]-} ]] && envnote "if [[ -r $e ]]; then source $e; fi" "$o: this file was sourced by your old config; its PATH lines are carried over above, the rest only if you uncomment this"
  fi
}

# ---- zsh / sh ------------------------------------------------------------------
zsh_assign() { # <origin> <exported 0|1> <word> [array words...]
  local o=$1 x=$2 w=$3; shift 3
  local n=${w%%(\+|)=*} op== v=${w#*=} raw r
  [[ $w == ${n}+=* ]] && op=+=
  if [[ $n == path ]]; then
    local -a items=()
    if [[ $v == '(' ]]; then
      for r in "$@"; do [[ $r == ')' ]] && break; pitem "${(Q)r}" "$o" && items+=("$REPLY"); done
    else
      pitem "${(Q)v}" "$o" && items+=("$REPLY")
    fi
    [[ $op == += ]] && items=(@BASE@ $items)
    pathval "$o" $items; return
  fi
  if [[ $n == PATH ]]; then
    local -a items=(); local uv=${(Q)v}
    [[ $op == += ]] && uv="\$PATH$uv"
    for r in "${(@s.:.)uv}"; do [[ -z $r ]] && continue; pitem "$r" "$o" && items+=("$REPLY"); done
    pathval "$o" $items; return
  fi
  [[ $n == [A-Za-z_][A-Za-z0-9_]# ]] || return
  if xp "${(Q)v}"; then VARS[$n]=$REPLY; fi
  envok "$n" || return
  raw=$w
  if [[ $raw == *(\$\(|\`)* ]]; then
    if [[ $raw != *(/usr/libexec/java_home|brew\ --prefix|go\ env\ GOPATH|xcrun\ )* ]]; then
      envnote "export $raw" "$o: runs a command, not copied automatically"; return
    fi
  fi
  if (( x )); then envline "$n" "export $raw" "$o"; else envline "$n" "$raw" "$o"; fi
}
zsh_segment() { # <origin> <words...>
  local o=$1; shift
  local -a w=("$@"); local i x=0
  # drop keywords / case labels in front
  while (( $#w )) && [[ $w[1] == (if|then|else|elif|do|while|until|\{|\(|\!|\}|fi|done|esac|time|noglob|builtin|command) ]]; do shift w; done
  if (( $#w )) && [[ $w[1] != *=\( && ${w[(I)\)]} -gt 0 && ${w[(I)\)]} -le 3 ]]; then w=(${w[${w[(i)\)]}+1,-1]}); fi
  (( $#w )) || return
  case $w[1] in
    export|typeset|declare|local|readonly|integer)
      [[ $w[1] == export ]] && x=1
      local -a rest=(${w[2,-1]})
      while (( $#rest )) && [[ $rest[1] == -* ]]; do [[ $rest[1] == -*x* ]] && x=1; shift rest; done
      for (( i = 1; i <= $#rest; i++ )); do
        if [[ $rest[i] == *=\( ]]; then zsh_assign "$o" $x "$rest[i]" ${rest[i+1,-1]}; break; fi
        [[ $rest[i] == [A-Za-z_]*=* ]] && zsh_assign "$o" $x "$rest[i]"
      done ;;
    [A-Za-z_]*=*)
      if [[ $w[1] == *=\( ]]; then zsh_assign "$o" 0 "$w[1]" ${w[2,-1]}; return; fi
      for i in $w; do [[ $i == [A-Za-z_]*(+|)=* ]] || return; done   # FOO=bar cmd: a command prefix
      for i in $w; do zsh_assign "$o" 0 "$i"; done ;;
    eval)
      local s=${(j: :)w[2,-1]} inner
      s=${(Q)s}
      if [[ $s == \$\(*\) ]]; then inner=${${s#\$\(}%\)}
      elif [[ $s == \`*\` ]]; then inner=${${s#\`}%\`}
      else [[ $ROLE == old ]] && envnote "${(j: :)w}" "$o: eval of something other than a command's output, not copied automatically"; return; fi
      inithook "$o" ${(z)inner} ;;
    source|.|\\.)
      [[ -n ${w[2]-} ]] && srcfile "$o" "${(Q)w[2]}" zsh ;;
  esac
}
scan_zsh() { # <file> <label>
  local file=$1 lab=$2 line buf= n=0 start=0 fdepth=0 conda=0 cblock=
  [[ -r $file ]] || return 0
  [[ -n ${SEEN_FILE[$ROLE:$file]-} ]] && return 0; SEEN_FILE[$ROLE:$file]=1
  while IFS= read -r line || [[ -n $line ]]; do
    (( n++ ))
    # managed blocks and lines we disabled
    [[ $line == '# >>> terminal-setup:zprofile >>>'* || $line == '# <<< terminal-setup:zprofile <<<'* ]] && continue  # (brew shellenv: parsed)
    if [[ $line == '# >>> terminal-setup:'* ]]; then fdepth=-1; continue; fi
    if (( fdepth == -1 )); then [[ $line == '# <<< terminal-setup:'* ]] && fdepth=0; continue; fi
    if [[ $line == '# >>> conda initialize >>>'* ]]; then conda=1; cblock=$line; start=$n; continue; fi
    if (( conda )); then
      cblock+=$'\n'$line
      if [[ $line == '# <<< conda initialize <<<'* ]]; then conda=0; hook conda "$cblock" "$lab:$start"; fi
      continue
    fi
    [[ $line == '#[terminal-setup]'* ]] && continue
    if [[ -n $buf ]]; then buf+=" $line"; else buf=$line; start=$n; fi
    if [[ $buf == *\\ && $buf != *\\\\ ]]; then buf=${buf%\\}; continue; fi
    line=$buf; buf=
    # skip function bodies (they don't run at startup)
    if (( fdepth > 0 )); then
      local t=${line//[^\{]/} u=${line//[^\}]/}; (( fdepth += $#t - $#u )); (( fdepth < 0 )) && fdepth=0; continue
    fi
    if [[ $line == [[:space:]]#(function[[:space:]]##[^[:space:]]##|[A-Za-z_][A-Za-z0-9_:.-]#[[:space:]]#\(\))[[:space:]]#(\{*|) ]]; then
      local t=${line//[^\{]/} u=${line//[^\}]/}; fdepth=$(( $#t - $#u )); (( fdepth < 0 )) && fdepth=0
      [[ $line != *\{* ]] && fdepth=1
      continue
    fi
    [[ $line == [[:space:]]#(\#*|) ]] && continue
    local -a tok=(${(Z+C+)line}) seg=()
    local tk=
    for tk in $tok ''; do
      if [[ -z $tk || $tk == (\;|\&\&|\|\||\||\&|\;\;|\;\&|\|\&) ]]; then
        (( $#seg )) && zsh_segment "$lab:$start" $seg
        seg=()
      else seg+=("$tk"); fi
    done
  done <"$file"
}

# ---- fish --------------------------------------------------------------------------
fish_val() { # <raw fish token> -> REPLY = zsh word (for exports); return 1 if untranslatable
  local t=${(Q)1}
  if [[ $t == \(*\) ]]; then
    if [[ $t == \((/usr/libexec/java_home|brew\ --prefix|/opt/homebrew/bin/brew\ --prefix|go\ env\ GOPATH)* ]]; then REPLY="\$${t}"; return 0; fi
    return 1
  fi
  [[ $t == *\(*\)* ]] && return 1
  [[ $t == \~ ]] && t='$HOME'; [[ $t == \~/* ]] && t="\$HOME/${t#\~/}"
  REPLY=$t
}
fish_set() { # <origin> <words after set>
  local o=$1; shift
  local -a w=("$@") vals=(); local x=0 U=0 app=0 pre=0 er=0 n t pth=0
  while (( $#w )) && [[ $w[1] == -* ]]; do
    case $w[1] in
      --export) x=1 ;; --universal) U=1 ;; --append) app=1 ;; --prepend) pre=1 ;; --erase|--query|--show|--names) er=1 ;;
      --path) pth=1 ;; --*) ;;
      -*) [[ $w[1] == -*x* ]] && x=1; [[ $w[1] == -*U* ]] && U=1; [[ $w[1] == -*a* ]] && app=1; [[ $w[1] == -*p* ]] && pre=1; [[ $w[1] == -*[eqSn]* ]] && er=1 ;;
    esac
    shift w
  done
  (( er )) && return
  n=${w[1]-}; [[ -z $n ]] && return; vals=(${w[2,-1]})
  if [[ $n == (PATH|fish_user_paths) ]]; then
    local -a items=(); local base=PATH
    [[ $n == fish_user_paths ]] && base=fish_user_paths
    for t in $vals; do
      t=${(Q)t}
      if [[ $t == \$$base ]]; then items+=(@BASE@); continue; fi
      pitem "$t" "$o" && items+=("$REPLY")
    done
    (( app )) && items=(@BASE@ $items)
    (( pre )) && items=($items @BASE@)
    local s=$STREAM; [[ $n == fish_user_paths ]] && STREAM=fup
    if [[ $n == fish_user_paths && ${items[(I)@BASE@]} -eq 0 ]]; then
      [[ $ROLE == old ]] && FUP=()
    fi
    pathval "$o" $items; STREAM=$s; return
  fi
  [[ $n == [A-Za-z_][A-Za-z0-9_]# ]] || return
  local -a zv=(); local bad=0
  for t in $vals; do if fish_val "$t"; then zv+=("$REPLY"); else bad=1; fi; done
  local sep=' '; [[ $n == *PATH* || $n == *DIRS ]] && sep=:
  local val=${(pj:$sep:)zv}
  if xp "$val"; then VARS[$n]=$REPLY; fi
  envok "$n" || return
  (( x )) || return
  if (( bad )); then envnote "set -gx $n ${vals[*]}" "$o: fish command substitution, not translated"; return; fi
  envline "$n" "export $n=\"${val//\"/\\\"}\"" "$o"
}
fish_gen() { # <origin> <generator words...>  (cmd ... | source / eval (cmd ...))
  local o=$1; shift
  local -a c=("$@") z=(); local t
  for t in $c; do
    case ${(Q)t} in
      fish) z+=(zsh) ;; shell.fish) z+=(shell.zsh) ;; --shell=fish) z+=(--shell=zsh) ;; \$argv) ;;
      *) z+=("${(Q)t}") ;;
    esac
  done
  [[ ${z[1]:t} == (pyenv|rbenv|nodenv|goenv|jenv) && ${z[(I)init]} -gt 0 && ${z[(I)zsh]} -eq 0 && ${z[(I)--path]} -eq 0 ]] && z+=(zsh)
  [[ ${z[1]:t} == (zoxide|starship|atuin|mcfly) && ${z[(I)init]} -gt 0 && ${z[(I)zsh]} -eq 0 ]] && z+=(zsh)
  [[ ${z[1]:t} == direnv && ${z[(I)hook]} -gt 0 && ${z[(I)zsh]} -eq 0 ]] && z+=(zsh)
  [[ ${z[1]:t} == (mise|rtx) && ${z[(I)activate]} -gt 0 && ${z[(I)zsh]} -eq 0 ]] && z+=(zsh)
  inithook "$o" "${(@q-)z}"
}
fish_segment() { # <origin> <words...>
  local o=$1; shift
  local -a w=("$@"); local t
  while (( $#w )) && [[ $w[1] == (and|or|not|if|else|while|begin|end|command|builtin|\!) ]]; do shift w; done
  (( $#w )) || return
  case $w[1] in
    set) fish_set "$o" ${w[2,-1]} ;;
    fish_add_path)
      local mode=pre pth=0; local -a items=(); shift w
      for t in $w; do
        case $t in
          -a|--append) mode=post ;; -p|--prepend) mode=pre ;; -P|--path) pth=1 ;; -*) ;;
          *) pitem "${(Q)t}" "$o" && items+=("$REPLY") ;;
        esac
      done
      local s=$STREAM; (( pth )) || STREAM=fup
      (( $#items )) && padd $mode "$o" $items
      STREAM=$s ;;
    source|.) [[ -n ${w[2]-} && ${w[2]} != - ]] && srcfile "$o" "${(Q)w[2]}" fish ;;
    bass) [[ ${w[2]-} == (source|.) && -n ${w[3]-} ]] && srcfile "$o" "${(Q)w[3]}" zsh ;;
    eval) if [[ ${w[2]-} == \(*\) ]]; then t=${${w[2]#\(}%\)}; fish_gen "$o" ${(z)t}; else fish_gen "$o" ${w[2,-1]}; fi ;;
  esac
}
scan_fish() { # <file> <label>
  local file=$1 lab=$2 line n=0 fdepth=0 cur
  [[ -r $file ]] || return 0
  [[ -n ${SEEN_FILE[$ROLE:$file]-} ]] && return 0; SEEN_FILE[$ROLE:$file]=1
  while IFS= read -r line || [[ -n $line ]]; do
    (( n++ ))
    [[ $line == [[:space:]]#(\#*|) ]] && continue
    local -a tok=(${(Z+C+)line}) seg=() segs=()
    (( $#tok )) || continue
    # function bodies don't run at startup
    if (( fdepth > 0 )); then
      [[ $tok[1] == (function|if|for|while|begin|switch) ]] && (( fdepth++ ))
      [[ $tok[1] == end ]] && (( fdepth-- ))
      continue
    fi
    if [[ $tok[1] == function ]]; then fdepth=1; continue; fi
    # generator | source
    local pi=${tok[(I)\|]}
    if (( pi > 0 )) && [[ ${tok[pi+1]-} == (source|.) ]]; then
      local -a g=(${tok[1,pi-1]}); local k=${g[(I)(\;|and|or)]}
      (( k )) && g=(${g[k+1,-1]})
      while (( $#g )) && [[ $g[1] == (and|or|not|if|command) ]]; do shift g; done
      (( $#g )) && fish_gen "$lab:$n" $g
      continue
    fi
    local tk=
    for tk in $tok ''; do
      if [[ -z $tk || $tk == (\;|\&\&|\|\||\||\&) ]]; then
        (( $#seg )) && fish_segment "$lab:$n" $seg
        seg=()
      else seg+=("$tk"); fi
    done
  done <"$file"
}
fish_unesc() { # fish_variables value escapes -> REPLY
  local s=$1 out= c
  while [[ -n $s ]]; do
    if [[ $s == (#b)\\x([0-9a-fA-F][0-9a-fA-F])* ]]; then
      if [[ ${(L)match[1]} == 1e ]]; then out+=$'\x1e'; else out+=${(#):-0x$match[1]}; fi
      s=${s[5,-1]}
    elif [[ $s == \\\\* ]]; then out+='\'; s=${s[3,-1]}
    else out+=${s[1]}; s=${s[2,-1]}; fi
  done
  REPLY=$out
}
scan_fishvars() { # <file> <label>
  local file=$1 lab=$2 line n=0 kv name val x
  [[ -r $file ]] || return 0
  while IFS= read -r line || [[ -n $line ]]; do
    (( n++ ))
    [[ $line == SETUVAR[[:space:]]* ]] || continue
    x=0; kv=${line#SETUVAR[[:space:]]}
    if [[ $kv == --export[[:space:]]* ]]; then x=1; kv=${kv#--export[[:space:]]}; fi
    name=${kv%%:*}; val=${kv#*:}
    fish_unesc "$val"; val=$REPLY
    local -a parts=("${(@ps:\x1e:)val}")
    if [[ $name == fish_user_paths ]]; then
      local -a items=(); local t=
      for t in $parts; do [[ -n $t ]] && pitem "$t" "$lab:$n" && items+=("$REPLY"); done
      local s=$STREAM; STREAM=fup; (( $#items )) && padd post "$lab:$n" $items; STREAM=$s
      continue
    fi
    (( x )) || continue
    local sep=' '; [[ $name == *PATH* ]] && sep=:
    val=${(pj:$sep:)parts}
    VARS[$name]=$val
    envok "$name" || continue
    hx "$val"; envline "$name" "export $name=$REPLY" "$lab:$n (fish universal)"
  done <"$file"
}

# ---- run -------------------------------------------------------------------------------
local role kind file lab
# live first, so 'old' entries already in effect can be recognised
for pass in live old; do
  while IFS=$'\t' read -r role kind file lab; do
    [[ $role == $pass ]] || continue
    ROLE=$role
    case $kind in
      zsh) STREAM=zsh; scan_zsh "$file" "$lab" ;;
      fish) STREAM=fish; scan_fish "$file" "$lab" ;;
      fishvars) STREAM=fish; scan_fishvars "$file" "$lab" ;;
    esac
  done <"$LIST"
  [[ $pass == live ]] && VARS=(HOME "$H")
done

# ---- combine: zsh order first, then fish (fish_user_paths in front of fish's PATH)
local -a FISHALL=($FUP $FL) pre=() post=() all=()
local -A have
local side e
local -a L
for side in zsh fish; do
  L=(); if [[ $side == zsh ]]; then L=($ZL); else L=($FISHALL); fi
  local b=0
  for e in $L; do
    if [[ $e == @BASE@ ]]; then b=1; continue; fi
    [[ -n ${have[$e]-} ]] && continue; have[$e]=1
    if (( b )); then post+=("$e"); else pre+=("$e"); fi
  done
done
: >"$OUT/expect.txt"
local -a PRE_OK=() POST_OK=() MISS=()
classify() { # <entry> <pre|post>
  local e=$1 o=${ORIGIN[$1]-?}
  if (( ${SYSD[(Ie)$e]} )); then return; fi
  if [[ -n ${IGN[$e]-} ]]; then rep IGNORED "$e" "$o"; return; fi
  if [[ -n ${LIVE_DIR[$e]-} ]]; then
    [[ -d $e ]] && print -r -- "$e	$o	live" >>"$OUT/expect.txt"
    rep LIVE "$e" "${LIVE_DIR[$e]}"; return
  fi
  [[ -d $e ]] && print -r -- "$e	$o	carried" >>"$OUT/expect.txt"
  hx "$e"
  if [[ -d $e ]]; then
    if [[ $2 == pre ]]; then PRE_OK+=("$REPLY	$o"); else POST_OK+=("$REPLY	$o"); fi
    rep ADD "$2" "$e" "$o"
  else MISS+=("$REPLY	$o"); rep MISS "$e" "$o"; fi
}
for e in $pre; do classify "$e" pre; done
for e in $post; do classify "$e" post; done

{
  print -r -- '# PATH from your earlier shell config (zsh and fish), restored by terminal-setup.'
  print -r -- '# Managed file: regenerated by setup-terminal.sh / restore-path.sh, so edits here'
  print -r -- '# are lost. Add your own PATH changes to ~/.zprofile; to leave an entry out, put'
  print -r -- '# the directory on a line in ~/.config/terminal-setup/path-ignore.'
  print -r -- '# Sourced from ~/.zshenv (every zsh, incl. ssh commands) and again at the end of'
  print -r -- '# ~/.zprofile (login shells), after macOS path_helper has reordered PATH.'
  print -r -- 'typeset -U path PATH'
  if (( $#PRE_OK + $#POST_OK )); then
    print -r -- 'path=('
    local x
    for x in $PRE_OK; do printf '  %-40s # %s\n' "${x%%	*}" "${x#*	}"; done
    print -r -- '  $path'
    for x in $POST_OK; do printf '  %-40s # %s\n' "${x%%	*}" "${x#*	}"; done
    print -r -- ')'
  fi
  if (( $#MISS )); then
    print -r -- '# Not added: these directories do not exist on this Mac (re-run after installing):'
    for x in $MISS; do printf '#   %-38s # %s\n' "${x%%	*}" "${x#*	}"; done
  fi
  print -r -- 'export PATH'
} >"$OUT/path.zsh"
print -r -- $(( $#PRE_OK + $#POST_OK )) $#MISS >"$OUT/path.count"

# ---- env.zsh ---------------------------------------------------------------------------
local -A doneenv donehook
local na=0 nn=0 k key l o
{
  print -r -- '# Environment and tool set-up from your earlier shell config (zsh and fish),'
  print -r -- '# carried over by terminal-setup. Managed file: regenerated on every run; put your'
  print -r -- '# own lines in ~/.zshrc instead. Sourced from ~/.zshrc (interactive shells).'
  for x in $ENVL; do
    k=${x%%	*}; x=${x#*	}; key=${x%%	*}; x=${x#*	}; l=${x%	*}; o=${x##*	}
    case $k in
      E)
        if [[ -n ${LIVE_ENV[$key]-} ]]; then rep LIVEENV "$key" "${LIVE_ENV[$key]}"; continue; fi
        [[ -n ${IGN[$key]-} ]] && { rep IGNORED "$key" "$o"; continue; }
        if [[ -n ${doneenv[$key]-} ]]; then
          [[ ${doneenv[$key]} == "$l" ]] && continue
          [[ $o == *fish* ]] && continue    # zsh wins over fish for the same name
        fi
        doneenv[$key]=$l; print -r -- "$l  # $o"; (( na++ )); rep ENV "$key" "$o" ;;
      H)
        if [[ -n ${LIVE_HOOK[$key]-} ]]; then rep LIVEHOOK "$key" "${LIVE_HOOK[$key]}"; continue; fi
        [[ -n ${IGN[$key]-} ]] && { rep IGNORED "$key" "$o"; continue; }
        [[ -n ${donehook[$key]-} ]] && continue
        donehook[$key]=1
        if [[ $l == *$'\n'* ]]; then print -r -- "# $o"; print -r -- "$l"; else print -r -- "$l  # $o"; fi
        (( na++ )); rep HOOK "$key" "$o" ;;
      N)
        [[ -n ${donehook[N:$l]-} ]] && continue; donehook[N:$l]=1
        print -r -- "# $l"; print -r -- "#   ^ ${o}"; (( nn++ )); rep ENVNOTE "$o" ;;
    esac
  done
} >"$OUT/env.zsh"
print -r -- $na $nn >"$OUT/env.count"
print -rl -- $REP >"$OUT/report.txt"
exit 0
PATHX_ENGINE_EOF
}

# --- --list ----------------------------------------------------------------------
if [ "$RP_LIST" -eq 1 ]; then
  newest="$(pick_backup)"
  echo "Backups in $(r_short "$BKROOT") (newest first):"
  for n in $(backups_newest_first); do
    d="$BKROOT/$n"; files=""
    for f in .zshrc .zshenv .zprofile .zlogin .profile .bash_profile; do [ -f "$d/${ZREL}$f" ] && files="$files $f"; done
    mark=" "; tag=""
    if has_pathish "$d/${ZREL}.zshrc"; then tag=" [has PATH/env lines]"; fi
    if [ "$d" = "$newest" ]; then mark="*"; tag="$tag  <- used by default"; fi
    printf ' %s %-28s%s%s\n' "$mark" "$n" "${files:- (no shell files)}" "$tag"
  done
  exit 0
fi

# --- choose the sources ---------------------------------------------------------------
BK=""
OLDRC=""; OLDLABEL="old ~/.zshrc"
CURRC="$ZD/.zshrc"
if [ -n "$RP_PICK" ]; then
  case "$RP_PICK" in /*) BK="$RP_PICK" ;; *) BK="$BKROOT/$RP_PICK" ;; esac
  [ -d "$BK" ] || r_die "No such backup: $RP_PICK (see --list)"
  if [ -f "$BK/${ZREL}.zshrc" ]; then OLDRC="$BK/${ZREL}.zshrc"; fi
elif [ "$RP_SETUP" = replace ] && has_pathish "$CURRC"; then
  OLDRC="$CURRC"                      # about to be replaced: it is the old config
elif [ "$RP_SETUP" = merge ] && has_pathish "$CURRC"; then
  OLDRC=""                            # merged: its lines stay live
else
  BK="$(pick_backup)"
  if [ -n "$BK" ]; then OLDRC="$BK/${ZREL}.zshrc"; fi
fi

LIST="$RTMP/sources"
: >"$LIST"
addsrc() { if [ -f "$3" ]; then printf '%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" >>"$LIST"; fi; }
# live: what a new shell loads now (managed blocks are ignored by the engine)
addsrc live zsh "$ZD/.zshenv" "~/.zshenv"
addsrc live zsh "$ZD/.zprofile" "~/.zprofile"
if [ "$OLDRC" != "$CURRC" ]; then addsrc live zsh "$CURRC" "~/.zshrc"; fi
addsrc live zsh "$ZD/.zlogin" "~/.zlogin"
# old: in the order zsh read them
if [ -n "$BK" ]; then
  addsrc old zsh "$BK/${ZREL}.zshenv" "old ~/.zshenv"
  addsrc old zsh "$BK/${ZREL}.zprofile" "old ~/.zprofile"
  addsrc old zsh "$BK/.profile" "old ~/.profile"
  addsrc old zsh "$BK/.bash_profile" "old ~/.bash_profile"
fi
if [ -n "$OLDRC" ]; then addsrc old zsh "$OLDRC" "$OLDLABEL"; fi
if [ -n "$BK" ]; then addsrc old zsh "$BK/${ZREL}.zlogin" "old ~/.zlogin"; fi
addsrc old fishvars "$FISHD/fish_variables" "fish_variables"
if [ -d "$FISHD/conf.d" ]; then
  for f in "$FISHD"/conf.d/*.fish; do [ -f "$f" ] && addsrc old fish "$f" "fish conf.d/$(basename "$f")"; done
fi
addsrc old fish "$FISHD/config.fish" "config.fish"

OUT="$RTMP/out"; mkdir -p "$OUT"
write_engine "$RTMP/pathx.zsh"
if ! /bin/zsh -f "$RTMP/pathx.zsh" "$HOME" "$LIST" "$OUT" "$BK" 2>"$RTMP/engine.err"; then
  r_die "Couldn't read the old config: $(head -c 400 "$RTMP/engine.err" | tr '\n' ' ')"
fi
if [ -s "$RTMP/engine.err" ]; then rlog "engine stderr: $(head -c 2000 "$RTMP/engine.err")"; fi
/bin/zsh -n "$OUT/path.zsh" || r_die "internal error: generated path.zsh has a syntax error; nothing changed"
/bin/zsh -n "$OUT/env.zsh" || r_die "internal error: generated env.zsh has a syntax error; nothing changed"
read -r NADD NMISS <"$OUT/path.count"
read -r NENV NENVNOTE <"$OUT/env.count"
if [ -n "$RP_EMIT" ]; then mkdir -p "$RP_EMIT"; cp "$OUT"/* "$RP_EMIT"/; fi

# --- --expect / --check ------------------------------------------------------------------
if [ "$RP_EXPECT" -eq 1 ]; then cat "$OUT/expect.txt"; exit 0; fi
check_present() { # <path-string> [carried] -> prints missing "dir<TAB>origin" lines
  local p=":$1:" only="${2:-}" d o st
  while IFS="$(printf '\t')" read -r d o st; do
    [ -n "$d" ] || continue
    if [ -n "$only" ] && [ "$st" != "$only" ]; then continue; fi
    case "$p" in *":$d:"*) ;; *) printf '%s\t%s\n' "$d" "$o" ;; esac
  done <"$OUT/expect.txt"
}
if [ "$RP_CHECK" -eq 1 ]; then
  r_head "Checking PATH against your old config"
  [ -n "$BK$OLDRC" ] && r_info "Old zsh config: $(r_short "${OLDRC:-$BK}")"
  total="$(grep -c . "$OUT/expect.txt" || true)"
  lp="$(login_path)"
  miss="$(check_present "$lp")"
  if [ -z "$miss" ]; then r_ok "All $total directories from the old PATH that exist here are on a new login shell's PATH"; rc=0
  else
    r_err "Missing from a new login shell's PATH:"; printf '%s\n' "$miss" | sed 's/^/        /' >&2; rc=1
  fi
  ni="$(noninteractive_path)"; miss="$(check_present "$ni" carried)"
  if [ -n "$miss" ]; then r_warn "Not on PATH for non-interactive 'ssh host command' shells: $(printf '%s\n' "$miss" | cut -f1 | tr '\n' ' ')"; fi
  exit "$rc"
fi

# --- report -------------------------------------------------------------------------------
r_head "Restore PATH from your earlier shell config"
if [ -n "$OLDRC" ]; then r_info "Old zsh config: $(r_short "$OLDRC")"
elif [ "$RP_SETUP" = merge ]; then r_info "~/.zshrc still has your own PATH lines (merged), so only fish settings are carried over"
else r_warn "No backup with your own ~/.zshrc PATH lines was found in $(r_short "$BKROOT") (see --list)"; fi
if [ -n "$BK" ] && [ "$OLDRC" != "$CURRC" ]; then r_info "Backup folder: $(r_short "$BK")"; fi
if [ -f "$FISHD/config.fish" ] || [ -f "$FISHD/fish_variables" ] || [ -d "$FISHD/conf.d" ]; then r_info "Fish config: $(r_short "$FISHD")"; fi
TAB="$(printf '\t')"
rr() { sed -n "s/^$1$TAB//p" "$OUT/report.txt"; }
if [ "$NADD" -gt 0 ]; then
  r_info "PATH entries to restore, in order (\$path = the system PATH):"
  rr ADD | while IFS="$TAB" read -r w d o; do if [ "$w" = pre ]; then printf '        + %-40s %s(%s)%s\n' "$(r_short "$d")" "$R_D" "$o" "$R_0"; fi; done
  printf '          %s\n' '$path'
  rr ADD | while IFS="$TAB" read -r w d o; do if [ "$w" = post ]; then printf '        + %-40s %s(%s)%s\n' "$(r_short "$d")" "$R_D" "$o" "$R_0"; fi; done
else
  r_ok "No PATH entries to restore (everything is already set, or nothing was found)"
fi
rr LIVE | while IFS="$TAB" read -r d o; do r_ok "Already set by your current config: $(r_short "$d") ($o)"; done
rr MISS | while IFS="$TAB" read -r d o; do r_warn "Skipped, directory doesn't exist here: $(r_short "$d") ($o)"; done
rr IGNORED | while IFS="$TAB" read -r d o; do r_info "Left out (listed in path-ignore): $d"; done
rr DYN | while IFS="$TAB" read -r x o; do r_warn "Can't be resolved without running it, left out: $x ($o)"; done
rr NOTE | while IFS="$TAB" read -r x o; do r_info "$o $x"; done
rr MISSINGSRC | while IFS="$TAB" read -r x o; do r_info "Sourced file no longer exists: $(r_short "$x") ($o)"; done
rr SKIP | while IFS="$TAB" read -r x o; do r_info "Not carried over: $x ($o)"; done
if [ "$NENV" -gt 0 ] || [ "$NENVNOTE" -gt 0 ]; then
  if [ "$RP_ALLENV" -eq 1 ]; then r_info "Environment and tool set-up for ~/.config/terminal-setup/env.zsh:"
  else r_info "Environment and tool set-up found (written only with --all-env):"; fi
  grep -v '^#' "$OUT/env.zsh" | sed 's/^/        /'
  if [ "$NENVNOTE" -gt 0 ]; then r_warn "$NENVNOTE line(s) can't be carried over automatically; they're in env.zsh as comments:"
    awk 'prev != "" && /^#   \^ / { sub(/^#   \^ /, ""); print "        " prev "   <- " $0 }
         { prev = ($0 ~ /^# [^ ]/ && NR > 3) ? substr($0, 3) : "" }' "$OUT/env.zsh"; fi
fi
rr LIVEENV | while IFS="$TAB" read -r n o; do r_ok "$n is already set by your current config ($o)"; done
rr LIVEHOOK | while IFS="$TAB" read -r n o; do r_ok "$n set-up is already in your current config ($o)"; done

# --- write ---------------------------------------------------------------------------------------
WANT_PATH=0; if [ "$NADD" -gt 0 ] || [ "$NMISS" -gt 0 ] || [ -f "$PATHF" ]; then WANT_PATH=1; fi
WANT_ENV=0; if [ "$RP_ALLENV" -eq 1 ] && { [ "$NENV" -gt 0 ] || [ "$NENVNOTE" -gt 0 ] || [ -f "$ENVF" ]; }; then WANT_ENV=1; fi
if [ "$WANT_PATH" -eq 0 ] && [ "$WANT_ENV" -eq 0 ]; then
  r_ok "Nothing to change"
  if [ -n "$RP_EMIT" ]; then echo "0 0 0" >"$RP_EMIT/result"; fi
  exit 0
fi

BEFORE=""
if [ "$RP_EMB" -eq 0 ]; then BEFORE="$(login_path)"; fi

# planned files (in $RTMP/new) for: path.zsh, env.zsh, .zshenv, .zprofile, .zshrc
mk_plan() { # <path.zsh-ref> <env.zsh-ref> <dir>
  local d="$3"
  mkdir -p "$d"
  block_text path "$1" "Your PATH from the earlier config (also for ssh commands and scripts)" >"$d/b.zshenv"
  block_text path "$1" "Re-applied after macOS path_helper (/etc/zprofile), which reorders PATH" >"$d/b.zprofile"
  block_text env "$2" "Environment and tool set-up from the earlier config (pyenv, nvm, ...)" >"$d/b.zshrc"
  if [ "$WANT_PATH" -eq 1 ]; then
    put_block "$ZD/.zshenv" path "$d/b.zshenv" bottom "$d/zshenv"
    put_block "$ZD/.zprofile" path "$d/b.zprofile" bottom "$d/zprofile"
  fi
  if [ "$WANT_ENV" -eq 1 ] && [ "$RP_NOZSHRC" -eq 0 ]; then
    if [ "$NENV" -gt 0 ]; then put_block "$CURRC" env "$d/b.zshrc" after-main "$d/zshrc"
    else put_block "$CURRC" env "" after-main "$d/zshrc"; fi
  fi
}
mk_plan '$HOME/.config/terminal-setup/path.zsh' '$HOME/.config/terminal-setup/env.zsh' "$RTMP/new"
for f in zshenv zprofile zshrc; do
  if [ -f "$RTMP/new/$f" ]; then /bin/zsh -n "$RTMP/new/$f" || r_die "internal error: the new ~/.$f would have a syntax error (check: zsh -n ~/.$f); nothing changed"; fi
done
if [ -n "$RP_EMIT" ]; then if [ "$WANT_ENV" -eq 1 ] && [ "$NENV" -gt 0 ]; then echo 1 >"$RP_EMIT/env.active"; else echo 0 >"$RP_EMIT/env.active"; fi; fi

if [ "$RP_DRY" -eq 0 ] && [ "$RP_YES" -eq 0 ] && [ -t 0 ] && [ -t 1 ]; then
  printf '   Write these changes (files are backed up first)? [y/N] '
  read -r ans || ans=""
  case "$ans" in y|Y|yes|YES) ;; *) r_info "Nothing changed."; exit 0 ;; esac
fi

if [ "$RP_DRY" -eq 0 ]; then mkdir -p "$ST"; fi
if [ "$WANT_PATH" -eq 1 ]; then
  rp_install "PATH file" "$PATHF" "$OUT/path.zsh"
  rp_install "~/.zshenv (PATH block)" "$ZD/.zshenv" "$RTMP/new/zshenv"
  rp_install "~/.zprofile (PATH block, after path_helper)" "$ZD/.zprofile" "$RTMP/new/zprofile"
fi
if [ "$WANT_ENV" -eq 1 ]; then
  rp_install "Environment file" "$ENVF" "$OUT/env.zsh"
  if [ "$RP_NOZSHRC" -eq 0 ]; then rp_install "~/.zshrc (env block)" "$CURRC" "$RTMP/new/zshrc"; fi
fi
if [ -n "$RP_EMIT" ]; then echo "$R_CHANGES $R_BACKUPS $WANT_ENV" >"$RP_EMIT/result"; fi
if [ "$RP_EMB" -eq 1 ]; then exit 0; fi

# --- validate (standalone) ------------------------------------------------------------------------
r_head "Validation"
if [ "$RP_DRY" -eq 1 ]; then
  if [ "$ZD" = "$HOME" ]; then
    SIM="$RTMP/sim"; mkdir -p "$SIM"
    for f in .zshenv .zprofile .zshrc .zlogin .zlogout; do [ -f "$ZD/$f" ] && cp "$ZD/$f" "$SIM/$f"; done
    for f in .p10k.zsh .zsh_aliases; do [ -e "$ZD/$f" ] && ln -s "$ZD/$f" "$SIM/$f"; done
    cp "$OUT/path.zsh" "$SIM/path.zsh"; cp "$OUT/env.zsh" "$SIM/env.zsh"
    ZD_SAVE="$ZD"; ZD="$SIM"; CURRC="$SIM/.zshrc"
    mk_plan "$SIM/path.zsh" "$SIM/env.zsh" "$RTMP/simnew"
    ZD="$ZD_SAVE"
    for f in zshenv zprofile zshrc; do [ -f "$RTMP/simnew/$f" ] && cp "$RTMP/simnew/$f" "$SIM/.$f"; done
    AFTER="$(login_path "$SIM")"
    r_info "Simulated new login shell (zsh -lic) with these changes:"
  else
    AFTER=""; r_info "ZDOTDIR is set, so the new PATH can't be simulated; run without --dry-run to see it"
  fi
else
  for f in "$PATHF" "$ENVF" "$ZD/.zshenv" "$ZD/.zprofile" "$CURRC"; do
    if [ -f "$f" ]; then /bin/zsh -n "$f" 2>/dev/null || r_warn "zsh -n reports a syntax error in $(r_short "$f")"; fi
  done
  r_ok "zsh -n: the changed files parse cleanly"
  AFTER="$(login_path)"
fi
if [ -n "$AFTER" ]; then
  printf '%s\n' "$BEFORE" | tr ':' '\n' >"$RTMP/before.txt"
  printf '%s\n' "$AFTER" | tr ':' '\n' >"$RTMP/after.txt"
  r_info "New login shell PATH (+ added, - removed):"
  diff -U 99 "$RTMP/before.txt" "$RTMP/after.txt" | sed -n '4,$p' | sed 's/^/        /' || true
  if cmp -s "$RTMP/before.txt" "$RTMP/after.txt"; then sed 's/^/          /' "$RTMP/after.txt"; fi
  miss="$(check_present "$AFTER")"
  if [ -z "$miss" ]; then r_ok "Every directory from the old PATH that exists here is on the new PATH"
  else r_warn "Still missing (they may be set up by a tool that isn't installed): $(printf '%s\n' "$miss" | cut -f1 | tr '\n' ' ')"; fi
  removed="$(comm -23 <(sort -u "$RTMP/before.txt") <(sort -u "$RTMP/after.txt") | grep . || true)"
  if [ -n "$removed" ]; then r_warn "These were on PATH before and no longer are: $(printf '%s\n' "$removed" | tr '\n' ' ')"; fi
elif [ "$RP_DRY" -eq 0 ]; then
  r_warn "Couldn't start a test login shell to read the new PATH; open a new terminal and run: echo \$PATH"
fi
if [ "$RP_DRY" -eq 1 ]; then
  r_info "Dry run: nothing was changed. Run again without --dry-run to apply."
else
  if [ "$R_CHANGES" -gt 0 ]; then
    if [ "$R_BACKUPS" -gt 0 ]; then r_ok "$R_CHANGES file(s) changed; previous versions saved in $(r_short "$R_BKDIR")"
    else r_ok "$R_CHANGES file(s) created (there was nothing to back up)"; fi
  else
    r_ok "Everything was already up to date — nothing changed"
  fi
  r_info "Open a new terminal window (or run: exec zsh -l) and check: echo \$PATH"
  if [ "$RP_ALLENV" -eq 0 ] && [ "$NENV" -gt 0 ]; then
    r_info "To also restore the $NENV environment/tool-init line(s) shown above: $RP_NAME --all-env"
  fi
fi
