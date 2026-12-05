# QA report — 0.6.0

**Decision: release 0.6.0.** It rests on the automated suite (ruff, mypy, pytest on macOS) and the live rc5 run on the user's Macs. It is not a full production pass: see "Not run live".

## Live run (rc5, on the user's Macs)

| Runbook step | Host-A | Host-B | Host-C |
| --- | --- | --- | --- |
| 1–8 (tools, install, seed and subnets, mesh keys, host keys, client fragment, authorized_keys, matrix) | passed | passed | passed |
| 9 Shell environment | passed | passed | passed |
| 13 GitHub SSH keys | passed | passed | passed |
| 10 Sync, 11 Tasks, 12 App config (optional) | not run live | not run live | not run live |

All three Macs run rc5 on Python 3.13; all three mesh keys show `has_passphrase=0`, `gh-main` is active, shellenv was applied and `github test` passed, and the TUI was checked by hand.

## Automated

ruff, mypy and the full pytest suite on macOS (Host-R, Python 3.13); counts are in the release report. New tests: the fleet file is validated and there is no built-in fleet; a state seeded before `fleet.json` existed loads unchanged and reading writes nothing; `--save-state` is approved and undone; the parity test covers the new `mesh fleet` modes.

## Not run live

- Steps 10–12 (optional) on any Mac; covered by automated tests only.
- The fleet-file commands (`mesh fleet --install/--save-state`) on a real Mac.

# QA report — 0.5.2

**Decision: GO.** It rests on automated Linux evidence plus the rc7 real-Mac run.

## Root cause: File › Quit did nothing

`run_menu_action` called `getattr(self, "action_" + name)()` directly.
- `Quit` maps to Textual's inherited `App.action_quit`, which is `async`. `Refresh` (`action_refresh`) is also `async`.
- Calling either one only created a coroutine that was never awaited, so nothing ran.
- The `q` and `r` keys worked, because Textual's binding dispatcher awaits actions.

Fix: the dispatcher now runs any awaitable result as a worker, so every action type dispatches. A missing action shows a note, and a test asserts that every item names a real action.

## Menu items (keyboard and mouse), before (v0.5.1 code) and after

| Menu › item | Before | After |
|---|---|---|
| File › Refresh | **FAIL** (nothing happened) | Pass |
| File › Quit | **FAIL** (nothing happened) | Pass (the app exits) |
| Edit › New device / Edit device / Remove device | Pass | Pass (the dialog opens; Esc closes it) |
| View › Inventory, Topology, Enrollment, Keys, Jobs, Settings | Pass | Pass (the active tab changes) |
| View › 2D plan / Text list | Pass | Pass (the mode changes) |
| View › Next theme / Themes… | Pass | Pass |
| Network › Discover interfaces | Pass | Pass |
| Network › Directed check | Pass (it only switched tab) | Pass (Topology with Preview directed check focused) |
| Help › Help / Topology controls | Pass | Pass |
| Help › About | Pass ("About this build") | Pass ("About SSHush", opens Settings › About) |

That is 20 items × 2 input methods = 40 tests. The before column is from the same test file run against the b522e06 code: 4 failed and 52 passed.

All 15 shortcuts pass, before and after: `1`–`6`, `n`, `e`, `x`, `t`, `T`, `?`, `b`, `r`, `q`.

## About features → end-to-end evidence

| Feature | Test |
|---|---|
| Inventory add/edit/remove | `test_051_usability`, `test_e2e_tui_ssh` |
| Discovery and subnet approval | `test_051_usability`, `test_rc7_fresh_state`, `test_e2e_tui_ssh` |
| Key creation, protected and passphrase-free | `test_e2e_tui_ssh`. Both keys authenticate to the isolated sshd in `test_regressions` |
| Enrollment with a pinned host key (isolated sshd) | `test_e2e_tui_ssh`: a mismatch is refused, a match is pinned, and a changed host key is refused |
| Directed check: preview, approve, cancel | `test_e2e_tui_ssh`, `test_regressions` (cancel and stop) |
| 2D and text topology | `test_052_menus`, `test_ui_settings`, `test_rc3_acceptance` |
| NO_COLOR monochrome | `test_rc3_acceptance`, `test_regressions` |

## Evidence

- ruff and mypy are clean.
- The full suite has **237 passed, 0 skipped** (Linux, Python 3.12.16).
- pipx installs from the wheel, the sdist and `git+file` all work. The upgrade from the 0.5.1 wheel with `pipx install --force` works. `pipx upgrade` was not verified. See `qa/pipx_verify.txt`.
- The secret scan is clean.
- Screenshots of every menu and of the About pane at 80x24 and 70x24 are in `docs/screenshots/`.

