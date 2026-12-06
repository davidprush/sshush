# Changelog

## 1.1.11 (2026-12-05)

Final tidy round on 1.1.10. See CHANGES.md for details. No change to what SSHush does. One UI fix: the open menu.

- **Open menus no longer hide the workspace.** 1.1.10 painted a full-width opaque band from the menu bar to the bottom
  of the open menu; at 120x40 and 160x45 that hid the Hosts list, the top borders of both panes, the Inventory tabs and
  the selected host's details. A menu now overlays only its own box, its shadow (right column, bottom row) and an
  opaque margin of one cell beyond the box, so no text still touches the border (the 1.1.10 gain). Every cell more than
  two cells from the box is identical to the screen without the menu, for every menu, HUDdy and Slate, at 80x24,
  120x40 and 160x45. New tests: `tests/test_119_menu_outside_unchanged.py` (fails on the 1.1.10 code, passes now) and
  `tests/test_120_dialogs_render.py` (every dialog: panel inside the screen, nothing leaking around it, no pure white).
  Pictures before and after: `qa/menu-overlap-1.1.11/`.
- The trufflehog gate has one scoped allowlist: the unverified `Box` hit on line 63 of the vendored
  `wheelhouse/textual-8.2.8-py3-none-any.whl` (a file hash in its RECORD). The wheel is unchanged (sha256 pinned in
  `packaging/trufflehog_scoped.zsh`). A Box hit in any other file, or any other detector anywhere, still fails the gate.
- `paste-blocks/PASTE-BLOCKS.md` no longer describes the removed Ollama pre-check or the old staging path; it describes
  the real `mktemp -d "$TMPB/sshush-1.1.11-stage.XXXXXX"` staging and the wrapper's `sshush-1.1.11-wrap.XXXXXX`.
- `pyproject.toml` authors: David P. Rush <davidprush@gmail.com>. Licence stays MIT.
- README: the upgrade sentence lists 1.1.8, 1.1.9 and 1.1.10 correctly (1.1.10 had garbled it).

## 1.1.10 (2026-12-05)

Closing round for every open SSHush defect. See CHANGES.md for details.

- Open menus sit on an opaque band (theme `$background`) that covers every row of the box plus a one-cell shadow
  column and shadow row, so host-list and pane text is never cut mid-word at the box edge (HUDdy and Slate, 80x24 and
  120x40). Regression: `tests/test_118_menu_edges.py`; before/after pictures in `qa/menu-overlap-1.1.10/`.
- The 16 stale cases that still expected the pre-1.1.6 see-through dialogs now assert the opaque-dialog design.
- The release gate runs the full `tests/` suite serially (`packaging/full_suite.zsh`) and fails unless every
  `tests/test_*.py` file ran. Snapshot tests no longer share a fixed `/tmp` scratch folder.
- The paste block stages in `sshush-1.1.10-stage.XXXXXX` and the wrapper in `sshush-1.1.10-wrap.XXXXXX`.
- The leftover Ollama loopback pre-check is gone from the block (SSHush never uses a model server).
- Test fixtures no longer hold a real volume path or a stored private-key placeholder; throwaway keys are made at
  test time. gitleaks and trufflehog report 0 findings with no new allowlist entries.


## 1.1.9 (2026-12-05)

Paste-block and packaging round on 1.1.8. See CHANGES.md for details. No change to what SSHush does.

- The paste block and wrapper have no `#` comment lines inside the subshell, so the `# comment line` check in
  `paste-blocks/test-blocks.zsh` passes on them (1.1.8 had three at lines 66, 77 and 78).
- Release packaging now lives in the tree (`packaging/make_release_zip.py`) and always packs `test-blocks.zsh` from the
  tree at the pack commit. At pack time it fails unless the working file, the committed file and the file read back
  out of the finished zip are byte-identical. (The 1.1.8 zip shipped an older helper, 13,613 bytes against 14,560 at
  the tag.)
- `HANDOVER.md` records that archive commit `20226c1` in `sshush-2026-11` is authored by Grok Bot; the archive history
  is not rewritten.

## 1.1.8 (2026-12-04)

Offline-install round on 1.1.7. See CHANGES.md for details.

- The release zip now includes a sha-pinned wheelhouse of every runtime dependency (arm64 macOS, Python 3.13 wheels
  only). The paste block verifies all N wheels and prints `offline: all N wheels in the zip` before it touches the
  existing install, then installs with `--no-index --find-links` so it never contacts the network.
- A missing or mismatched wheel stops the block with nothing installed. pipx rollback if the install itself fails is
  unchanged.

## 1.1.7 (2026-12-03)

Small round on 1.1.6. See CHANGES.md for details.

- The install wrapper (and the block, in the same form) strips a trailing slash from TMPDIR before joining a path, so a
  TMPDIR that already ends in / no longer produces T//. test-blocks checks the real expanded paths.
- Real Ghostty captures of Themes and Help at 80x24 in HUDdy and Slate (1.1.5 vs 1.1.7) are in evidence/ghostty/.

## 1.1.6 (2026-12-03)

Polish round on 1.1.5. See CHANGES.md for details.

