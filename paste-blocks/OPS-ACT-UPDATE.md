# Update the ops-act forced command (SSHush 1.1.2 and later)

David runs this on a real Mac later, after SSHush 1.1.2 or later is installed. It only rewrites the `ops-act` line inside
SSHush's marked block on the destination (every other line is kept byte for byte). The default stays
`restrict,command="<HOME>/.local/bin/ops-agent act-gate"`, where `<HOME>` is that destination account's home,
resolved there at preview/install time. This switches it to `restrict,command="<HOME>/.local/bin/ops-agent act"`
(or back).

1.1.1 wrote the bare name `ops-agent`. Forced commands run with `PATH=/usr/bin:/bin:/usr/sbin:/sbin`, so that
bare name is not found. `sshush mesh ops-act` and `sshush mesh authkeys install` rewrite those 1.1.1 lines to the
absolute form. If the persisted command is already the mode you asked for but the remote line is still the bare
name, that is a migration (preview and typed approval, not a no-op). Undo restores the previous line.

Preview first. Nothing is changed until you type the exact phrase the preview prints. Work in `${TMPDIR:-/tmp}`;
keep all working files under that folder. The preview shows fingerprints and option strings, never a
private key, never a key blob, and never a private address.

Replace `<mac>` with the destination's fleet name (the same name you use with `sshush mesh authkeys install --to`).

## Preview (changes nothing)

```zsh
sshush mesh ops-act --to <mac> --command act
```

You should see the key fingerprint (never the key blob), the current and new option strings (absolute
`~/.local/bin/ops-agent` path), a note that only the ops-act line inside the marked block changes, a warning if
`ops-agent` is not yet present at that path, and:

```
Type exactly: APPROVE OPS-ACT <mac> <16-character plan prefix>
Preview only. To apply: --confirm "APPROVE OPS-ACT <mac> <16-character plan prefix>"
```

JSON form (`sshush-ops-act/1`, no key text) includes `agent_present`. An already-set no-op is `status: done` with
`"noop": true` and no `change_id`.

```zsh
sshush mesh ops-act --to <mac> --command act --json
```

## Apply (typed approval)

Copy the phrase from the preview, quotes included:

```zsh
sshush mesh ops-act --to <mac> --command act --confirm "APPROVE OPS-ACT <mac> <16-character plan prefix>"
```

On success the command prints a `change_id` (`chg_…`). A later `sshush mesh authkeys install --to <mac>` regenerates
the same `act` command (it does not silently revert to `act-gate`) and keeps the absolute path.

## Undo

```zsh
sshush undo apply <change_id>
# preview, then:
sshush undo apply <change_id> --confirm "APPROVE UNDO <change_id>"
```

That restores the previous ops-act line (and the persisted per-destination command).

A migration of a 1.1.1 bare-name line (same command, remote still bare) is a recorded change too, so it has a
`change_id` and can be undone. Undo re-installs the persisted command in its absolute form; it never puts the
bare name back, because the bare name cannot run under the forced-command PATH.
Run the same command again afterwards: once the remote line is already in the exact absolute form it reports
`"noop": true` and writes nothing.

## Switch back to act-gate without undo

```zsh
sshush mesh ops-act --to <mac> --command act-gate
sshush mesh ops-act --to <mac> --command act-gate --confirm "APPROVE OPS-ACT <mac> <16-character plan prefix>"
```

`--command` accepts only the literals `act-gate` and `act`. Any other value is refused and changes nothing.