## Not verifiable here

- Ghostty on a Mac.
- Real en0 approval and routes.
- A real host you own.
- The GitHub Actions workflow (it has never run).
- Python 3.11 and 3.13.

---

# QA report — 0.5.1 (final)

**Decision: GO.** It rests on automated Linux evidence plus the rc7 real-Mac run. 0.5.1 changes UI flow, docs and packaging only. Security rules are unchanged.

## Audit (Textual pilot, real non-demo state, simulated interface discovery)

| Function | Sizes | Result | Issue found | Fix |
|---|---|---|---|---|
| Discover: approve | 120x40, 80x24, 70x24 | Pass | After approval the APPROVE prompt stayed and the field kept its text. An address typed there gave the same mismatch error again and again (the user's loop) | Field clears. "X is approved" shown. Focus moves to Check address |
| Discover: IP in approval field | 120x40, 80x24, 70x24 | Pass | Rejected as a mismatch | Checked as an address and never approved. The value moves to Check address |
| Discover: approve again | 3 sizes | Pass | Error | "already approved", plus the next step |
| Discover: revoke | 3 sizes | Pass | No way to revoke in the UI | Revoke selected, shown only for an approved prefix |
| Discover: labels, Done, Esc | 3 sizes | Pass | Fields were unlabelled | "Approval line" and "Check address" labels. Done always visible. Esc closes |
| Discover: repeated mistake | 80x24 | Pass | Identical error each time | A second identical attempt gets new guidance ("Same text as before…") |
| Discover: APPROVE line in Check address | 80x24 | Pass | Checked as an address | Moved to Approval line |
| Discover: Enter keys | 80x24 | Pass | — | No. to Approval line to approve. Enter in Check address checks |
| Discover: layout with long messages | 70x24 | Pass | **The action row was pushed off screen** (found in a screenshot) | The list takes only the leftover height. A test asserts the buttons stay inside the dialog |
| Inventory: add/edit | 3 sizes | Pass | A save error closed the form and lost the typed data | Form stays open with "Not saved. … Fix it". Endpoint example shown. `-` means any interface |
| Inventory: edit/remove, no selection | 80x24 | Pass | Did nothing silently | A note says what to do |
| Inventory: remove mismatch | 80x24 | Pass | Vague message | Shows the exact name. Esc cancels |
| Inventory: next step | 120x40 | Pass | No guidance after adding a device | The detail says "Next: Enrollment (3)" |
| Enrollment: preview/approve/mismatch | existing tests | Pass | Mismatch did not show the expected text | Shows the exact confirmation |
| Directed check: preview/approve/cancel/result | existing sshd tests | Pass | Mismatch did not show the expected text | Shows the exact text, plus "Nothing was run" |
| Keys: protected and passphrase-free | existing tests | Pass | — | — |
| Topology: 2D/text, empty state | existing tests | Pass | — | — |
| Theme, prefs persistence, menus, help, quit | existing tests + pipx smoke | Pass | — | — |
| Banner | all | Removed | — | The row is reclaimed. The version is in the menu bar |
| Demo mode | CLI/UI/docs | Removed from the user surface | — | No `--demo` flag, badge, docs or screenshots. Internal fixtures remain |
| Loops/timeouts | code review | Pass | An IPC handler could block on a stalled client | 30 s socket timeout. The others were already bounded: subprocess deadlines ≤60 s, the route query (3 s), the service start deadline, and cancel polling |

## Evidence

| Check | Result |
|---|---|
| ruff, mypy | Clean |
| Full suite (Linux, Python 3.12.16, OpenSSH sshd fixtures) | **179 passed, 0 skipped** |
| New `tests/test_051_usability.py` | 13 tests, including the exact user sequence at 3 sizes |
| Darwin simulation (**NOT A MAC RUN**) | 23 passed. See `qa/darwin_sim_0.5.1_NOT_A_MAC_RUN.txt` |
| pipx: wheel, sdist, `git+file` | All three install with `--python python3.12`. `sshush --version` prints 0.5.1. A pilot TUI smoke test passes. See `qa/pipx_verify_0.5.1.txt` |
| Repo secret scan | 130 files, no secrets or artifacts. The only hits are the redaction marker strings in `redact.py` |
| Screenshots | 33, regenerated from real state. Discover after approval inspected at 80x24 and 70x24 |

## Not verifiable here

- Ghostty rendering on a Mac.
- Approval of a physical en0 interface and real macOS routes.
- A pin and check against a real owned host.
- The GitHub Actions workflow (never executed).
- Python 3.11 and 3.13 (declared, not executed).

---

# QA report — 0.5.0 (final)

0.5.0 is 0.5.0rc7 with two code changes: the version string, and status wording updated to match the GO decision. The banner now reads `SSHush 0.5.0 · core release.`, and the About, Help, CLI description and `mac_acceptance.py` labels were updated to match. No behaviour changed. The doc and script edits are listed in CHANGELOG.

## Decision

**GO for production on Linux and macOS, based on automated evidence.**

## Evidence

| Kind | Source | Result |
|---|---|---|
| Real macOS (rc7, report 20261108-080945) | Your run: macOS 27.2 arm64 (26B123), Python 3.12.16, Ghostty 1.4.0, TERM=xterm-ghostty, 80×24, fish 4.9.3 | Checksums and install pass; read-only acceptance pass (`keychain_invoked false`); secret scan pass. Live-state copy 14/14 PASS on a fresh state (0 devices, 0 keys, 0 pins, no job or network at startup, settings 0600, original unchanged). Portable tests **164 passed, 2 skipped**: `test_stage2.py:334` (openrsync lacks `--protect-args`; sync is deferred) and `test_stage2.py:811` (Linux-only fixture) |
| Earlier real macOS runs | rc3, rc4, rc5 | 17, 8 and 1 failures, all fixed in rc4–rc6 (see the sections below) |
| Linux (this VM, 0.5.0) | Debian 13.7, Python 3.12.16, OpenSSH 10.0p2 | 166 passed, 0 skipped. ruff and mypy are clean. Clean eval install: `qa/clean_eval_install_0.5.0.txt` |
| UI | Textual pilot tests: layout matrix 120×40/100×30/80×24/70×24, overlays and focus, Discover approval flow, topology, keys, themes, preferences, NO_COLOR. Headless screenshots in `screenshots/` | Pass. **Not Ghostty font rendering** |

## Not exercised (stated explicitly)

- **Manual Ghostty visual checks were not performed by hand.** You decided they are not a release gate. The UI was verified with the Textual pilot and headless screenshots. `docs/MACOS_CHECKLIST.md` is optional.
- **Not exercised on your Mac:**
  - approval of a physical interface;
  - a real-host pin or directed check (the Mac suite used disposable local sshd fixtures);
  - IPv6 link-local approval.
- `tools/mac_acceptance.py` now labels `mac-hardware/ghostty/physical-interfaces` as `manual-optional`. It printed `pending` in the rc7 Mac report.

## Deferred (not in 0.5.0)

3D topology, sync, host-config transfer, Homebrew, fleet metrics, workflows, schedules, and triggers. Their entry points are removed, and stored automation never runs. Keychain, launchd, an LLM, and certificates were not introduced.

---

## Earlier: QA report — 0.5.0rc7

**Not a production release.** rc7 has not been run on a Mac.

## Your manual Ghostty run of rc5 (real macOS 27.2, Ghostty 1.4.0)

You stopped the checklist after Step 2. Items you did not report as problems count as passed, by your own statement.

| Item | Result |
|---|---|
| Step 1: `version` prints 0.5.0rc5; `capabilities` shows `os darwin`, `keychain_invoked false`, launchd not loaded, rsync 2.6.9 refused | **passed** |
| Launch, default theme, no footer, layout, tabs, Discover opening from every tab, Esc and focus return | **passed** (you reported no problem) |
| Discover: approve a prefix | **failed.** You could not tell what to type. "10 APPROVE iface cidr" did not enable, and the list disappeared |
| 1.1.1.1 denied | **not run** (blocked by the approval step) |
| Topology | **failed.** Nothing appeared on a fresh state |
| Key generation | **failed / not run.** It looked blocked by Discover |
| Steps 3–4 | **not run** |

## Reproduction (Textual pilot, simulated macOS interface list)

- **Your input reproduced on rc6.** No. 10 plus the placeholder text typed literally gives `type the interface and CIDR confirmation exactly`, and that message **replaced the list**.
- **Index and confirmation in one field.** This gave `index must be an integer`, and the list was again replaced.
- **What the confirmation required.** The exact `APPROVE en0 <cidr>` worked, but that text was never displayed. After success, the header still read "Nothing below is approved".
- **Diagnosis.** This was a UX defect, not an approval-logic defect: the backend check worked as designed.
- **Keys.** On a fresh live state with no approved prefixes, Generate protected key succeeded. There was no dependency on approval.
- **Topology.** The canvas was blank, with no text, on an empty inventory.

## Fixes and tests

All tests are in `tests/test_rc7_fresh_state.py`, run at 80×24 and 70×24 (and 100×30 where noted):

- your exact flow, now with an inline error while the list is preserved;
- the "10 APPROVE" case;
- a dropdown pick that shows the required text and does not auto-fill;
- the exact line approving the prefix, with the `APPROVED` mark and the approved list;
- 1.1.1.1 DENIED, and on Linux a LAN address ALLOWED;
- every control inside the dialog;
- demo state refused inline;
- the topology empty state, then a device appearing;
- a protected key on a fresh state with no approval, showing path and mode 0600, with the passphrase absent from the message, ~/.ssh hash unchanged, and policy still empty;
- the fresh-state buttons on Enrollment, Topology and Keys explaining what is needed instead of dead-ending.

## Evidence

| Kind | Result |
|---|---|
| Real macOS: automated runs | rc3 17 failed; rc4 8 failed; rc5 1 failed / 156 passed / 2 skipped; live-state SKIP |
| Real macOS: manual Ghostty | rc5 results as above; **Ghostty gate still pending** |
| Linux (this VM) | rc7: 166 passed, 0 skipped. ruff and mypy are clean. Clean eval install: `qa/clean_eval_install_rc7.txt` |
| Darwin simulation | `qa/darwin_simulation_NOT_A_MAC_RUN.txt`. **Not a Mac run** |

## Go / no-go

- **Linux core: go.**
- **Production / macOS: NO-GO** until your rc7 automated run passes, the live-state check runs, and the short `docs/MACOS_CHECKLIST.md` passes in Ghostty.

---

## Earlier: QA report — 0.5.0rc6

rc6 changes two tests only; no product code changed. It is **not a production release**, and rc6 has not been run on a Mac.

## Evidence (each kind kept separate)

| Kind | Run | Result |
|---|---|---|
| Real macOS #1 | rc3, macOS 27.2 arm64, Ghostty 1.4.0, fish 4.9.3, Python 3.12.16, 80×24 | 120 passed, 17 failed, 1 skipped |
| Real macOS #2 | rc4, same Mac | 138 passed, 8 failed, 2 skipped |
| **Real macOS #3** | rc5, same Mac (report 20261108-065348) | **156 passed, 1 failed, 2 skipped.** Checksums, install, read-only acceptance and the secret scan all passed. **Live-state check: SKIP**, because nothing exists at the default path and no `--state` was given. **Ghostty, mac-hardware and physical interfaces: pending.** |
| Linux (this VM) | rc6, Debian 13.7, Python 3.12.16, OpenSSH 10.0p2 | 159 passed, 0 skipped (`test_stage2.py:805` now runs with `/usr/sbin/sshd`). ruff and mypy are clean. Clean eval install: see `qa/clean_eval_install_rc6.txt` |
| Darwin *simulation* | Linux with `sys.platform` patched and macOS-shaped fixtures | `qa/darwin_simulation_NOT_A_MAC_RUN.txt`. **Not a Mac run.** |

## Results of the rc5 Mac run

- **Failure.** `test_approvals_and_service.py:179` asserted `os.path.exists("/proc/1")`, and macOS has no `/proc`. The product behaviour being tested was correct: stop refused to signal pid 1 (`signalled False` passed). The check is now `os.kill(1, 0)`, where success or PermissionError both mean pid 1 is alive. No other test relies on `/proc`.
- **Skip `test_stage2.py:805`.** The test checked only this box's `/tmp/sshd-extract` path, so the reason "sshd is not available" was wrong on your Mac. The test is still not meant to run on macOS, for two reasons. It injects a Linux `lo` route. It also needs rsync `--protect-args`, which openrsync lacks, and sync is deferred. The skip reason now says exactly that. The test was not forced to run.
- **Skip `test_stage2.py:334`.** openrsync does not support `--protect-args`. This skip is correct.

## Go / no-go

- **Linux core: go**, based on the runs listed above.
- **Production / macOS: NO-GO** until your rc6 Mac run passes, the live-state check actually runs, and the manual Ghostty checklist is done.

---

## Earlier: QA report — 0.5.0rc5

rc5 is a narrow fix release for the rc4 macOS failures. There is no rewrite, no new feature, nothing retained was removed, and no service entry points were added. **This is not a production release.** rc5 has not run on a Mac.

## Evidence (kinds kept separate)

| Kind | Source | Result |
|---|---|---|
| Real macOS #1 | Your rc3 run on macOS 27.2 arm64, Ghostty 1.4.0, fish 4.9.3, Py 3.12.16, 80×24 | 120 passed, 17 failed, 1 skipped |
| **Real macOS #2** | Your rc4 run on the same machine | **138 passed, 8 failed, 2 skipped.** Checksums, install, read-only acceptance and secret scan passed. Live state was SKIP (missing at the default path) |
| Linux (this VM) | Debian 13.7, Py 3.12.16, OpenSSH 10.0p2 fixtures | rc5: 158 passed, 1 skipped (stage2 sshd-path skip; `tests/test_stage2.py` rerun with sshd present: 30 passed). With a 106-character `--basetemp`: 158 passed, 1 skipped. ruff and mypy clean. Logs: `qa/linux_full_rc5.txt`, `qa/linux_long_basetemp_rc5.txt` |
| Darwin *simulation* | `sys.platform` patched; macOS 27-shaped route fixtures | 21 passed (`qa/darwin_simulation_NOT_A_MAC_RUN.txt`). **Not a Mac run** |

## rc4 Mac failures: causes and fixes

**A. Real bug: one address broke all route evidence.**
- Cause: `platform_routes` ran `route -n get <v6>` without `-inet6`, and turned any nonzero exit into `route_unsupported` for every address. On your Mac this hit the address list `127.0.0.1, ::1, fd15:…:4696, 192.0.2.214`.
- Fix: IPv6 lookups now use `route -n get -inet6` (a link-local zone is kept). A "not in table" or no-route answer adds no route for that address, so only that target fails closed (`not_on_link`). A missing `route` binary or any other error still fails the whole lookup closed.
- `_evaluate_darwin` gets the same change and denies with "no route to this address".
- Tests: v6 loopback, own ULA via lo0 LOCAL, not-in-table per address, broken command, and missing binary.

**B. Test bug: route evidence was only gathered for `8.8.8.8`.**
- Cause: the test gathered routes for `8.8.8.8` only. The app's `observe_routes` gathers routes for every address it evaluates, as the code shows.
- Fix: the test now gathers routes for every address it evaluates, the same way.

**C. Real bug: service start failed on long socket paths.**
- Cause: `<state>/service.sock` was 132 bytes under `/private/var/folders/…/pytest-of-you/…`. That is over macOS's 104-byte `sun_path` limit, so `bind()` raised and the service exited with code 1.
- Linux reproduction: with a 106-character basetemp, the rc4 code fails with the same exit, and the log tail now shows `OSError: AF_UNIX path too long`.
- Fix: if the in-state path is over 100 bytes, the socket is `/tmp/sshush-<uid>/<sha256(root)[:24]>.sock`. That directory must be owned by the user, mode 0700, and not a symlink, or start is refused. The socket stays 0600 and the peer-uid check is unchanged.
- The start error now includes the tail of the service log. The service log holds no secrets.
- Tests are in `tests/test_socket_path.py`, plus a full-suite run with a long basetemp.

**D. Test bug: the test depended on the host's rsync.**
- Cause: the step-clock test relied on the local rsync. macOS ships openrsync, so the result was `rsync_unsupported` instead of `timeout`.
- Fix: the test sets `SSHUSH_RSYNC` to a stub that prints a 3.2.7 version banner. Transfers still go through the test's fake transport. Sync stays deferred and was not expanded.

## Commands (unchanged Fish flow)

```fish
cd ~/Downloads; ditto -x -k sshush-0.5.0rc5-eval.zip .; cd sshush-0.5.0rc5-eval
fish tools/mac-qualify.fish            # or: --state "/path/to/live-state"
```

## Go / no-go

- **Linux core: go.** The suites are green and the clean eval install passed.
- **Production / macOS: NO-GO** until your rc5 Mac run passes, the live-state copy check runs (you still need to give `--state` or create the default path), and the Ghostty checklist is done.

---

## Earlier: QA report — 0.5.0rc4

rc4 is a narrow fix release on top of rc3. It covers the failures from the first real macOS run. Nothing was rewritten, no features were added, and nothing retained was removed. **This is not a production release.** rc4 has not run on a Mac.

## Evidence kinds (kept separate)

| Kind | Source | Result |
|---|---|---|
| **Real macOS (first)** | Your run of rc3 `tools/mac-qualify.fish`: macOS 27.2 arm64, Ghostty 1.4.0, TERM=xterm-ghostty, 80×24, fish 4.9.3, Python 3.12.16 | rc3: 120 passed, **17 failed**, 1 skipped; secret-scan WARNING; live state SKIP |
| Linux (this VM) | Debian 13.7, Python 3.12.16, OpenSSH 10.0p2 fixtures, Textual pilot | rc4: **148 passed**, 0 failed; ruff clean; mypy clean (41 files) |
| Darwin *simulation* | macOS 27-shaped `route -n get` fixtures, `sys.platform` patched to `darwin`, and a simulated long ifconfig list | Passes. This is **not** a Mac run |

## Causes and fixes for the Mac failures

1. **The tests used Linux route evidence.** `tests/netutil.py` and several tests called `current_linux_routes()` directly. On a Mac it raises `route_unsupported`. They now call `tests.netutil.host_routes()`, which uses the app's own `platform_routes` (`/proc` on Linux, `route -n get` on macOS). Audit result: the product calls `current_linux_routes` in only two places, `platform_routes` and `evaluate_with_host`, and both are behind `sys.platform.startswith("linux")`. `test_darwin_branch_never_reads_linux_routes` asserts that the darwin branch does not use it.
2. **Product bug: the Mac's own en0 address was refused with `route_conflict`.** On macOS, `route -n get 192.0.2.214` (the Mac's own address) answers with `interface: lo0, flags: <UP,HOST,DONE,LOCAL>`. The darwin path read this as "another interface (lo0) owns an equal or longer prefix". Fix: `parse_route_get` now marks a route as `local` only when its flags include `HOST` and `LOCAL` and its destination is exactly the target (a /32 or /128). `connected_egress` attributes that route to the discovered interface that owns the address, and only when the target equals that interface's own address. These cases are still refused, with fixtures for each:
   - a route via `utun4` (`route_conflict`)
   - a non-LOCAL host route on lo0
   - a LOCAL route for a peer address the interface does not own
   - gateway and default routes

   LAN peers with `gateway: link#14` and `WASCLONED` flags, and subnet routes with `CLONING`, pass as on-link. The fixtures are `tests/fixtures/macos27-route-{self,peer,subnet,utun,lo-nonlocal}.txt` and the tests are in `tests/test_darwin_routes.py`. Before the fix these tests failed (6 failed / 2 passed against the rc3 `discover.py`).
