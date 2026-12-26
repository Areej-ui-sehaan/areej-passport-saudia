"""PR-9 (PR-09 audit) HTTP handlers: final sample disposition.
Extracted from the router so http_api.py stays thin; Router inherits
these methods.
"""
from __future__ import annotations

from . import custody


class Pr09Handlers:
    def record_final_disposition(self, actor, params, query, body):
        return 200, custody.record_final_disposition(
            self.store, actor, sample_id=params["sample_id"],
            final_disposition=body.get("final_disposition") or "",
            disposition_ref=body.get("disposition_ref") or "")
