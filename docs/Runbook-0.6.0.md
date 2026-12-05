# SSHush 0.6.0 Runbook (zsh)

> Addresses here are documentation placeholders (`192.0.2.x`, `198.51.100.x`, RFC 5737). Use the bridge0 addresses
> `sshush policy discover` lists on your own Macs.

## Only you can do these

These four steps need your hands or your accounts, so SSHush and Grok Bot never do them. Each one has a check. The step numbers below show where each fits in the full setup.

1. **Include line, on each Mac (after step 6).** SSHush never edits `~/.ssh/config`.
   ```zsh
   cp -p ~/.ssh/config ~/.ssh/config.before-sshush-0.6 2>/dev/null
   { print -r -- "Include ~/.local/share/sshush/ssh_config.d/sshush.conf"; cat ~/.ssh/config 2>/dev/null } > ~/.ssh/config.new && mv ~/.ssh/config.new ~/.ssh/config && chmod 600 ~/.ssh/config
   ```
   Check: `head -1 ~/.ssh/config` prints the Include line, and `ssh -G host-b | grep '^hostname'` prints `hostname 192.0.2.105`. Undo: `mv ~/.ssh/config.before-sshush-0.6 ~/.ssh/config`.
2. **HOSTKEY lines (step 5).** Print one on each Mac with `sshush mesh hostkey`, or use Mesh > Mesh… > Show this Mac's HOSTKEY line. On Host-R, run it from your own Terminal:
   ```zsh
   print -r -- "HOSTKEY host-r $(awk '{print $1, $2}' /etc/ssh/ssh_host_ed25519_key.pub)"
   ```
   Paste all four lines into `~/.local/share/sshush/hostkeys.txt` on each of Host-A, Host-B and Host-C, then pin them.
   Check: `grep -c '^HOSTKEY ' ~/.local/share/sshush/hostkeys.txt` prints `4`. After pinning, `sshush mesh show` lists each remote endpoint as `hostkey_pinned`.
3. **GitHub key scope (step 13), on each Mac that registers a key.**
   ```zsh
   gh auth refresh -h github.com -s admin:public_key
   ```
   Check: `gh auth status 2>&1 | grep -o 'admin:public_key'` prints `admin:public_key`.
4. **Homebrew rsync on Host-R, from your own account (Homebrew belongs to you there; the botuser account cannot write `/opt/homebrew`).**
   ```zsh
   brew install rsync
   ```
   Check: `zsh -c 'command -v rsync; rsync --version | head -1'` prints `/opt/homebrew/bin/rsync` and version 3.2 or newer. If it prints `/usr/bin/rsync`, add the `~/.zshenv` line from step 1 to that account.

---

This is the full setup for the SSHush 0.6 mesh on **Host-A (192.0.2.28)**, **Host-B (192.0.2.105)** and **Host-C (192.0.2.45)**. Host-R (192.0.2.92) only receives connections. Host-M (192.0.2.227) is listed in inventory only.

Paste each block into zsh on the Mac named in its heading. Every block ends with a check. **Stop at the first check that fails** and read what it printed.

You can do every step after step 2 in the TUI too (`sshush tui`), from the **Mesh** menu or these shortcuts:
- `m` Mesh
- `s` Sync assignments
- `l` Tasks
- `c` App config and shell environment
- `g` GitHub keys
- `u` Changes and undo

Each screen shows a preview and asks you to type the same APPROVE line as the command. Back or Esc returns.

Ground rules (these are built in; the runbook relies on them):
- SSHush **never writes your local `~/.ssh`**. It writes its own client fragment and known_hosts in its state directory, `~/.local/share/sshush`. Step 6 has you add one `Include` line by hand.
- The only thing SSHush writes on another Mac is its own marked block in that Mac's `~/.ssh/authorized_keys`. Before writing, it saves a backup next to the file (`authorized_keys.sshush-bak.<time>`), and only after you type the approval.
- Every change shows a preview and asks you to type an approval such as `APPROVE CHANGE 1a2b3c4d5e6f`. `sshush undo list` and `sshush undo apply <chg_id>` reverse any state-file change.
- Second Brain's `sb-sync`/`sb-backup` and their keys are never touched. Sync assignments refuse Second Brain paths.
- Nothing goes in `~/Desktop`. Downloads go to `~/Downloads/SSHush-0.6.0`.
- Your existing mac-ssh-mesh setup stays in place until parity is proven. See `docs/Retire-mac-ssh-mesh.md`.