3. **UI bug: Discover Close could not be clicked at 70×24 when the output was long.** The list was an unbounded `Static`, so the action row was pushed off the screen. The list is now in `#discover-scroll`, which is capped from the screen height. The inputs and the Enable/Close row keep fixed rows. `test_long_darwin_discovery_keeps_actions_visible_and_close_clickable[70×24, 80×24]` checks this with 30 simulated macOS 27 interfaces:
   - every control is inside the dialog;
   - a hit-test at each control returns that control;
   - the list scrolls;
   - a click on Close dismisses the dialog.

   The test fails on rc3 dialogs.py and passes on rc4. New screenshots: `overlay-discover-long-darwin-sim-70.png` and `-80.png` (simulated data, headless render).
4. **openrsync rejects `--protect-args`.** `test_real_rsync_dry_run_does_not_copy` now probes `rsync --protect-args --version` and skips if that fails. Sync is still deferred and was not expanded.
5. **`test_executor_revalidation_uses_the_step_clock` was only correct on Linux.** Its fake `platform_routes` delegated to the real one, which runs `route -n get` on darwin. On non-Linux it now keeps the same clock-expiry contract and returns the injected routes.
6. **Secret-scan warning.** The rc3 scan grepped the whole report for `correct horse|hunter2|passphrase=`. Those strings are the suite's own public fixture passphrases (in `tests/`), and pytest prints test source in failure tracebacks. With 17 failures, those lines reached the report. I have not seen your report file itself, so this is inferred from the pattern and the traceback output. The new `tools/report_scan.py`:
   - masks only those fixture literals, as `[fixture-passphrase]`;
   - flags any private-key armor, and any `passphrase=`/`password=` literal that is not a fixture;
   - reports line numbers only, never the matched text;
   - exits non-zero on a real finding (verified with synthetic reports).

   Product code never prints passphrases. **To confirm on your side,** check the rc3 report: the flagged lines should all sit inside pytest traceback source blocks.
