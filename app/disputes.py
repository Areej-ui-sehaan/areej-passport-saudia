"""PR-23 Disputes and independent review.

Either party may challenge an assertion.  The challenged signed fact is
preserved untouched; the dispute record carries the counterstatement,
attached evidence, an independent reviewer (never the challenger) and
notifications to both owners.  Challenging the latest closeout reopens the
record while the old closeout keeps its original time and blockers —
closed does not mean exonerated.
"""
from __future__ import annotations

import json

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_iso

TARGET_TYPES = {"execution_report", "closeout_run", "decision", "assertion"}


def _dispute_or_404(store: Store, dispute_id) -> dict:
    row = store.q1("SELECT * FROM disputes WHERE id=?", (dispute_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _public_dispute(store: Store, row: dict) -> dict:
    out = dict(row)
    out["reopened_closeout"] = bool(out["reopened_closeout"])
    out["notifications"] = json.loads(out.pop("notifications_json") or "[]")
    out["evidence"] = [dict(r) for r in store.q(
        "SELECT * FROM dispute_evidence WHERE dispute_id=? ORDER BY created_at, id",
        (out["id"],))]
    return out


def _validate_target(store: Store, batch, target_type, target_id, revision_id):
    if target_type == "execution_report":
        row = store.q1("SELECT batch_id FROM execution_reports WHERE id=?", (target_id,))
        if not row or row["batch_id"] != batch["id"]:
            raise validation("target execution report does not belong to this batch.",
                             code="DISPUTE_TARGET_MISMATCH")
    elif target_type == "closeout_run":
        row = store.q1("SELECT batch_id FROM closeout_runs WHERE id=?", (target_id,))
        if not row or row["batch_id"] != batch["id"]:
            raise validation("target closeout does not belong to this batch.",
                             code="DISPUTE_TARGET_MISMATCH")
    elif target_type == "decision":
        row = store.q1("SELECT r.batch_id AS batch_id FROM decisions d "
                       "JOIN batch_revisions r ON r.id=d.revision_id WHERE d.id=?",
                       (target_id,))
        if not row or row["batch_id"] != batch["id"]:
            raise validation("target decision does not belong to this batch.",
                             code="DISPUTE_TARGET_MISMATCH")
    elif target_type == "assertion":
        if not target_id:
            raise missing_basis("target_id")
    return None


def _notify(store, conn, dispute_id, batch, target_type, target_id, actor, when):
    """Record notification to both owners as durable dispute facts."""
    notes = []
    recipients = []
    if batch.get("responsible_person_id"):
        recipients.append((batch["responsible_person_id"], batch.get("created_by_org") or "",
                           "batch_responsible_owner"))
    if target_type == "closeout_run":
        row = store.q1("SELECT created_by_person, created_by_org FROM closeout_runs WHERE id=?",
                       (target_id,))
        if row:
            recipients.append((row["created_by_person"], row["created_by_org"],
                               "closeout_owner"))
    elif target_type == "execution_report":
        row = store.q1("SELECT reported_by_person, reported_by_org FROM execution_reports "
                       "WHERE id=?", (target_id,))
        if row:
            recipients.append((row["reported_by_person"], row["reported_by_org"],
                               "report_owner"))
    elif target_type == "decision":
        row = store.q1("SELECT recorder_person_id, recorder_org_id FROM decisions WHERE id=?",
                       (target_id,))
        if row:
            recipients.append((row["recorder_person_id"], row["recorder_org_id"],
                               "decision_recorder"))
    seen = set()
    for person_id, org_id, role in recipients:
        if (person_id, role) in seen or not person_id:
            continue
        seen.add((person_id, role))
        notes.append({"person_id": person_id, "organisation_id": org_id or None,
                      "owner_role": role, "channel": "in_app",
                      "dispute_id": dispute_id, "notified_at": when,
                      "notified_by_person": actor.person_id})
    return notes


def create_dispute(store: Store, actor: Actor, *, batch_id, target_type, target_id="",
                   revision_id=None, challenger_person_id=None, challenger_org_id=None,
                   counterstatement="", independent_reviewer_person_id=None,
                   independent_reviewer_org_id=None, evidence_refs=None,
                   evidence_kinds=None, closeout_run_id=None) -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    auth.check_action(store, actor, "dispute_open", project_id=batch["project_id"])
    target_type = (target_type or "").strip().lower()
    if target_type not in TARGET_TYPES:
        raise validation("target_type is not recognised.", allowed=sorted(TARGET_TYPES))
    if not counterstatement or not str(counterstatement).strip():
        raise missing_basis("counterstatement")
    challenger = challenger_person_id or actor.person_id
    if independent_reviewer_person_id and independent_reviewer_person_id == challenger:
        raise validation("The independent reviewer must differ from the challenger.",
                         code="REVIEWER_MUST_BE_INDEPENDENT")
    _validate_target(store, batch, target_type, target_id or "", revision_id)
    # Determine whether this reopens the latest closed record.
    reopened = 0
    effective_closeout_id = closeout_run_id
    if target_type == "closeout_run" and target_id:
        crow = store.q1("SELECT outcome FROM closeout_runs WHERE id=?", (target_id,))
        latest = store.q1("SELECT id FROM closeout_runs WHERE batch_id=? ORDER BY "
                          "created_at DESC, rowid DESC LIMIT 1", (batch_id,))
        if crow and crow["outcome"] in {"COMPLETE", "EXCEPTION_CLOSED"} and latest \
                and latest["id"] == target_id:
            reopened = 1
            effective_closeout_id = target_id
    elif closeout_run_id:
        crow = store.q1("SELECT id, outcome FROM closeout_runs WHERE id=? AND batch_id=?",
                        (closeout_run_id, batch_id))
        if crow and crow["outcome"] in {"COMPLETE", "EXCEPTION_CLOSED"}:
            reopened = 1
    dispute_id = new_id("DSP")
    now = now_iso()
    notes = _notify(store, store.conn, dispute_id, batch, target_type, target_id or "",
                    actor, now)
    refs = [str(r).strip() for r in (evidence_refs or []) if str(r).strip()]
    kinds = list(evidence_kinds or [])
    status = "under_review" if independent_reviewer_person_id else "open"
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO disputes(id,batch_id,revision_id,project_id,target_type,"
            "target_id,challenger_person_id,challenger_org_id,counterstatement,"
            "independent_reviewer_person_id,independent_reviewer_org_id,status,"
            "reopened_closeout,closeout_run_id,notifications_json,created_by_person,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (dispute_id, batch_id, revision_id, batch["project_id"], target_type,
             target_id or "", challenger, challenger_org_id or actor.acting_org_id,
             str(counterstatement).strip(), independent_reviewer_person_id,
             independent_reviewer_org_id, status, reopened,
             effective_closeout_id or None, json.dumps(notes, sort_keys=True),
             actor.person_id, now, now))
        for i, ref in enumerate(refs):
            conn.execute(
                "INSERT INTO dispute_evidence(id,dispute_id,evidence_ref,evidence_kind,"
                "added_by_person,created_at) VALUES(?,?,?,?,?,?)",
                (new_id("DEV"), dispute_id, ref,
                 kinds[i] if i < len(kinds) else "reference", actor.person_id, now))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="DISPUTE_OPENED", entity_type="dispute",
                           entity_id=dispute_id,
                           payload={"target_type": target_type, "target_id": target_id or "",
                                    "reopened_closeout": bool(reopened),
                                    "closeout_run_id": effective_closeout_id or None,
                                    "notified_owner_ids": [n["person_id"] for n in notes]})
        if reopened:
            store.append_event(conn, organisation_id=actor.acting_org_id,
                               project_id=batch["project_id"], actor_person_id=actor.person_id,
                               action="CLOSED_RECORD_REOPENED", entity_type="dispute",
                               entity_id=dispute_id,
                               payload={"closeout_run_id": effective_closeout_id,
                                        "original_closeout_preserved": effective_closeout_id})
    return get_dispute(store, actor, dispute_id)


