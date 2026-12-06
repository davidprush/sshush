#!/bin/zsh
# SSHush 1.1.11: runs the universal paste block and its scp-fetch wrapper on BotMachine against the S4 release zip
# (sshush-s4-1.1.11.zip). Cases:
#   hygiene   no work-volume or desktop path, no '!' in the block or wrapper, no '#' comment line inside the block or wrapper subshell, ${TMPDIR:-/tmp}, shas pinned, /bin/zsh -f
#   cd ~      the block and the wrapper open with ( set -e -o pipefail then cd ~
#   wrong-host  OPS_TEST_HOST=botmachine: the block stops (exit 2) before copying or installing anything
#   missing   the zip is not on the source: the block stops with its hint and installs nothing
#   fresh     AirHub, AlphaPro, AirClient: TMPDIR set, no settings file -> "HUDdy (the default)"
#   upgrade   TMPDIR unset (/tmp), a 1.0.0 settings file; the 1.1.10 wheel (3rd argument) is pipx-installed first,
#             so this is a real 1.1.10 -> 1.1.11 upgrade (state is kept)
#   rerun     over the existing install, a saved GitHub Dark pick -> "GitHub Dark (your saved choice)"
#   rollback  1.1.10 installed, then a pipx whose install fails after the old app was moved aside: the block must print
#             ROLLBACK, exit non-zero, and leave the 1.1.10 app working with no leftover backup
#   wrapper   the wrapper refuses a block whose sha256 differs; with the right block it runs it under /bin/zsh -f
#   slash     TMPDIR ending in / must not produce // in the wrapper mktemp path or the block working folder
# scp and curl are local stand-ins in a copy of the block (scp copies from the releases folder; curl never reaches
# Ollama); pipx installs into a scratch PIPX_HOME and settings live in a scratch SSHUSH_STATE_DIR. Nothing touches
# AirHub, AlphaPro or AirClient, ~/.ssh or ~/.local.
# Usage: zsh test-blocks.zsh <folder with sshush-s4-1.1.11.zip and .sha256> [output folder] [sshush-1.1.10 wheel]
HERE=${0:A:h}  # resolved before cd ~ so a relative path still works
set -e -o pipefail
cd ~
V=1.1.11
ZIP=sshush-s4-$V
BLOCK=$HERE/block-sshush-$V.zsh
WRAP=$HERE/wrapper-sshush-$V.zsh
REL=${1:?folder with sshush-s4-1.1.11.zip and .sha256}
OUT=${2:-$HERE}
FROM=${3:-}  # optional previous sshush wheel (1.1.10) for a real upgrade and the rollback case
TMP=${TMPDIR:-/tmp}; TMP=${TMP%/}
T=$(/usr/bin/mktemp -d $TMP/sshush-$V-blocks.XXXXXX)
extract_wheelhouse_n() {
  /usr/bin/unzip -p "$REL/sshush-s4-$V.zip" sshush-$V/wheelhouse/WHEELHOUSE.sha256 > $T/WHEELHOUSE.sha256
  /usr/bin/awk 'NF && $1 ~ /^[0-9a-f]{64}$/ {n++} END {print n+0}' $T/WHEELHOUSE.sha256
}
WHEELHOUSE_N=$(extract_wheelhouse_n)
[[ $WHEELHOUSE_N -gt 0 ]] || { echo "wheelhouse manifest missing or empty in the zip"; exit 1; }
print -r -- "test-blocks start  N=$WHEELHOUSE_N  from=${FROM:-none}"
SHARED=/tmp/sshush-$V-stage.
REALPIPX=$(command -v pipx)
mkdir -p $T/fake $T/failpipx
cat > $T/fake/scp <<EOS
#!/bin/zsh
set -e
args=(); for a in "\$@"; do [[ "\$a" == "-q" ]] || args+=("\$a"); done
dest=\${args[-1]}
for s in "\${args[@]:0:-1}"; do /bin/cp "$REL/\${s##*/}" "\$dest"; done
EOS
chmod 755 $T/fake/scp
print -r -- '#!/bin/zsh
echo "scp: No such file or directory" >&2
exit 1' > $T/fake/scp-missing
chmod 755 $T/fake/scp-missing
print -r -- '#!/bin/zsh
exit 7' > $T/fake/curl
chmod 755 $T/fake/curl
# a pipx whose install runs and then fails (as a broken download or a full disk would), everything else is real pipx
cat > $T/failpipx/pipx <<EOS
#!/bin/zsh
if [[ "\$1" == install ]]; then "$REALPIPX" "\$@" >/dev/null 2>&1; echo "pipx: simulated install failure" >&2; exit 1; fi
exec "$REALPIPX" "\$@"
EOS
chmod 755 $T/failpipx/pipx
sed_block() { /usr/bin/sed -e "s|/usr/bin/scp|$T/fake/scp|g" -e "s|/usr/bin/curl|$T/fake/curl|g" $BLOCK > $1; }
count() { /usr/bin/awk -v t="$1" '$0 == t {n++} END {print n+0}' $2; }
starts() { /usr/bin/awk -v t="$1" 'index($0, t) == 1 {n++} END {print n+0}' $2; }
# The previous release's wheel is installed offline; under the dead-proxy gates its transitives come from the 1.1.11 wheelhouse.
ensure_wh() {
  if [[ ! -d $T/wh ]]; then
    /bin/mkdir -p $T/whzip
    /usr/bin/unzip -qo -d $T/whzip $REL/sshush-s4-$V.zip "sshush-$V/wheelhouse/*.whl"
    /bin/ln -s $T/whzip/sshush-$V/wheelhouse $T/wh
  fi
}
preinstall() {  # $1 = scratch root: pipx-install the 1.1.10 wheel offline (deps from the 1.1.11 wheelhouse)
  local FD=${FROM:A:h} rc
  ensure_wh
  set +e
  env PIPX_HOME=$1/pipx PIPX_BIN_DIR=$1/bin $REALPIPX install --python python3.13 \
    --pip-args "--no-index --find-links $T/wh" \
    --preinstall "ops-core @ file://$FD/ops_core-0.1.1-py3-none-any.whl" \
    --preinstall "huddy-theme @ file://$FD/huddy_theme-0.2.0-py3-none-any.whl" "$FROM" > $T/pre-${1:t}.log 2>&1
  rc=$?
  if [[ $rc == 0 ]]; then
    env PIPX_HOME=$1/pipx PIPX_BIN_DIR=$1/bin $REALPIPX runpip sshush install -q --no-index --find-links "$FD" \
      --no-deps --force-reinstall ops-core==0.1.1 huddy-theme==0.2.0 >> $T/pre-${1:t}.log 2>&1
    rc=$?
  fi
  set -e
  if [[ $rc != 0 ]]; then
    print -r -- "preinstall of 1.1.10 failed (rc=$rc). log:" >&2
    /usr/bin/tail -30 $T/pre-${1:t}.log >&2
    return $rc
  fi
  $1/bin/sshush --version
}
summary=()

