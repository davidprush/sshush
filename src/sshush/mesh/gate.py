"""One place where 0.6 previews become approved, single-use actions."""

from __future__ import annotations

from typing import Any

from sshush.approvals import consume, create_approval, expected_confirmation
from sshush.errors import ApprovalError
from sshush.mesh.common import ask_confirmation


def confirmation_for(payload: dict[str, Any]) -> str:
    return expected_confirmation(payload)


def approve(backend: Any, payload: dict[str, Any], preview_text: str, typed: str | None) -> dict[str, Any]:
    """Prompt (or take --confirm), record the approval, and consume it at once.

    The approval row is bound to the payload digest and is single use, the same
    as every earlier SSHush approval. A wrong confirmation changes nothing.
    """
    expected = confirmation_for(payload)
    answer = ask_confirmation(expected, typed)
    if answer != expected:
        raise ApprovalError("typed confirmation does not match the preview; nothing was changed")
    approval = create_approval(backend.paths.inventory_db, payload, preview_text, answer)
    consume(backend.paths.inventory_db, approval["id"], payload)
    backend.jobs.audit("approval.create", {"id": approval["id"], "action": payload.get("action")})
    return approval


def record_job(backend: Any, action: str, status: str, payload: dict[str, Any], approval_id: str | None,
               *, code: str | None = None, message: str | None = None) -> dict[str, Any]:
    job: dict[str, Any] = backend.jobs.create_job(
        action=action, status=status, payload=payload, approval_id=approval_id,
        error_code=code, error_message=message,
    )
    return job
