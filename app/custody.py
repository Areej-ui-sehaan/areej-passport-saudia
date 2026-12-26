"""PR-09 Sample custody registry.

A sample belongs to a batch revision and may itself be a split of a parent
sample.  Custody moves by handoffs: a handoff starts as a *sender assertion*
(`pending`) and only becomes evidence of receipt when the recipient records
an acceptance reference (`accepted`).  A sender-only split therefore stays
unresolved and keeps the completeness check failing -- exactly the PR-09
acceptance behaviour.  See docs/what-and-why/03-custody-evidence.md.
"""
from __future__ import annotations

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import validation, missing_basis, concealed_not_found
from .util import new_id, now_iso, parse_instant, iso_z

RECEIPT_STATUSES = {"accepted", "denied", "broken"}


def _revision_or_404(store: Store, revision_id) -> dict:
    row = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _sample_or_404(store: Store, sample_id) -> dict:
    row = store.q1("SELECT * FROM samples WHERE id=?", (sample_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def require_sample_access(store: Store, actor: Actor, sample_id) -> dict:
    sample = _sample_or_404(store, sample_id)
    rev = _revision_or_404(store, sample["batch_revision_id"])
    cases.require_batch_access(store, actor, rev["batch_id"])
    sample["_batch_revision"] = rev
    return sample


def _public_sample(store: Store, sample: dict) -> dict:
    out = {k: v for k, v in sample.items() if not k.startswith("_")}
    out["handoffs"] = [dict(r) for r in store.q(
        "SELECT * FROM custody_handoffs WHERE sample_id=? ORDER BY created_at, id",
        (sample["id"],))]
    return out


def create_sample(store: Store, actor: Actor, *, batch_revision_id,
                  parent_sample_id=None, collection_actor="",
                  location_ref="", source_time=None, custodian="",
                  seal_ref=None, final_disposition="") -> dict:
    rev = _revision_or_404(store, batch_revision_id)
    cases.require_unsealed(rev)
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "custody_record",
                      project_id=batch["project_id"])
    if source_time is None or str(source_time).strip() == "":
        raise missing_basis("source_time")
    when = parse_instant(str(source_time), "source_time")
    if parent_sample_id:
        parent = store.q1("SELECT * FROM samples WHERE id=?", (parent_sample_id,))
        if not parent:
            raise validation("parent_sample_id does not resolve to a sample.",
                             missing_field="parent_sample_id")
        if parent["batch_revision_id"] != batch_revision_id:
            raise validation(
                "A split sample must belong to the same batch revision as its "
                "parent.", code="SPLIT_REVISION_MISMATCH")
    if not collection_actor or not str(collection_actor).strip():
        raise missing_basis("collection_actor")
    sample_id = new_id("SMP")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO samples(id,parent_sample_id,batch_revision_id,"
            "collection_actor,location_ref,source_time,custodian,seal_ref,"
            "final_disposition,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (sample_id, parent_sample_id or None, batch_revision_id,
             str(collection_actor).strip(), location_ref or "", iso_z(when),
             custodian or "", seal_ref or None, final_disposition or "",
             "open", now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action="SAMPLE_CREATED", entity_type="sample",
                           entity_id=sample_id,
                           payload={"batch_revision_id": batch_revision_id,
                                    "parent_sample_id": parent_sample_id or None})
    return get_sample(store, actor, sample_id)


def get_sample(store: Store, actor: Actor, sample_id) -> dict:
    return _public_sample(store, require_sample_access(store, actor, sample_id))


def record_handoff(store: Store, actor: Actor, *, sample_id, sender_assertion,
                   sender_org=None, intended_recipient="",
                   recipient_org=None) -> dict:
    sample = require_sample_access(store, actor, sample_id)
    rev = sample["_batch_revision"]
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "custody_handoff",
                      project_id=batch["project_id"])
    if not sender_assertion or not str(sender_assertion).strip():
        raise missing_basis("sender_assertion")
    handoff_id = new_id("HOFF")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO custody_handoffs(id,sample_id,sender_org,"
            "sender_assertion,intended_recipient,recipient_org,acceptance_ref,"
            "receipt_status,handoff_status,created_at) "
            "VALUES(?,?,?,?,?,?,NULL,'pending','open',?)",
            (handoff_id, sample_id, sender_org or actor.acting_org_id,
             str(sender_assertion).strip(), intended_recipient or "",
             recipient_org or None, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action="CUSTODY_HANDOFF_SENT", entity_type="custody_handoff",
                           entity_id=handoff_id,
                           payload={"sample_id": sample_id,
                                    "receipt_status": "pending"})
    return get_sample(store, actor, sample_id)


def accept_handoff(store: Store, actor: Actor, *, handoff_id,
                   acceptance_ref=None, receipt_status="accepted") -> dict:
    receipt_status = (receipt_status or "accepted").lower()
    if receipt_status not in RECEIPT_STATUSES:
        raise validation("receipt_status is not recognised.",
                         allowed=sorted(RECEIPT_STATUSES))
    row = store.q1("SELECT * FROM custody_handoffs WHERE id=?", (handoff_id,))
    if not row:
        raise concealed_not_found()
    sample = require_sample_access(store, actor, row["sample_id"])
    rev = sample["_batch_revision"]
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "custody_accept",
                      project_id=batch["project_id"])
    if receipt_status == "accepted" and not (acceptance_ref and str(acceptance_ref).strip()):
        raise missing_basis("acceptance_ref")
    with store.tx() as conn:
        cur = conn.execute(
            "SELECT * FROM custody_handoffs WHERE id=?", (handoff_id,)).fetchone()
        if cur["receipt_status"] == "accepted":
            if (acceptance_ref or None) == (cur["acceptance_ref"] or None):
                return get_sample(store, actor, row["sample_id"])  # idempotent replay
            raise validation(
                "This handoff was already accepted under a different reference.",
                code="HANDOFF_ALREADY_ACCEPTED")
        conn.execute(
            "UPDATE custody_handoffs SET acceptance_ref=?, receipt_status=?, "
            "recipient_org=COALESCE(recipient_org,?) WHERE id=?",
            (str(acceptance_ref).strip() if acceptance_ref else None,
             receipt_status, actor.acting_org_id, handoff_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action="CUSTODY_HANDOFF_RECEIPT", entity_type="custody_handoff",
                           entity_id=handoff_id,
                           payload={"sample_id": row["sample_id"],
                                    "receipt_status": receipt_status,
                                    "acceptance_ref": acceptance_ref or None})
    return get_sample(store, actor, row["sample_id"])


def custody_completeness(store: Store, revision_id) -> dict:
    """PR-09: every sample under the revision needs an accepted handoff.

    A sender-only (pending) handoff, a denied/broken receipt, or a sample with
    no handoff at all leaves the sample unresolved and the check failing.
    """
    samples = store.q("SELECT * FROM samples WHERE batch_revision_id=? "
                      "ORDER BY created_at, id", (revision_id,))
    blockers = []
    unresolved = []
    for s in samples:
        handoffs = store.q(
            "SELECT * FROM custody_handoffs WHERE sample_id=? ORDER BY created_at, id",
            (s["id"],))
        accepted = [h for h in handoffs if h["receipt_status"] == "accepted"]
        if accepted:
            continue
        unresolved.append(s["id"])
        pending = [h["id"] for h in handoffs if h["receipt_status"] == "pending"]
        if pending:
            blockers.append({
                "code": "UNRESOLVED_CUSTODY_HANDOFF", "sample_id": s["id"],
                "pending_handoff_ids": pending,
                "message": "Custody for this sample rests on a sender assertion "
                           "only; no recipient acknowledgement is recorded."})
        elif handoffs:
            blockers.append({
                "code": "CUSTODY_NOT_ACCEPTED", "sample_id": s["id"],
                "receipt_statuses": [h["receipt_status"] for h in handoffs],
                "message": "Custody receipt was not accepted for this sample."})
        else:
            blockers.append({
                "code": "CUSTODY_HANDOFF_MISSING", "sample_id": s["id"],
                "message": "No custody handoff is recorded for this sample."})
    return {"complete": not blockers, "blockers": blockers,
            "unresolved_sample_ids": unresolved,
            "sample_count": len(samples)}
