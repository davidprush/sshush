"""Structured errors. Messages must stay free of secrets."""

from __future__ import annotations

from typing import Any


class SSHushError(Exception):
    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(f"{code}: {message}")

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class CapabilityError(SSHushError):
    pass


class PolicyDenied(SSHushError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("policy_denied", message, details=details)


class ValidationError(SSHushError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("validation", message, details=details)


class ApprovalError(SSHushError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("approval", message, details=details)


class DemoBlocked(SSHushError):
    def __init__(self, message: str = "demo state cannot perform network or credential mutations") -> None:
        super().__init__("demo_blocked", message)
