# SSHush

Keyboard-first terminal app (a Textual TUI plus a matching command line) for a small SSH mesh of Macs that you own. It keeps your machine inventory, approved network prefixes, purpose-specific SSH keys, pinned host keys and directed connectivity checks in one place. It can also set up the mesh itself: mesh keys, host-key exchange, the SSH client fragment, authorized_keys blocks on the other Macs, sync assignments, LaunchAgent tasks, app config sync and GitHub SSH keys.

Every change shows a preview, asks you to type an approval line, and can be undone. SSHush never writes your `~/.ssh` (one documented exception: a marked block in the *remote* `authorized_keys`, backed up first). Opening it never contacts a host.

![SSHush in the HUDdy theme, Topology tab (the look is unchanged since 1.0.3)](docs/screenshots/sshush-huddy-topology.png)

Version **1.1.11**. MIT licensed. Release notes: [CHANGELOG.md](CHANGELOG.md).

## Features

| Area | What you get |
| --- | --- |
| Inventory | Devices with a user and one or more `host port family interface` endpoints. Exactly one device is `local` (this machine). |
| Network policy | A numbered list of this Mac's interface prefixes. You approve a prefix by typing `APPROVE <iface> <cidr>`; a narrower **route-pinned** range (for example `bridge0 169.254.77.0/24`) needs `APPROVE PINNED <iface> <cidr>`. `policy check` says ALLOWED or DENIED with the reason. No packets are sent. |
| Keys | ed25519 keys per purpose, protected (passphrase typed twice) or explicitly passphrase-free, mode 0600 in the state directory. |
| Host keys | Fingerprint committed out of band, then the key is pinned only when it matches. Mesh Macs exchange `HOSTKEY` lines and pin them. |
| Fleet file | Your Macs, their roles (full, receive-only, inventory-only) and LAN / Thunderbolt addresses live in `<state>/fleet.json`, which you edit. An example with placeholder addresses ships with the package. |
| Mesh | `mesh-admin`, `mesh-sync` and `mesh-tasks` keys, rekey with undo, a client fragment in the state directory (you add one `Include` line), a marked authorized_keys block per source Mac on the others, and the directed-check matrix. |
| Shell environment | Bundled restore-path 1.3.0 (`shellenv check / dry-run / apply`) with a snapshot and undo. |
| Sync | rsync assignments, Thunderbolt first, every overwritten file kept in `.sshush-versions/run-<id>/`, one-step revert. |
| Tasks | LaunchAgents built from a whitelist of actions, never RunAtLoad, refused if what you approved has changed. |
| App config | Ghostty, zsh, git, editor and Herdr config export / pull / diff / apply with backups and undo; anything that looks like a credential is refused. |
| GitHub | SSH keys for git over SSH, registered with `gh`, GitHub host keys pinned. |
| Undo | Every file change can be undone byte for byte (`sshush undo`). |
| Ops Centre (optional) | 1.1.0: `sshush health --json` (`ops-health/1`), `sshush keys --json` (key metadata only), a packaged `ops-app.toml` / `ops-role.toml`, and three restricted Ops keys (`sshush mesh ops-keys`). 1.1.1: `keys retire` / `keys copy-public` (preview + typed phrase; the key file is never deleted; the public line is copied, never printed), `mesh ops-act` (switch the ops-act forced command between act-gate and act; persisted so a later `authkeys install` does not revert it), and `n_keys` on `keys --json`. SSHush works exactly the same with no Ops Centre component installed. |
| UI | Menu bar (F10, alt+letter, mouse), 23 themes plus the opt-in HUDdy Slate (HUDdy default, GitHub Dark second; full 24-bit colour over ssh), a screen for every CLI command. |

## How it works

SSHush is a Python package with a Textual terminal UI (`sshush tui`) and a matching command line. Every action that changes something follows the same path in both: a preview of the exact change, a one-shot typed approval line, and an undo. Opening the app never contacts a host and starts no stored automation.

