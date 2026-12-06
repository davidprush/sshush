# SSHush 1.1.11 · paste block (AirHub, AlphaPro, AirClient)

1.1.11 has **one** block for all three Macs. You paste the short **wrapper** below into zsh on the Mac. It copies the
universal block `block-sshush-1.1.11.zsh` from BotMachine with `/usr/bin/scp`, checks it against the sha256 pinned in
the wrapper, and runs it with `/bin/zsh -f` (no zsh startup files). If the copy fails or the sha256 differs, it stops
and nothing changes.

## Paste this (same on every Mac)

```zsh
( set -e -o pipefail
  cd ~
  stop() { print -r -- "STOP: $*"; exit 1; }
  print -r -- "step: fetch the SSHush 1.1.11 block, $(TZ=America/New_York /bin/date '+%Y-%m-%d %H:%M ET')"
  N=block-sshush-1.1.11.zsh
  WANT=5f69cef34a07344d617d56a0207286351c57dcccb3041b5d3cd6705c8203b9ca
  H=david@botmachine
  H=$H.local
  TMPB=${TMPDIR:-/tmp}; TMPB=${TMPB%/}
  if D=$(/usr/bin/mktemp -d "$TMPB/sshush-1.1.11-wrap.XXXXXX"); then :; else stop "could not make a staging folder (mktemp). Nothing changed."; fi
  trap '/bin/rm -rf "$D"' EXIT
  if /usr/bin/scp -q "$H:/Users/Shared/GrokProjects/ops-centre/releases/$N" "$D/$N"; then :; else stop "could not copy $N from BotMachine ($H). Nothing changed."; fi
  GOT=$(/usr/bin/shasum -a 256 "$D/$N" | /usr/bin/awk '{print $1}')
  if [[ $GOT == "$WANT" ]]; then :; else stop "$N does not match its sha256. Nothing changed."; fi
  /bin/zsh -f "$D/$N"
)
```

The wrapper stages the block in its own fresh folder from `/usr/bin/mktemp -d "$TMPB/sshush-1.1.11-wrap.XXXXXX"` (with
`TMPB=${TMPDIR:-/tmp}; TMPB=${TMPB%/}`) and removes that folder when it ends. It is also in the release zip as
`paste-blocks/wrapper-sshush-1.1.11.zsh` and next to the zip in `ops-centre/releases/`.

## What the block does, in order

The block and the wrapper are each wrapped in `( set -e -o pipefail` followed by `cd ~`, so they stop at the first
failed step and never leave your shell in a strange state. Neither contains a `!` (so zsh history expansion can never
bite) and both use only `${TMPDIR:-/tmp}` for temporary files.

1. **Pre-check (information only):** whether the Mac is docked (Thunderbolt Bridge `bridge0` active) and the current
   swap from `sysctl vm.swapusage`, printed as `swap: … (info only; this install or update does not stop on swap)`.
   The block makes no network call here: no loopback probe and no `curl`.
2. **Which Mac:** reads the Mac's LocalHostName. AirHub, AlphaPro and AirClient go ahead; any other Mac stops with
   `STOP: this block is for AirHub, AlphaPro or AirClient, and this Mac is '…'. Nothing changed.` (exit 2).
3. **Working folder:** `TMPB=${TMPDIR:-/tmp}; TMPB=${TMPB%/}`, then a fresh folder from
   `/usr/bin/mktemp -d "$TMPB/sshush-1.1.11-stage.XXXXXX"` (the block prints it as `working folder: …`). If `mktemp`
   fails the block stops with `STOP: could not make a staging folder (mktemp). Nothing was installed.` The folder is
   removed when the block ends (`trap … EXIT`), whether it succeeded or stopped. A trailing slash on `TMPDIR` does not
   produce `//`. Nothing is written anywhere else except the pipx install.
4. **Copy and check:** `/usr/bin/scp` of `sshush-s4-1.1.11.zip` and its `.sha256` from BotMachine
   (`botmachine.local`, folder `/Users/Shared/GrokProjects/ops-centre/releases`), `shasum -a 256 -c` of the zip, unzip,
   and a second check of the three first-party wheels inside it against the hashes pinned in the block:
   - `sshush-1.1.11-py3-none-any.whl` `395101fbbca9a1c950206042f5cf8751962ebbd9a35426556d57f5044021a597`
   - `ops_core-0.1.1-py3-none-any.whl` `1a21b2e516378fd34afa989372cded387f6199f325c18bd806f52ca302b82bb3`
   - `huddy_theme-0.2.0-py3-none-any.whl` `f100c91f34898ae66b10705e28df248bc0efa20e4bcc6ce5de8fb37d787c53f2`

   It then checks every wheel in `wheelhouse/` against `wheelhouse/WHEELHOUSE.sha256` (the full runtime closure:
   arm64 macOS / Python 3.13 wheels, sha256-pinned). On success it prints `offline: all N wheels in the zip`
   (N is the real count in that manifest). If any wheel is missing or mismatched, the block stops here and does
   not touch the existing install.

   If the zip (or its `.sha256`) cannot be copied, the block stops right there with a hint and installs nothing.