`<this>` below means `host-a`, `host-b` or `host-c`. Lowercase is fine.

---

## 1. Tools (each Mac: Host-A, Host-B, Host-C)

```zsh
brew install python@3.13 pipx rsync gh
pipx ensurepath
# rsync must be Homebrew's (>= 3.2) for non-interactive SSH sessions too:
grep -q 'sshush: brew path' ~/.zshenv 2>/dev/null || print -r -- 'eval "$(/opt/homebrew/bin/brew shellenv)"  # sshush: brew path' >> ~/.zshenv
exec zsh
```

Check:
```zsh
rsync --version | head -1     # expect: rsync  version 3.2.x or newer
zsh -c 'command -v rsync'      # expect: /opt/homebrew/bin/rsync
gh --version | head -1
```

## 2. Install SSHush 0.6.0 (each Mac)

The wheel is on Host-R in a shared folder, which any account can read.

```zsh
mkdir -p ~/Downloads/SSHush-0.6.0
scp host-r:/path/to/sshush-0.6.0-py3-none-any.whl ~/Downloads/SSHush-0.6.0/
pipx install --force ~/Downloads/SSHush-0.6.0/sshush-0.6.0-py3-none-any.whl
```

Check:
```zsh
sshush --version                        # expect: 0.6.0
head -1 "$(command -v sshush)"          # the venv's python: must be python3.11, 3.12 or 3.13
sshush capabilities | head -5
```

Notes:
- **Use the `host-r` alias, not `192.0.2.92`.** The `host-r` alias in your `~/.ssh/config` carries your user and key for Host-R. Plain `scp 192.0.2.92:...` gets `Permission denied (publickey)` because that alias does not apply to the bare address. (After step 6, SSHush's own mesh alias for Host-R exists too, but it is for SSHush's mesh keys, so keep using your own alias here.)
- **pipx and the interpreter.** `pipx install --force` ignores `--python` (pipx 1.18 prints "pipx ignores --python when you pass --force"), so it is left out. With `--force`, pipx picks an interpreter that satisfies SSHush's `requires-python` (3.11 to 3.13); with Homebrew's default 3.15 that is python3.13. If the check above shows anything else, run once: `pipx reinstall --python python3.13 sshush` (it reinstalls the same wheel with that interpreter). Verified on Host-R with pipx 1.18.11.
- Your existing inventory, keys and state carry over unchanged.

## 3. Seed the mesh and approve the subnets (each Mac)

macOS reports the Thunderbolt Bridge as **bridge0 169.254.0.0/16**, not /24. On Host-A (en2) and Host-C (en3), a second adapter also holds 169.254.0.0/16. Because of that, approving bridge0 169.254.0.0/16 alone gets `route_conflict` there. Since 0.6.0rc3 you also approve a **route-pinned** range: **bridge0 198.51.100.0/24**. SSHush then allows a Thunderbolt address only when macOS's own `route -n get <ip>` sends it through bridge0, and it keeps denying the address when the route goes anywhere else.

`policy discover` now prints a 0-based index next to every prefix. You can approve by `--index N`, or by name with `--interface NAME --cidr CIDR`. Re-running an approval you already gave changes nothing.

### 3a. All three Macs

The fleet (members, roles, LAN and Thunderbolt addresses, SSH user) lives in a file you edit: `fleet.json` in SSHush's state directory. A state seeded by 0.6.0rc1 to rc5 keeps working without one: SSHush reads the fleet from that state and writes nothing. To start a new fleet, write the example, edit it, then install it (preview, typed approval, undo):
```zsh
sshush mesh fleet --example > ~/Downloads/fleet.json      # edit names, addresses, user
sshush mesh fleet --install ~/Downloads/fleet.json          # preview, then the typed approval line
sshush mesh fleet                                           # shows the fleet and where it came from
```
On a Mac that was seeded before 0.6.0, `sshush mesh fleet --save-state` writes the fleet it reads from state into `fleet.json` (optional, with approval and undo).