7. **No live state.** `mac-qualify.fish` now accepts `--state PATH` (fish `argparse`, plus `--help`). If the default path is missing, it prints `SKIP` with a note on how to rerun with `--state`. That SKIP is not counted as a pass.

## Commands (Fish, explicit venv, no activation, no --demo)

```fish
cd ~/Downloads
shasum -a 256 -c SHA256SUMS   # in the delivery folder
ditto -x -k sshush-0.5.0rc4-eval.zip .
cd sshush-0.5.0rc4-eval
fish tools/mac-qualify.fish
# or, if the live state is elsewhere:
fish tools/mac-qualify.fish --state "$HOME/Library/Application Support/sshush-mac-live-check"
```

Send back the printed `~/sshush-0.5.0rc4-mac-qualify-<stamp>.txt`. Then do the manual Ghostty checklist in `docs/MACOS_CHECKLIST.md`.

## Go / no-go

- **Linux core: go.** 148/148 tests pass, the clean install from the eval zip works, and the checksums verify.
- **Production / macOS: NO-GO** until your rc4 Mac run passes and the Ghostty checklist is done. The macOS fixes are backed by your real report and the fixture simulation only.

---

## Earlier: QA report — 0.5.0rc3

Consolidated repair of 0.5.0rc2 (baseline: the rc2 source ZIP in `0.5.0rc2/`, labelled commit `b185744`). No framework change, no new features, and nothing retained was removed. **This is not a production release. macOS and Ghostty were not run.** That gate is yours to run with `tools/mac-qualify.fish`.

