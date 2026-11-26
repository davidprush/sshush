"""SSHush 0.6 mesh features: one tool for keys, mesh config, shell env, sync,
scheduled tasks, app config and GitHub keys.

Every mutation here follows the same contract: a preview that shows exactly
what changes, a typed approval bound to a digest of that preview, and an undo.
Nothing in this package writes the user's local ~/.ssh. The one documented
exception (S-1) is a marked SSHush block in a *remote* authorized_keys file,
which is backed up on the remote side before it is changed.
"""
