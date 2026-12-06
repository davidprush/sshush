#!/bin/zsh -f
# SSHush release gate, test step (1.1.10): the whole tests/ suite, serially, with every snapshot test, against the
# tree's own src. Scratch HOME and TMPDIR. Fails unless every tests/test_*.py file ran and nothing failed.
# Usage: packaging/full_suite.zsh <venv with pytest> <log dir>
set -o pipefail
export PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin PYTHONDONTWRITEBYTECODE=1
V=${1:?venv}; L=${2:?log dir}
T=${0:A:h:h}
/bin/mkdir -p "$L"
S=$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/sshush-suite.XXXXXX") || exit 1
trap '/bin/rm -rf "$S"' EXIT
/bin/mkdir -p "$S/home" "$S/tmp"
export HOME=$S/home TMPDIR=$S/tmp/ PYTHONPATH=$T/src
cd "$T" || exit 1
# Serial on purpose: -p no:xdist, so no -n can sneak in. Snapshots are compared, never updated.
"$V/bin/pytest" -p no:cacheprovider -p no:xdist -q -rfEs --tb=short --junitxml="$L/full-suite.xml" tests \
  > "$L/full-suite.txt" 2>&1
rc=$?
/usr/bin/tail -25 "$L/full-suite.txt"
"$V/bin/python" "$T/packaging/suite_count.py" "$T" "$L/full-suite.xml" | /usr/bin/tee "$L/full-suite-counts.txt"
crc=$?
if [[ $rc == 0 && $crc == 0 ]]; then print -r -- FULL_SUITE_PASS; exit 0; fi
print -r -- "FULL_SUITE_FAIL pytest_rc=$rc count_rc=$crc"
exit 1
