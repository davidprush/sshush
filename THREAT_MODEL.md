# Threat model

SSHush Stage 1 is a local evaluation tool for one operator managing their own machines. It is not an enterprise control plane.

## Assets

- The inventory, policy, and job databases in the state directory.
- Purpose-specific private keys under `keys/`.
- The private `known_hosts` and SSH client fragment.
- Approvals, which authorize one exact payload.
- The operator's existing `~/.ssh` tree, which this program does not own.

## Trust boundary

The operator's user account is the trust boundary. Anyone who can run code as that user can read the state directory, the socket, and the private keys. The Unix socket checks the peer uid and is mode `0600` in a `0700` directory. It does not try to stop a same-user attacker.

A different uid is rejected. If peer credentials cannot be read, the service refuses the connection.

## What Stage 1 tries to prevent

- Treating RFC1918, `.local`, or a name that also has a public address as local. Every DNS answer must pass policy or the name is rejected.
- Connecting through an ambient proxy, `ProxyJump`, `ProxyCommand`, or an SSH agent. The client config is a private file, `-F` is set, and the child environment drops proxy variables and `SSH_AUTH_SOCK`.
- Accepting a host key because `ssh-keyscan` printed it. The operator types a fingerprint first. A scan that does not match cannot be approved. A later different key is rejected and the pin file is left unchanged.
- Expanding an approval by editing the payload, the policy, or the DNS set. The hash is consumed once and rechecked.
- Writing through a symlink, or appending a duplicate public key by substring match.
- Putting a passphrase on a command line, in the environment, in the job database, or in the audit log.
- Reporting partial, failed, blocked, cancelled, dry-run, or interrupted work as success.
- Killing an unrelated pid. A pid file is signalled only when `/proc` or `ps` shows this service's foreground command. Pid 1 is never considered ours.

## What Stage 1 does not prevent

- A same-user process reading private keys or attaching a debugger.
- The passphrase living briefly in process memory. CPython strings are not wiped.
- A malicious terminal or a compromised `ssh` / `ssh-keygen` binary on `PATH`.
- Remote password bootstrap. That path is deferred. The first trust still has to be established out of band, then pinned here.
- Traffic that leaves an explicitly enabled interface prefix. Enabling a prefix is a conscious choice. A prefix that is no longer on a live interface stops matching.
- Keychain integration and launchd loading. The capability report can see `security` and `ssh-add` and does not call them. The launchd file is a template the operator may load. SSHush does not call `security`, `ssh-add`, or `launchctl`. Running the app on a Mac does not add those calls.
- Bugs in OpenSSH itself.

## Fail-closed spots

- Unknown OS, unreadable interfaces, or an unreadable route table deny the address.
- An address covered only by the default route is denied. Loopback is not exempt: it still needs an explicit enabled prefix and an on-link route for that interface.
- The state directory cannot be `~/.ssh` or a directory inside it.
- `~/.ssh/config`, default identity files, and `~/.ssh/authorized_keys` are not written. Local authorized_keys copies stay inside the state directory. There is no switch that points those writes at the operator's real SSH directory.
- File sync builds an argv for rsync. Filenames are not a shell command. A dry-run hash is part of the approval. rsync is not a transaction.
- Homebrew install and upgrade do not run. Inventory is a fixed `brew list` read.
- Host identity is not written back. The only transferred basename is `.editorconfig`.
- Metric samples store parser output. A missing field is unknown, not a guess.
- An encrypted purpose key is unlocked only in the foreground process. OpenSSH is given one key-passphrase prompt and no password or keyboard-interactive authentication. The helper answers only `Enter passphrase for key '<path>': ` where `<path>` is a short-lived symlink to the selected key, and it reads the secret once from a mode `0600` Unix socket in a mode `0700` directory. Inherited file descriptors are not used, because OpenSSH closes them before starting askpass. The passphrase is not placed in argv, the environment, the helper script, logs, or SQLite. The directory is removed when the check ends, is cancelled, or times out. A same-user process can connect to that socket while it exists; other users cannot. The background service refuses that key instead of falling through to `~/.ssh` or an agent.
- When no identity is selected, the generated client config sets `IdentityFile none`. Omitting the option would still let OpenSSH try `~/.ssh/id_*` from the passwd home, which is not the same as `$HOME`.

