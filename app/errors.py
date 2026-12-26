"""Stable error contract (PRD section 17).

Every failure is a machine-readable body:
    {code, message, correlation_id, retryable, next_actions}

Caller-facing messages must never confirm the existence of another
organisation's case.  ``concealed_not_found`` is therefore byte-identical
for "does not exist" and "exists but is out of scope".
"""
from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str,
                 next_actions=None, retryable: bool = False, **extra):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable
        self.next_actions = next_actions or []
        self.extra = extra

    def body(self, correlation_id: str) -> dict:
        out = {
            "code": self.code,
            "message": self.message,
            "correlation_id": correlation_id,
            "retryable": self.retryable,
            "next_actions": self.next_actions,
        }
        out.update(self.extra)
        return out


def concealed_not_found() -> ApiError:
    """Uniform missing-resource response (PRD 17, Query protection)."""
    return ApiError(404, "NOT_FOUND", "Resource not found.",
                    next_actions=["CHECK_IDENTIFIER_OR_ACCESS"])


def validation(message: str, **extra) -> ApiError:
    code = extra.pop("code", "VALIDATION_FAILED")
    return ApiError(422, code, message,
                    next_actions=["CORRECT_INPUT"], **extra)


def missing_basis(field: str, owner: str = "") -> ApiError:
    return ApiError(422, "MISSING_BASIS",
                    f"Required basis is missing: {field}.",
                    next_actions=["SUPPLY_BASIS"],
                    missing_field=field, responsible_owner=owner or None)