def get_dispute(store: Store, actor: Actor, dispute_id) -> dict:
    dispute = _dispute_or_404(store, dispute_id)
    cases.require_batch_access(store, actor, dispute["batch_id"])
    return _public_dispute(store, dispute)


def list_disputes(store: Store, actor: Actor, batch_id) -> list:
    cases.require_batch_access(store, actor, batch_id)
    return [_public_dispute(store, dict(r)) for r in store.q(
        "SELECT * FROM disputes WHERE batch_id=? ORDER BY created_at, id", (batch_id,))]


def _open_dispute_or_raise(dispute):
    if dispute["status"] in {"resolved", "withdrawn"}:
        raise validation("This dispute is already closed; its history is preserved.",
                         code="DISPUTE_ALREADY_RESOLVED")


def add_evidence(store: Store, actor: Actor, dispute_id, *, evidence_ref,
                 evidence_kind="reference") -> dict:
    dispute = _dispute_or_404(store, dispute_id)
    cases.require_batch_access(store, actor, dispute["batch_id"])
    auth.check_action(store, actor, "dispute_open", project_id=dispute["project_id"])
    _open_dispute_or_raise(dispute)
    if not evidence_ref or not str(evidence_ref).strip():
        raise missing_basis("evidence_ref")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO dispute_evidence(id,dispute_id,evidence_ref,evidence_kind,"
            "added_by_person,created_at) VALUES(?,?,?,?,?,?)",
            (new_id("DEV"), dispute_id, str(evidence_ref).strip(), evidence_kind or "reference",
             actor.person_id, now_iso()))
        conn.execute("UPDATE disputes SET updated_at=? WHERE id=?", (now_iso(), dispute_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=dispute["project_id"], actor_person_id=actor.person_id,
                           action="DISPUTE_EVIDENCE_ADDED", entity_type="dispute",
                           entity_id=dispute_id,
                           payload={"evidence_ref": str(evidence_ref).strip()})
    return get_dispute(store, actor, dispute_id)


def record_counterstatement(store: Store, actor: Actor, dispute_id, *, counterstatement) -> dict:
    dispute = _dispute_or_404(store, dispute_id)
    cases.require_batch_access(store, actor, dispute["batch_id"])
    auth.check_action(store, actor, "dispute_open", project_id=dispute["project_id"])
    _open_dispute_or_raise(dispute)
    if not counterstatement or not str(counterstatement).strip():
        raise missing_basis("counterstatement")
    with store.tx() as conn:
        conn.execute("UPDATE disputes SET counterstatement=?, updated_at=? WHERE id=?",
                     (str(counterstatement).strip(), now_iso(), dispute_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=dispute["project_id"], actor_person_id=actor.person_id,
                           action="DISPUTE_COUNTERSTATEMENT_RECORDED", entity_type="dispute",
                           entity_id=dispute_id,
                           payload={"counterstatement": str(counterstatement).strip()})
    return get_dispute(store, actor, dispute_id)


def assign_reviewer(store: Store, actor: Actor, dispute_id, *,
                    independent_reviewer_person_id, independent_reviewer_org_id=None) -> dict:
    dispute = _dispute_or_404(store, dispute_id)
    cases.require_batch_access(store, actor, dispute["batch_id"])
    auth.check_action(store, actor, "dispute_review", project_id=dispute["project_id"])
    _open_dispute_or_raise(dispute)
    if not independent_reviewer_person_id:
        raise missing_basis("independent_reviewer_person_id")
    if independent_reviewer_person_id == dispute["challenger_person_id"]:
        raise validation("The independent reviewer must differ from the challenger.",
                         code="REVIEWER_MUST_BE_INDEPENDENT")
    with store.tx() as conn:
        conn.execute(
            "UPDATE disputes SET independent_reviewer_person_id=?, "
            "independent_reviewer_org_id=?, status='under_review', updated_at=? WHERE id=?",
            (independent_reviewer_person_id, independent_reviewer_org_id, now_iso(), dispute_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=dispute["project_id"], actor_person_id=actor.person_id,
                           action="DISPUTE_REVIEW_ASSIGNED", entity_type="dispute",
                           entity_id=dispute_id,
                           payload={"reviewer_person_id": independent_reviewer_person_id})
    return get_dispute(store, actor, dispute_id)


def resolve_dispute(store: Store, actor: Actor, dispute_id, *, outcome,
                    resolution_text) -> dict:
    dispute = _dispute_or_404(store, dispute_id)
    cases.require_batch_access(store, actor, dispute["batch_id"])
    auth.check_action(store, actor, "dispute_review", project_id=dispute["project_id"])
    _open_dispute_or_raise(dispute)
    outcome = (outcome or "").strip().lower()
    if outcome not in {"upheld", "rejected", "resolved", "withdrawn"}:
        raise validation("outcome must be upheld, rejected, resolved or withdrawn.")
    if not resolution_text or not str(resolution_text).strip():
        raise missing_basis("resolution_text")
    if actor.person_id == dispute["challenger_person_id"]:
        raise ApiError(403, "REVIEWER_MUST_BE_INDEPENDENT",
                       "The challenger cannot resolve their own dispute; an "
                       "independent reviewer must decide.",
                       next_actions=["ASSIGN_INDEPENDENT_REVIEWER"])
    if outcome != "withdrawn" and not dispute.get("independent_reviewer_person_id"):
        raise ApiError(422, "INDEPENDENT_REVIEWER_REQUIRED",
                       "Assign an independent reviewer before resolving this dispute.",
                       next_actions=["ASSIGN_INDEPENDENT_REVIEWER"])
    if dispute.get("independent_reviewer_person_id") and \
            actor.person_id != dispute["independent_reviewer_person_id"]:
        raise ApiError(403, "REVIEWER_MISMATCH",
                       "Only the assigned independent reviewer may resolve this dispute.",
                       next_actions=["ASK_ASSIGNED_REVIEWER"])
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE disputes SET status=?, outcome=?, resolution_text=?, "
            "resolved_by_person=?, resolved_by_org=?, resolved_at=?, updated_at=? WHERE id=?",
            ("withdrawn" if outcome == "withdrawn" else "resolved", outcome,
             str(resolution_text).strip(), actor.person_id, actor.acting_org_id, now,
             now, dispute_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=dispute["project_id"], actor_person_id=actor.person_id,
                           action="DISPUTE_RESOLVED", entity_type="dispute",
                           entity_id=dispute_id,
                           payload={"outcome": outcome,
                                    "independent_reviewer_person_id":
                                        dispute.get("independent_reviewer_person_id")})
    return get_dispute(store, actor, dispute_id)
