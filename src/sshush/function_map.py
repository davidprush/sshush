"""Mapping from the original ssh_mesh_setup.py functions.

The original script is a behavior reference. It is not executed or shipped.
"""

from __future__ import annotations

FUNCTION_MAP: tuple[dict[str, str], ...] = (
    {
        "original": "print_rich_or_plain",
        "status": "implemented",
        "where": "sshush.cli.render_text / Textual widgets",
        "notes": "Rich when color is available, plain text for --plain and NO_COLOR.",
    },
    {
        "original": "print_topology_chart",
        "status": "implemented",
        "where": "sshush.topology.render_topology",
        "notes": "Draws measured directed links only. Does not assert a full mesh.",
    },
    {
        "original": "setup_logging",
        "status": "implemented",
        "where": "sshush.jobs.JobStore.audit",
        "notes": "SQLite audit by default. A logfile is created only when a path is requested, append-only, redacted. No unconditional cwd log.",
    },
    {
        "original": "parse_arguments",
        "status": "implemented",
        "where": "sshush.cli.main",
        "notes": "Endpoints replace the unused --ips list. Dry-run is honored.",
    },
    {
        "original": "interactive_collect_details",
        "status": "implemented",
        "where": "sshush.ui device form",
        "notes": "TUI collection validates fields and honors the dry-run checkbox.",
    },
    {
        "original": "confirm_action",
        "status": "implemented",
        "where": "sshush.approvals",
        "notes": "Typed confirmation is bound to a payload hash. A changed parameter cannot reuse it.",
    },
    {
        "original": "handle_error",
        "status": "implemented",
        "where": "sshush.jobs statuses and device replace",
        "notes": "Retry builds a new preview. Correction replaces the endpoint and drops the old pin. Abort cancels. Skip leaves the job failed.",
    },
    {
        "original": "run_ssh_command",
        "status": "implemented",
        "where": "sshush.ssh.run_bounded",
        "notes": "Timeout is required. Process group is cancellable. Argv and config are isolated.",
    },
    {
        "original": "check_ssh_copy_id",
        "status": "deferred",
        "where": "sshush.capabilities",
        "notes": "Homebrew install and ssh-copy-id are not invoked. The Stage 2 internet exception is not implemented.",
    },
    {
        "original": "generate_local_key",
        "status": "implemented",
        "where": "sshush.keys.generate_ed25519",
        "notes": "Purpose-specific key inside the state directory. No overwrite of ~/.ssh/id_ed25519. Passphrase via PTY only.",
    },
    {
        "original": "install_local_key_to_remote",
        "status": "deferred",
        "where": "sshush.executors._remote_keys",
        "notes": "Password ssh-copy-id and typing yes to host keys are deferred. A BatchMode publickey install exists only after an explicit pin and grant.",
    },
    {
        "original": "retrieve_remote_public_key",
        "status": "deferred",
        "where": "sshush.executors._fetch",
        "notes": "Remote ssh-keygen -N '' is not implemented. A constant cat of an existing id_ed25519.pub is available and does not create keys.",
    },
    {
        "original": "add_public_key_to_file",
        "status": "implemented",
        "where": "sshush.keys.update_authorized_keys",
        "notes": "Exact blob match, lock, atomic replace, symlink refusal. Default path is inside the state directory.",
    },
    {
        "original": "distribute_all_public_keys",
        "status": "implemented",
        "where": "sshush.backend directed grants",
        "notes": "Each directed grant is explicit. Approving one set does not authorize future devices. No implicit full mesh.",
    },
    {
        "original": "setup_ssh_config_on_local",
        "status": "implemented",
        "where": "sshush.ssh.render_client_fragment",
        "notes": "Writes a private fragment under the state directory. Does not append to ~/.ssh/config.",
    },
    {
        "original": "test_mesh_connections",
        "status": "implemented",
        "where": "sshush.executors._connect",
        "notes": "One directed measurement at a time or an explicit list. Mixed results are partial, never success. Local-only checks are not labeled a full mesh.",
    },
    {
        "original": "main",
        "status": "implemented",
        "where": "sshush.cli.main and sshush.ui.app",
        "notes": "TUI is the primary interface. Dry-run returns before mutations. The summary uses job statuses and does not claim a false complete mesh.",
    },
)
