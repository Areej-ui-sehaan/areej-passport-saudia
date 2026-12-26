"""PR-09 Sample custody registry.

A sample belongs to a batch revision and may itself be a split of a parent
sample.  Custody moves by handoffs: a handoff starts as a *sender assertion*
(`pending`) and only becomes evidence of receipt when the recipient records
a terminal receipt (`accepted`, `denied` or `broken`).  A sender-only split
therefore stays unresolved and keeps the completeness check failing --
exactly the PR-09 acceptance behaviour.

ADR 14 hardens the slice: sender/recorder identities are server-derived,
acceptance binds to the offer's named recipient and can never come from the
sender, receipts are terminal (denied/broken need a reference and an
enumerated reason, and mark the sample disputed), completeness follows the
latest handoff in insertion order, receipt references are unique across the
registry, sealed revisions refuse custody mutations, and the final
disposition is a post-receipt transition.  See
docs/what-and-why/14-custody-receipt-binding.md.
"""
from __future__ import annotations

import sqlite3

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_dt, now_iso, parse_instant, iso_z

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


def _handoffs(store_or_conn, sample_id) -> list:
    # Insertion order: created_at has one-second granularity, so rowid is the
    # tiebreak that keeps a handoff chain in the order it was recorded
    # (ordering by the random UUID id scrambled same-second offers).
    sql = ("SELECT * FROM custody_handoffs WHERE sample_id=? "
           "ORDER BY created_at, rowid")
    if hasattr(store_or_conn, "execute"):  # raw connection (inside a tx)
        rows = store_or_conn.execute(sql, (sample_id,)).fetchall()
    else:  # Store: go through its locked query helper
        rows = store_or_conn.q(sql, (sample_id,))
    return [dict(r) for r in rows]


def _public_sample(store: Store, sample: dict) -> dict:
    out = {k: v for k, v in sample.items() if not k.startswith("_")}
    out["handoffs"] = _handoffs(store, sample["id"])
    return out


def _recipient_binding_error(store: Store, actor: Actor, handoff) -> ApiError | None:
    """Fail closed when the offer names a recipient the acceptor is not.

    A person ID binds to that person, an org ID (or `recipient_org`) to the
    acceptor's acting org, and a free-text recipient additionally requires a
    matching recipient_org — an unresolvable name must not silently pass.
    Offers that name nobody keep the ADR 03 behaviour (grant + not-sender).
    """
    intended = str(handoff.get("intended_recipient") or "").strip()
    recip_org = str(handoff.get("recipient_org") or "").strip()
    if not intended and not recip_org:
        return None
    wrong = ApiError(
        403, "WRONG_RECIPIENT",
        "This handoff was offered to a different recipient; only the named "
        "recipient may record its receipt.",
        next_actions=["NOTIFY_NAMED_RECIPIENT"])
    if intended:
        if store.q1("SELECT id FROM persons WHERE id=?", (intended,)):
            if actor.person_id != intended:
                return wrong
        elif store.q1("SELECT id FROM organisations WHERE id=?", (intended,)):
            if actor.acting_org_id != intended:
                return wrong
        elif not recip_org or actor.acting_org_id != recip_org:
            return wrong
    if recip_org and actor.acting_org_id != recip_org:
        return wrong
    return None


