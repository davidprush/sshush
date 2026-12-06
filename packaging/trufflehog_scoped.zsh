#!/bin/zsh -f
# SSHush release gate: trufflehog with ONE scoped allowlist and nothing else.
#
# The vendored third-party wheel wheelhouse/textual-8.2.8-py3-none-any.whl (never modified; sha256 pinned below) holds
# one trufflehog "Box" hit, unverified: line 63 of its RECORD file, the hash column of the textual/box_model.py row.
# It is a file hash, not a credential. trufflehog's --exclude-detectors is global, so it is NOT used on the tree.
# The allowlist is scoped to that one file and that one detector like this:
#   1. main pass     every detector over everything EXCEPT that wheel (--exclude-paths: packaging/trufflehog-exclude-paths.txt,
#                    one regex that matches only that wheel's file name). Must find 0.
#   2. wheel, other  the wheel alone, Box detector excluded, every other detector on. Must find 0.
#   3. wheel, Box    the wheel alone, Box detector only. Must find exactly 1: that wheel, line 63, Box, and the sha256 of the
#                    matched text equal to ALLOW_RAW_SHA. A second Box hit, or a different one, fails.
#   If a copy of the wheel does not have the pinned sha256, the exemption does not apply to it: it is scanned in full
#   (all detectors) and must find 0. A Box hit in any other file is found by pass 1 and fails the gate.
# In git mode the same passes run over the history: pass 1 skips that path, and every distinct blob that ever sat at that
# path in any ref is extracted and put through passes 2 and 3 (or the full scan when its sha256 is not the pinned one).
#
# Usage: trufflehog_scoped.zsh fs|git <dir> <outdir> [label]
#   fs  <dir> is a source tree or an unpacked zip
#   git <dir> is a git repository (all refs)
# Environment: TRUFFLEHOG = path of the trufflehog binary (default: trufflehog on PATH). Exit 0 only if every pass is clean.
set -o pipefail
export PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
MODE=${1:?fs or git}; SRC=${2:?directory}; OUT=${3:?output folder}; LABEL=${4:-$MODE}
HERE=${0:A:h}
TH=${TRUFFLEHOG:-trufflehog}
EXCL=$HERE/trufflehog-exclude-paths.txt
ALLOW_WHEEL=textual-8.2.8-py3-none-any.whl
ALLOW_WHEEL_SHA=267375fd402dc8d981457212efa71f0e3365fd17bba144ba9bb3ed7563cb374a
ALLOW_DETECTOR=Box
ALLOW_LINE=63
ALLOW_RAW_SHA=fd2471577d4a8442da1ed801a2873dc39403d9829a87e3a433ef2d9b247cff2f
COMMON=(--no-update --no-verification --results=verified,unknown,unverified --json)
/bin/mkdir -p "$OUT"
fail=0
N=0

show() {  # print each finding of a json-lines file: detector, file, line, commit, verified
  /opt/homebrew/bin/python3.13 -c '
import json, sys
for line in open(sys.argv[1]):
    if "DetectorName" not in line:
        continue
    d = json.loads(line); m = d["SourceMetadata"]["Data"]; m = m.get("Filesystem") or m.get("Git") or {}
    print("   ", d["DetectorName"], m.get("file", "?"), m.get("line", ""), (m.get("commit") or "")[:7], "verified" if d.get("Verified") else "unverified")' "$1"
}
run() {  # <name> <trufflehog args...>: sets N to the number of findings; a failed run fails the gate
  local name=$1; shift
  local rc=0 f=$OUT/th-$LABEL-$name.json
  "$TH" "$@" $COMMON > "$f" 2> "$OUT/th-$LABEL-$name.err" || rc=$?
  N=$(/usr/bin/grep -c '"DetectorName"' "$f" || true)
  print -r -- "trufflehog $LABEL $name: rc=$rc findings=$N"
  if (( N > 0 )); then show "$f"; fi
  (( rc == 0 )) || { print -r -- "  trufflehog exited $rc"; fail=1; }
}
expect_zero() { if (( N == 0 )); then :; else fail=1; fi }

# pass 1: everything except the one wheel
if [[ $MODE == fs ]]; then run main filesystem "$SRC" --exclude-paths="$EXCL"
elif [[ $MODE == git ]]; then run main git "file://$SRC" --exclude-paths="$EXCL"
else print -r -- "STOP: mode must be fs or git"; exit 2; fi
expect_zero

# passes 2 and 3 for every copy of the wheel
WHEELS=()
if [[ $MODE == fs ]]; then
  WHEELS=("${(@f)$(/usr/bin/find "$SRC" -type f -name "$ALLOW_WHEEL" -not -path '*/.git/*' | /usr/bin/sort)}")
  WHEELS=(${WHEELS:#})
else
  i=0
  for blob in ${(f)"$(git -C "$SRC" log --all --no-abbrev --raw --format= --no-renames -- "*$ALLOW_WHEEL" | /usr/bin/awk '$5 != "D" {print $4}' | /usr/bin/sort -u)"}; do
    i=$(( i + 1 ))
    /bin/mkdir -p "$OUT/blob-$LABEL-$i"
    git -C "$SRC" cat-file blob "$blob" > "$OUT/blob-$LABEL-$i/$ALLOW_WHEEL"
    WHEELS+=("$OUT/blob-$LABEL-$i/$ALLOW_WHEEL")
  done
fi
print -r -- "$LABEL: $#WHEELS copy(ies) of $ALLOW_WHEEL to check ($MODE)"
j=0
for w in $WHEELS; do
  j=$(( j + 1 ))
  got=$(/usr/bin/shasum -a 256 "$w" | /usr/bin/awk '{print $1}')
  if [[ $got != $ALLOW_WHEEL_SHA ]]; then
    print -r -- "$LABEL: copy $j has sha256 $got, not the pinned one: no exemption, full scan"
    run wheel-$j-full filesystem "$w"; expect_zero
    continue
  fi
  print -r -- "$LABEL: copy $j has the pinned sha256 (exemption: $ALLOW_DETECTOR, RECORD line $ALLOW_LINE, this file only)"
  run wheel-$j-other filesystem "$w" --exclude-detectors=$ALLOW_DETECTOR; expect_zero
  run wheel-$j-box filesystem "$w" --include-detectors=$ALLOW_DETECTOR
  if ! /opt/homebrew/bin/python3.13 -c '
import hashlib, json, sys
wheel, detector, line, want = sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
hits = [json.loads(l) for l in open(sys.argv[1]) if "DetectorName" in l]
ok = len(hits) == 1
if ok:
    h = hits[0]; m = h["SourceMetadata"]["Data"]["Filesystem"]
    ok = (h["DetectorName"] == detector and m["file"].endswith(wheel) and m["line"] == line
          and hashlib.sha256(h["Raw"].encode()).hexdigest() == want)
print("   allowlisted finding is exactly the known one" if ok else "   BOX FINDINGS DIFFER from the one allowlisted (count %d)" % len(hits))
sys.exit(0 if ok else 1)' "$OUT/th-$LABEL-wheel-$j-box.json" "$ALLOW_WHEEL" "$ALLOW_DETECTOR" "$ALLOW_LINE" "$ALLOW_RAW_SHA"; then fail=1; fi
done

if (( fail == 0 )); then print -r -- "trufflehog $LABEL: PASS (0 findings; 1 allowlisted $ALLOW_DETECTOR finding in $ALLOW_WHEEL line $ALLOW_LINE)"; exit 0; fi
print -r -- "trufflehog $LABEL: FAIL"; exit 1
