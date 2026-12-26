"""PR-10 (PR-10 audit) HTTP handlers: human evidence review transition.
Extracted from the router so http_api.py stays thin; Router inherits
these methods.
"""
from __future__ import annotations

from . import evidence


class Pr10Handlers:
    def set_review_status(self, actor, params, query, body):
        return 200, evidence.set_review_status(
            self.store, actor, params["evidence_id"],
            body.get("review_status"))
