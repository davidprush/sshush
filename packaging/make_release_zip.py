"""Build sshush-s4-<version>.zip (+ .sha256) from a committed work tree into OUTDIR. Unpacks to sshush-<version>/.

Usage: python3.13 make_release_zip.py <tree> <outdir> [--tag vX.Y.Z]

paste-blocks/test-blocks.zsh is always taken from the tree at the pack commit. Pack-time check: the working
file, the blob at HEAD (and at --tag, if given) and the entry read back from the finished zip must be
byte-identical, or this script exits non-zero and removes the zip.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path

args = [a for a in sys.argv[1:] if not a.startswith("--")]
TREE = Path(args[0]).resolve()
OUTDIR = Path(args[1])
TAG = ""
if "--tag" in sys.argv:
    TAG = sys.argv[sys.argv.index("--tag") + 1]
    args = [a for a in args if a != TAG]
VERSION = re.search(r'^version = "([0-9.]+)"', (TREE / "pyproject.toml").read_text(), re.M).group(1)
TOP = f"sshush-{VERSION}"
ZIP = OUTDIR / f"sshush-s4-{VERSION}.zip"
HELPER = "paste-blocks/test-blocks.zsh"
DIST = [
    f"sshush-{VERSION}-py3-none-any.whl",
    f"sshush-{VERSION}.tar.gz",
    "ops_core-0.1.1-py3-none-any.whl",
    "ops_core-0.1.1.tar.gz",
    "huddy_theme-0.2.0-py3-none-any.whl",
    "huddy_theme-0.2.0.tar.gz",
]
BLOCKS = [
    f"block-sshush-{VERSION}.zsh",
    f"wrapper-sshush-{VERSION}.zsh",
    "PASTE-BLOCKS.md",
    "test-blocks.zsh",
    "OPS-ACT-UPDATE.md",
]
TOPFILES = ["CHANGES.md", "README.md", "LICENSE", "CHANGELOG.md", "ops-app.toml", "ops-role.toml"]
BAD = ("__pycache__", ".egg-info", ".venv", ".DS_Store", ".pyc")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def git_blob(rev: str) -> bytes:
    return subprocess.run(["git", "-C", str(TREE), "show", f"{rev}:{HELPER}"], check=True, capture_output=True).stdout


def fail(msg: str) -> None:
    print("PACK STOP:", msg)
    if ZIP.exists():
        ZIP.unlink()
    sys.exit(1)


work = (TREE / HELPER).read_bytes()
dirty = subprocess.run(["git", "-C", str(TREE), "status", "--porcelain", "--", "."], capture_output=True, text=True, check=True).stdout.strip()
if dirty:
    print("PACK STOP: the tree has uncommitted changes; commit first:\n" + dirty)
    sys.exit(1)
if git_blob("HEAD") != work:
    print("PACK STOP: working test-blocks.zsh differs from HEAD")
    sys.exit(1)
if TAG and git_blob(TAG) != work:
    print(f"PACK STOP: working test-blocks.zsh differs from tag {TAG}")
    sys.exit(1)

files: list[tuple[str, Path]] = []
for name in DIST:
    files.append((f"dist/{name}", TREE / "dist" / name))
    files.append((f"dist/{name}.sha256", TREE / "dist" / f"{name}.sha256"))
wh = TREE / "wheelhouse"
manifest = wh / "WHEELHOUSE.sha256"
assert manifest.is_file(), manifest
wheels = sorted(p for p in wh.iterdir() if p.suffix == ".whl")
assert wheels, "wheelhouse has no wheels"
assert not list(wh.glob("*.tar.gz")), "wheelhouse must not contain sdists"
for p in wheels:
    assert "py3-none-any" in p.name or "macosx" in p.name, p.name
    assert "x86_64" not in p.name, p.name
    files.append((f"wheelhouse/{p.name}", p))
files.append(("wheelhouse/WHEELHOUSE.sha256", manifest))
for name in BLOCKS:
    files.append((f"paste-blocks/{name}", TREE / "paste-blocks" / name))
for name in TOPFILES:
    files.append((name, TREE / name))
files.append((".gitleaks.toml", TREE / "packaging" / "gitleaks-release.toml"))
for p in sorted((TREE / "docs").rglob("*")):
    if p.is_file() and not any(b in str(p) for b in BAD):
        files.append((str(p.relative_to(TREE)), p))
for arc, p in files:
    assert p.is_file(), p
    assert not any(b in arc for b in BAD), arc
for name in DIST:
    line = (TREE / "dist" / f"{name}.sha256").read_text().split()
    assert line[0] == sha((TREE / "dist" / name).read_bytes()) and line[1] == name, name
listed: dict[str, str] = {}
for raw in manifest.read_text().splitlines():
    if raw.strip():
        digest, name = raw.split()
        listed[name] = digest
assert set(listed) == {p.name for p in wheels}, (set(listed), {p.name for p in wheels})
for p in wheels:
    assert listed[p.name] == sha(p.read_bytes()), p.name
man_text = "".join(f"{sha(p.read_bytes())}  {arc}\n" for arc, p in files)
OUTDIR.mkdir(parents=True, exist_ok=True)
if ZIP.exists():
    ZIP.unlink()
with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as z:
    for arc, p in files:
        z.write(p, f"{TOP}/{arc}")
    z.writestr(f"{TOP}/MANIFEST.sha256", man_text)
with zipfile.ZipFile(ZIP) as z:
    packed = z.read(f"{TOP}/{HELPER}")
if packed != work:
    fail("the helper read back from the zip is not byte-identical to the tree's test-blocks.zsh")
(OUTDIR / f"sshush-s4-{VERSION}.zip.sha256").write_text(f"{sha(ZIP.read_bytes())}  sshush-s4-{VERSION}.zip\n")
print(f"helper check: working == HEAD{' == ' + TAG if TAG else ''} == zip entry, {len(work)} bytes, sha256={sha(work)}")
print(sha(ZIP.read_bytes()), ZIP, len(files) + 1, "entries", len(wheels), "wheels")
