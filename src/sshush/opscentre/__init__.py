"""1.1.0 (Ops Centre S4): SSHush's side of the Ops Centre contracts.

* ``contracts``: the packaged ``ops-app.toml`` (``ops-app/2``) and ``ops-role.toml`` (``ops-role/1``).
* ``health``: ``sshush health --json`` (``ops-health/1``), local state only, counts and states only.
* ``keysmeta``: ``sshush keys --json`` (``sshush-keys/1``), key metadata only, never key material.

Ops Centre is optional. SSHush works the same with no collector, agent or shared settings present, never calls an
Ops service, and opens no listening socket. Importing this package starts nothing.
"""

from __future__ import annotations
