# SSHush 1.1.9 changes

Leftovers from 1.1.8 (Brainstorm brief of 2026-12-05, approved by David). Base: tag `v1.1.8` (`778dec2`) plus the
follow-up commit `8b89211` (the `#`-comment check in `paste-blocks/test-blocks.zsh`). The 1.1.8 tree, tag, release zip
and archive entry are untouched. Work tree: `/Users/Shared/GrokProjects/ops-centre/s32-sshush-1.1.9/`. No GitHub push.
Commits and the tag are authored by David P. Rush <davidprush@gmail.com>.

## Fixes

- **No `#` comment lines in the paste block.** The 1.1.8 block had comment lines at 66, 77 and 78 inside its subshell,
  which breaks when the block is pasted into an interactive zsh. They are gone from the 1.1.9 block. What they said:
  an interrupted run leaves the old app in the `-before-` backup folder and the block puts it back first (line 66);
  the old venv is moved aside rather than reinstalled over, because a reinstall re-resolves huddy-theme and ops-core
  from PyPI, where they do not exist, and the ROLLBACK function restores it if the new install fails (lines 77 and 78).
  The `test-blocks.zsh` check from `8b89211` now passes on the block and the wrapper.
- **The release helper cannot go stale again.** `packaging/make_release_zip.py` builds the zip from the tree. It takes
  `paste-blocks/test-blocks.zsh` from the tree at the pack commit (never from an earlier zip), and at pack time it
  refuses to finish unless the working file, `HEAD`'s blob and the zip entry are byte-identical (and, if the tag
  exists, the tag's blob too). It prints the sha256 and byte size it packed.
- **Authorship note.** Archive commit `20226c1` in `sshush-2026-11` is authored by Grok Bot. History there is not
  rewritten; the repo config and every new commit use David P. Rush <davidprush@gmail.com> (see HANDOVER.md).

## What did not change

SSHush itself (CLI, TUI, mesh, keys, Ops Centre commands) is the 1.1.8 code with the version string bumped. The offline
wheelhouse (17 wheels, only the sshush wheel is new) and the block's install, rollback and swap-info-only behaviour are
as in 1.1.8. Snapshots changed only where the version string appears.

## House rules kept

Paste block: `/bin/zsh -f`, no `!`, no `#` lines in the subshell, `${TMPDIR:-/tmp}`, `( set -e -o pipefail` + `cd ~`,
the scp wrapper pins the block sha. HUDdy stays the default. No pure white.

## Tag history (local only, never pushed)

`v1.1.9` is made on this tree only if the candidate zip builds and passes. The 1.1.8 tag (`778dec2`) and older are
untouched.