- Themes and Help dialogs are fully opaque (`SSHushModal` overrides Textual's `ModalScreen` 60% overlay): host names
  from the screen behind no longer show through the border, the padding, or the 1-cell margin around the box at 80x24,
  in every theme.
- In demo mode the Settings / About line shows the friendly `state_label` (`demo`), never a raw temp path. The same
  rule is tested on every main screen.
- Topology `~` (illustrative) spokes read at least 3:1 against the background in every theme, 4.5:1 where a lift
  reaches it. Measured from the drawn screen for all 24 themes.

## 1.1.5 (2026-12-03)

Polish round on 1.1.4. See CHANGES.md for details.

- The T dialog opens on the theme in use, marked `✓ … (current)`, so Enter keeps it; it has a Close button and fits
  80x24. HUDdy is first (marked default) in the Themes menu and the T dialog, then HUDdy Slate once enabled, a divider,
  then the rest.
- All text reads at least 4.5:1 in every theme (muted text, placeholders, Select prompts, the focused title, status
  values, menu and dialog titles, status words, mesh-view labels); disabled buttons stay dimmer but at least 3:1, at
  full opacity. Measured from the drawn screen for all 24 themes.
- STATE shows `demo`, `~/…/<folder>` or the folder name, never a temp path. The Hosts hint is `n add · Enter select` in
  the status-bar key style. Scrollbars use the theme colours. The Themes menu scrolls with ▲/▼ cues at 80x24; at
  120x40 the Hosts list fits its hosts with a `6 hosts · press n to add` line.
- The release zip ships a `.gitleaks.toml`, and `redact.py` holds no literal key header: gitleaks on the unzipped zip
  (wheels and sdists expanded) reports nothing. Documentation examples use RFC 5737 addresses.
- `stop_service` reports a service that exits while being checked as stopped; the service lifecycle test waits on
  events instead of fixed times.

## 1.1.4 (2026-12-03)

Fix round on 1.1.3 (functional items 1-7, visual items V1-V5). See CHANGES.md for details.

- `mypy --strict` clean (typing only). The `jobs.sqlite.bak-*` backup is created with mode 600 (O_EXCL, never through
  a symlink). `sshush tui --demo` is accepted. Two workflow tests no longer look for a machine-wide `sleep 30`.
- One universal paste block for AirHub, AlphaPro and AirClient (host detection), fetched by a wrapper that pins its
  sha256 and runs it with `/bin/zsh -f`; no `!`, `${TMPDIR:-/tmp}` only, swap reported as information only. A failed
  install rolls back to the previous version (also in `scripts/install.sh`).
- Contrast: unfocused pane titles use a new `$label-dim` (4.5:1 or better), status-bar labels and the brand a new
  `$hud-label` (4.5:1 on the primary fill), muted text at least 3:1; measured from the drawn screen for every theme.
  Unfocused pane titles are brighter in HUDdy (an intentional look change).
- GitHub Light background `#f6f8fa` (no pure white in any theme).
- 80x24: version always in the header, Hosts stacked above the details, status bar fitted to the width (HELP always
  kept, STATE cut from the left). 120x40: the activity log takes only the rows it needs.
- `sshush themes list`: heading, HUDdy first marked default, colour swatches on a terminal.
- `.gitleaksignore` suppresses the two synthetic historic findings in `gitleaks git` too. LICENSE: David P. Rush.

## 1.1.3 (2026-11-30)

Additive follow-up to 1.1.2 (Ops Brief S24 Part C). All 1.1.2 behaviour is preserved. The default look (HUDdy and
GitHub Dark, and every other default theme) is pixel-identical to 1.1.2: every 1.1.2 snapshot differs only in the
version shown in the title bar.

- **HUDdy Slate, an opt-in alternate theme** (`huddy-theme` 0.2.0, was 0.1.0). Canonical Slate tokens: panels
  `#090e18`, text `#d9e4f1`, accent `#78c8dc`, no pure white. A focused tab and a selected row use `#090e18` text on
  `#78c8dc`; menus and dialogs stay see-through. Choose it with `sshush themes set slate` or a
  settings file. It is not in the default theme list, the picker, the `t` cycle or the default Settings dropdown
  (it appears in them while it is the theme in use); `sshush themes list --all` lists it. A saved theme is never
  overwritten, and HUDdy stays the default.
- `huddy-theme` is pinned to 0.2.0 (default HUDdy and GitHub Dark tokens are byte-identical to 0.1.0). Paste blocks
  and test-blocks use the 0.2.0 wheel (sha256 `f100c91f…`) and stage in `${TMPDIR:-/tmp}/ops-s24-sshush-1.1.3`.
- New tests (`tests/test_114_slate.py`, golden values in `tests/fixtures/golden_112.json` from the 1.1.2 code).

## 1.1.2 (2026-11-28)

Additive follow-up to 1.1.1. All 1.1.1 behaviour is preserved, except the Ops forced-command path.

- **Absolute `~/.local/bin/ops-agent` path in every Ops forced command.** Forced commands run under
  `PATH=/usr/bin:/bin:/usr/sbin:/sbin`, so the bare name `ops-agent` is not found. `ops-read`, `ops-act`
  and `act-gate` now use the destination account's absolute `<HOME>/.local/bin/ops-agent <mode>`, with
  `<HOME>` resolved on the destination at preview/install time (never the source home). The allow-list
  accepts only that exact form (safe path characters, no `..`). If the agent is missing, the line is still
  written and the preview/JSON report `agent_present: false` with a warning. `mesh authkeys install` and
  `mesh ops-act` rewrite existing 1.1.1 bare-name lines inside SSHush's marked block (preview shows old and
  new lines; undo restores them). When the command is already set to the same mode but the remote still has
  a bare name, that is a migration, not a no-op: the real remote file is read first, and `noop: true` is
  reported only when every ops-act line in the marked block is already the exact absolute form. An already-set
  no-op now includes `noop: true` in
  `sshush-ops-act/1`. `ops-models` is unchanged (`command="/usr/bin/false"`). See
  `paste-blocks/OPS-ACT-UPDATE.md`.

## 1.1.1 (2026-11-28)

Additive follow-up to 1.1.0. All 1.1.0 behaviour is preserved. No look, layout, theme, key-generation or
`~/.ssh` behaviour change. Key files are never deleted.

- **`sshush keys retire <fingerprint>`**: without `--confirm`, preview only (fingerprint, purpose, whether it is the
  active key, where it is installed from SSHush records, what stops working, and the exact phrase). With
  `--confirm "APPROVE RETIRE <fingerprint>"` the key is marked retired in SSHush key status; the file is kept. Wrong
  or missing phrase, an unknown or already-retired key, or the only active key for a purpose that is installed on a
  host (use `mesh rekey` instead) exits non-zero and changes nothing. Recorded as a change, so `sshush undo apply`
  un-retires it. `--json` uses schema `sshush-keys-retire/1` (fingerprint, purpose, status, phrase or change_id; never
  key text).
