# Contributing to SSHush

Thanks for helping. SSHush handles SSH keys and remote `authorized_keys`, so changes are held to its security rules first and convenience second.

## Set up

```zsh
brew install python@3.13
python3.13 -m venv .venv
.venv/bin/python -m pip install -c constraints.txt -e ".[dev]"
```

## Before you open a pull request

```zsh
.venv/bin/python -m ruff check src tests tools
.venv/bin/python -m mypy src/sshush
.venv/bin/python -m pytest -q
```

All three must pass. CI runs the same commands on Python 3.11, 3.12 and 3.13.

## Rules a change must keep

- **Preview, typed approval, undo.** Every mutation shows an exact preview, needs a typed one-shot approval line, and has an undo. Read-only actions need none.
- **`~/.ssh` is never written.** The one exception is the marked `sshush:<mac>` block in a *remote* `authorized_keys`, backed up first.
- **No secrets in arguments, environment variables, logs, databases, screenshots or settings.** Private keys live in the state directory, mode 0600.
- **Pinned host keys and approved, route-checked prefixes** are never relaxed to make a test pass.
- **Opening the app contacts no host and starts no automation.**
- **State formats stay backward compatible.** Existing inventories, keys and change sets must keep loading; add a test when you touch them.
- **TUI parity.** A new CLI command needs a TUI action registered in `PARITY` (`src/sshush/ui/tools06.py`) and a row in `docs/TUI-Parity.md`; `tests/test_060_rc5_parity.py` enforces it.

## Tests and examples use placeholders

Use `host-a`, `host-b`, `host-c`, `mac-a.local`, `/Users/you`, and the documentation ranges `192.0.2.0/24`, `198.51.100.0/24` (and `169.254.77.x` for Thunderbolt link-local). Never commit real host names, addresses, user names, keys or tokens. Tests get a placeholder fleet from `tests/conftest.py`.

## Commits

Small, focused commits with a clear message. Add a line to `CHANGELOG.md` under an "Unreleased" heading for anything user-visible.