Set `ME` for the Mac you are on, then paste the rest unchanged:
```zsh
ME=host-a        # on Host-B: ME=host-b    on Host-C: ME=host-c
sshush mesh show | head -1 | grep -q "$ME" || sshush mesh seed --this $ME     # preview, then APPROVE SEED <id>
sshush policy discover
```
Wi-Fi (already ALLOWED on all three Macs; this only repeats it). Use the interface that `policy discover` lists for 192.0.2.0/24, usually `en0`:
```zsh
sshush policy enable --interface en0 --cidr 192.0.2.0/24 --confirm "APPROVE en0 192.0.2.0/24"
```
Thunderbolt Bridge. First confirm that macOS itself routes the Thunderbolt addresses through bridge0:
```zsh
for ip in 198.51.100.2 198.51.100.3 198.51.100.4; do print -r -- "$ip -> $(route -n get $ip 2>/dev/null | awk '/interface:/{print $2}')"; done
```
Expect `bridge0` for the two other Macs. Your own address shows `lo0`, which is fine. Then approve both entries. The /16 one may already be in place; re-running it does nothing.
```zsh
sshush policy enable --interface bridge0 --cidr 169.254.0.0/16 --confirm "APPROVE bridge0 169.254.0.0/16"
sshush policy enable --interface bridge0 --cidr 198.51.100.0/24 --confirm "APPROVE PINNED bridge0 198.51.100.0/24"
sshush policy show
```

### 3b. Check, per Mac

Host-A:
```zsh
sshush policy check 198.51.100.2 198.51.100.3 192.0.2.105 192.0.2.45 192.0.2.92 100.64.0.1 8.8.8.8
```
Host-B:
```zsh
sshush policy check 198.51.100.3 198.51.100.4 192.0.2.28 192.0.2.45 192.0.2.92 100.64.0.1 8.8.8.8
```
Host-C:
```zsh
sshush policy check 198.51.100.2 198.51.100.4 192.0.2.28 192.0.2.105 192.0.2.92 100.64.0.1 8.8.8.8
```
Expected:
- The two other Macs' 198.51.100.x addresses show **ALLOWED (route-pinned prefix; the OS routes this address via bridge0)**.
- The 192.0.2.x addresses show **ALLOWED**.
- 100.64.0.1 (Tailscale is deferred) and 8.8.8.8 show **DENIED**.
- If you check this Mac's own Thunderbolt address, it shows DENIED ("this machine's own address"). That is correct.

Then run `sshush mesh show`.

### 3c. Only if a check says `route_mismatch: the OS routes 198.51.100.x via enN`

This means macOS really does send that address out the other adapter, so SSHush is right to refuse it. Find which adapter it is:
```zsh
networksetup -listallhardwareports | grep -B1 -A1 -E 'Device: en(2|3)$'
```
It is not a bridge member: bridge members do not get their own address. It is most likely another Thunderbolt port, a USB/Thunderbolt Ethernet adapter, or a dock or display port configured as a separate service, and it self-assigned a 169.254 address because nothing answers DHCP on it. Pick one fix:

1. **Recommended if you don't use that adapter's network: turn its IPv4 off.** This survives reboots and can be undone. Use the service name exactly as `networksetup -listallnetworkservices` shows it:
   ```zsh
   networksetup -listallnetworkservices
   sudo networksetup -setv4off "<service name for en2 or en3>"
   # undo: sudo networksetup -setdhcp "<service name>"
   ```
   Alternatively, add that port to the Thunderbolt Bridge: System Settings > Network > ... > Manage Virtual Interfaces > Thunderbolt Bridge.
2. **Static host routes to bridge0.** These are lost on reboot or when bridge0 goes down, so re-run them after each boot:
   ```zsh
   for ip in 198.51.100.2 198.51.100.3 198.51.100.4; do route -n get $ip 2>/dev/null | grep -q 'interface: lo0' || sudo route -n add -host $ip -interface bridge0; done
   # remove: for ip in 198.51.100.2 198.51.100.3 198.51.100.4; do sudo route -n delete -host $ip; done
   ```

After either fix, re-run the route loop in 3a and the check in 3b.

Manual non-link-local addresses on bridge0 (for example 10.77.1.x/24) would also remove the ambiguity. They would change the Thunderbolt addresses the mesh is seeded with, though, so they are not used here.

## 4. Mesh keys (each Mac)

