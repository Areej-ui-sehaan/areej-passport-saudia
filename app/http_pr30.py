"""PR-30 recovery HTTP handlers (PRD 11, recovery).

Operators need three things over HTTP during a recovery: issue and inspect the
independent receipts, reconcile a restored copy against them, and — only when
that reconciliation stands — reopen reliance.  The journal path is configured
on the deployment (``BATCH_PASSPORT_RECEIPT_JOURNAL``); it is never taken from
a request.
"""
from __future__ import annotations

from . import receipts, recovery


class Pr30Handlers:
    # ----------------------------------------------------------- receipts --
    def issue_recovery_receipt(self, actor, params, query, body):
        return 201, receipts.issue(
            self.store, actor,
            kind=body.get("kind"),
            subject_id=body.get("subject_id") or "",
            subject_digest=body.get("subject_digest") or "",
            object_key=body.get("object_key") or "",
            object_digest=body.get("object_digest") or "",
            object_bytes=body.get("object_bytes"),
            detail=body.get("detail") or {})

    def list_recovery_receipts(self, actor, params, query, body):
        return 200, {"items": receipts.list_receipts(
            self.store, actor, kind=query.get("kind") or None,
            subject_id=query.get("subject_id") or None)}

    def backfill_recovery_receipts(self, actor, params, query, body):
        return 200, receipts.backfill(self.store, actor)

    def recovery_journal(self, actor, params, query, body):
        doc = receipts.read_journal()
        return 200, {"journal_ref": doc["journal_ref"], "count": doc["count"],
                     "exists": doc["exists"], "chain_ok": doc["chain_ok"],
                     "broken_at": doc["broken_at"],
                     "latest_digest": doc["latest_digest"]}

    # ------------------------------------------------------- reconciliation --
    def open_recovery_run(self, actor, params, query, body):
        return 201, recovery.reconcile(
            self.store, actor,
            restored_copy_ref=body.get("restored_copy_ref") or "",
            incident_at=body.get("incident_at") or None,
            loss_basis=body.get("loss_basis") or "")

    def list_recovery_runs(self, actor, params, query, body):
        return 200, {"items": recovery.list_runs(self.store, actor)}

    def get_recovery_run(self, actor, params, query, body):
        return 200, recovery.get_run(self.store, actor, params["run_id"])

    def reopen_recovery_run(self, actor, params, query, body):
        return 200, recovery.reopen(self.store, actor, params["run_id"],
                                    note=body.get("note") or "")

    # --------------------------------------------------------------- state --
    def recovery_status(self, actor, params, query, body):
        return 200, recovery.status(self.store, actor)

    def recovery_snapshot(self, actor, params, query, body):
        return 200, recovery.snapshot(self.store, actor)
