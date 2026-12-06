# SSHush 0.6 TUI parity

Every 0.6 command, and `policy discover/enable/check/disable/show`, has a TUI action that calls the same functions, so it shows the same preview, asks for the same typed approval line, and has the same undo. `tests/test_060_rc5_parity.py` reads the CLI parser and fails if a command has no registered TUI action (`PARITY` in `src/sshush/ui/tools06.py`), and pilot tests drive the new actions at 80x24 and 70x24.

51 commands, all mapped. No 0.6 action is CLI-only.

How every screen works: pick the action, fill its fields, press **Preview**, type the line after "Type exactly:", press **Approve** (read-only actions say **Run**). Back or Esc always returns to the main screen. A failed step keeps your input; passphrase fields are always cleared.

| Runbook step | CLI command | TUI location |
| --- | --- | --- |
| 12 | `sshush config apply` | Mesh > App config… (c) > **Apply a snapshot** |
| 12 | `sshush config diff` | Mesh > App config… (c) > **Diff a snapshot** |
| 12 | `sshush config export` | Mesh > App config… (c) > **Export this Mac's config** |
| 12 | `sshush config pull` | Mesh > App config… (c) > **Pull a snapshot from a Mac** |
| 13 | `sshush github create` | Mesh > GitHub keys… (g) > **Create a key** |
| 13 | `sshush github list` | Mesh > GitHub keys… (g) > **List keys (and GitHub status)** |
| 13 | `sshush github register` | Mesh > GitHub keys… (g) > **Register on GitHub (gh)** |
| 13 | `sshush github revoke` | Mesh > GitHub keys… (g) > **Revoke on GitHub and retire** |
| 13 | `sshush github rotate` | Mesh > GitHub keys… (g) > **Rotate (new key)** |
| 13 | `sshush github test` | Mesh > GitHub keys… (g) > **Test git over SSH** |
| 7 | `sshush mesh authkeys` | Mesh > Mesh… (m) > **Install authorized_keys block** |
| 7 | `sshush mesh authkeys install` | Mesh > Mesh… (m) > **Install authorized_keys block** |
| 7 | `sshush mesh authkeys remove` | Mesh > Mesh… (m) > **Remove authorized_keys block** |
| 6 | `sshush mesh config` | Mesh > Mesh… (m) > **Write the client fragment** |
| 5 | `sshush mesh hostkey` | Mesh > Mesh… (m) > **Show and copy this Mac's HOSTKEY line** |
| 4 | `sshush mesh keys` | Mesh > Mesh… (m) > **Create mesh keys** |
| 4 | `sshush mesh ops-keys` | Mesh > Mesh… (m) > **Create Ops Centre keys (optional)** (1.1.0) |
| 4 | `sshush mesh ops-act` | Mesh > Mesh… (m) > **Set the ops-act forced command** (1.1.1) |
| 8 | `sshush mesh matrix` | Mesh > Mesh… (m) > **Run the matrix from this Mac** |
| 5 | `sshush mesh pin` | Mesh > Mesh… (m) > **Pin host keys from pasted lines** |
| 4 | `sshush mesh rekey` | Mesh > Mesh… (m) > **Rekey a mesh key** |
| 3 | `sshush mesh fleet` | Mesh > Mesh… (m) > **Show the fleet** |
| 3 | `sshush mesh fleet --example` | Mesh > Mesh… (m) > **Show the fleet** (shows the example when there is no fleet yet) |
| 3 | `sshush mesh fleet --install` | Mesh > Mesh… (m) > **Install a fleet file** |
| 3 | `sshush mesh fleet --save-state` | Mesh > Mesh… (m) > **Save this state's fleet to fleet.json** |
| 3 | `sshush mesh seed` | Mesh > Mesh… (m) > **Seed the fleet** |
| 3–6 checks | `sshush mesh show` | Mesh > Mesh… (m) > **Show members, pins, keys** |
| 3 (undo) | `sshush mesh unseed` | Mesh > Mesh… (m) > **Unseed (undo the seed)** |
| 3 | `sshush policy check` | Network > Discover and policy… (p) > **Check addresses** |
| 3 | `sshush policy disable` | Network > Discover and policy… (p) > **Revoke a prefix** |
| 3 | `sshush policy discover` | Network > Discover and policy… (p) > **Discover (numbered prefixes)** |
| 3 | `sshush policy enable` | Network > Discover and policy… (p) > **Approve a prefix (exact or pinned)** |
| 3 | `sshush policy show` | Network > Discover and policy… (p) > **Show the policy file** |
| 9 | `sshush shellenv apply` | Mesh > App config… (c) > **Shell environment apply (this Mac)** |
| 9 | `sshush shellenv check` | Mesh > App config… (c) > **Shell environment check** |
| 9 | `sshush shellenv dry-run` | Mesh > App config… (c) > **Shell environment dry run** |
| 10 | `sshush sync assign` | Mesh > Sync assignments… (s) > **Add or change an assignment** |
| 10 | `sshush sync list` | Mesh > Sync assignments… (s) > **List assignments** |
| 10 | `sshush sync revert` | Mesh > Sync assignments… (s) > **Revert a run** |
| 10 | `sshush sync run` | Mesh > Sync assignments… (s) > **Run an assignment (preview)** |
| 10 | `sshush sync runs` | Mesh > Sync assignments… (s) > **List runs** |
| 10 | `sshush sync unassign` | Mesh > Sync assignments… (s) > **Remove an assignment** |
| 11 | `sshush tasks add` | Mesh > Tasks (LaunchAgents)… (l) > **Add a task** |
| 11 | `sshush tasks list` | Mesh > Tasks (LaunchAgents)… (l) > **List tasks** |
| 11 | `sshush tasks run` | Mesh > Tasks (LaunchAgents)… (l) > **Run a task now** |
| 11 | `sshush tasks uninstall` | Mesh > Tasks (LaunchAgents)… (l) > **Remove a task** |
| any (undo) | `sshush undo apply` | Mesh > Changes and undo… (u) > **Undo a change** |
| any (undo) | `sshush undo list` | Mesh > Changes and undo… (u) > **List all changes** |
| 8 | `sshush mesh matrix --plan` | Mesh > Mesh… (m) > **Show the full matrix plan** |
| 5 | `sshush mesh pin --hostkeys` | Mesh > Mesh… (m) > **Pin host keys from a file** |
| 4 | `sshush mesh rekey --list` | Mesh > Mesh… (m) > **List rekeys** |
| 4 | `sshush mesh rekey --undo` | Mesh > Mesh… (m) > **Undo a rekey** |

Notes:
- `mesh pin` in the TUI takes pasted HOSTKEY lines (a multi-line box), or a file path like the CLI.
- `mesh hostkey`: Run also copies the HOSTKEY line to the clipboard (OSC 52, plus `pbcopy` on macOS). It is public key material only.
- `mesh config`: the preview and the result show the exact `Include` line, and whether `~/.ssh/config` has it. SSHush never edits `~/.ssh/config`; you add the line by hand.
- The policy actions are also in the older Network > Discover interfaces dialog, which accepts a typed `APPROVE PINNED <iface> <cidr>` line since 0.6.0rc5.
- `policy disable` is new in 0.6.0rc5: it is the undo of `policy enable`, approval `APPROVE REVOKE <iface> <cidr>`.
- Passphrases are typed only into masked fields (TUI) or getpass prompts (CLI), never into arguments.