# 1. hygiene
files=($BLOCK $WRAP $HERE/PASTE-BLOCKS.md $HERE/OPS-ACT-UPDATE.md)
VOLW='/Volumes/W''ork'; DESK='Desk''top'  # split so this file itself has neither string
hits=$(/usr/bin/grep -n -e "$VOLW" -e "$DESK" $files || true)
if [[ -z $hits ]]; then summary+=("PASS  no block or doc mentions the work volume or a desktop path"); else summary+=("FAIL  found: $hits"); fi
BANG=$(printf '\041')
for f in $BLOCK $WRAP; do
  b=$(/usr/bin/grep -c -F -e "$BANG" $f || true)
  p=$(/usr/bin/grep -c -e '@[A-Z_]*SHA@' $f || true)
  tm=$(/usr/bin/grep -c -F -e '${TMPDIR:-/tmp}' $f || true)
  ok=FAIL; [[ $b == 0 && $p == 0 && $tm -ge 1 ]] && ok=PASS
  summary+=("$ok  ${f:t}  '!' lines $b  unpinned shas $p  \${TMPDIR:-/tmp} $tm")
done
# no '#' comment lines inside the paste-block / wrapper subshell (a line whose first
# non-space character is #, between the opening "( set -e -o pipefail" and the closing ")").
# The 1.1.11 block has none (1.1.8 had them at lines 66, 77 and 78; 1.1.9 removed them; 1.1.10 and 1.1.11 have none).
for f in $BLOCK $WRAP; do
  hits=$(/usr/bin/awk '
    $0 == "( set -e -o pipefail" { insh=1; next }
    insh && $0 == ")" { insh=0; next }
    insh && $0 ~ /^[[:space:]]*#/ { printf "%d:%s\n", NR, $0 }
  ' $f)
  ok=FAIL
  if [[ -z $hits ]]; then ok=PASS; fi
  summary+=("$ok  ${f:t}  no # comment lines in the subshell${hits:+  $hits}")
done
zf=$(/usr/bin/grep -c -F -e '/bin/zsh -f "$D/$N"' $WRAP || true)
pin=$(/usr/bin/awk -F= '/^  WANT=/ {print $2}' $WRAP)
bsha=$(/usr/bin/shasum -a 256 $BLOCK | /usr/bin/awk '{print $1}')
ok=FAIL; [[ $zf == 1 && $pin == $bsha ]] && ok=PASS
summary+=("$ok  wrapper runs the block with /bin/zsh -f ($zf) and pins its sha256 (pinned ${pin[1,12]}, block ${bsha[1,12]})")
wsha=$(/usr/bin/unzip -p $REL/$ZIP.zip sshush-$V/dist/sshush-$V-py3-none-any.whl | /usr/bin/shasum -a 256 | /usr/bin/awk '{print $1}')
bpin=$(/usr/bin/awk -F= '/^  WHEEL_SHA=/ {print $2}' $BLOCK)
ok=FAIL; [[ $bpin == $wsha ]] && ok=PASS
summary+=("$ok  block pins the zip's sshush wheel sha256 (${bpin[1,12]})")

# 2. both open with ( set -e -o pipefail then cd ~
for f in $BLOCK $WRAP; do
  l1=$(/usr/bin/sed -n 1p $f); l2=$(/usr/bin/sed -n 2p $f)
  ok=FAIL; [[ $l1 == '( set -e -o pipefail' && ( $l2 == 'cd ~' || $l2 == '  cd ~' ) ]] && ok=PASS
  summary+=("$ok  ${f:t} opens with ( set -e -o pipefail / cd ~")
done

# 2b. TMPDIR ending in / must not produce // in the real wrapper or block temp path
slash_td=$T/endslash-tmpdir
mkdir -p $slash_td
slash_td=${slash_td%/}/
wrap_setup=$(/usr/bin/awk '/^  TMPB=/ {p=1} p {print} /mktemp -d/ {exit}' $WRAP | /usr/bin/sed -E 's/^  if D=/  D=/; s/); then :; else.*/)/')
wrap_path=$(/bin/zsh -f -c 'set -e -o pipefail; TMPDIR=$1; eval "$2"; print -r -- "$D"; /bin/rm -rf "$D"' /bin/zsh "$slash_td" "$wrap_setup")
block_setup=$(/usr/bin/awk '/^  TMPB=/ {p=1} p {print} /mktemp -d/ {exit}' $BLOCK | /usr/bin/sed -E 's/^  if WORK=/  WORK=/; s/); then :; else.*/)/')
block_path=$(/bin/zsh -f -c 'set -e -o pipefail; TMPDIR=$1; V=$2; eval "$3"; print -r -- "$WORK"; /bin/rm -rf "$WORK"' /bin/zsh "$slash_td" "$V" "$block_setup")
ok=FAIL
if [[ -n $wrap_path && $wrap_path != *//* && $wrap_path == ${slash_td%/}/sshush-$V-wrap.* && -n $block_path && $block_path != *//* && $block_path == ${slash_td%/}/sshush-$V-stage.* ]]; then
  ok=PASS
fi
summary+=("$ok  no // in temp paths when TMPDIR ends with /  wrapper $wrap_path  block $block_path")

# 2c. no loopback URL, no curl and no Ollama or LM Studio probe in the block (SSHush uses neither)
probe=$(/usr/bin/grep -c -E '127\.0\.0\.1|curl|[Oo]llama|LM ?Studio|11434|:1234' $BLOCK || true)
ok=FAIL; [[ $probe == 0 ]] && ok=PASS
summary+=("$ok  block has no loopback URL and no model-server pre-check (lines matched: $probe)")
oldname=$(/bin/cat $BLOCK $WRAP | /usr/bin/awk '/ops-s29/ {n++} END {print n+0}')
ok=FAIL; [[ $oldname == 0 ]] && /usr/bin/grep -q "sshush-\$V-stage.XXXXXX" $BLOCK && /usr/bin/grep -q "sshush-$V-wrap.XXXXXX" $WRAP && ok=PASS
summary+=("$ok  staging names: block sshush-$V-stage.XXXXXX, wrapper sshush-$V-wrap.XXXXXX, no ops-s29 name left")

# 3. wrong host
R=$T/wronghost; mkdir -p $R/tmp $R/state; sed_block $T/b.zsh
set +e
( cd /; env TMPDIR=$R/tmp/ OPS_TEST_HOST=botmachine PIPX_HOME=$R/pipx PIPX_BIN_DIR=$R/bin SSHUSH_STATE_DIR=$R/state \
    /bin/zsh -f $T/b.zsh ) > $T/wronghost.log 2>&1
rc=$?
set -e
st=$(starts "STOP: this block is for AirHub, AlphaPro or AirClient, and this Mac is 'botmachine'." $T/wronghost.log)
ok=FAIL; [[ $rc == 2 && $st == 1 && ! -e $R/pipx && -z $(ls $R/tmp) ]] && ok=PASS
summary+=("$ok  wrong-host  exit $rc  stop line $st  copied or installed $([[ -e $R/pipx || -n $(ls $R/tmp) ]] && echo yes || echo no)")

# 4. missing zip
R=$T/missing; mkdir -p $R/tmp $R/state
/usr/bin/sed -e "s|$T/fake/scp|$T/fake/scp-missing|g" $T/b.zsh > $T/b-missing.zsh
set +e
( cd /; env TMPDIR=$R/tmp/ OPS_TEST_HOST=airhub PIPX_HOME=$R/pipx PIPX_BIN_DIR=$R/bin SSHUSH_STATE_DIR=$R/state \
    /bin/zsh -f $T/b-missing.zsh ) > $T/missing.log 2>&1
rc=$?
set -e
hint=$(starts "STOP: $ZIP.zip" $T/missing.log)
ok=FAIL; [[ $rc != 0 && $hint == 1 && ! -e $R/pipx/venvs/sshush && ! -e $R/bin/sshush ]] && ok=PASS
summary+=("$ok  missing-zip  exit $rc  hint line $hint  installed $([[ -e $R/pipx/venvs/sshush ]] && echo yes || echo no)")

# 5-7. fresh (all three Macs), upgrade from 1.1.10, rerun
check_install() {  # $1 run  $2 mac  $3 log  $4 rc  $5 want folder  $6 theme line  $7 before
  local got ver deps solo th zipok whlok ok
  got=$(/usr/bin/awk -F': ' '/^working folder:/ {print $2}' $3)
  ver=$(count "sshush $V" $3); deps=$(count "ops-core 0.1.1 · huddy-theme 0.2.0" $3)
  solo=$(count "other Ops Centre packages: none (SSHush is standalone)" $3); th=$(count "$6" $3)
  mac=$(count "this Mac: $2" $3); zipok=$(count "$ZIP.zip: OK" $3)
  whlok=$(/usr/bin/awk '/dist\/.*\.whl: OK$/ {n++} END {print n+0}' $3)
  off=$(count "offline: all $WHEELHOUSE_N wheels in the zip" $3)
  swp=$(starts "swap: " $3); swi=$(/usr/bin/grep -c 'info only' $3 || true)
  ok=FAIL
  [[ $4 == 0 && $got == $5* && ! -e $got && $got != *//* && $ver == 1 && $deps == 1 && $solo == 1 && $th == 1 && $mac == 1 && $zipok == 1 && $whlok == 3 && $off == 1 \
    && $swp == 1 && $swi == 1 ]] && ok=PASS
  summary+=("$ok  $2  $1  before $7  exit $4  folder $got  removed $([[ -e $got ]] && echo no || echo yes)  version $ver  deps $deps  standalone $solo  theme $th  zip sha $zipok  wheel shas $whlok  offline $off  swap info-only $swi")
}
for mac in AirHub AlphaPro AirClient; do
  R=$T/fresh-$mac; mkdir -p $R/tmp $R/state
  set +e
  ( cd /; env TMPDIR=$R/tmp/ OPS_TEST_HOST=${(L)mac}.local OPS_TEST_SWAPUSAGE='total = 1024.00M  used = 512.00M  free = 512.00M' \
      PIPX_HOME=$R/pipx PIPX_BIN_DIR=$R/bin SSHUSH_STATE_DIR=$R/state /bin/zsh -f $T/b.zsh ) > $T/fresh-$mac.log 2>&1
  rc=$?
  set -e
  check_install fresh $mac $T/fresh-$mac.log $rc $R/tmp/sshush-$V-stage. "theme after first launch: HUDdy (the default)" none
done

R=$T/upgrade; mkdir -p $R/state
print -r -- '{"theme": "powerlevel10k", "active_tab": "tab-keys"}' > $R/state/settings.json; chmod 600 $R/state/settings.json
pre=-
if [[ -n $FROM ]]; then
  set +e
  set +e
  pre=$(preinstall $R)
  prc=$?
  set -e
  if [[ $prc != 0 ]]; then summary+=("FAIL  rollback preinstall of 1.1.10 (rc=$prc)"); pre=FAIL; fi
  prc=$?
  set -e
  if [[ $prc != 0 ]]; then summary+=("FAIL  upgrade preinstall of 1.1.10 (rc=$prc)"); pre=FAIL; fi
fi
set +e
( cd /; env -u TMPDIR OPS_TEST_HOST=alphapro PIPX_HOME=$R/pipx PIPX_BIN_DIR=$R/bin SSHUSH_STATE_DIR=$R/state /bin/zsh -f $T/b.zsh ) > $T/upgrade.log 2>&1
rc=$?
set -e
check_install upgrade AlphaPro $T/upgrade.log $rc $SHARED "theme after first launch: HUDdy (switched once from 1.0.0; press T or use the Themes menu to change)" "$pre"
[[ -e $R/pipx/sshush-before-$V ]] && summary+=("FAIL  upgrade left $R/pipx/sshush-before-$V behind")

R=$T/fresh-AirHub
print -r -- '{"theme": "github-dark", "theme_migrated_101": true}' > $R/state/settings.json; chmod 600 $R/state/settings.json
pre=$($R/bin/sshush --version 2>/dev/null || echo none)
set +e
( cd /; env TMPDIR=$R/tmp/ OPS_TEST_HOST=airhub PIPX_HOME=$R/pipx PIPX_BIN_DIR=$R/bin SSHUSH_STATE_DIR=$R/state /bin/zsh -f $T/b.zsh ) > $T/rerun.log 2>&1
rc=$?
set -e
check_install rerun AirHub $T/rerun.log $rc $R/tmp/sshush-$V-stage. "theme after first launch: GitHub Dark (your saved choice)" "$pre"

# 8. rollback: the new install fails after the old app was moved aside; 1.1.10 must come back
if [[ -n $FROM ]]; then
  R=$T/rollback; mkdir -p $R/tmp $R/state
  pre=$(preinstall $R)
  set +e
  ( cd /; env TMPDIR=$R/tmp/ PATH=$T/failpipx:$PATH OPS_TEST_HOST=airclient PIPX_HOME=$R/pipx PIPX_BIN_DIR=$R/bin \
      SSHUSH_STATE_DIR=$R/state /bin/zsh -f $T/b.zsh ) > $T/rollback.log 2>&1
  rc=$?
  set -e
  after=$($R/bin/sshush --version 2>/dev/null || echo none)
  rb=$(starts "ROLLBACK: " $T/rollback.log)
  back=$(count "ROLLBACK: sshush $pre is back in place" $T/rollback.log)
  stp=$(starts "STOP: the $V install failed and was rolled back" $T/rollback.log)
  ok=FAIL; [[ $rc != 0 && $after == $pre && $rb == 2 && $back == 1 && $stp == 1 && ! -e $R/pipx/sshush-before-$V ]] && ok=PASS
  summary+=("$ok  rollback  before $pre  exit $rc  after $after  rollback lines $rb  back-in-place $back  stop $stp  backup left $([[ -e $R/pipx/sshush-before-$V ]] && echo yes || echo no)")
else
  summary+=("FAIL  rollback not run (give the 1.1.10 wheel as the 3rd argument)")
fi

# 9. wrapper: wrong sha refused; right sha runs the block (which stops at the host check here, so nothing installs)
mkdir -p $T/wsrc/good $T/wsrc/bad
/bin/cp $BLOCK $T/wsrc/good/
print -r -- '( print -r -- TAMPERED )' > $T/wsrc/bad/${BLOCK:t}
for kind in bad good; do
  cat > $T/fake/scp-w <<EOS
#!/bin/zsh
set -e
args=(); for a in "\$@"; do [[ "\$a" == "-q" ]] || args+=("\$a"); done
/bin/cp "$T/wsrc/$kind/\${args[1]##*/}" "\${args[-1]}"
EOS
  chmod 755 $T/fake/scp-w
  /usr/bin/sed -e "s|/usr/bin/scp|$T/fake/scp-w|g" $WRAP > $T/w.zsh
  set +e
  ( cd /; env OPS_TEST_HOST=nowhere OPS_TEST_SWAPUSAGE=x /bin/zsh -f $T/w.zsh ) > $T/wrapper-$kind.log 2>&1
  rc=$?
  set -e
  if [[ $kind == bad ]]; then
    s=$(starts "STOP: ${BLOCK:t} does not match its sha256." $T/wrapper-$kind.log); tam=$(count TAMPERED $T/wrapper-$kind.log)
    ok=FAIL; [[ $rc == 1 && $s == 1 && $tam == 0 ]] && ok=PASS
    summary+=("$ok  wrapper refuses a changed block  exit $rc  stop $s  ran it $tam")
  else
    s=$(starts "STOP: this block is for AirHub, AlphaPro or AirClient, and this Mac is 'nowhere'." $T/wrapper-$kind.log)
    ok=FAIL; [[ $rc == 2 && $s == 1 ]] && ok=PASS
    summary+=("$ok  wrapper runs the pinned block under /bin/zsh -f  exit $rc  block host check reached $s")
  fi
done

mkdir -p $OUT/logs && /bin/cp $T/*.log $OUT/logs/
print -l -- $summary | tee $OUT/test-blocks-result.txt
/bin/rm -rf $T
print -l -- $summary | /usr/bin/awk '/^FAIL/ {f=1} END {exit f}'