## Environment that was actually used (Linux only)

- OS: Debian 13.7, Linux 6.12.94 x86_64 (cloud VM). No macOS process ran.
- Python: CPython 3.12.16 (uv-managed). The box's system python3 is 3.13 and wasn't used for this.
- Dependencies (from `constraints.txt`): textual 8.2.8, rich 14.3.4, pytest 8.4.2, pytest-asyncio 0.26.0, ruff 0.17.4, mypy 1.20.2, build 1.6.1.
- OpenSSH 10.0p2 Debian-7+deb13u4, which provided ssh, ssh-keygen, and an extracted sshd. sshd was used only for disposable fixtures bound to the VM's own interface address on a random port. rsync 3.4.1 was used only for the preserved deferred-feature tests.
- Headless Textual pilot at 120×40, 100×30, 80×24, and 70×24. These are not Ghostty font renderings.

## Defects found in rc2 and fixed

1. **Pins never applied in the TUI.** Approve pin queued an `ssh.enroll` job for a background service that this release does not start. Directed checks with a passphrase-free key were queued the same way. Both now run in the app process after the typed approval (`Backend.run_approved`, `run_directed_check`).
2. Number-key tab switching failed after a control inside a pane had focus. TabbedContent switched back to the pane that held the focused descendant. Focus is now cleared, and then the tab strip is focused.
3. Single-key app shortcuts (1–6, n, e, x, t, T, b, r, ?, q) acted behind open dialogs and menus. They are now inactive while an overlay is open.
4. Closing a dialog opened from a menu left focus on the Theme dropdown. Focus now returns to the control that had it before the menu opened.
5. Action rows could stack at 120 columns because `_fit_rows` measured before layout. They are now re-fitted after layout, on resize, and on tab change.
6. Topology clicks missed labels after focus. The focus border changed the canvas geometry, and the hit test used a recomputed size. The border is now constant, and hit-testing uses the grid that was actually drawn.
7. At 80×24 and 70×24 the theme list covered the whole screen. Dialogs are now capped at 94%×88% so the menu bar and workspace stay visible. Hints and labels wrap.
8. With the sidebar shown, narrow tabs clipped Settings, and the menu bar lost Help at 70 columns. Tab labels and the brand now shorten deliberately.
9. Enrollment endpoints did not follow the device selected in the sidebar, and check selections were cleared after every refresh.
10. A duplicate key purpose silently created a second key. It is now refused before ssh-keygen runs. If a record cannot be stored, only the files from that call are removed. An empty comment gave the misleading message "unsupported characters".
11. A failed check said only "no directed check succeeded". It now names the reason: host key does not match the pin, authentication refused or wrong passphrase, refused, or timeout.
12. A saved colour mode overrode an explicit `NO_COLOR`.
13. Non-Dirlume Textual themes were registered as available. Now only the 22 Dirlume themes are registered.
14. Deferred features: the leftover app actions for sync, Homebrew, host config, metrics, workflows, and service start were removed. Stored metrics are no longer shown in topology. The Jobs table lists retained operations only. The topology help no longer describes 3D controls. The modules remain in the source tree.
15. Smaller fixes: checkboxes are now one row, the colour-mode field has a label, and the topology header is cut at a word boundary.