def create_sample(store: Store, actor: Actor, *, batch_revision_id,
                  parent_sample_id=None, collection_actor="",
                  location_ref="", source_time=None, custodian="",
                  seal_ref=None, storage_ref="", final_disposition="") -> dict:
    rev = _revision_or_404(store, batch_revision_id)
    cases.require_unsealed(rev)
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "custody_record",
                      project_id=batch["project_id"])
    if source_time is None or str(source_time).strip() == "":
        raise missing_basis("source_time")
    when = parse_instant(str(source_time), "source_time")
    if when > now_dt():
        # A collection time in the future is the PRD's named time
        # inconsistency; refuse it instead of recording an impossible chain.
        raise validation("source_time cannot be in the future.",
                         code="TIME_INCONSISTENT", field="source_time")
    if parent_sample_id:
        parent = store.q1("SELECT * FROM samples WHERE id=?", (parent_sample_id,))
        if not parent:
            raise validation("parent_sample_id does not resolve to a sample.",
                             missing_field="parent_sample_id")
        if parent["batch_revision_id"] != batch_revision_id:
            raise validation(
                "A split sample must belong to the same batch revision as its "
                "parent.",
                code="SPLIT_REVISION_MISMATCH")
    if not collection_actor or not str(collection_actor).strip():
        raise missing_basis("collection_actor")
    if final_disposition and str(final_disposition).strip():
        # Disposition is only meaningful once custody has been received;
        # declaring it at creation would pre-empt the receipt entirely.
        raise validation(
            "final_disposition is recorded after receipt via "
            "record_final_disposition, not at sample creation.",
            code="FINAL_DISPOSITION_EARLY")
    sample_id = new_id("SMP")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO samples(id,parent_sample_id,batch_revision_id,"
            "collection_actor,location_ref,source_time,custodian,seal_ref,"
            "storage_ref,final_disposition,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (sample_id, parent_sample_id or None, batch_revision_id,
             str(collection_actor).strip(), str(location_ref or "").strip(),
             iso_z(when), str(custodian or "").strip(),
             str(seal_ref).strip() if seal_ref else None,
             str(storage_ref or "").strip(), "", "open", now_iso()))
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
    # sender_org is accepted for contract compatibility but always derived
    # server-side: the authenticated actor *is* the sender, and a
    # client-supplied org would let one party impersonate another (ADR 14).
    sample = require_sample_access(store, actor, sample_id)
    rev = sample["_batch_revision"]
    cases.require_unsealed(rev)
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "custody_handoff",
                      project_id=batch["project_id"])
    if not sender_assertion or not str(sender_assertion).strip():
        raise missing_basis("sender_assertion")
    if sample["status"] == "closed":
        raise validation("This sample is closed by its final disposition "
                         "and cannot move again.",
                         code="SAMPLE_CLOSED")
    intended = str(intended_recipient or "").strip()
    recip_org = str(recipient_org).strip() if recipient_org else None
    handoff_id = new_id("HOFF")
    with store.tx() as conn:
        for existing in _handoffs(conn, sample_id):
            if (existing["receipt_status"] == "pending"
                    and str(existing["intended_recipient"] or "").strip() == intended
                    and (existing["recipient_org"] or None) == recip_org):
                raise validation(
                    "A pending offer to this recipient already exists for "
                    "this sample.",
                    code="DUPLICATE_HANDOFF_OFFER")
        conn.execute(
            "INSERT INTO custody_handoffs(id,sample_id,sender_org,"
            "sender_person_id,sender_assertion,intended_recipient,"
            "recipient_org,acceptance_ref,receipt_status,handoff_status,"
            "created_at) VALUES(?,?,?,?,?,?,?,NULL,'pending','open',?)",
            (handoff_id, sample_id, actor.acting_org_id, actor.person_id,
             str(sender_assertion).strip(), intended, recip_org, now_iso()))
        if sample["status"] == "disputed":
            # A fresh offer supersedes the disputed state as the live chain
            # position; the denied/broken receipt stays in the history.
            conn.execute(
                "UPDATE samples SET status='open' WHERE id=? AND status='disputed'",
                (sample_id,))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action="CUSTODY_HANDOFF_SENT", entity_type="custody_handoff",
                           entity_id=handoff_id,
                           payload={"sample_id": sample_id,
                                    "receipt_status": "pending",
                                    "intended_recipient": intended or None,
                                    "recipient_org": recip_org})
    return get_sample(store, actor, sample_id)


