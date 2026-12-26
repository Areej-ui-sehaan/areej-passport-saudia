"""PR-14 Review assignment and item-level questions.

A review is assigned to a named person/organisation.  Questions are items,
not a single verdict: each keeps its category (missing evidence vs
substantive objection), the exact field and source clause, the next owner,
and its resolution with actor and time.  The preparer view therefore shows
one field at a time with reason, clause and next owner, while the reviewer
keeps the full history and can compare versions after resubmission
(`submissions.compare_revisions`).
"""
from __future__ import annotations

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import validation, missing_basis, concealed_not_found
from .util import new_id, now_iso

CATEGORIES = {"missing_evidence", "substantive_objection"}


def _review_or_404(store: Store, review_id) -> dict:
    row = store.q1("SELECT * FROM reviews WHERE id=?", (review_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _question_or_404(store: Store, question_id) -> dict:
    row = store.q1("SELECT * FROM review_questions WHERE id=?", (question_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _batch_for_revision(store, actor, revision_id) -> tuple[dict, dict]:
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    return dict(rev), batch


def assign_review(store: Store, actor: Actor, *, revision_id,
                  assignee_person_id, assignee_org_id=None, due_at=None) -> dict:
    rev, batch = _batch_for_revision(store, actor, revision_id)
    auth.check_action(store, actor, "review_assign", project_id=batch["project_id"])
    if not assignee_person_id or not str(assignee_person_id).strip():
        raise missing_basis("assignee_person_id")
    review_id = new_id("REVU")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO reviews(id,revision_id,assignee_person_id,"
            "assignee_org_id,status,assigned_by_person,due_at,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (review_id, revision_id, str(assignee_person_id).strip(),
             assignee_org_id or None, "assigned", actor.person_id,
             due_at or None, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="REVIEW_ASSIGNED", entity_type="review",
                           entity_id=review_id,
                           payload={"revision_id": revision_id,
                                    "assignee": str(assignee_person_id).strip()})
    return get_review(store, actor, review_id)


def add_question(store: Store, actor: Actor, *, review_id, category, message,
                 field_ref="", clause_ref="", next_owner_person_id=None,
                 next_owner_org_id=None) -> dict:
    review = _review_or_404(store, review_id)
    rev, batch = _batch_for_revision(store, actor, review["revision_id"])
    auth.check_action(store, actor, "review_question", project_id=batch["project_id"])
    category = (category or "").lower()
    if category not in CATEGORIES:
        raise validation("category must distinguish missing evidence from a "
                         "substantive objection.", allowed=sorted(CATEGORIES))
    if not message or not str(message).strip():
        raise missing_basis("message")
    qid = new_id("QST")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO review_questions(id,review_id,revision_id,category,"
            "field_ref,clause_ref,message,next_owner_person_id,next_owner_org_id,"
            "status,created_by_person,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (qid, review_id, review["revision_id"], category, field_ref or "",
             clause_ref or "", str(message).strip(), next_owner_person_id or None,
             next_owner_org_id or None, "open", actor.person_id, now_iso()))
        conn.execute("UPDATE reviews SET status='in_review' WHERE id=?", (review_id,))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="REVIEW_QUESTION_ADDED", entity_type="review_question",
                           entity_id=qid,
                           payload={"category": category, "field_ref": field_ref or "",
                                    "clause_ref": clause_ref or ""})
    return get_review(store, actor, review_id)


def resolve_question(store: Store, actor: Actor, *, question_id,
                     resolution_text, resolution_evidence_ref="") -> dict:
    q = _question_or_404(store, question_id)
    rev, batch = _batch_for_revision(store, actor, q["revision_id"])
    auth.check_action(store, actor, "review_resolve", project_id=batch["project_id"])
    if not resolution_text or not str(resolution_text).strip():
        raise missing_basis("resolution_text")
    if q["status"] == "resolved":
        raise validation("This question is already resolved; history is preserved "
                         "and cannot be rewritten.", code="QUESTION_ALREADY_RESOLVED")
    with store.tx() as conn:
        conn.execute(
            "UPDATE review_questions SET status='resolved', resolution_text=?, "
            "resolution_evidence_ref=?, resolved_by_person=?, resolved_at=? WHERE id=?",
            (str(resolution_text).strip(), resolution_evidence_ref or "",
             actor.person_id, now_iso(), question_id))
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM review_questions WHERE review_id=? AND "
            "status='open'", (q["review_id"],)).fetchone()["n"]
        if remaining == 0:
            conn.execute("UPDATE reviews SET status='completed' WHERE id=?",
                         (q["review_id"],))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="REVIEW_QUESTION_RESOLVED", entity_type="review_question",
                           entity_id=question_id,
                           payload={"resolution_evidence_ref":
                                    resolution_evidence_ref or ""})
    return get_review(store, actor, q["review_id"])


def _public_review(store: Store, review: dict) -> dict:
    out = dict(review)
    out["questions"] = [dict(r) for r in store.q(
        "SELECT * FROM review_questions WHERE review_id=? ORDER BY created_at, id",
        (review["id"],))]
    return out


def get_review(store: Store, actor: Actor, review_id) -> dict:
    review = _review_or_404(store, review_id)
    _batch_for_revision(store, actor, review["revision_id"])
    return _public_review(store, review)


def list_questions_for_revision(store: Store, actor: Actor, revision_id) -> list:
    """Preparer view: one field/order at a time with clause + next owner."""
    _batch_for_revision(store, actor, revision_id)
    rows = store.q("SELECT * FROM review_questions WHERE revision_id=? "
                   "ORDER BY created_at, id", (revision_id,))
    out = []
    for r in rows:
        d = dict(r)
        d["next_action"] = ("SUPPLY_EVIDENCE" if d["category"] == "missing_evidence"
                            else "RESPOND_TO_OBJECTION")
        out.append(d)
    return out