## Regression evidence: the new tests fail on rc2

The new tests were copied into the unmodified rc2 tree:

```
cd rc2ref/sshush-0.5.0rc2 && python -m pytest tests/test_rc3_acceptance.py tests/test_e2e_tui_ssh.py -q
20 failed, 4 passed
```

The failures on rc2 were:

- All 12 layout-matrix cases (tab key after focus, and full-screen theme list)
- All 4 topology-click cases
- 22-theme availability
- `NO_COLOR`
- The Jobs display and startup check
- The end-to-end flow (duplicate purpose)

The queued-pin defect was found by reading the code and by running the end-to-end test against the fixed tree. On rc2 that test stops earlier, at the duplicate-purpose step.

## Commands and results on the final tree

```
venv312/bin/ruff check src tests tools          -> All checks passed!
venv312/bin/mypy                                -> Success: no issues found in 41 source files
venv312/bin/python -m pytest -q -rs             -> 138 passed in 353.63s (0 skipped, 0 failed)
SOURCE_DATE_EPOCH=1794009600 python -m build    -> sshush-0.5.0rc3.tar.gz, sshush-0.5.0rc3-py3-none-any.whl
```

The suite includes:

- **`tests/test_e2e_tui_ssh.py`**: real keys and a real disposable sshd, driven only by key presses and clicks.
  - Discovery is opened from Keys with alt+k. The prefix is approved, and Esc restores the Keys tab and its focused field.
  - Protected-key cases: an empty passphrase is refused, and a mismatched one is refused with no record or files.
  - A protected key and a passphrase-free key are generated (mode 0600, inside the state directory). A duplicate purpose is refused.
  - Two devices are added through the form, and one is selected with the mouse.
  - Enrollment: a fingerprint mismatch is refused. A matching fingerprint is approved and the pin is written.
  - Directed checks: the passphrase-free key gives SUCCEEDED. A wrong passphrase gives FAILED with "authentication refused". The correct passphrase gives SUCCEEDED, and the passphrase field is cleared.
  - A changed host key on the same address and port gives FAILED, and the re-pin preview reports "already pinned" and is not approvable.
  - Cancel against a silent listener gives CANCELLED.
  - After a restart, inventory, keys, the pin, and the tab are preserved. No passphrase appears in any state file.
