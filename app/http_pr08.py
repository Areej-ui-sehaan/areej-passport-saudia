"""PR-8 (PR-08 audit) HTTP handlers: explicit batch merges.
Extracted from the router so http_api.py stays thin; Router inherits
these methods.
"""
from __future__ import annotations

from . import cases


class Pr08Handlers:
    def merge_batches(self, actor, params, query, body):
        return 201, cases.merge_batches(
            self.store, actor, surviving_batch_id=params["batch_id"],
            merged_batch_id=body.get("merged_batch_id"),
            reason=body.get("reason") or "")
