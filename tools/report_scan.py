"""Precise secret scan for a qualification report.

- Masks the test suite's own fixture passphrases (they appear when pytest
  prints test source in a failure traceback). They are public test literals,
  not user secrets, and are replaced with [fixture-passphrase].
- Flags real hazards: private-key armor of any kind, and passphrase=/password=
  assignments with a literal value that is not a known fixture.
Prints line numbers only, never the matched text. Exit 1 on a real finding.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

FIXTURES = ("correct horse 1", "correct horse", "hunter2secret", "hunter2")
ARMOR = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|BEGIN OPENSSH PRIVATE KEY")
ASSIGN = re.compile(r"(?i)\b(passphrase|password|passwd)\s*[=:]\s*['\"]([^'\"]+)['\"]")


def main(path: str) -> int:
    report = Path(path)
    lines = report.read_text(encoding="utf-8", errors="replace").splitlines()
    masked = 0
    real: list[tuple[int, str]] = []
    out: list[str] = []
    for number, line in enumerate(lines, 1):
        if ARMOR.search(line):
            real.append((number, "private-key armor"))
        for match in ASSIGN.finditer(line):
            if match.group(2) not in FIXTURES:
                real.append((number, f"{match.group(1).lower()} literal"))
        new = line
        for literal in FIXTURES:
            new = new.replace(literal, "[fixture-passphrase]")
        if new != line:
            masked += 1
        out.append(new)
    report.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"fixture passphrase literals masked on {masked} line(s) (test source, not user secrets)")
    if real:
        for number, kind in real:
            print(f"WARNING line {number}: {kind}; do not share this report until reviewed")
        return 1
    print("no private-key armor or non-fixture passphrase text found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
