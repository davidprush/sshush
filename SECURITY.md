# Security policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.6.x | yes |
| < 0.6 | no |

## Reporting a vulnerability

Please report privately: use GitHub's **Report a vulnerability** (Security > Advisories) on this repository. Do not open a public issue for a security problem.

Include the version (`sshush --version`), macOS version, what you did, and what happened. Never include private keys, passphrases, tokens or real host addresses; redact them.

You should get an answer within a week. Fixes are released as a patch version and noted in `CHANGELOG.md`.

## What counts

Anything that breaks the model in [THREAT_MODEL.md](THREAT_MODEL.md), for example:

- SSHush writing to local `~/.ssh`, or touching `authorized_keys` lines outside its marked block;
- a mutation without a preview and typed approval, or one that cannot be undone;
- a passphrase or private key reaching arguments, environment, logs, databases, settings or screenshots;
- connecting with an unpinned or changed host key;
- reaching an address outside an approved, directly routed prefix;
- opening the app contacting a host or starting automation.
