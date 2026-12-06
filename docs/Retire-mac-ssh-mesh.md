# Retiring mac-ssh-mesh 1.0.3 (after SSHush 0.6 parity)

SSHush 0.6 does everything mac-ssh-mesh 1.0.3 did, plus pinned host keys, approved subnets, typed approvals and undo. The unit test `test_parity_with_mac_ssh_mesh_1_0_3` runs mac-ssh-mesh's own zsh functions against SSHush's output. It checks the roles, the receive-only rule, the authorized_keys block semantics and the host/address map.

SSHush never writes local `~/.ssh` (rule S-1), so retiring is **done by hand**, and only once all of these are true:

1. `sshush mesh matrix` succeeds on Host-A, Host-B and Host-C (every row).
2. `ssh <mac>` and `ssh <mac>-tb` work through the SSHush `Include` line.
3. Second Brain still works exactly as before (its own probe; SSHush never touches it).

Then, on each Mac (zsh):

```zsh
# 1. Back up first (never ~/Desktop).
mkdir -p ~/Documents/Mac-SSH-Mesh-Retired-1.0.3
cp -p ~/.ssh/config ~/.ssh/authorized_keys ~/Documents/Mac-SSH-Mesh-Retired-1.0.3/

# 2. Look at the mac-ssh-mesh blocks (read only).
grep -n 'mac-ssh-mesh' ~/.ssh/config ~/.ssh/authorized_keys
```

3. Edit `~/.ssh/config` and `~/.ssh/authorized_keys` by hand. Remove **only** the lines between the mac-ssh-mesh markers. Leave the `# >>> sshush:` blocks, the Second Brain keys and every other line alone.
4. Run the check from another Mac: `sshush mesh matrix` still succeeds.
5. Keep `~/.ssh/User-<ComputerName>-id_ed25519` until every Mac is done, because SSHush's `--bootstrap-key` may still need it. Delete nothing. Archive the mac-ssh-mesh script folder rather than removing it.

Undo: copy the two files back from `~/Documents/Mac-SSH-Mesh-Retired-1.0.3/`.