- **`tests/test_rc3_acceptance.py`**:
  - A layout matrix: 4 sizes × 3 sidebar states (unset, shown, hidden) × 6 panes × focused and disabled states × every dialog. Each visible control must sit inside its pane. Each button must be at least its label width and at most label + 4. A row whose buttons fit must stay on one line. Dialogs must be transparent overlays smaller than the screen.
  - Discovery from every pane by keyboard and by mouse, with shortcut keys checked as inert inside the dialog and focus restored exactly.
  - Clicking the first and last character of every topology label at all 4 sizes, plus `]` cycling.
  - All 22 themes picked through the top dropdown: palette colours checked, saved, and restored.
  - Preferences: mouse and keyboard tab changes, sidebar unset versus explicit, password-field typing kept out of settings, mode 0600, and corrupt, legacy, `3d`, and removed-tab values. Demo and live settings stay separate.
  - `NO_COLOR` takes precedence.
  - Startup: no network socket and no subprocess, and a queued `sync.apply` job stays queued and hidden.
- The earlier rc2 suites, adjusted only where they called the deferred-feature app actions that were removed. Those tests now open the preserved dialogs directly. Their sync and workflow tests are kept, and sync runs with real rsync over the fixture sshd.

## Clean install from the evaluation bundle (outside the checkout)