def accept_handoff(store: Store, actor: Actor, *, handoff_id,
                   acceptance_ref=None, receipt_status="accepted",
                   receipt_reason="") -> dict:
    receipt_status = (receipt_status or "accepted").lower()
    if receipt_status not in RECEIPT_STATUSES:
        raise validation("receipt_status is not recognised.",
                         allowed=sorted(RECEIPT_STATUSES))
    row = store.q1("SELECT * FROM custody_handoffs WHERE id=?", (handoff_id,))
    if not row:
        raise concealed_not_found()
    handoff = dict(row)
    sample = require_sample_access(store, actor, handoff["sample_id"])
    rev = sample["_batch_revision"]
    cases.require_unsealed(rev)
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "custody_accept",
                      project_id=batch["project_id"])
    # No party can assert another party's receipt: the sender never records
    # the receipt of their own offer, whatever grants their role holds.
    if handoff.get("sender_person_id") and handoff["sender_person_id"] == actor.person_id:
        raise ApiError(
            403, "HANDOFF_SELF_ACCEPTANCE",
            "The sender of a handoff cannot record its receipt.",
            next_actions=["NOTIFY_INTENDED_RECIPIENT"])
    binding_error = _recipient_binding_error(store, actor, handoff)
    if binding_error:
        raise binding_error
    ref = str(acceptance_ref).strip() if acceptance_ref else ""
    if not ref:
        raise missing_basis("acceptance_ref")
    reason = str(receipt_reason or "").strip()
    if receipt_status in ("denied", "broken") and not reason:
        # A denial/breakage is a discrepancy record: it must say why, in an
        # enumerated reason the reviewer can act on (ADR 14).
        raise missing_basis("receipt_reason")
    replay = False
    try:
        with store.tx() as conn:
            cur_row = conn.execute(
                "SELECT * FROM custody_handoffs WHERE id=?",
                (handoff_id,)).fetchone()
            cur = dict(cur_row)
            if cur["receipt_status"] != "pending":
                identical = (
                    cur["receipt_status"] == receipt_status
                    and (cur["acceptance_ref"] or "") == ref
                    and cur.get("accepted_by_person") in (None, actor.person_id)
                    and (cur.get("receipt_reason") or "") == reason)
                if identical:
                    replay = True  # idempotent replay; resolve after the tx
                elif cur["receipt_status"] == "accepted":
                    raise validation(
                        "This handoff was already accepted under a different "
                        "reference.",
                        code="HANDOFF_ALREADY_ACCEPTED")
                else:
                    # Terminal receipt: disagreement is preserved, never
                    # rewritten; corrections travel as a new offer.
                    raise validation(
                        "This handoff already has a terminal receipt and "
                        "cannot be changed; record a new offer instead.",
                        code="HANDOFF_RECEIPT_FINAL")
            else:
                clash = conn.execute(
                    "SELECT id FROM custody_handoffs WHERE acceptance_ref=? "
                    "AND id<>?", (ref, handoff_id)).fetchone()
                if clash:
                    raise validation(
                        "This receipt reference already acknowledges another "
                        "handoff.",
                        code="DUPLICATE_RECEIPT_REF")
                now = now_iso()
                conn.execute(
                    "UPDATE custody_handoffs SET acceptance_ref=?, "
                    "receipt_status=?, recipient_org=COALESCE(recipient_org,?), "
                    "accepted_by_person=?, received_at=?, receipt_reason=? "
                    "WHERE id=?",
                    (ref, receipt_status, actor.acting_org_id,
                     actor.person_id, now, reason, handoff_id))
                if receipt_status == "accepted":
                    # Custody actually moves now: the accepting person
                    # becomes the sample's custodian of record.
                    conn.execute(
                        "UPDATE samples SET custodian=? WHERE id=?",
                        (actor.person_id, handoff["sample_id"]))
                else:
                    conn.execute(
                        "UPDATE samples SET status='disputed' WHERE id=?",
                        (handoff["sample_id"],))
                store.append_event(
                    conn, organisation_id=actor.acting_org_id,
                    project_id=batch["project_id"],
                    actor_person_id=actor.person_id,
                    action="CUSTODY_HANDOFF_RECEIPT",
                    entity_type="custody_handoff", entity_id=handoff_id,
                    payload={"sample_id": handoff["sample_id"],
                             "receipt_status": receipt_status,
                             "acceptance_ref": ref,
                             "receipt_reason": reason or None,
                             "recorded_by": actor.person_id})
    except sqlite3.IntegrityError:
        # Backstop: the per-sample UNIQUE(sample_id, acceptance_ref) fired
        # (e.g. a legacy row shape the in-transaction check cannot see).
        raise validation("This receipt reference already acknowledges another "
                         "handoff.", code="DUPLICATE_RECEIPT_REF")
    return get_sample(store, actor, handoff["sample_id"])