5. **Install, with rollback:** an existing `sshush` pipx venv (1.0.x through 1.1.7) is **moved aside** to
   `<PIPX_HOME>/sshush-before-1.1.11` rather than reinstalled over (pipx would then look for huddy-theme and ops-core on
   PyPI, where they do not exist). Then `pipx install --python python3.13 --pip-args "--no-index --find-links <wheelhouse>"
   --preinstall "ops-core @ file://…" --preinstall "huddy-theme @ file://…" <sshush wheel>` and
   `pipx runpip sshush install --no-index --find-links <wheelhouse> --no-deps --force-reinstall ops-core==0.1.1
   huddy-theme==0.2.0`, so the install never contacts the network, and `sshush --version` must say `1.1.11`.
   **If any of that fails**, the block prints `ROLLBACK: …`, removes the half-made install, puts the previous version
   back exactly as it was (`ROLLBACK: sshush 1.1.7 is back in place`) and stops. On success the moved-aside copy is
   deleted. If a run is cut off half way, the next run puts the previous version back first. Your state directory
   (`~/.local/share/sshush`, or `$SSHUSH_STATE_DIR`), inventory, keys, pins, approvals and fleet file are never
   touched, and nothing writes `~/.ssh`.
6. **Version lines:** `before: …`, `sshush 1.1.11`, `ops-core 0.1.1 · huddy-theme 0.2.0`, and
   `other Ops Centre packages: none (SSHush is standalone)`.
7. **Theme line:** what the TUI will show on first launch (`HUDdy (the default)`, `HUDdy (switched once from 1.0.0; …)`
   or `<theme> (your saved choice)`). Nothing is changed.

HUDdy Slate is an opt-in alternate theme and is never switched on by the block (`sshush themes set slate`, back with
`sshush themes set huddy`). Nothing contacts AirHub, AlphaPro or AirClient over the network, and the TUI makes no
network contact at startup.

Expected output ends with:

```
offline: all N wheels in the zip
before: 1.1.7
sshush 1.1.11
ops-core 0.1.1 · huddy-theme 0.2.0
other Ops Centre packages: none (SSHush is standalone)
theme after first launch: …
Open it with: sshush tui   (nothing contacts the network at startup)
Optional Ops Centre: sshush health --json · sshush keys --json · sshush mesh ops-keys (see PASTE-BLOCKS.md)
```

## Optional: Ops Centre (later, by hand)

Nothing here is needed to use SSHush. When Ops Centre is set up:

- `sshush health --json` needs to know which Ops host this Mac is. It uses the fleet file's `this` when that is
  `airhub`, `alphapro` or `airclient`; otherwise add `"ops_host": "airhub"` (or `alphapro` / `airclient`) to
  SSHush's `settings.json`, or set `SSHUSH_OPS_HOST`. Without one of these it exits 2 and prints no JSON.
- `sshush mesh ops-keys` creates the restricted `ops-read`, `ops-act` and `ops-models` keys after you type
  `APPROVE NEW KEYS ops-read,ops-act,ops-models`; `sshush mesh authkeys install --to <mac>` and `sshush mesh config`
  then install and use them as usual (preview, typed approval, undo).
- `sshush keys retire` / `sshush keys copy-public` (preview, then a typed phrase). `sshush mesh ops-act` switches the
  ops-act forced command between `act-gate` and `act`. See `OPS-ACT-UPDATE.md` to change a destination after install.

Colour over ssh: if you open SSHush on one Mac from Ghostty on another (`/usr/bin/ssh -t <your ssh alias> sshush tui`),
SSHush sets 24-bit colour itself when `TERM` is `xterm-ghostty`, so no `SetEnv`/`AcceptEnv` change is needed.

Verified on BotMachine with `test-blocks.zsh` against the release zip (stand-in `scp`, scratch pipx): hygiene, `cd ~`,
no loopback URL, `curl` or model-server probe in the block, the `mktemp` staging names, wrong Mac, missing zip, fresh
install on each Mac, upgrade from the real 1.1.10 wheel, rerun, rollback after a failed install, and the wrapper's
sha256 check.
