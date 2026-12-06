# Acceptance checklist — 0.5.2

This candidate accepts the implemented application on the Linux evidence below. It does not accept the original full list. Rows marked absent are features the program does not have. A hardware test cannot complete them. Rows marked pending are checks, still unrun, of behavior the program already has.

`tools/mac_acceptance.py` is read-only. With no extra flags it builds a temporary, isolated state, prints capabilities, and exits. It does not enroll a host, copy a file, start the service, call `launchctl`, or call `ssh-add`. Do not point it at a directory you cannot delete. It refuses `~/.ssh`.

No sanctioned Mac worker was connected when this candidate was packed. Do not borrow a user machine or a credential to close these rows.

## How to run the read-only script

Use Python 3.12. A system `python3` that reports 3.15 is not a supported interpreter. These commands use the virtualenv program directly, which works in Fish:

The virtualenv from the earlier read-only check is already `/tmp/sshush-mac-check312`. Use it. Do not create another one for this candidate.

```fish
/tmp/sshush-mac-check312/bin/python -m pip install -c constraints.txt dist/sshush-0.5.2-py3-none-any.whl
/tmp/sshush-mac-check312/bin/python tools/mac_acceptance.py
```

Run that from this directory, whether it is a checkout with `dist/` already built or the unpacked evaluation bundle. Expected on any OS: the script prints `0.5.2`, `keychain_invoked false`, `RESULT local-readonly: pass`, then `not-in-release` for Keychain, launchd, and automation. It then prints `manual-optional` for `mac-hardware`, `ghostty`, and `physical-interfaces`; those are by-eye checks, not release gates. Exit status 0 means the read-only checks passed.

## Matrix

| Requirement | Linux evidence in this tree | Mac / hardware |
|---|---|---|
| Inventory, discovery, 23 themes, HUDdy default (1.0.1), no footer | `tests/test_tui.py`, `tests/test_reduced_ui.py` | Pending in Ghostty |
| Host-key pin and a mismatched key refused | Enrollment tests and the ephemeral sshd check | Pending. Type a fingerprint you read out of band |
| Approved interface and subnet only | Policy tests. Loopback is not a production exemption | Pending on the interfaces you have. `1.1.1.1` stays denied |
| Protected and unprotected keys, secrets not stored | `tests/test_regressions.py` sshd authentication for both, UI mismatch test | Pending. `ps` must not show the passphrase. Mode `0600`. Not `~/.ssh/id_ed25519` |
| Directed check and cancellation | Service and TUI check tests on Linux | Pending one owned-host check |
| Sync, Homebrew, metrics, workflows, schedules | Not in the menus or `sshush --help`. The worker does not advance a stored workflow | Not in this release |
| Keychain and launchd | Not called. Not a menu or a checklist step | Not in this release |
| Local LLMs and agent teams | Not in the project | Not in the project |
| Ghostty and physical interfaces | Not run. Linux TUI tests are not a substitute | Pending |

## Manual session, only on a machine you own

Do these yourself. The script will not. Do not paste a passphrase or a private key into a chat, a ticket, or a log. Keep the live directory already in use. Do not start a new inventory for this check.

```fish
set -x SSHUSH /tmp/sshush-mac-check312/bin/sshush
set -x SSHUSH_LIVE "$HOME/Library/Application Support/sshush-mac-live-check"
$SSHUSH --state $SSHUSH_LIVE version
$SSHUSH --state $SSHUSH_LIVE capabilities
```

Expect `0.5.2`, `os` `darwin`, and `keychain_invoked` false.

1. In Ghostty, run `$SSHUSH --state $SSHUSH_LIVE tui`. There is no banner row; the menu bar starts with `SSHush`; there is no badge. F10 opens the menu. There is no footer. The Theme control lists 23 themes and starts on HUDdy (1.0.1; a 1.0.0 state is switched to HUDdy once, later picks are kept).
2. From any tab, Network, Discover interfaces. The list opens on top of that tab. Approve only a prefix you intend: pick it, type `APPROVE <iface> <cidr>` into Approval line, press Approve selected. Check address reports ALLOWED/DENIED. `1.1.1.1` stays denied. Esc returns to the same tab.
3. Keys. Enter a purpose and a comment. A protected key needs the passphrase in both fields. Generate without a passphrase is the other button. Neither value is written to `settings.json`. The new file is under the live state directory, mode `0600`, and it is not `~/.ssh/id_ed25519`. `~/.ssh` is unchanged.
4. Enrollment. Type a host-key fingerprint you read on the other machine. Paste or scan the public key only after that. Approve only if the preview shows the same fingerprint. The link stays untested.
5. Topology. Choose this machine, the owned remote, the endpoint, and the purpose key. Preview, type the confirmation the preview prints, and run. VERIFIED appears only when the check returns `sshush-ok`. A refused preview is a successful safety result.
6. Quit and start the TUI again with the same `$SSHUSH_LIVE`. The theme, topology mode, active tab, and sidebar choice are still selected. A missing sidebar choice hides the sidebar only when the window is narrower than 88 columns. Choosing shown keeps it shown there, and the sidebar says the window is narrow. A different `--state` directory starts at Powerlevel10k. Nothing in that restart opens a connection by itself. The selected node, camera, and unsaved dialog text are not restored.

Keychain, launchd, sync, Homebrew, metrics, and schedules are not in this release. Do not load a launch agent for it.
