# SSHush 1.1.11 changes

Final tidy round (Brainstorm brief of 2026-12-05, approved by David). Base: branch `release-1.1.10` at `ff512dd`
(tag `v1.1.10`). The 1.1.10 tree, tag and release files are untouched. Work tree:
`/Users/Shared/GrokProjects/ops-centre/s34-sshush-1.1.11/` (branch `release-1.1.11`). No GitHub push. Commits and the
tag are authored by David P. Rush <davidprush@gmail.com>. No behaviour change and one UI fix (item 0); earlier rounds are in CHANGELOG.md.

## Changes

0. **Menu overlay is a patch, not a band (the one UI change).** In 1.1.10 `MenuVeil` blanked every row from the menu bar
   to one row under the open menu, across the full width. At 120x40 and 160x45 that hid the Hosts list, the top borders
   of both panes, the Inventory tabs and the selected host's details. `MenuVeil` now covers only the box, the shadow
   column and shadow row, and one opaque margin cell on the left, on the right (after the shadow column) and below
   (after the shadow row). Nothing else is covered, so every cell more than two cells from the box is unchanged. The
   1.1.10 rule that no workspace text touches the box border still holds. HUDdy and Slate, every menu.
   `tests/test_119_menu_outside_unchanged.py` compares the composited screen (character, colours, visible attributes)
   with and without the menu, every menu, both themes, 80x24, 120x40 and 160x45 (and the Settings theme drop-down by
   characters); it fails on the 1.1.10 code (`ff512dd`, run from a scratch copy of `src`) and passes now.
   `tests/test_118_menu_edges.py` keeps every case; only the geometry asserts changed, from the full-width band to the
   patch, and 160x45 was added. `tests/test_120_dialogs_render.py` checks every dialog at the three sizes. The menu
   snapshots (`test_070` View/File/... at 120x40, `test_114` Slate menu at three sizes) were regenerated on purpose.
   Pictures: `qa/menu-overlap-1.1.11/before-1.1.10`, `after-1.1.11` (every menu, both themes, three sizes) and
   `dialogs-1.1.11` (every dialog).
1. **trufflehog allowlist, scoped to one file and one detector.** trufflehog reports one unverified `Box` finding in
   the vendored third-party wheel `wheelhouse/textual-8.2.8-py3-none-any.whl`: line 63 of its RECORD, the hash column
   of the `textual/box_model.py` row. It is a file hash, not a credential (it was already present in 1.1.8 to 1.1.10).
   `--exclude-detectors` is global, so it is not used on the tree. `packaging/trufflehog_scoped.zsh` runs three passes
   instead: (1) every detector over everything except that one wheel (`--exclude-paths`, the single regex in
   `packaging/trufflehog-exclude-paths.txt`); (2) that wheel alone with only the Box detector off; (3) that wheel alone
   with only the Box detector on, which must give exactly one finding: that wheel, line 63, and the sha256 of the
   matched text equal to the pinned value. A wheel with any other sha256 gets no exemption and is scanned in full. In
   git mode every distinct blob that ever sat at that path is put through the same passes. The wheel itself is not
   changed (sha256 `267375fd402dc8d981457212efa71f0e3365fd17bba144ba9bb3ed7563cb374a`). The release gate runs the script on
   the tree, on the git history and on the unpacked zip, and all three must pass. Scoping was proven in a scratch
   folder with run-time fake canaries (never committed): a Box-shaped line in another file, the same wheel under
   another name, a modified wheel under the allowlisted name, and a GitHub-token-shaped canary (loose, and committed
   then deleted in history) are all still flagged.
2. **PASTE-BLOCKS.md** describes the real staging: `/usr/bin/mktemp -d "$TMPB/sshush-1.1.11-stage.XXXXXX"` in the block
   and `.../sshush-1.1.11-wrap.XXXXXX` in the wrapper, both removed when they end, and no longer mentions the Ollama
   loopback pre-check or the old `ops-s29` staging path.
3. **pyproject.toml** authors are `David P. Rush <davidprush@gmail.com>`. The licence stays MIT.

Version bump to 1.1.11 follows in the version strings, block and wrapper file names, test-blocks.zsh (previous release is
now 1.1.10) and the snapshots that show the version in the title bar. README's upgrade sentence is corrected.

## House rules kept

Paste block: `/bin/zsh -f`, no `!`, no `#` lines in the subshell, `${TMPDIR:-/tmp}`, `( set -e -o pipefail` + `cd ~`,
the scp wrapper pins the block sha. HUDdy stays the default. No pure white.
