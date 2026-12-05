# Original script function map

The user-authored `ssh_mesh_setup.py` is a behavioral reference. It is not executed and it is not included as a runnable file. SSHush reimplements the safe intent and records every original function.

| Original function | Status | Where | Notes |
|---|---|---|---|
| `print_rich_or_plain` | implemented | `sshush.cli.render_text`, Textual widgets | Rich when color is available. Plain text for `--plain` and `NO_COLOR`. |
| `print_topology_chart` | implemented | `sshush.topology.render_topology` | Measured directed links only. A full mesh is not implied. |
| `setup_logging` | implemented | `sshush.jobs.JobStore.audit` | SQLite audit by default. A file is created only when a path is requested. No unconditional log in the working directory. |
| `parse_arguments` | implemented | `sshush.cli.main` | Endpoints replace the unused `--ips` list. `--dry-run` is honored. |
| `interactive_collect_details` | implemented | device form in the TUI | Validation runs before save. The dry-run checkbox does not write. |
| `confirm_action` | implemented | `sshush.approvals` | The typed confirmation is bound to a payload hash. A changed parameter cannot reuse it. |
| `handle_error` | implemented | job statuses and device replace | Retry builds a new preview. Editing a device drops the old endpoint pin and rewrites `known_hosts`. |
| `run_ssh_command` | implemented | `sshush.ssh.run_bounded` | Timeout is required. The process group is cancellable. |
| `check_ssh_copy_id` | deferred | `sshush.capabilities` | Homebrew install and `ssh-copy-id` are not invoked. The Stage 2 internet exception is not implemented. |
| `generate_local_key` | implemented | `sshush.keys.generate_ed25519` | Purpose-specific key inside the state directory. No overwrite of `~/.ssh/id_ed25519`. Passphrase via a controlling PTY only. |
| `install_local_key_to_remote` | deferred | `sshush.executors._remote_keys` | Password `ssh-copy-id` and typing `yes` to host keys are deferred. A BatchMode publickey install exists only after an explicit pin and grant. |
| `retrieve_remote_public_key` | deferred | `sshush.executors._fetch` | Remote `ssh-keygen -N ""` is not implemented. A constant `cat` of an existing `id_ed25519.pub` does not create keys. |
| `add_public_key_to_file` | implemented | `sshush.keys.update_authorized_keys` | Exact blob match, lock, atomic replace, symlink refusal. The default file lives in the state directory. |
| `distribute_all_public_keys` | implemented | directed grants | Each directed grant is explicit. One approval does not cover future devices. |
| `setup_ssh_config_on_local` | implemented | `sshush.ssh.render_client_fragment` | Private fragment under the state directory. `~/.ssh/config` is not appended to. |
| `test_mesh_connections` | implemented | `sshush.executors._connect` | Directed measurements. Mixed results are `partial`, never success. |
| `main` | implemented | `sshush.cli.main` and the TUI | Dry-run returns before mutations. The summary uses job statuses. |

The machine-readable copy is `sshush.function_map.FUNCTION_MAP`. Tests require these 17 names and only the statuses `implemented` and `deferred`.

## Defects from the reference that this tree avoids

- `shutil` is imported where `which` is used.
- Interactive dry-run does not write.
- Endpoints are stored; an address list is not dropped.
- Logging does not create a cwd file unless asked.
- Existing keys are not renamed with a broken `.pub` suffix. Overwrite is refused.
- Remote key generation with an empty `-N` is not implemented.
- Public keys are parsed by type, base64, and the 32-byte ed25519 payload, not by a substring search.
- Host and user tokens are validated before they reach SSH argv or a config fragment.
- Addresses must sit in an explicitly enabled interface prefix. RFC1918 and `.local` are not approvals.
- `authorized_keys` updates match the whole key blob and write atomically.
- Replacing an endpoint deletes the old pin and rewrites `known_hosts`.
- A failed phase stays failed or partial. The summary does not say the mesh is complete.
- A check from this client is a directed measurement, not a full mesh.
- Every SSH subprocess has a timeout and a cancel path.

## 0.6: mac-ssh-mesh 1.0.3 and restore-path 1.3.0

| Script function | SSHush 0.6 |
|---|---|
| mac-ssh-mesh roles / DEF_RECEIVE_ONLY | `mesh/fleet.py` FLEET, roles |
| mac-ssh-mesh `~/.ssh/config` block | `mesh/meshplan.py` `render_fragment` (state dir; Include by hand) |
| mac-ssh-mesh authorized_keys block | `mesh/meshplan.py` `block_plan`/`run_block` (per-source, backed up) |
| mac-ssh-mesh connectivity test | `mesh/meshplan.py` `matrix_preview` (pinned, policy-checked) |
| restore-path.sh 1.3.0 | `data/restore-path.sh` (verbatim) via `mesh/shellenv.py` |