**State lives outside your `~/.ssh`.** Inventory, network policy, the fleet file, mesh metadata, purpose-specific keys (mode 0600), a private `known_hosts`, the SSH client fragment, change sets and backups all live in `~/.local/share/sshush` (or `--state` / `SSHUSH_STATE_DIR`). SSHush refuses to use `~/.ssh` as the state directory and never writes your local SSH config, identities or `authorized_keys`. You add one `Include` line to `~/.ssh/config` by hand, pointing at the fragment SSHush wrote.

**The mesh.** You describe the Macs you own in a fleet file: each machine's role (full, receive-only, or inventory-only) and its LAN / Thunderbolt endpoints. An example with placeholder host names and documentation addresses ships with the package. On each Mac you seed inventory from that file, approve that Mac's interface prefixes, and create purpose-specific keys (`mesh-admin`, `mesh-sync`, `mesh-tasks`). Macs exchange `HOSTKEY` lines; a host key is pinned only when the fingerprint you committed matches. `sshush mesh config` writes the client fragment. `sshush mesh authkeys install --to NAME` adds a marked block to the *other* Mac's `authorized_keys` (the existing file is backed up first). `sshush mesh matrix` then runs directed connectivity checks. Optional Ops Centre keys (`ops-read`, `ops-act`, `ops-models`) can be created and installed into the same marked block with restricted forced commands; SSHush works the same when no Ops Centre component is present.

**Network policy.** An address is used only if it sits inside a prefix you approved and the OS routing table sends it directly through that interface. A narrower route-pinned range (for example a Thunderbolt link-local prefix in the fleet example) has a stricter check. Gateway, VPN and default routes are denied.

## Requirements

