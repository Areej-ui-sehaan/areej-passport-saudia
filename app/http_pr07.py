"""PR-7 (PR-07 audit) HTTP handlers: declaration completeness assertion.
Extracted from the router so http_api.py stays thin; Router inherits
these methods.
"""
from __future__ import annotations

from . import cases


class Pr07Handlers:
    def set_declaration_assertion(self, actor, params, query, body):
        return 200, cases.set_declaration_assertion(
            self.store, actor, revision_id=params["revision_id"],
            assertion=body.get("assertion") or "",
            basis=body.get("basis") or "")
