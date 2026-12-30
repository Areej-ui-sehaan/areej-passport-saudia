"""PR-56 HTTP surface: the returned handover file (Delivery Plan §01).

Filing a returned file is a receipt-side act — the same action PR-13 uses for a
reviewer receipt (`receipt_record`), because the file is the evidence for exactly
that fact and inventing a separate permission would let one role file the paper
without being able to record what it says.  The product's decision surface is
untouched: no route here decides anything.

Routes:

* ``POST /v1/submissions/{id}/returns`` — file the returned file.  Body:
  ``{content, kind, issuer_org_id, claimed_outcome, packet_digest_claimed,
  issuer_ref?, signatory_ref?, issued_on?, reviewer_receipt_ref?, media_type?,
  note?, items?}``.  Identical bytes for the same submission return the first
  filing with ``duplicate: true``.
* ``GET  /v1/submissions/{id}/returns`` — the returns for one submission, with the
  claimed outcome, the register snapshot and the differences.
* ``GET  /v1/returns/{return_id}`` — one return with its manifest items.
* ``GET  /v1/projects/{id}/returns`` — the project's returns and, separately, the
  dispatched packets with no returned file.
"""
from __future__ import annotations

from . import handover
from .auth import Actor
from .db import Store
from .errors import validation


class HandoverHandlers:
    def __init__(self, store: Store):
        self.store = store

    def file_handover_return(self, actor: Actor, params, query, body):
        body = body or {}
        for field in ("content", "issuer_org_id", "claimed_outcome"):
            if not str(body.get(field) or "").strip():
                raise validation(f"{field} is required to file a returned file.",
                                 code="RETURNED_FIELD_MISSING",
                                 missing_field=field)
        out = handover.record_return(
            self.store, actor, submission_id=params["submission_id"],
            content=body["content"], kind=body.get("kind") or "RETURNED_MANIFEST",
            source_name=body.get("source_name") or "handover.txt",
            issuer_org_id=body["issuer_org_id"],
            claimed_outcome=body["claimed_outcome"],
            packet_digest_claimed=body.get("packet_digest_claimed"),
            issuer_ref=body.get("issuer_ref") or "",
            signatory_ref=body.get("signatory_ref") or "",
            issued_on=body.get("issued_on") or "",
            reviewer_receipt_ref=body.get("reviewer_receipt_ref") or "",
            media_type=body.get("media_type") or "text/plain",
            note=body.get("note") or "", items=body.get("items"))
        return (200 if out.get("duplicate") else 201), out

    def list_handover_returns(self, actor: Actor, params, query, body):
        return 200, handover.list_returns(self.store, actor,
                                          params["submission_id"])

    def get_handover_return(self, actor: Actor, params, query, body):
        return 200, handover.get_return(self.store, actor, params["return_id"])

    def list_project_returns(self, actor: Actor, params, query, body):
        return 200, handover.project_returns(self.store, actor,
                                             params["project_id"])