def record_final_disposition(store: Store, actor: Actor, *, sample_id,
                             final_disposition, disposition_ref="") -> dict:
    """Record what finally happened to a received sample (PR-09).

    Only meaningful once the latest custody receipt is accepted: a sample
    that nobody has acknowledged cannot yet be analysed, destroyed or
    returned.  Closes the sample in the same transaction as the audit event.
    """
    sample = require_sample_access(store, actor, sample_id)
    rev = sample["_batch_revision"]
    cases.require_unsealed(rev)
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "custody_record",
                      project_id=batch["project_id"])
    disposition = str(final_disposition or "").strip()
    if not disposition:
        raise missing_basis("final_disposition")
    replayed = False
    with store.tx() as conn:
        cur = dict(conn.execute("SELECT * FROM samples WHERE id=?",
                                (sample_id,)).fetchone())
        if cur["status"] == "closed" and cur["final_disposition"] == disposition:
            replayed = True  # idempotent replay; resolve after the tx
        elif cur["status"] == "closed":
            raise validation("This sample is already closed by a different "
                             "final disposition.", code="SAMPLE_CLOSED")
        if not replayed:
            chain = _handoffs(conn, sample_id)
            if not chain or chain[-1]["receipt_status"] != "accepted":
                raise validation(
                    "Final disposition requires an accepted custody receipt "
                    "first.",
                    code="FINAL_DISPOSITION_BEFORE_RECEIPT")
            conn.execute(
                "UPDATE samples SET final_disposition=?, status='closed' WHERE id=?",
                (disposition, sample_id))
            store.append_event(
                conn, organisation_id=actor.acting_org_id,
                project_id=batch["project_id"], actor_person_id=actor.person_id,
                action="SAMPLE_FINAL_DISPOSITION_RECORDED", entity_type="sample",
                entity_id=sample_id,
                payload={"final_disposition": disposition,
                         "disposition_ref": str(disposition_ref or "").strip() or None})
    return get_sample(store, actor, sample_id)


def custody_completeness(store: Store, revision_id) -> dict:
    """PR-09: every sample under the revision needs an accepted handoff.

    The *latest* handoff in insertion order governs: a sender-only (pending)
    latest receipt, a denied/broken latest receipt, or no handoff at all
    leaves the sample unresolved and the check failing.  Earlier assertions
    (including disagreements) stay preserved in the sample history.
    """
    samples = store.q("SELECT * FROM samples WHERE batch_revision_id=? "
                      "ORDER BY created_at, rowid", (revision_id,))
    blockers = []
    unresolved = []
    for s in samples:
        handoffs = _handoffs(store, s["id"])
        if handoffs and handoffs[-1]["receipt_status"] == "accepted":
            continue
        unresolved.append(s["id"])
        if not handoffs:
            blockers.append({
                "code": "CUSTODY_HANDOFF_MISSING", "sample_id": s["id"],
                "message": "No custody handoff is recorded for this sample."})
        elif handoffs[-1]["receipt_status"] == "pending":
            blockers.append({
                "code": "UNRESOLVED_CUSTODY_HANDOFF", "sample_id": s["id"],
                "pending_handoff_ids": [h["id"] for h in handoffs
                                        if h["receipt_status"] == "pending"],
                "message": "Custody for this sample rests on a sender "
                           "assertion only; no recipient acknowledgement "
                           "is recorded."})
        else:
            latest = handoffs[-1]
            blockers.append({
                "code": "CUSTODY_NOT_ACCEPTED", "sample_id": s["id"],
                "receipt_statuses": [h["receipt_status"] for h in handoffs],
                "latest_receipt_status": latest["receipt_status"],
                "receipt_reason": latest.get("receipt_reason") or "",
                "message": "Custody receipt was not accepted for this sample."})
    return {"complete": not blockers, "blockers": blockers,
            "unresolved_sample_ids": unresolved,
            "sample_count": len(samples)}