- macOS (the mesh, LaunchAgent and route features are macOS-specific; the core app and tests also run on Linux).
- Python **3.11, 3.12 or 3.13** (`requires-python = ">=3.11,<3.14"`). The recommended interpreter is Homebrew's `python@3.13`.
- [Homebrew](https://brew.sh), `pipx`, and Homebrew `rsync` for sync assignments (macOS ships `openrsync`).
- OpenSSH (`ssh`, `ssh-keygen`), which macOS includes.
- `gh` (GitHub CLI) only for registering GitHub keys.
- [Ghostty](https://ghostty.org) is recommended for truecolor and the HUDdy theme.

```zsh
brew install python@3.13 pipx rsync gh
pipx ensurepath          # then open a new terminal
```

## Install

From the release zip's `dist/` folder. SSHush 1.1.11 depends on `ops-core` 0.1.1 and `huddy-theme` 0.2.0, which ship as
wheels next to it; they are installed from those files, never from PyPI (Textual, Rich and jsonschema come from PyPI as
before):

```zsh
cd sshush-1.1.11/dist
pipx install --python python3.13 --preinstall "ops-core @ file://$PWD/ops_core-0.1.1-py3-none-any.whl" \
  --preinstall "huddy-theme @ file://$PWD/huddy_theme-0.2.0-py3-none-any.whl" ./sshush-1.1.11-py3-none-any.whl
# or, in a plain venv:
python3.13 -m pip install ./ops_core-0.1.1-py3-none-any.whl ./huddy_theme-0.2.0-py3-none-any.whl ./sshush-1.1.11-py3-none-any.whl
```

From a source checkout:

```zsh
pipx install --python python3.13 .
```

A helper script with the same pipx install lives in [`scripts/install.sh`](scripts/install.sh).

On Linux, the core app and the test suite install the same way from a source checkout or from the wheel (`pipx` or a venv, Python 3.11-3.13). Mesh setup, LaunchAgent tasks and the route-pinned policy checks are macOS-specific and are not supported as a Linux mesh.

Check the install and the interpreter pipx chose:

```zsh
sshush --version                     # expect: 1.1.11
head -1 "$(command -v sshush)"       # the venv's python: must be python3.11, 3.12 or 3.13
sshush capabilities | head -5
```

Upgrading over an earlier install (1.0.x, 1.1.0, 1.1.1, 1.1.2, 1.1.3, 1.1.4, 1.1.5, 1.1.6, 1.1.7, 1.1.8, 1.1.9, 1.1.10, or 1.1.11, or reinstalling 1.1.11): remove the pipx app first, then install as above.
`pipx uninstall sshush` removes only the app's venv; your state directory (`~/.local/share/sshush` or
`$SSHUSH_STATE_DIR`) is separate and carries over unchanged.

```zsh
cd sshush-1.1.11/dist
pipx uninstall sshush
pipx install --python python3.13 --preinstall "ops-core @ file://$PWD/ops_core-0.1.1-py3-none-any.whl" \
  --preinstall "huddy-theme @ file://$PWD/huddy_theme-0.2.0-py3-none-any.whl" ./sshush-1.1.11-py3-none-any.whl
head -1 "$(command -v sshush)"       # check the interpreter again
```

Do not use `pipx install --force` over an existing 1.1.0-capable venv: pipx then re-resolves `huddy-theme` and
`ops-core` from PyPI, where they are not published, and the install fails.

## Quick start

```zsh
sshush tui                           # the TUI, default state directory
sshush --state ~/sshush-lab tui      # a separate state directory
```

A first mesh, on each Mac (the full walk-through is [docs/Runbook-0.6.0.md](docs/Runbook-0.6.0.md)):

```zsh
# 1. Describe your fleet (placeholders in the example: host-a, host-b, host-c, 192.0.2.x)
sshush mesh fleet --example > ~/Downloads/fleet.json
${EDITOR:-nano} ~/Downloads/fleet.json
sshush mesh fleet --install ~/Downloads/fleet.json      # preview, typed approval, undo

# 2. Seed this Mac's inventory and approve its subnets
sshush mesh seed --this host-a
sshush policy discover
sshush policy enable --interface en0 --cidr 192.0.2.0/24

# 3. Keys, host keys, client fragment
sshush mesh keys
sshush mesh hostkey                                     # copy this line to the other Macs
sshush mesh pin --hostkeys ~/Downloads/hostkeys.txt
sshush mesh config                                      # prints the one Include line you add by hand

# 4. authorized_keys block on the other Macs, then the matrix
sshush mesh authkeys install --to host-b
sshush mesh matrix
```

Each command that changes something prints a preview and the line to type, for example `APPROVE SEED <id>`. In a script, pass that line with `--confirm "..."`; with no terminal and no `--confirm` the command exits with code 3 and changes nothing.

## Usage and keybindings

### Layout and menus

The TUI has six tabs (Inventory, Topology, Enrollment, Keys, Jobs, Settings) and a menu bar. Open the menus with **F10** or **alt+letter**, move with the arrows, choose with Enter, close with Esc.

| Menu | Items |
| --- | --- |
| File | Refresh, Quit |
| Edit | New device, Edit device, Remove device |
| View | The six tabs, Topology 2D plan / text list, Next theme, Themes… |
| Network | Discover interfaces, Discover and policy… (p), Directed check |
| Mesh | Mesh… (m), Sync assignments… (s), Tasks (LaunchAgents)… (l), App config… (c), GitHub keys… (g), Changes and undo… (u) |
| Help | Help (?), Topology controls, About SSHush |

### Shortcuts

| Key | Action |
| --- | --- |
| `1`–`6` | Inventory, Topology, Enrollment, Keys, Jobs, Settings |
| `n` / `e` / `x` | New, edit, remove device |
| `m` `s` `l` `c` `g` `u` | Mesh, Sync, Tasks, App config, GitHub keys, Changes and undo |
| `p` | Discover and policy |
| `t` / `T` | Next theme / theme list |
| `b` | Toggle the sidebar |
| `r` | Refresh |
| `?` | Help |
| `F10`, alt+letter | Menus |
| `Esc` | Close the current dialog, menu or screen (Back) |
| `q` | Quit (only when no dialog is open) |

Inside a dialog, letters and digits are typed as text; they never switch tabs or quit. In the Topology 2D plan, arrows nudge, shift+arrows pan, `+`/`-` zoom, `[`/`]` cycle the selection and `0` resets the view.

### The tabs

- **Inventory.** `n` adds a device: name, user, origin (`local` or `remote`) and endpoint lines such as `192.0.2.20 22 ipv4 -` (`-` means any interface). A wrong entry keeps your text and states the fix. `x` removes after you type the device name.
- **Topology.** A 2D plan or a text list of measured directed links (only a measured VERIFIED link is solid). Choose source, target, endpoint and key, then **Preview directed check**, type the confirmation, **Approve and run**.
- **Enrollment.** Commit the host-key fingerprint you read on the other machine (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`), paste or scan the public key, **Preview pin**, retype the fingerprint. A mismatch is refused.
- **Keys.** Purpose and comment; **Generate protected key** (same passphrase twice) or the separate **Generate without a passphrase**.
- **Jobs.** Checks and pins with their status; **Cancel selected** stops a running job.
- **Settings.** Theme, color mode (`auto`, `truecolor`, `standard`, `none`); preferences persist (never passphrases or approvals).

### Preview → typed approval → undo

1. Pick an action and fill its fields.
2. Press **Preview**. The preview shows exactly what will change (files with diffs, remote commands, keys) and the line to type after "Type exactly:".
3. Type that line and press **Approve**. Read-only actions have a **Run** button instead and need no approval.
4. The result names the undo (a change id for **Changes and undo**, or the inverse action such as Unseed, Revoke a prefix, Undo a rekey, Remove authorized_keys block).

**Back** or **Esc** always returns to the main screen. A failed step keeps what you typed, except passphrase fields, which are always cleared. Approvals are one-shot: they are never saved or pre-filled.

## CLI reference

Every CLI command has a TUI action with the same preview, approval and undo; the full map is [docs/TUI-Parity.md](docs/TUI-Parity.md). `sshush <command> --help` shows the options.

| Command | What it does |
| --- | --- |
| `sshush tui` / `--version` / `capabilities` | Open the TUI, print the version, show what this Mac supports |
| `sshush devices list/add/remove` | Inventory |
| `sshush policy discover/enable/disable/check/show` | Approved prefixes (`enable --index N` or `--interface I --cidr C`; `disable` is the undo) |
| `sshush keys list/generate`, `check preview/run`, `jobs list/cancel` | Core keys, directed checks, job history |
| `sshush mesh fleet [--example \| --install FILE \| --save-state]` | Show, start from the example, install, or save the fleet file |
| `sshush mesh seed --this NAME` / `unseed` / `show` | Seed inventory from the fleet; undo; members, pins, keys and ALLOWED/DENIED |
| `sshush mesh keys [--admin-no-passphrase]` | Create mesh-admin, mesh-sync, mesh-tasks |
| `sshush mesh rekey --purpose P [--no-passphrase] \| --undo rk_… \| --list` | Replace a mesh key, with undo |
| `sshush mesh hostkey` / `pin --hostkeys FILE` | Exchange and pin host keys |
| `sshush mesh config` | Write the client fragment in the state directory |
| `sshush mesh authkeys install\|remove --to NAME [--via lan\|tb]` | The marked remote authorized_keys block |
| `sshush mesh matrix [--plan]` | Directed checks from this Mac, or the whole plan |
| `sshush shellenv check/dry-run/apply` | restore-path 1.3.0 |
| `sshush sync assign/unassign/list/run/runs/revert` | Sync assignments |
| `sshush tasks add/list/uninstall/run` | LaunchAgent tasks |
| `sshush config export/pull/diff/apply` | App config |
| `sshush github create/rotate/list/register/revoke/test` | GitHub SSH keys |
| `sshush undo list/apply` | Undo any 0.6 change |
| `sshush themes list [--all]` / `themes set <id>` | Themes (`--all` also lists the opt-in HUDdy Slate) |
| `sshush health [--json]` | 1.1.0: local health; with `--json` one `ops-health/1` object (counts and states only, no names, paths or secrets) |
| `sshush keys --json` | 1.1.0: metadata for every key SSHush made (`sshush-keys/1`): purpose, fingerprint, comment, created, passphrase yes/no, retired, installed on, age, pending rekey. Never key material. 1.1.1 also reports `n_keys` (row count, including retired) |
| `sshush keys retire` | 1.1.1: mark a key retired after `APPROVE RETIRE <fingerprint>` (the file is kept; undo un-retires it) |
| `sshush keys copy-public` | 1.1.1: copy the public key line to the clipboard after `APPROVE COPY PUBLIC <fingerprint>` (never printed) |
| `sshush mesh ops-keys` | 1.1.0: create the restricted `ops-read`, `ops-act` and `ops-models` keys (`APPROVE NEW KEYS ops-read,ops-act,ops-models`) |
| `sshush mesh ops-act` | 1.1.1: set the ops-act forced command to `act-gate` or `act` (`APPROVE OPS-ACT <mac> <plan16>`) |

### Ops Centre (optional, 1.1.0 through 1.1.11)

SSHush is a standalone app. Ops Centre is optional: with no collector, agent or shared settings present, every command
and the TUI behave as before, and SSHush never calls an Ops service or opens a listening port. What 1.1.0 adds for it:

- **`ops-app.toml` / `ops-role.toml`** (packaged in `sshush/data/`, schemas `ops-app/2` and `ops-role/1`, class
  `client`, hosts airhub, alphapro, airclient). They validate with `ops-core` 0.1.1.
- **`sshush health --json`** reads only local state and writes nothing. Its `host` is the fleet's `this` when that is an
  Ops host id, else the `ops_host` key in `settings.json` (for example `"ops_host": "airhub"`), else
  `SSHUSH_OPS_HOST`. With none of these it prints no JSON and exits 2; it never guesses a machine identity.
- **`sshush keys --json`** is metadata only (`keys list` and `keys generate` are unchanged).
- **Restricted Ops keys** (`sshush mesh ops-keys`, passphrase-free). `sshush mesh authkeys install --to <mac>` puts them
  in the same marked block with forced commands: `ops-read` → `restrict,command="<HOME>/.local/bin/ops-agent read-only"` (only `sample` and
  `health`), `ops-act` → `restrict,command="<HOME>/.local/bin/ops-agent act-gate"` (refuses everything in ops-agent 0.1.x), `ops-models` →
  `restrict,port-forwarding,permitopen="127.0.0.1:11434",permitopen="127.0.0.1:1234",command="/usr/bin/false"` (no
  commands; model tunnels to those two loopback ports only). `sshush mesh config` adds a stanza per Mac and key
  (`<mac>-ops-read` ...) with `IdentitiesOnly yes`, `IdentityAgent none`, `BatchMode yes`, `ForwardAgent no` and
  `ConnectTimeout 3`, so an Ops alias only ever offers its own key. Mesh keys and stanzas are unchanged.
- **1.1.2:** every Ops forced command uses the destination account's absolute
  `<HOME>/.local/bin/ops-agent <mode>` (`read-only`, `act`, `act-gate`). `mesh authkeys install` and
  `mesh ops-act` migrate 1.1.1 bare-name lines. An already-set no-op reports `noop: true`.
- **1.1.1:** `sshush keys retire` / `sshush keys copy-public` (preview and a typed phrase; key files are never deleted;
  the public line is copied, never printed). `sshush mesh ops-act` switches the ops-act forced command between
  `act-gate` and `act`; the choice is persisted so a later `authkeys install` does not revert it (see
  `paste-blocks/OPS-ACT-UPDATE.md`). `sshush keys --json` adds optional `n_keys`.

## Configuration

Everything SSHush keeps lives in `~/.local/share/sshush`, or in `--state DIR` / `SSHUSH_STATE_DIR`: inventory and job SQLite databases, `settings.json`, `policy.json`, `fleet.json`, `mesh.json`, `keys/`, its own `known_hosts`, the client fragment, change sets and backups. Private keys there are mode 0600. SSHush refuses `--state ~/.ssh`.

Preferences (theme, color mode) are stored in `settings.json`. Passphrases, approvals and private-key material are never written there.

The fleet example with placeholder hosts (`host-a`, `host-b`, `host-c`, documentation addresses in `192.0.2.0/24` and `169.254.77.0/24`) is in [`examples/fleet.example.json`](examples/fleet.example.json).

## Theming

HUDdy (soft contrast) is the default theme; GitHub Dark is second. There are 23 themes in all. Selected rows use dark text (`#080e19`) on the accent (`#5ee1ff`) in every dark theme.

### Colour over ssh (truecolor)

ssh forwards `TERM` but not `COLORTERM`. When `TERM` names a 24-bit terminal (`xterm-ghostty`, `xterm-kitty`, `*-truecolor`, `*-direct`) or `TERM_PROGRAM` is Ghostty, iTerm or WezTerm, SSHush sets `COLORTERM=truecolor` for itself before the TUI starts, so HUDdy's `#080e19` arrives exact. `NO_COLOR` always wins. For other terminals, forward it yourself: `SetEnv COLORTERM=truecolor` in your client `~/.ssh/config` host entry and `AcceptEnv COLORTERM` in the server's `sshd_config`. When colour still cannot be confirmed over ssh, the activity panel says so once.

**HUDdy Slate (opt-in, 1.1.3).** A quieter, cooler alternate from `huddy-theme` 0.2.0: panels `#090e18`, text
`#d9e4f1`, accent `#78c8dc`, no pure white. A focused tab and a selected row use `#090e18` text on the `#78c8dc` fill;
menus stay fully transparent and dialogs keep the see-through, dimmed backdrop. It is never the default and never part of
the theme list, picker or `t` cycle. Choose it with `sshush themes set slate` (or `sshush themes list --all` to see it),
or `"theme": "slate"` in `settings.json`; while it is in use it also shows in the Settings dropdown, the theme list and
the command palette. A saved theme is never overwritten. Switch back with `sshush themes set huddy`.
Over ssh, use Ghostty (truecolor); the 256- and 16-colour maps for Slate come from `huddy-theme` 0.2.0.

A matching Ghostty (and VS Code, Obsidian, btop) theme is published in [huddy-themes](https://github.com/davidprush/huddy-themes).

## Security model

The full model is [THREAT_MODEL.md](THREAT_MODEL.md); how to report a problem is [SECURITY.md](SECURITY.md).

- **Your `~/.ssh` is never written.** No change to `~/.ssh/config`, `~/.ssh/id_*`, `known_hosts` or your local `authorized_keys`. The client fragment lives in the state directory; `sshush mesh config` prints the single `Include` line, and **you** add it to `~/.ssh/config` by hand.
- **The one exception: a marked remote authorized_keys block.** `mesh authkeys install --to NAME` adds a block marked `sshush:<this mac>` to the *other* Mac's `~/.ssh/authorized_keys`, after copying the file to `authorized_keys.sshush-bak.<time>`. It needs a typed approval; `mesh authkeys remove` is the undo. Lines outside the block are never touched.
- **Pinned host keys.** Connections use `StrictHostKeyChecking yes` against SSHush's own `known_hosts`. A changed key is rejected, never silently replaced.
- **Approved and route-pinned prefixes.** An address is used only if it is inside a prefix you approved and the OS route table sends it directly through that interface. A route-pinned range (e.g. `bridge0 169.254.77.0/24`) is allowed only while `route -n get <ip>` says that interface. DNS answers are revalidated against routes; gateway, VPN and default routes are denied; unknown means denied.
- **Approvals and undo.** Every mutation shows a preview and needs a typed, one-shot approval line; every file change is backed up and undoable byte for byte. Keys are retired, never deleted.
- **No secrets in the wrong places.** Passphrases and private-key material never go into arguments, environment variables, logs, databases, screenshots or settings. A passphrase crosses a mode-0600 Unix socket to a one-shot askpass helper.
- **No startup side effects.** Opening the app contacts no host and starts no stored automation.

## Troubleshooting

- **`scp` of the wheel fails with `Permission denied (publickey)`.** Copy using the host's alias in your own `~/.ssh/config` (for example `scp host-a:/path/to/sshush-1.1.0-py3-none-any.whl ~/Downloads/`), not the bare address: the alias carries your user and key, the bare IP does not.
- **Wrong interpreter after a pipx install.** Check with `head -1 "$(command -v sshush)"`. If it is not python3.11–3.13, run `pipx uninstall sshush` and install again with `--python python3.13` as under Install (`pipx reinstall` and `pipx install --force` look for huddy-theme and ops-core on PyPI and fail; `--force` also ignores `--python`).
- **I want a passphrase-free mesh or GitHub key.** `sshush mesh keys --admin-no-passphrase`, `sshush mesh rekey --purpose mesh-admin --no-passphrase`, `sshush github create --no-passphrase`. Interactively, an empty mesh-admin passphrase asks you to type `NO PASSPHRASE`.
- **A mesh key has the wrong passphrase setting, or must be replaced.** `sshush mesh rekey --purpose mesh-admin` (preview, `APPROVE REKEY mesh-admin`); the old key is retired and kept. Then re-run `sshush mesh authkeys install --to <mac>` for each Mac the preview names. Undo: `sshush mesh rekey --undo rk_…`.
- **`route_mismatch: the OS routes 169.254.77.x via enN`** (or `route_conflict` on bridge0). When two interfaces hold 169.254.0.0/16, approve the pinned range too: `sshush policy enable --interface bridge0 --cidr 169.254.77.0/24` (typed `APPROVE PINNED bridge0 169.254.77.0/24`). If macOS itself routes the address via another adapter, fix the route (System Settings > Network, service order) and re-check with `route -n get 169.254.77.2` and `sshush policy check 169.254.77.2`.
- **"no fleet yet".** Run `sshush mesh fleet --example > ~/Downloads/fleet.json`, edit it, then `sshush mesh fleet --install ~/Downloads/fleet.json`.
- **Herdr config.** The Herdr config path SSHush uses is not confirmed; check the diff before applying it.
- **Alt-letter menus do nothing in Ghostty.** Set `macos-option-as-alt = true`, or use F10.
- **`AF_UNIX path too long`.** Long state paths use `/tmp/sshush-<uid>/` for the socket; if that directory belongs to someone else or has loose permissions SSHush refuses it. Remove it and retry.

## Uninstall and undo

Undo individual changes first if you want them gone:

```zsh
sshush undo list
sshush undo apply <change-id>                    # restores the exact bytes
sshush mesh authkeys remove --to host-b          # per Mac where you installed a block
sshush tasks uninstall <task-id>                 # per LaunchAgent task
sshush mesh unseed
```

Then remove the `Include` line you added to `~/.ssh/config`, and uninstall:

```zsh
pipx uninstall sshush
```

This leaves your state directory. Back it up, then delete it yourself if you no longer need it:

```zsh
tar czf ~/Downloads/sshush-state-backup.tgz -C ~/.local/share sshush
rm -r ~/.local/share/sshush
```

## Project structure

```
src/sshush/          # application package (CLI, TUI, mesh, policy, themes)
tests/               # pytest suite (temporary homes, placeholder hosts)
docs/                # runbook, theme notes, TUI parity, screenshots
docs/screenshots/    # verified Ghostty captures
examples/            # fleet.example.json and an SSH config fragment
scripts/             # install helper
tools/               # screenshot and scan helpers
qa/                  # acceptance helpers
```

## Contributing

```zsh
python3.13 -m venv .venv
.venv/bin/python -m pip install -c constraints.txt -e ".[dev]"
.venv/bin/python -m ruff check src tests tools
.venv/bin/python -m mypy src/sshush
.venv/bin/python -m pytest -q
.venv/bin/python -m build
```

Tests use temporary homes and placeholder hosts (`host-a`, `192.0.2.x`), block accidental DNS, and some start an ephemeral localhost `sshd`. See [CONTRIBUTING.md](CONTRIBUTING.md). `tools/capture_shots.py` regenerates screenshots into `docs/screenshots/`.

## License

MIT License. Copyright (c) 2026 David P. Rush. Author: David P. Rush <davidprush@gmail.com>. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
