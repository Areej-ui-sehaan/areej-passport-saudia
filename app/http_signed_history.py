"""PR-44 HTTP surface: the signed-history record G3 is signed against.

``POST …/signed-history`` examines the archive — A19's inventory, a verified
native document, a deliberately incomplete package and a withdrawal the archive
still carries — and records what it found.  ``GET …/signed-history/g3`` returns
the references a signature should cite, or refuses and names the items that were
not run or that failed.
"""
from __future__ import annotations

from . import signed_history
from .auth import Actor
from .db import Store


class SignedHistoryHandlers:
    def __init__(self, store: Store):
        self.store = store

    def record_signed_history(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, signed_history.record_signed_history(
            self.store, actor, project_id=params["project_id"],
            batch_id=body.get("batch_id") or (query or {}).get("batch_id") or None)

    def signed_history_snapshot(self, actor: Actor, params, query, body):
        return 200, signed_history.signed_history_snapshot(
            self.store, actor, params["project_id"])

    def signed_history_g3_evidence(self, actor: Actor, params, query, body):
        return 200, signed_history.g3_evidence(self.store, actor,
                                               params["project_id"])
