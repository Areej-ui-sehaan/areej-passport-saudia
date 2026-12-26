"""PR-5 (PR-05 audit) HTTP handlers: verified-context asset resolution,
related batches and duplicate distinctness.  Extracted from the router so
http_api.py stays thin; Router inherits these methods.
"""
from __future__ import annotations

from . import cases


class Pr05Handlers:
    def resolve_asset(self, actor, params, query, body):
        return 200, cases.resolve_asset(
            self.store, actor, project_id=params["project_id"],
            facility_id=body.get("facility_id"),
            asset_type=body.get("asset_type"),
            external_id=body.get("external_id"))

    def create_related_batch(self, actor, params, query, body):
        return 201, cases.create_related_batch(
            self.store, actor, prior_batch_id=params["batch_id"],
            opening_litres_raw=body.get("opening_litres_raw") or body.get("opening_litres"),
            opening_state=body.get("opening_state") or "unknown",
            event_purpose=body.get("event_purpose") or "",
            responsible_person_id=body.get("responsible_person_id"),
            source=body.get("source"),
            physical_boundary=body.get("physical_boundary"),
            relation=body.get("relation") or "material_change",
            reason=body.get("reason") or "")

    def record_distinctness(self, actor, params, query, body):
        return 201, cases.record_distinctness(
            self.store, actor, batch_id=params["batch_id"],
            other_batch_id=body.get("other_batch_id"),
            basis=body.get("basis") or "")
