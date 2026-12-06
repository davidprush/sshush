#!/usr/bin/env fish
# SSHush 0.5.2 macOS qualification. Run from the unpacked evaluation bundle:
#   cd ~/Downloads/sshush-0.5.2-eval; and fish tools/mac-qualify.fish
#   fish tools/mac-qualify.fish --state "$HOME/path/to/live-state"   (optional)
#
# What it does:
#  - uses /tmp/sshush-mac-check312/bin/python explicitly (no activation)
#  - records sw_vers, uname, Python, pip freeze, TERM/TERM_PROGRAM, terminal size
#  - installs the bundled wheel with constraints.txt into that venv only
#  - copies (never modifies) the live state and checks startup/preferences/
#    inventory preservation on the copy with network sockets refused
#  - installs pytest into a temporary --target folder (not into the venv) and
#    runs the shipped portable tests, including the 4-size layout checks
#  - runs the disposable localhost-only sshd tests if /usr/sbin/sshd works
#  - never prints secrets; writes one report file and prints its path
# It does not touch ~/.ssh, launchd, Keychain, or the original live state.

set -g VENV /tmp/sshush-mac-check312
set -g PY $VENV/bin/python
set -g LIVE_DEFAULT "$HOME/Library/Application Support/sshush-mac-live-check"
set -g LIVE $LIVE_DEFAULT
argparse 'state=' 'h/help' -- $argv
or exit 2
if set -q _flag_help
    echo "usage: fish tools/mac-qualify.fish [--state PATH]"
    echo "  --state PATH  live SSHush state folder to copy-check (default: $LIVE_DEFAULT)"
    exit 0
end
if set -q _flag_state
    set -g LIVE $_flag_state
end
set -g BUNDLE (pwd)
set -g STAMP (date +%Y%m%d-%H%M%S)
set -g WORK (mktemp -d /tmp/sshush-qualify-XXXXXX)
set -g REPORT "$HOME/sshush-0.5.2-mac-qualify-$STAMP.txt"
set -g WHEEL $BUNDLE/dist/sshush-0.5.2-py3-none-any.whl

function section --argument-names title
    echo "" >>$REPORT
    echo "== $title ==" >>$REPORT
end

if not test -x $PY
    echo "Missing $PY. Nothing was changed." >&2
    exit 2
end
if not test -f $WHEEL
    echo "Run this from the unpacked sshush-0.5.2-eval folder (missing $WHEEL)." >&2
    exit 2
end

echo "SSHush 0.5.2 macOS qualification report $STAMP" >$REPORT
section "Environment"
sw_vers >>$REPORT 2>&1
uname -a >>$REPORT 2>&1
$PY -VV >>$REPORT 2>&1
echo "TERM=$TERM TERM_PROGRAM=$TERM_PROGRAM TERM_PROGRAM_VERSION=$TERM_PROGRAM_VERSION" >>$REPORT
echo "COLORTERM=$COLORTERM NO_COLOR="(set -q NO_COLOR; and echo set; or echo unset) >>$REPORT
echo "terminal size: "(tput cols 2>/dev/null)"x"(tput lines 2>/dev/null) >>$REPORT
echo "fish $version" >>$REPORT
section "pip freeze before"
$PY -m pip freeze >>$REPORT 2>&1

section "Checksums"
shasum -a 256 -c SHA256SUMS >>$REPORT 2>&1
and echo "RESULT checksums: pass" >>$REPORT
or echo "RESULT checksums: fail" >>$REPORT

section "Install wheel into $VENV with constraints"
$PY -m pip install --upgrade -c $BUNDLE/constraints.txt $WHEEL >>$REPORT 2>&1
and echo "RESULT install: pass" >>$REPORT
or echo "RESULT install: fail" >>$REPORT
$VENV/bin/sshush --version >>$REPORT 2>&1
section "pip freeze after"
$PY -m pip freeze >>$REPORT 2>&1

section "Live state copy checks (original is only hashed)"
if test -d "$LIVE"
    cp -Rp "$LIVE" $WORK/state-copy
    $PY $BUNDLE/tools/state_copy_check.py "$LIVE" $WORK/state-copy >>$REPORT 2>&1
else
    echo "SKIP: no live state at $LIVE" >>$REPORT
    if test "$LIVE" = "$LIVE_DEFAULT"
        echo "NOTE: the default state path does not exist. If your live state is elsewhere," >>$REPORT
        echo "      rerun with: fish tools/mac-qualify.fish --state /path/to/state" >>$REPORT
        echo "      This check is not counted as a pass." >>$REPORT
    else
        echo "NOTE: --state was given but that folder does not exist. Nothing was copied." >>$REPORT
    end
end

section "Read-only acceptance script"
$PY $BUNDLE/tools/mac_acceptance.py >>$REPORT 2>&1

section "Portable test suite (installed wheel, pytest in a temporary folder)"
$PY -m pip install --quiet --target $WORK/testdeps -c $BUNDLE/constraints.txt pytest pytest-asyncio >>$REPORT 2>&1
if test -x /usr/sbin/sshd
    echo "sshd: /usr/sbin/sshd present; disposable fixture tests will run on a local interface address" >>$REPORT
else
    echo "sshd: not available; the SSH fixture test will SKIP" >>$REPORT
end
cd $WORK
cp -R $BUNDLE/tests $WORK/tests
env -u NO_COLOR PYTHONPATH=$WORK/testdeps:$WORK SSHUSH_TEST_SSHD=/usr/sbin/sshd $PY -m pytest $WORK/tests -q -rs --color=no -p no:cacheprovider >>$REPORT 2>&1
and echo "RESULT portable-tests: pass" >>$REPORT
or echo "RESULT portable-tests: fail (see above)" >>$REPORT
cd $BUNDLE

section "Secret scan of this report"
# Masks the suite's public fixture passphrases (shown in failure tracebacks)
# and flags only real hazards, by line number.
$PY $BUNDLE/tools/report_scan.py $REPORT >$WORK/scan.txt 2>&1
and echo "RESULT secret-scan: pass" >>$WORK/scan.txt
or echo "RESULT secret-scan: REVIEW (see warnings above)" >>$WORK/scan.txt
cat $WORK/scan.txt >>$REPORT

section "Manual Ghostty checks (optional)"
echo "Optional, not a release gate. docs/MACOS_CHECKLIST.md lists by-eye checks you may run in Ghostty." >>$REPORT
rm -rf $WORK
echo $REPORT