- A saved workflow is configuration, not code. Import rejects a shell, a webhook, a URL, and secret fields. Read steps still go through the same enrollment, host-key, and route checks as a manual read. A sync step inside a workflow does not reuse an approval: each run stops until someone types the confirmation for a new dry-run. An interrupted sync is marked uncertain and is not started again. The service does not store a passphrase.
- Schedules are a local daily clock. There is no inbound webhook. A completion trigger cannot call itself, cannot form a cycle, and stops after three triggered runs.

## Out of scope on purpose

Local LLMs and agent teams. Recurring permission to mutate without a person present. None of those have controls in the TUI.

0.5.0 is the reduced-core release. Sync, Homebrew, host-config copy, fleet metrics, workflows, schedules, Keychain, and launchd are not in this release. Local LLMs and agent teams are not in the project. The automated qualification passed on your Mac (rc7). These were not exercised by hand on a Mac: manual Ghostty visual checks, approval of a physical interface, and a real-host pin or check. Those rows are in `docs/ACCEPTANCE_CHECKLIST.md`. An unrun hardware check is not a pass, and a hardware check cannot add a feature this program does not start.

## 0.6 mesh additions

- **Remote authorized_keys writes.** This is the only write outside the state directory. It touches a per-source marked block only. The file is backed up beside itself before any change. The data goes over stdin, never as arguments. The approval is typed and bound to the exact lines. Unattended keys (mesh-sync, mesh-tasks) carry `restrict`.
- **Local `~/.ssh` is never written.** The client fragment and GitHub known_hosts live in the state directory. GitHub host keys are pinned from api.github.com/meta.
- **Unattended LaunchAgents.** These run only whitelisted actions with passphrase-free restricted keys. They refuse if the task, the assignment or the plist changed after approval, and never RunAtLoad.
- **Sync** refuses Second Brain, `~/.ssh`, keychains, `~/Desktop`, secret files and Host-R as a source. Deletion is off by default, and every overwritten file is versioned.
- **App config sync** uses a whitelist. A credential scan blocks export and apply. Snapshots are hash-checked.
- **Approvals.** Every 0.6 mutation has a preview, a single-use typed approval (15-minute TTL, bound to the payload hash), and an undo.

## 0.6.0rc3 route-pinned prefixes

- A route-pinned approval needs a distinct typed line: `APPROVE PINNED <iface> <cidr>`.
- It covers only a range inside a prefix that interface holds now.
- It allows an address only when the OS's current route for that address uses the pinned interface. On macOS that is `route -n get`; on Linux it is the longest matching routes.
- It never widens an approval to another interface, a gateway, or the default route.
- The check runs again on every connection, just like exact approvals.

## 0.6.0rc4 rekey

- Rekey never deletes key material. The old key is retired (key-status.json) and its file stays in the state directory; undo swaps the two back.
- The new key's passphrase is read with getpass (or the TUI's masked fields), fed to ssh-keygen through a pty, and never stored, logged, put in argv, environment, the approval payload, or the rekey record.
- The passphrase choice is collected before the approval. The CLI has no option that takes a passphrase value.
- A passphrase-free mesh-admin key is an explicit choice: `--admin-no-passphrase`/`--no-passphrase`, typing `NO PASSPHRASE`, or the TUI's "No passphrase" field. An empty entry alone never makes one.
- A remote block holding a retired key keeps that key usable on that Mac until the block is re-installed; the preview names those Macs.

## 0.6.0rc5 TUI parity

- TUI actions call the same plan and apply functions as the CLI; the approval line, its payload binding and TTL are unchanged.
- The HOSTKEY copy puts only the public host key line on the clipboard.
- Pasted HOSTKEY lines go through the same parser and pin plan as `mesh pin --hostkeys`; a different key already pinned is still refused.
- Revoking a policy prefix needs `APPROVE REVOKE <iface> <cidr>`; route revalidation and pinned-prefix checks are unchanged.