```
unzip sshush-0.5.0rc3-eval.zip -> /tmp/evalcheck; sha256sum -c SHA256SUMS -> OK
python3.12 -m venv /tmp/evalcheck/venv
/tmp/evalcheck/venv/bin/python -m pip install -c constraints.txt dist/sshush-0.5.0rc3-py3-none-any.whl
/tmp/evalcheck/venv/bin/sshush version            -> 0.5.0rc3 (imported from site-packages)
/tmp/evalcheck/venv/bin/python tools/mac_acceptance.py -> RESULT local-readonly: pass; mac-hardware/ghostty/physical-interfaces: pending
```

## Linux smoke run of `tools/mac-qualify.fish` (not a macOS result)

The script was run on the Linux VM with fish 4.0.2, using a throwaway `/tmp/sshush-mac-check312` venv that already had rc2 installed and a synthetic live state under a fake HOME. That run found and fixed two script bugs: function-scoped variables, and reliance on pushd. The results were:

- install pass
- state-copy pass (original unchanged)
- local-readonly pass
- portable tests 138 passed, including the sshd fixture
- secret scan clean
- `sw_vers` absent, as expected on Linux

After that run, `--color=no` was added to the script's test step and the bundle was repacked, so the checksum line covers the final file. The smoke run's checksum step failed only because the script had been edited in place inside the unpacked bundle.

## Outstanding gates (production NO-GO until closed)

- **macOS + Ghostty + Fish + your venv and live state:** not executed by me, because no Mac access exists. Run `fish tools/mac-qualify.fish` from the unpacked bundle, then go through the manual Ghostty checklist in `docs/MACOS_CHECKLIST.md`, and return the report file.
- **Physical network / real hosts:** not exercised. Only the disposable fixture on this VM's own interface was used.
- macOS `ifconfig` and `route` parsing is covered only by fixtures.
- The approved compact preview v2 image was not available to me. Dirlume's source (palettes, semantic roles, dialog and menu pattern) was used as the reference instead.