- **`sshush keys copy-public <fingerprint>`**: after `APPROVE COPY PUBLIC <fingerprint>`, the public key line is
  copied with `pbcopy` or OSC 52 (never printed). Stdout and `--json` (`sshush-keys-copy/1`) contain only fingerprint,
  purpose and `copied`. The private key is never read.
- **`sshush mesh ops-act --to <mac> --command act-gate|act`**: switches only the ops-act forced-command line inside
  SSHush's marked block between the two allow-listed option strings. Preview, typed phrase `APPROVE OPS-ACT <mac> <plan16>`,
  backup, recorded change, and undo. The chosen command is persisted per destination so a later `mesh authkeys install`
  regenerates the same command. See `paste-blocks/OPS-ACT-UPDATE.md`.
- **`n_keys`** on `sshush keys --json`: integer row count (including retired) at the top level after `keys`. Schema id
  stays `sshush-keys/1`; every existing field is unchanged. Ops Centre 0.6.0 treats `n_keys` as optional.

## 1.1.0 (2026-11-26)

Ops Centre onboarding (Spec 2.1 stage S4). SSHush stays 100% standalone: nothing changes when Ops Centre is absent.
No look, layout, mesh, approval, pinning, subnet or `~/.ssh` behaviour change.

- **`sshush health --json`**: one `ops-health/1` object (built and checked with `ops-core` 0.1.1), local state only,
  counters `hosts_total`, `hosts_reachable`, `keys_ok`, `ops_keys_ok` and (once a sync ran) `last_sync_age_s`; theme
  id and source; swap and RSS. A payload with anything secret-like becomes `invalid-health`. `host` comes from the
  fleet's `this`, the new optional settings key `ops_host`, or `SSHUSH_OPS_HOST`, and is never invented.
- **`sshush keys --json`** (`sshush-keys/1`): key metadata only, scrubbed and refused if anything secret-like remains.
  `keys list` and `keys generate` are unchanged.
- **Restricted Ops keys** `ops-read`, `ops-act`, `ops-models` (`sshush mesh ops-keys`, typed approval
  `APPROVE NEW KEYS ops-read,ops-act,ops-models`), installed through the existing authorized_keys block with forced
  commands matching ops-agent 0.1.2, and client stanzas with `IdentitiesOnly yes` and `ConnectTimeout 3`. The
  authorized_keys line validator (local and remote) accepts each Ops option string only on its own purpose's line.
- **Packaged `ops-app.toml` (`ops-app/2`) and `ops-role.toml` (`ops-role/1`)**.
- **Dependencies:** `ops-core>=0.1.1,<0.2` and `huddy-theme==0.1.0`, installed from the local wheels shipped in
  `dist/`. HUDdy and GitHub Dark tokens now come from `huddy-theme`; SSHush 1.0.3's own variant roles stay as explicit
  overrides (`themes.SSHUSH_VARIANT`), so every palette is byte-identical to 1.0.3.
- Snapshots: only the version text in the title (`SSHush 1.0.3` -> `SSHush 1.1.0`) changed.

## 1.0.3 (2026-11-24)

HUDdy Soft Contrast and dark selected-item text (App Design Template 1.1 §2.1.1 and §2.5, HUDdy Soft Contrast
Spec 1.0 §2.1 and §3). No hue, layout, feature, CLI, mesh, approval, pinning, subnet or `~/.ssh` change.

- **Fix: selected view-tab text is dark on the accent.** With the Inventory…Settings strip focused, the active tab
  was drawn in light text on the accent (HUDdy `#e2f4ff` on `#5ee1ff`, 1.36:1; GitHub Dark `#e6edf3` on
  `#4493f8`, 2.62:1) because `#main-tabs Tabs Tab.-active { color: $foreground }` overrode Textual's block cursor.
  The `$foreground` colour now applies only while the strip is unfocused; focused, the tab shows the theme
  background on the accent (HUDdy `#080e19` on `#5ee1ff`, 12.59:1; GitHub Dark `#0d1117` on `#4493f8`, 6.11:1).