All three keys are passphrase-free. mesh-sync and mesh-tasks are restricted on the remote side; mesh-admin is not, so anyone who can read its file (mode 600, in SSHush's state directory) can use it. You accepted that.

**Host-A and Host-C** (no keys yet):
```zsh
sshush mesh keys --admin-no-passphrase      # preview; type APPROVE NEW KEYS mesh-admin,mesh-sync,mesh-tasks
sshush mesh show | grep has_passphrase      # expect three lines, each has_passphrase=0
```

Without `--admin-no-passphrase`, `mesh keys` asks for a mesh-admin passphrase before it creates anything. If you press Enter on an empty passphrase, it explains, then asks you to type `NO PASSPHRASE` (or press Enter to type a passphrase again). If you give up, it still creates mesh-sync and mesh-tasks; run it again later to add mesh-admin.

**Host-B** (mesh-admin already exists with a passphrase; replace it):
```zsh
sshush mesh rekey --purpose mesh-admin --no-passphrase    # preview; type APPROVE REKEY mesh-admin
sshush mesh show | grep has_passphrase                    # expect mesh-admin ... has_passphrase=0
sshush mesh rekey --list                                  # note the rk_... id (undo: sshush mesh rekey --undo rk_...)
```
The old key is retired, not deleted; its file stays in the state directory. If the preview shows a WARNING that an authorized_keys block holding the old key was installed on a Mac, re-run `sshush mesh authkeys install --to <mac>` for that Mac after step 7. Rekey works for mesh-sync and mesh-tasks too; they are always passphrase-free. The Mesh screen (Mesh menu) has the same actions: Rekey a mesh key, Undo a rekey.

Check on each Mac: `sshush keys list` shows the purposes `mesh-admin`, `mesh-sync` and `mesh-tasks` (on Host-B also the retired old mesh-admin). Their files are in `~/.local/share/sshush/keys/`, mode 600. Nothing new appears in `~/.ssh`:
```zsh
ls -l ~/.ssh | wc -l    # same count as before
```

## 5. Exchange host keys and pin them (each Mac)

On **each** of the three Macs:
```zsh
sshush mesh hostkey     # prints one line: HOSTKEY <this> ssh-ed25519 AAAA...
```

On **Host-R**, in its own Terminal (it has no SSHush mesh role and does not run SSHush):
```zsh
print -r -- "HOSTKEY host-r $(awk '{print $1, $2}' /etc/ssh/ssh_host_ed25519_key.pub)"
```

Collect the four lines. On each of the three Macs, paste them all into this heredoc. Pasting this Mac's own line too is fine; it is ignored.
```zsh
cat > ~/.local/share/sshush/hostkeys.txt <<'HK'
HOSTKEY host-a ssh-ed25519 AAAA...
HOSTKEY host-b ssh-ed25519 AAAA...
HOSTKEY host-c ssh-ed25519 AAAA...
HOSTKEY host-r ssh-ed25519 AAAA...
HK
sshush mesh pin --hostkeys ~/.local/share/sshush/hostkeys.txt     # preview, then APPROVE PIN <id>
```

Check: `sshush mesh show` lists each remote member's LAN and Thunderbolt endpoint as `hostkey_pinned`. If a key a Mac presents ever differs from its pin, SSHush refuses the connection. To re-pin, edit the file and run `mesh pin` again; you get a new preview.

## 6. Client fragment and the one Include line (each Mac)

```zsh
sshush mesh config      # preview, then APPROVE CHANGE <id>; writes ~/.local/share/sshush/ssh_config.d/sshush.conf
```

Now add the Include line by hand: see **Only you can do these**, item 1.

Check:
```zsh
ssh -G host-b | grep -E '^(hostname|identityfile|userknownhostsfile|stricthostkeychecking)'
# expect hostname 192.0.2.105, an identityfile under ~/.local/share/sshush/keys, stricthostkeychecking true
ssh -G host-b-tb | grep '^hostname'    # expect 198.51.100.2
```
(Run the check for the other Macs too: `host-a`, `host-c`, `host-r`.)

## 7. Install this Mac's authorized_keys block on the others (each full Mac)

Your current mac-ssh-mesh key still works, so SSHush uses it once, read-only, to log in and write its own block:
```zsh
for dst in host-a host-b host-c host-r; do
  [[ $dst == <this> ]] && continue
  sshush mesh authkeys install --to $dst --bootstrap-key ~/.ssh/User-$(scutil --get ComputerName)-id_ed25519
done
```
Each run shows the exact lines, then asks for `APPROVE KEYS <dst> <id>`. If the key file has a different name, pass the right path (it is your `mac-ssh-mesh` key). On the remote Mac, the block sits between `# >>> sshush:<this> >>>` and `# <<< sshush:<this> <<<`. The mesh-sync and mesh-tasks keys carry `restrict`, which means no pty and no forwarding.

Check (after the first Mac has done this, from that Mac):
```zsh
ssh host-b 'grep -c "sshush:" ~/.ssh/authorized_keys; ls ~/.ssh/authorized_keys.sshush-bak.* | tail -1'
```

Undo for a single Mac: `sshush mesh authkeys remove --to <dst>`. This removes only this Mac's block, and SSHush saves another backup first.

## 8. Connection matrix (each full Mac, after all three did step 7)

```zsh
sshush mesh matrix --plan     # all 15 directed checks (3 full Macs x LAN/TB + Host-R)
sshush mesh matrix            # runs this Mac's rows; APPROVE MATRIX <id>; mesh-admin passphrase asked once
sshush jobs list | head -20
```
Check: every row from this Mac shows `succeeded`. Rows that are `skipped ... host key not pinned` mean step 5 missed that Mac.

Second Brain stays untouched. To confirm it still works, run its own read-only probe exactly as you normally do (for example `sb-sync --status`). SSHush never runs or edits it.

## 9. Shell environment (restore-path 1.3.0), each Mac

```zsh
sshush shellenv check
sshush shellenv dry-run
sshush shellenv apply          # snapshot + APPROVE SHELLENV <this>; undo with: sshush undo apply <chg_id>
exec zsh
sshush shellenv check          # expect: nothing left to restore
```
To read the state of another Mac without changing it: `sshush shellenv check --on host-b`.

## 10. Sync assignments (on the Mac that owns the folder)

Example: Host-A's `~/Projects` copied to Host-B and Host-C (Thunderbolt first, LAN as the fallback). Deletions are off unless you add `--delete`.
```zsh
sshush sync assign --id projects --source host-a --to host-b,host-c --local ~/Projects --exclude node_modules/ --exclude .venv/
sshush sync list
sshush sync run projects --to host-b      # preview lists every file; APPROVE ...; overwritten files are kept in <dest>/.sshush-versions/run-<id>/
sshush sync runs
```
Undo a run: `sshush sync revert <run_id>` (`APPROVE REVERT <run_id>`). This restores the overwritten files from `.sshush-versions` and removes the files that run created.

Host-R can be a member (`--to host-r`). It can never be a source. SSHush refuses Second Brain paths, `~/.ssh`, keychains, `~/Desktop` and secret files.

Check: `sshush sync runs` shows `succeeded`, and `ssh host-b 'ls ~/Projects | head'` lists the files.

## 11. LaunchAgent tasks (each Mac, optional)

```zsh
sshush tasks add projects-hourly --kind sync --assignment projects --to host-b --every 60   # APPROVE TASK projects-hourly
sshush tasks add brew-daily --kind brew-diff --at 09:00
sshush tasks list
launchctl print gui/$(id -u)/com.sshush.task.projects-hourly | head -5
```
Tasks never run at load. A task refuses to run if its assignment has changed since you approved it. Every run is listed in `sshush jobs list`. Remove a task with `sshush tasks uninstall <id>` (`APPROVE REMOVE TASK <id>`). That deletes the plist and the launchd job and leaves nothing behind.

## 12. App config sync (Ghostty, zsh, git, editor, Herdr)

The Herdr path (`~/.config/herdr/config.toml`) is **unconfirmed**. Check where Herdr keeps its config on your Mac before you apply the `herdr` category.


On the Mac whose setup you want to copy (for example Host-A):
```zsh
sshush config export             # whitelisted files only; refuses anything that looks like a credential
```
On a Mac that should receive it (for example Host-B):
```zsh
sshush config pull --from host-a
sshush config diff --from host-a
sshush config apply --from host-a --only ghostty,git     # backups + APPROVE CHANGE <id>; undo: sshush undo apply <chg_id>
```
Check: `sshush config diff --from host-a` shows no differences for the categories you applied. The Brewfile in the export is for reference only; SSHush does not run `brew bundle`.

## 13. GitHub SSH keys for terminal git (each Mac)

```zsh
sshush github create                  # key gh-main in the state dir (passphrase asked twice); APPROVE NEW KEYS gh-main
gh auth login                         # if gh is not signed in yet
gh auth refresh -h github.com -s admin:public_key
sshush github register                # APPROVE GITHUB ADD <fingerprint>
sshush mesh config                    # refresh the fragment so Host github.com uses this key + pinned GitHub host keys
sshush github test                    # expect: Hi davidprush! You've successfully authenticated
```
Day-to-day: `sshush github list`. Rotate: `sshush github rotate`, then `sshush github register`, `sshush mesh config`, `sshush github test`, and finally `sshush github revoke --fingerprint <old>` (`APPROVE GITHUB DELETE <fp>`).

Check: `ssh -G github.com | grep identityfile` shows `~/.local/share/sshush/keys/...`, and `git ls-remote git@github.com:davidprush/<repo>.git` works.

## 14. Host-R

Host-R is Ethernet only (192.0.2.92) and receive-only; Tailscale is deferred. Steps 5 (its HOSTKEY line; see **Only you can do these**, item 2) and 7 (the other Macs install their blocks on it) are all it needs. It never connects out, and it is never a sync source.

If Host-R is a sync member, it needs Homebrew rsync: see **Only you can do these**, item 4.

## 15. When parity holds

Follow `docs/Retire-mac-ssh-mesh.md`. It is hand-run, removes nothing automatically, and you can reverse every step.


## Appendix: Doing this in the TUI

Start it with `sshush tui`. Every step above that runs an `sshush` command can also be done in the TUI, with the same preview, the same typed approval line and the same undo. Pick an action, fill its fields, press **Preview**, type the line shown after "Type exactly:", press **Approve** (read-only actions say **Run**). **Back** or **Esc** always returns; a failed step keeps what you typed, except passphrases, which are cleared. The full command-by-command table is `docs/TUI-Parity.md`.

| Step | In the TUI |
| --- | --- |
| 1. Tools | Not in the TUI: Homebrew installs happen before SSHush exists. |
| 2. Install | Not in the TUI: you install the TUI itself here. |
| 3. Seed and subnets | Mesh (m) > Show the fleet, Install a fleet file, Save this state's fleet to fleet.json, Seed the fleet. Network > Discover and policy (p): Discover (numbered prefixes), Approve a prefix (No. for an exact prefix, or Interface + CIDR; a narrower range such as bridge0 198.51.100.0/24 asks for `APPROVE PINNED bridge0 198.51.100.0/24`), Check addresses (ALLOWED/DENIED with the reason), Revoke a prefix (undo). The older Network > Discover interfaces also accepts a typed `APPROVE PINNED <iface> <cidr>` line. |
| 4. Mesh keys | Mesh (m) > Create mesh keys (set No passphrase to yes for a passphrase-free mesh-admin), Rekey a mesh key, Undo a rekey, List rekeys. Show members, pins, keys shows has_passphrase. |
| 5. Host keys | Mesh (m) > Show and copy this Mac's HOSTKEY line (Run copies it), then Pin host keys from pasted lines (paste all four lines into the box), or Pin host keys from a file. |
| 6. Client fragment | Mesh (m) > Write the client fragment. The preview and the result show the exact Include line and whether `~/.ssh/config` has it yet; you add it by hand. |
| 7. authorized_keys | Mesh (m) > Install authorized_keys block / Remove authorized_keys block (To Mac, Via lan or tb, Bootstrap key for the first install). |
| 8. Matrix | Mesh (m) > Run the matrix from this Mac; Show the full matrix plan. |
| 9. Shell environment | App config (c) > Shell environment check / dry run / apply (this Mac). Undo: Changes and undo (u). |
| 10. Sync | Sync assignments (s) > Add or change, Remove, List assignments, Run an assignment, List runs, Revert a run. |
| 11. Tasks | Tasks (l) > Add a task, List tasks, Run a task now, Remove a task. |
| 12. App config | App config (c) > Export, Pull a snapshot, Diff, Apply a snapshot. Undo: Changes and undo (u). |
| 13. GitHub | GitHub keys (g) > Create, Register, Test, Rotate, Revoke, List. |
| Undo | Changes and undo (u) > List all changes, Undo a change. |
| Only you can do these | Not in the TUI by design: editing `~/.ssh/config`, the Host-R HOSTKEY line, `gh auth refresh`, `brew install rsync`. SSHush never writes `~/.ssh` and never runs those for you. |
