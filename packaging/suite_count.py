"""Release gate (1.1.10): per-file pass/fail/skip from the full-suite junit xml.

Exits non-zero unless every tests/test_*.py file in the tree has at least one collected case, no case failed or
errored, and the xml names no file outside tests/. Usage: suite_count.py <tree> <junit.xml>
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path


def main(tree: Path, xml_path: str) -> int:
    files = sorted(p.name for p in (tree / "tests").glob("test_*.py"))
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for case in ET.parse(xml_path).getroot().iter("testcase"):
        parts = case.get("classname", "").split(".")
        name = next((part + ".py" for part in parts if part.startswith("test_")), "?")
        kinds = {child.tag for child in case}
        slot = 1 if kinds & {"failure", "error"} else 2 if "skipped" in kinds else 0
        counts[name][slot] += 1
    print(f"{'file':42} pass fail skip")
    for name in files:
        p, f, s = counts.get(name, [0, 0, 0])
        print(f"{name:42} {p:4} {f:4} {s:4}" + ("   NOT RUN" if p + f + s == 0 else ""))
    extra = sorted(set(counts) - set(files))
    for name in extra:
        print(f"{name:42} {counts[name][0]:4} {counts[name][1]:4} {counts[name][2]:4}   (not a tests/ file)")
    ran = [name for name in files if sum(counts.get(name, [0, 0, 0])) > 0]
    tp, tf, ts = (sum(v[i] for v in counts.values()) for i in range(3))
    print(f"TOTAL pass={tp} fail={tf} skip={ts} files_ran={len(ran)}/{len(files)}")
    return 0 if files and len(ran) == len(files) and tf == 0 and not extra else 1


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2]))