- **Selection rule at token level:** every dark theme whose background reaches 4.5:1 on its primary sets Textual's
  `block-cursor-foreground` to its background and `block-cursor-background` to its primary, so the device list
  highlight, the Keys/Jobs table cursors and the menu highlight use the same explicit colours (they were already
  dark through Textual's automatic contrast). Light themes and dark themes that fail the check are unchanged.
- **HUDdy Soft Contrast** (SSHush's own HUDdy variant, same hues within ±2°): background `#03060b` → `#080e19`,
  surface `#0a1322` → `#0d192c`, panel `#11223b` → `#132643`, text `#e2f4ff` → `#c0d0da`, secondary
  `#a5f3fc` → `#94f1fb`. Muted, accent, success, warning, error and branch colours, the 256/16-colour maps and all
  other themes are unchanged; button labels are recomputed and keep 4.5:1.

## 1.0.2 (2026-11-24)

Fixes the status bar's theme display and a packaging gap. Nothing else changed: no CLI, mesh, approval, pinning,
subnet, `~/.ssh`, theme-token or colour-handling changes.

- **Fix: the status bar follows the active theme.** With a saved theme other than HUDdy (for example GitHub Dark),
  the status bar read `THEME HUDdy` and its chips stayed HUDdy cyan. Cause: at startup the Settings dropdown's
  first value (HUDdy) arrived after the saved theme had been applied, switched the app to HUDdy for a moment
  (and saved it), the status bar was drawn then, and the switch back to the saved theme did not redraw it. Now the
  status bar is redrawn on every theme change, whatever made it (Themes menu, t/T, Settings dropdown, command
  palette, a saved or `gods-eye-hud`-aliased theme at startup), and a stale dropdown change is ignored, so the
  saved theme is never switched or overwritten at startup.
- **Packaging:** `pytest-textual-snapshot` is in the `dev` extras, so `pip install -e ".[dev]"` runs every
  snapshot test.

## 1.0.1 (2026-11-24)

Fixes the 1.0.0 Sync dialog cancel race and adopts App Design Template 1.0 (HUDdy default, unified GitHub Dark).
No CLI, mesh, approval, pinning, subnet or `~/.ssh` behaviour changed.

- **Fix: Sync dialog cancel race.** Cancelling or closing the Sync dialog (and the Brew, Host, Metrics and
  Workflow dialogs) while a background dry run or job was finishing could fail with
  `NoMatches("#sync-preview")`: the worker thread queried widgets of a dialog that was already gone. Worker
  results now go through a guard that drops them once the dialog is dismissed or unmounted, the Sync dialog's
  dry run is told to stop when the dialog closes, and the dialog's workers are cancelled on unmount.
- **HUDdy is the default theme** (template 1.0's God's Eye HUD palette: background `#03060b`, surface `#0a1322`,
  panel `#11223b`, accent `#5ee1ff`). `huddy` and the legacy `gods-eye-hud` both load it. A settings file from
  1.0.0 is switched to HUDdy once, with one note in the activity panel; every later choice (t, T, Themes menu,
  Settings, `sshush themes set`) is kept. Flag: `theme_migrated_101` in `settings.json`.
- **GitHub Dark unified on the template values:** primary `#4493f8`, muted `#8b949e`, panel `#21262d`.
- **Shared glyphs:** ◆/◇ for radio items (Themes menu, theme list, topology mode) and ■/□ for toggles (menu
  toggles, checkboxes) instead of ●/✓ and Textual's ▐X▌.
- **Focus is border-only:** no bold on focused checkboxes, highlighted menu rows or tabs; inactive tabs use the
  muted colour (4.5:1).
- **Dialogs are see-through and dimmed** (`$background` at 40 %): the screen stays visible, only the box is
  opaque. Menus stay fully transparent.
- **WCAG:** disabled button labels now keep 4.5:1 on the surface in every theme.
- **256/16 colours:** HUDdy and GitHub Dark use the template's explicit fallback maps, so background, surface and
  panel stay distinct. This applies only in a real terminal that reports 256 or 16 colours; headless runs (tests,
  snapshots) always use the exact tokens, whatever `TERM` says.
- **Truecolor over ssh:** `force_truecolor()` runs before the App is created (see README, "Colour over ssh").
- `ruff check` and `mypy` are clean (four old mypy/ruff findings fixed without behaviour change).

## 1.0.0 (2026-11-18)

First stable release. The Dirlume-template restyle from 0.7.0 (menu bar, Hosts and Selected panes, activity
panel and status bar, compact rounded role-coloured buttons, see-through menus and dialogs) is now final.
Only the version changed from 0.7.0: no functional, CLI, layout or security change. The menu-bar title,
`sshush --version`, Help and About now show 1.0.0.

## 0.7.0 (2026-11-17)

Restyled onto the Dirlume 1.7.3 TUI template: Dirlume 1.7.1's layout, 1.7.2's compact rounded buttons, and
1.7.3's see-through menus and dialogs. No functional, CLI or security change. See
`releases/sshush-0.7.0-changes.md` for the full Dirlume → SSHush mapping.

- Main screen: menu bar, a bordered **Hosts** pane (key list) and a bordered **Selected** interaction pane,
  then the Dirlume activity panel and the 2-row status bar.
- Buttons: Dirlume role colours (primary / neutral / dismiss / danger), a rounded border, one label row and no bold.
- Dialogs: rounded `$primary` box on a transparent backdrop, so the screen underneath stays visible.
- Menus: Dirlume 1.7.3 menu bar (equal-width rows, disabled-reason footer, kept inside the screen). New
  **Themes** menu, plus View ▸ Hosts pane (b) and View ▸ Activity panel (A). The theme dropdown moved to Settings.

## 0.6.0 (2026-11-14)

First final 0.6 release: the mesh tools from 0.6.0rc1 to rc5, plus a user-editable fleet file and a repository ready for GitHub.

**New: the fleet comes from a file you edit, `<state>/fleet.json`.**
- No machine names or addresses are built into the code any more. `sshush mesh fleet --example` prints an example with placeholder hosts (`host-a`, `host-b`, `host-c`, `host-r`, `host-m`) and documentation addresses (`192.0.2.x`, `198.51.100.x`); the same file is in `examples/fleet.example.json`.
- `sshush mesh fleet --install FILE` validates the file (user name, unique member names, roles `full` / `receive-only` / `inventory-only`, addresses, at least one full member) and installs it with a preview, a typed approval and undo. `sshush mesh fleet` shows the fleet and where it came from.
- TUI: Mesh > Show the fleet, Install a fleet file, Save this state's fleet to fleet.json.

**Migration: states seeded by 0.6.0rc1 to rc5 keep working unchanged.**
- With no `fleet.json`, SSHush reads the fleet from the existing `mesh.json` and inventory (names, roles, LAN and Thunderbolt addresses, SSH user). Reading writes nothing; no state format changed.
- `sshush mesh fleet --save-state` optionally writes that fleet to `fleet.json` (approval and undo).

**Repository.**
- Thorough README (zsh), CONTRIBUTING.md, SECURITY.md, MIT license (David Rush), a broader `.gitignore`, CI on Python 3.11 to 3.13.
- Documentation, examples and tests use placeholders only (`host-a`, `192.0.2.x`, `198.51.100.x`, `mac-a`, `/Users/you`). The 0.5.x screenshots were removed from the tree because they showed real addresses; `tools/capture_shots.py` regenerates them.

**Live QA (from the rc5 run).** Runbook steps 1 to 9 and 13 passed live on all three Macs. Steps 10 to 12 (optional) were not run live; they are covered by automated tests only. See QA_REPORT.md.

## 0.6.0rc5

**TUI parity: every 0.6 CLI command is in `sshush tui`, with the same preview, typed approval and undo.**
- New Network > Discover and policy… (p): numbered Discover, Approve a prefix by No. or by Interface + CIDR (a narrower range asks for `APPROVE PINNED <iface> <cidr>`), Check addresses (ALLOWED/DENIED with the reason), Revoke a prefix, Show the policy file. The older Discover interfaces dialog also accepts a typed `APPROVE PINNED` line.
- Mesh: Show members, pins, keys; List rekeys; Show and copy the HOSTKEY line (Run copies it); Pin host keys from pasted lines (multi-line box); Write the client fragment now shows the exact Include line and whether `~/.ssh/config` has it.
- Sync: List assignments, List runs. Tasks: List tasks. GitHub: List keys. App config: Shell environment dry run. Changes: List all changes.
- New CLI `sshush policy disable --interface I --cidr C --confirm "APPROVE REVOKE I C"`, the undo of `policy enable`.
- Read-only output is shared by the CLI and TUI (`sshush.mesh.views`), so both print the same text.
- `docs/TUI-Parity.md` maps every command to its TUI location. A test reads the CLI parser and fails if any 0.6 or policy command has no TUI action; pilot tests drive the new actions at 80x24 and 70x24.

**Runbook fixes from the live run.**
- The wheel is copied with `scp host-r:...` (an `~/.ssh/config` alias); `scp 192.0.2.92:...` fails with `Permission denied (publickey)` because the `host-r` alias in `~/.ssh/config` carries the user and key.
- `pipx install --force` ignores `--python` (verified with pipx 1.18.11), so the upgrade line is `pipx install --force <wheel>`, with `pipx reinstall --python python3.13 sshush` when the interpreter must change, and a check of the venv's python.
- New appendix: Doing this in the TUI.

**Compatibility.** No state format changed. Policy, mesh, keys, rekey records and change sets from rc3/rc4 load unchanged.

## 0.6.0rc4

**New: `sshush mesh rekey --purpose mesh-admin|mesh-sync|mesh-tasks [--no-passphrase]`.**
- Preview, typed approval `APPROVE REKEY <purpose>`, and undo `sshush mesh rekey --undo rk_...` (`APPROVE UNDO REKEY rk_...`). `--list` shows earlier rekeys.
- It retires the old key (the file is kept, never deleted) and creates a new one. If creating fails, the old key is made active again.
- The preview warns when an authorized_keys block holding the old key was installed on a Mac, and says to re-run `sshush mesh authkeys install --to <mac>`. Blocks now record which key ids they carry; older install jobs count conservatively.
- Undo un-retires the old key and retires the new one, with the same warning for the new key.
- `generate_key` now allows a purpose whose existing keys are all retired.
- Mesh screen: Rekey a mesh key, Undo a rekey; the overview shows each active key with has_passphrase.
- `sshush mesh show` lists the active keys with fingerprint and `has_passphrase=0/1`.

**Fixed: `mesh keys` could abort halfway, or make mesh-admin protected by accident.**
- Every input is collected before any key is created.
- An empty mesh-admin passphrase is explained; type `NO PASSPHRASE` to confirm a passphrase-free key, or press Enter to type one again. Mismatched entries re-prompt. After three tries mesh-admin is skipped.
- mesh-sync and mesh-tasks are created even when mesh-admin is skipped or fails; the exit code is 1 then.
- In the Mesh screen, Create mesh keys needs "No passphrase" set to yes for a passphrase-free mesh-admin; empty passphrase fields alone are refused before the approval is used.

## 0.6.0rc3

**Fixed: the Thunderbolt addresses were denied with `route_conflict` on Host-A and Host-C.**
- Root cause: when two interfaces hold the same prefix (bridge0 and en2/en3, both 169.254.0.0/16), SSHush credited the address to whichever interface ifconfig listed first. It then required the OS route to use that same interface.
  - On Host-A and Host-C, en2/en3 are listed before bridge0. `route -n get` answers bridge0, so the two disagreed and the address was denied.
  - On Host-B, bridge0 comes before en9/en12, so it passed.
- Fix: new **route-pinned** approvals.
  - You approve a narrower range on one interface (for example bridge0 198.51.100.0/24, or a /32 host) by typing `APPROVE PINNED bridge0 198.51.100.0/24`. The range must lie inside a prefix that interface holds now.
  - An address in the range is allowed only when the OS's own route for that exact address uses the pinned interface.
  - The address is still denied when:
    - the route goes elsewhere (`route_mismatch`);
    - there is no route evidence, or only the default route;
    - the route goes through a gateway;
    - routes of equal length sit on two interfaces;
    - the interface lost its prefix;
    - it is the network, broadcast or this Mac's own address.
  - Route revalidation is unchanged. Exact prefix approvals behave as before.

**Fixed: `policy discover` printed no index numbers.**
- It now prints a numbered (0-based) table with the approval commands; `--json` gives the old output, with an `index` added.
- `policy enable` also takes `--interface NAME --cidr CIDR` as an alternative to `--index`.

**Docs and seed text.**
- The Thunderbolt Bridge is shown as bridge0 169.254.0.0/16, as macOS reports it, plus the route-pinned 198.51.100.0/24.
- Runbook step 3 has corrected per-Mac commands, a route check, and fallbacks for a genuinely ambiguous route: turn off IPv4 on the stray adapter, or add static host routes.

**Compatibility.** Existing policy files load unchanged and keep their fingerprints; `route_pinned` is written only for new pinned entries. Keys, inventory and mesh state are untouched.

## 0.6.0rc2

**New: TUI screens for the 0.6 tools.** A new **Mesh** menu (alt+m) holds these screens:

| Screen | Shortcut |
|---|---|
| Mesh | `m` |
| Sync assignments | `s` |
| Tasks | `l` |
| App config | `c` |
| GitHub keys | `g` |
| Changes and undo | `u` |

- Every screen works the same way. You pick an action, fill it in, and press Preview. Then you type the same APPROVE line as the command line, and press Approve.
- Editing a field after a preview drops that preview.
- A wrong line or a failed run keeps what you typed, except passphrases, which are cleared after each attempt.
- Back and Esc always return.
- Read-only actions show **Run** and need no approval line.
- Tested by mouse and keyboard from the menu, by shortcut, and at 80x24 and 70x24.

**New approval form:** `APPROVE RUN TASK <id>` runs a task on demand from the TUI.

**Docs.**
- The runbook now starts with **Only you can do these**: the Include line, the HOSTKEY lines, `gh auth refresh -s admin:public_key`, and Homebrew rsync on Host-R. Each comes with a check.
- The Herdr config path is still unconfirmed. The docs and the App config screen say so.

## 0.6.0rc1

**New: the SSHush 0.6 mesh (roadmap priority 4), on the command line.** See `docs/Runbook-0.6.0.md`.
- Phase 0–1: mac-ssh-mesh 1.0.3 is folded in. `mesh seed` adds the fleet with its roles (Host-A, Host-B and Host-C full; Host-R receive-only on Ethernet; Host-M inventory-only). Keys are per purpose (mesh-admin, mesh-sync, mesh-tasks). Host keys are pinned from `HOSTKEY` lines. A client fragment is written in the state directory, and you add the `Include` line yourself. Each Mac gets a per-source marked authorized_keys block on the others, backed up first and installed with a bootstrap key. There is a 15-check matrix. Parity is tested against the 1.0.3 script's own functions.
- Phase 2: restore-path 1.3.0 is bundled (`shellenv`), with a snapshot and undo. Checks on another Mac are read-only.
- Phase 3–4: sync assignments use rsync >= 3.2, Thunderbolt first. Overwritten files are kept in `.sshush-versions/run-<id>/`, and `sync revert` undoes a run. Second Brain paths are refused.
- Phase 5: LaunchAgent tasks (sync, matrix, shellenv-check, brew-diff). Approvals bind the task and assignment digests. Tasks never run at load, and a failed or changed run shows in Jobs.
- Phase 6: app config sync for Ghostty, zsh, git, editor and Herdr. It uses a whitelist, a credential scan, backups and undo.
- Phase 7: GitHub SSH keys. Create, register (`gh`), test, rotate and revoke. GitHub host keys are pinned.
- `policy check` prints ALLOWED or DENIED for addresses, with the reason.
- `undo list/apply` reverses any 0.6 state-file change byte for byte.

**Not in this release.**
- No remote `shellenv apply`; run it on that Mac.
- The Herdr config path is unverified.
- mac-ssh-mesh retirement is a documented manual step.
- Real-Mac runs are pending the runbook.

## 0.5.2

**Fixed: File › Quit and File › Refresh did nothing from the menu bar.**
- Root cause: the menu dispatcher called each action method directly. `Quit` is Textual's inherited `App.action_quit` and `Refresh` is `async`. Both return a coroutine, which was never awaited, so nothing ran. The `q` and `r` keys worked, because Textual's binding dispatcher awaits the action.
- The dispatcher now runs any awaitable result. An item without an action shows a note instead of failing silently.

**Every menu item is now tested.** All 20 menu items are tested through both the keyboard (F10, arrows, Enter) and the mouse (click the title, click the item). Each test asserts the real effect:
- Quit exits;
- a tab item switches the tab;
- 2D/Text changes the topology mode;
- Next theme changes the theme;
- each dialog opens and closes with Esc.

All 15 shortcuts are tested the same way.

**Menu items.**
- Network › Directed check now opens Topology with **Preview directed check** focused.
- Help › About SSHush (was "About this build") opens Settings.

**Text.**
- The Settings About text is rewritten for production. It covers the version, a description, the verified features, NO_COLOR, the state path and the project URL. The internal QA notes are gone.
- The Help header no longer says "core release".

**Docs.** The README has complete install, upgrade (`pipx install --force` / `pipx upgrade`) and uninstall steps.

## 0.5.1

Usability and deployment release. It continues 0.5.0; there is no rewrite and no new feature area. Security rules are unchanged: typed approvals, pinned host keys, approved-subnet checks with DNS and route revalidation, and no contact at startup.

**Discover: the approval loop is fixed.** Root cause: after a successful approval the dialog still asked for the APPROVE line. An address typed into that field then got the same "does not match" error, over and over.
- After approval the field clears and the dialog shows `en0 X is approved`. Focus moves to **Check address**.
- An address typed into the approval field is checked as an address and is never approved.
- An `APPROVE …` line typed into Check address is moved to the approval field.
- Approving an already-approved prefix says so and points to the next step.
- The two fields are labelled **Approval line** and **Check address**.
- Buttons are **Approve selected** (shows the line, pre-fills nothing), **Revoke selected** (new, shown for an approved prefix) and **Done** (always visible).
- A repeated identical mistake gets new guidance. Enter moves from No. to Approval line, then approves.
- The interface list takes only the leftover height, so the action row stays on screen at 70x24 even with long messages.

**Elsewhere.**
- The device form keeps your text on a save error and states the fix. Endpoint lines show an example; `-` means any interface.
- Edit and remove with no device selected now explain what to do.
- A remove-name mismatch shows the exact name.
- An enrollment or check confirmation mismatch shows the exact text, and the check adds "Nothing was run".
- The device detail for an unpinned device names the next step (Enrollment).
- A service IPC connection now has a 30 s timeout, so a stalled client cannot hold a handler forever.

**Removed from the user surface.**
- The top banner row.
- The `--demo` flag, its badge, and demo documentation and screenshots. Internal test fixtures remain.
- The unused `tools/render_shots.py` and the example launchd plist.

**Packaging.**
- pipx-ready metadata: classifiers, and `[project.urls]` placeholders to edit.
- `sshush --version`.
- Documentation for `pipx install --python python3.12`.
- A GitHub-ready repository with CI (never executed) and `PUBLISHING.md`.
- A rewritten README.

## 0.5.0 (final)

Promoted from 0.5.0rc7. The only code changes are the version string and status wording:
- The TUI banner reads `SSHush 0.5.0 · core release.`
- The About, Help and CLI text no longer say "Not production" or "Mac unverified"; Help and the CLI note that sync, 3D and automation are deferred.
- `tools/mac_acceptance.py` labels the manual Mac items `manual-optional`.

No behaviour changed.

The release is based on your real-Mac rc7 qualification run (macOS 27.2 arm64, Python 3.12.16, Ghostty 1.4.0, 80×24):
- checksums and install passed;
- the live-state copy check passed 14/14 on a fresh state;
- the read-only acceptance check passed;
- portable tests: 164 passed, 2 skipped (deferred-sync rsync, and a Linux-only fixture);
- the secret scan passed.

It is also based on the Linux suite and on Textual pilot UI tests.

Doc and script changes:
- `docs/MACOS_CHECKLIST.md` is now optional. Its passphrase check uses Fish `read -s` and `string match`, so the passphrase never appears in a command line.
- The manual Ghostty section of `tools/mac-qualify.fish` is marked optional.

Deferred, not in this release: 3D topology, sync, host-config transfer, Homebrew, fleet metrics, workflows, schedules, and triggers. Keychain, launchd, an LLM, and certificates were not introduced.

## 0.5.0rc7

From your manual Ghostty checklist on rc5. The security rules are unchanged: approving a prefix still requires the exact typed `APPROVE <iface> <cidr>`, nothing is auto-filled or auto-approved, and demo state still refuses.

- **Discover dialog.** Root cause: any error, such as the placeholder "APPROVE iface cidr" typed literally, replaced the interface list. The exact required text was never shown. After a successful approval the list still said "Nothing below is approved". Now:
  - The list stays visible. Each row shows the family (IPv4/IPv6), link-local, and `APPROVED` where it applies. An `Approved:` summary follows the list.
  - You pick a prefix by number or from a dropdown. The dialog then shows `Selected [N] iface cidr. To approve, type exactly: APPROVE iface cidr`.
  - A mismatch shows an inline error that repeats the exact line. An out-of-range or malformed number, such as "10 APPROVE", is explained.
  - Success shows `Approved iface cidr`.
  - A new **Check address** field reports ALLOWED or DENIED with the reason, so `1.1.1.1` can be tested. It is a local route-table check only; no packets are sent.
- **Topology.** A fresh state shows `No devices yet. Add one in Inventory: press 1, then n…` instead of a blank canvas.
- **Keys.** Key generation never depended on network approval. That was confirmed on a fresh live state with no approved prefixes. The checklist made it look dependent. After generation, the message now shows the private-key path, its mode (0600), the `.pub` path, and that ~/.ssh was not touched. It never shows the passphrase.
- **Jobs.** The status line no longer says "Service: stopped" on a fresh state. It explains that checks and pins run in the app after approval.
- `docs/MACOS_CHECKLIST.md` is rewritten as a short list of the remaining items only.

## 0.5.0rc6

Test-only fixes from the third real macOS run (rc5: 156 passed, 1 failed, 2 skipped). No product code changed.

- `test_service_lifecycle_reconnect_cancel_and_restart`: the check that pid 1 survives the refused stop now uses `os.kill(1, 0)` (EPERM also counts as alive) instead of the Linux-only `/proc/1`. The assertion that the stop is refused (`signalled False`) is unchanged. A grep of the tests for other `/proc` assumptions found none in assertions; the Linux route source stays behind the platform branch.
- `test_rsync_over_ephemeral_sshd_uses_alias_and_port` hard-coded this build box's `/tmp/sshd-extract` sshd path, so it reported "sshd is not available" on a Mac that has `/usr/sbin/sshd`. It is a Linux-only deferred-sync fixture: it injects a Linux `lo` route and needs rsync with `--protect-args`. It now finds sshd through the shared fixture lookup and skips with an accurate reason: Linux-only fixture on macOS, no sshd binary, or no `--protect-args` rsync.

## 0.5.0rc5

Fixes from the second real macOS run (rc4 on macOS 27.2 arm64: 138 passed, 8 failed, 2 skipped; checksums, install and secret scan passed).

- macOS route lookup: IPv6 targets now use `route -n get -inet6`. A per-address "not in table" / no-route answer records no evidence for that address, so that target alone still fails closed. A missing or broken `route` command still fails the whole lookup closed (`route_unsupported`). Fixtures: `macos27-route6-loopback.txt`, `macos27-route6-ula-self.txt`, `macos27-route-not-in-table.txt`.
- Service socket: macOS limits AF_UNIX paths to 104 bytes. When `<state>/service.sock` would exceed 100 bytes, the socket is `/tmp/sshush-<uid>/<sha256(state root)[:24]>.sock`. That directory must be owned by the user, mode 0700, and not a symlink, otherwise start is refused. The socket itself stays 0600 and the peer-uid check is unchanged. A start failure now includes the tail of the service log. No service entry points were added to the UI.
- Tests: the public-address discovery test gathers route evidence for every evaluated address, as `observe_routes` does. The step-clock workflow test injects a fixed local rsync 3.2.7 version banner instead of relying on the host's rsync (openrsync on macOS). Sync stays deferred.

## 0.5.0rc4

Fixes from the first real macOS run (rc3 on macOS 27.2 arm64, Ghostty 1.4.0, fish 4.9.3, Python 3.12.16: 120 passed, 17 failed, 1 skipped).

- macOS route check: `route -n get <own address>` answers with a `LOCAL` host route on `lo0`. That was read as "another interface owns this address" and refused the Mac's own en0 address with `route_conflict`. A host route flagged `UP,HOST,LOCAL` whose destination is exactly the target is now attributed to the discovered interface that owns that address. Routes via another interface (utun, non-LOCAL lo0), gateway routes, default routes, and LOCAL routes for any address the interface does not own are still refused. `link#N` gateways and `WASCLONED`/`CLONING` entries are on-link as before. macOS 27-style fixtures added.
- Discover dialog: the interface list scrolls; the inputs and the Enable/Close row keep fixed rows and stay clickable at 70×24 and 80×24 with long macOS output.
- Tests use the app's own route source (`platform_routes`) instead of `current_linux_routes`, so they run on macOS. A test confirms the darwin branch never reads Linux routes.
- The real-rsync dry-run test skips when rsync lacks `--protect-args` (macOS openrsync). Sync stays deferred.
- `tools/mac-qualify.fish`: optional `--state PATH`; a clear note when the default state path is missing; the secret scan is `tools/report_scan.py`, which masks the suite's fixture passphrases (they appeared in pytest failure tracebacks) and warns only on private-key armor or non-fixture passphrase literals.

## 0.5.0rc3

Consolidated repair of the reduced core. No new features, no framework change.

- Pins, local authorized_keys copies, and directed checks with a passphrase-free key were queued for a background service that this release does not run, so they never executed. They now run in the app process after the typed approval.
- A failed directed check names the reason (pin mismatch, authentication refused or wrong passphrase, refused, timeout) instead of only "no directed check succeeded".
- Duplicate key purposes are refused before ssh-keygen runs; a key record that cannot be stored removes only the files that call created. An empty key comment gets a clear message.
- Enrollment endpoints follow the device selected in the sidebar. Directed-check selections survive the refresh after a check.
- Number keys after a keyboard tab switch: rc2 left focus in a field or dropdown, so the next number did not switch tabs. Focus now goes to the tab strip.
- Single-key shortcuts (1–6, n, e, x, t, T, b, r, ?, q) no longer act behind an open dialog or menu.
- Closing a dialog or menu returns focus to the control that had it, including dialogs opened from a menu.
- Action rows are measured after layout, so rows that fit are horizontal at first paint (rc2 could stack them at 120 columns).
- Dialogs keep the menu bar and workspace visible at 80×24 and 70×24 (the theme list covered the whole screen). Hints and pane labels wrap.
- Narrow tab strip and menu bar shorten labels instead of clipping Settings or Help.
- Topology: the plan keeps a constant border, and clicks are tested against the exact grid that was drawn, so label clicks select the right node after focus or resize. The header is cut at a word boundary.
- Only the 22 Dirlume themes are registered as available (as in Dirlume).
- An explicitly set `NO_COLOR` is no longer overridden by a saved colour mode.
- Deferred features: the leftover app actions for sync, Homebrew, host config, metrics, workflows, and service start are removed; stored metrics are not shown; the Jobs table shows retained operations only. Their modules stay in the tree.
- Checkboxes are one row.
- Added `tools/mac-qualify.fish`, `tools/state_copy_check.py`, `tools/capture_shots.py`, an end-to-end TUI test against a disposable sshd, and a layout/preferences acceptance suite.

## 0.5.0rc2

Action buttons stay as wide as their labels. 0.5.0rc1 set every button in an action row to the full pane width once that row was under 78 columns, and the tab pane was also laid out at the full screen width beside the sidebar, so the row ran off the right edge. Inputs stay full width. A row stacks, still at label width, only when the labels do not fit.

## 0.5.0rc1

Reduced core. The menus and commands keep inventory, discovery, keys, enrollment, directed checks, and a 2D or text topology. Sync, Homebrew, metrics, workflows, schedules, Keychain, and launchd are not entry points. A stored schedule is not started. A protected key requires two matching passphrases. Generate without a passphrase is a separate choice. Dialogs overlay the current screen. A mouse click hits the drawn 2D label.

## 0.4.0rc4

A mouse click on a tab is saved the same way as the keyboard. `sidebar_hidden` stays unset until you press `b`. False keeps the sidebar visible on a narrow window and says so. True keeps it hidden. Fitted 2D labels no longer share a row, and the device list shows the name and status without a repeated demo prefix.

## 0.4.0rc3

The approved compact layout is in the application. Fields and buttons are one cell high where the label still fits. Dialogs use paired fields and horizontal action rows. The menu bar keeps File, Edit, View, Network, Operations, and Help, and a Theme control lists all 22 palettes. Powerlevel10k is the default. The palettes are the Dirlume source colors passed through the same Theme map. `NO_COLOR` still forces a monochrome UI.

`settings.json` stores only `theme`, `ascii`, `color_mode`, `topology_mode`, `sidebar_hidden`, and `active_tab` for that state directory. Passphrases and approval strings are not stored. Demo and live directories stay separate.

## 0.4.0rc2

Packaging handoff for the same candidate. The evaluation zip now contains `dist/sshush-0.4.0rc2-py3-none-any.whl`, `tools/mac_acceptance.py`, the docs those instructions name, and a `SHA256SUMS` of those files only. The checksum file next to the archives lists the source zip, wheel, sdist, evaluation zip, and the copied documents and screenshots, and it does not list itself. `SOURCE_DATE_EPOCH=1794009600` is 2026-11-07 00:00:00 UTC.

Keychain integration and launchd loading are recorded as absent. Terminal.app and physical interfaces stay pending tests. Homebrew install, general host-config sync, a continuous fleet monitor, and non-daily schedules stay reduced. Local LLMs and agent teams stay excluded on purpose.

## 0.4.0rc1

Release candidate. Not an accepted production release. Linux evidence is in `QA_REPORT.md`. macOS, Keychain, launchd, Terminal.app, and physical interfaces are pending in `docs/ACCEPTANCE_CHECKLIST.md`.

This candidate packages the Stage 1 inventory and policy work, the Stage 2 sync and host-config work, and the Stage 3 workflows. It does not add a new operation. The interface now says it is a release candidate and that Mac hardware is not verified.

Declared Python support is 3.11, 3.12, and 3.13. This candidate was executed on 3.12.3.

### Carried forward

- 0.2.3: confirmation typing does not drop a sync preview; Apply runs on a worker with cancel; each SSH operation has a private config; `.editorconfig` backup is the destination file.
- 0.3.0: named workflows, daily schedules, completion triggers, and lease recovery. An interrupted sync is `uncertain` and is not replayed.
- 0.3.1: the mutation is claimed before copy; preview and approve are bound to the plan; a schedule slot and its run commit together; owner tokens are unguessable.
- 0.3.2: every worker transition checks the owner in the same transaction; the step deadline covers preparation.
- 0.3.3: that deadline and bounded resolver stay on the executor context that rechecks the host key, the name, and the route.

### Still not in this candidate

Exactly-once remote writes, a transactional rsync rollback, protection from a concurrent writer on the destination, cancellation of in-process DNS on a standalone apply, Homebrew install and upgrade, encrypted `.editorconfig` transfer in the host dialog, a continuous fleet monitor, schedules other than a daily clock, webhooks, and an unattended mutation grant. Local LLMs and agent teams are not in the project.
