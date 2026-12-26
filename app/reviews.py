"""PR-14 Review assignment and item-level questions.

A review is assigned to a named person/organisation.  Questions are items,
not a single verdict: each keeps its category (missing evidence vs
substantive objection), the exact field and source clause, the next owner,
and its resolution with actor and time.  The preparer view therefore shows
one field at a time with reason, clause and next owner, while the reviewer
keeps the full history and can compare versions after resubmission
(`submissions.compare_revisions`).  Identity binding (ADR 19): the
assignee must resolve to a real person independent of the preparer;
only the assignee raises questions; the asker never resolves their own
question and a named next owner is its only resolver.
"""
from __future__ import annotations

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_iso, parse_instant, iso_z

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


def _active_person_id(store, person_id, *, code, field):
    """Mirror cases._validate_responsible_person (PR-05): a named person
    must be a real, active person with an active membership — a bare
    string is never stored as fact (ADR 19)."""
    pid = str(person_id or "").strip() or None
    if pid is None:
        return None
    person = store.q1("SELECT status FROM persons WHERE id=?", (pid,))
    member = store.q1("SELECT id FROM memberships WHERE person_id=? "
                      "AND status='active' LIMIT 1", (pid,))
    if not person or person["status"] != "active" or not member:
        raise validation(f"{field} does not resolve to an active person "
                         "with an active membership.", code=code,
                         **{field: pid})
    return pid


def _check_membership(store, person_id, org_id):
    member = store.q1("SELECT id FROM memberships WHERE person_id=? "
                      "AND organisation_id=? AND status='active'",
                      (person_id, org_id))
    if member is None:
        raise validation("assignee_org_id is not an organisation the "
                         "assignee actively belongs to.",
                         code="ASSIGNEE_ORG_MISMATCH",
                         assignee_person_id=person_id,
                         assignee_org_id=org_id)


def _due_at(value):
    """due_at is an instant, not free text (ADR 19): an explicit offset
    is required and the value normalised to UTC; a past instant is a
    meaningful overdue marker, unlike tracking facts (PR-13)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return iso_z(parse_instant(value, "due_at"))


def assign_review(store: Store, actor: Actor, *, revision_id,
                  assignee_person_id, assignee_org_id=None, due_at=None) -> dict:
    rev, batch = _batch_for_revision(store, actor, revision_id)
    if rev["revision_no"] != batch["current_revision_no"]:
        # Fresh reviews belong to the current version (ADR 19); earlier
        # versions stay comparable via compare_revisions, not re-reviewable.
        raise ApiError(409, "REVISION_SUPERSEDED",
                       "Reviews are assigned to the current revision.",
                       revision_id=revision_id,
                       current_revision_no=batch["current_revision_no"])
    auth.check_action(store, actor, "review_assign", project_id=batch["project_id"])
    if not assignee_person_id or not str(assignee_person_id).strip():
        raise missing_basis("assignee_person_id")
    assignee_pid = _active_person_id(store, assignee_person_id,
                                     code="ASSIGNEE_UNRESOLVED",
                                     field="assignee_person_id")
    org = str(assignee_org_id or "").strip() or None
    if org:
        _check_membership(store, assignee_pid, org)
    if assignee_pid == actor.person_id:
        raise validation("The assigner cannot assign the review to "
                         "themselves.", code="REVIEW_SELF_ASSIGNMENT",
                         assignee_person_id=assignee_pid)
    preparers = {rev["created_by_person"], batch["created_by_person"],
                 batch["responsible_person_id"]} - {None, ""}
    if assignee_pid in preparers:
        raise validation("The preparer of a revision cannot review it.",
                         code="REVIEWER_IS_PREPARER",
                         assignee_person_id=assignee_pid)
    due = _due_at(due_at)
    # One active review per revision (ADR 19): an identical retry
    # returns the existing review; a second assignee conflicts.
    active = store.q1("SELECT * FROM reviews WHERE revision_id=? AND "
                      "status<>'completed' ORDER BY created_at, id LIMIT 1",
                      (revision_id,))
    if active is not None:
        if (active["assignee_person_id"] == assignee_pid
                and (active["assignee_org_id"] or None) == org):
            out = get_review(store, actor, active["id"])
            out["duplicate"] = True
            return out
        raise validation("An active review already exists for this "
                         "revision.", code="REVIEW_ALREADY_ACTIVE",
                         active_review_id=active["id"],
                         active_assignee_person_id=
                         active["assignee_person_id"])
    review_id = new_id("REVU")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO reviews(id,revision_id,assignee_person_id,"
            "assignee_org_id,status,assigned_by_person,due_at,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (review_id, revision_id, assignee_pid, org, "assigned",
             actor.person_id, due, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="REVIEW_ASSIGNED", entity_type="review",
                           entity_id=review_id,
                           payload={"revision_id": revision_id,
                                    "assignee": assignee_pid})
    out = get_review(store, actor, review_id)
    out["duplicate"] = False
    return out


def add_question(store: Store, actor: Actor, *, review_id, category, message,
                 field_ref="", clause_ref="", next_owner_person_id=None,
                 next_owner_org_id=None) -> dict:
    review = _review_or_404(store, review_id)
    rev, batch = _batch_for_revision(store, actor, review["revision_id"])
    # Identity binding (ADR 19): only the named assignee conducts the
    # review — checked before the mandate so no breadth of grant lets
    # another person raise questions in the reviewer's name.
    if actor.person_id != review["assignee_person_id"]:
        raise validation("Only the assigned reviewer may raise questions "
                         "on this review.", code="NOT_REVIEW_ASSIGNEE",
                         review_id=review_id,
                         assignee_person_id=review["assignee_person_id"])
    if review["status"] == "completed":
        raise validation("This review is completed; further questions "
                         "belong to a new assignment.",
                         code="REVIEW_COMPLETED", review_id=review_id)
    auth.check_action(store, actor, "review_question", project_id=batch["project_id"])
    category = (category or "").lower()
    if category not in CATEGORIES:
        raise validation("category must distinguish missing evidence from a "
                         "substantive objection.", allowed=sorted(CATEGORIES))
    if not message or not str(message).strip():
        raise missing_basis("message")
    # Preparer-actionable completeness (ADR 19): the single field at
    # issue, the source clause and a named next owner.
    field = str(field_ref or "").strip()
    if not field:
        raise missing_basis("field_ref")
    clause = str(clause_ref or "").strip()
    if not clause:
        raise missing_basis("clause_ref")
    owner_person = str(next_owner_person_id or "").strip() or None
    owner_org = str(next_owner_org_id or "").strip() or None
    if not owner_person and not owner_org:
        raise missing_basis("next_owner")
    if owner_person:
        owner_person = _active_person_id(
            store, owner_person, code="NEXT_OWNER_UNRESOLVED",
            field="next_owner_person_id")
    if owner_org and store.q1("SELECT id FROM organisations WHERE id=?",
                              (owner_org,)) is None:
        raise validation("next_owner_org_id does not resolve to an "
                         "organisation.", code="NEXT_OWNER_ORG_UNKNOWN",
                         next_owner_org_id=owner_org)
    # Lost-response retry of the identical open item returns it (ADR 19).
    dup = store.q1(
        "SELECT id FROM review_questions WHERE review_id=? AND "
        "status='open' AND category=? AND field_ref=? AND clause_ref=? "
        "AND message=? AND next_owner_person_id IS ? AND "
        "next_owner_org_id IS ? ORDER BY created_at, id LIMIT 1",
        (review_id, category, field, clause, str(message).strip(),
         owner_person, owner_org))
    if dup is not None:
        out = get_review(store, actor, review_id)
        out["duplicate"] = True
        out["duplicate_question_id"] = dup["id"]
        return out
    qid = new_id("QST")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO review_questions(id,review_id,revision_id,category,"
            "field_ref,clause_ref,message,next_owner_person_id,next_owner_org_id,"
            "status,created_by_person,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (qid, review_id, review["revision_id"], category, field, clause,
             str(message).strip(), owner_person, owner_org, "open",
             actor.person_id, now_iso()))
        conn.execute("UPDATE reviews SET status='in_review' WHERE id=?", (review_id,))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="REVIEW_QUESTION_ADDED", entity_type="review_question",
                           entity_id=qid,
                           payload={"category": category, "field_ref": field,
                                    "clause_ref": clause})
    out = get_review(store, actor, review_id)
    out["duplicate"] = False
    return out


def resolve_question(store: Store, actor: Actor, *, question_id,
                     resolution_text, resolution_evidence_ref="") -> dict:
    q = _question_or_404(store, question_id)
    rev, batch = _batch_for_revision(store, actor, q["revision_id"])
    # Resolution identity binding (ADR 19): the asker never resolves
    # their own question, and a named next-owner person is the only
    # resolver — checked before the mandate (see add_question).
    if actor.person_id == q["created_by_person"]:
        raise validation("The person who raised a question cannot "
                         "resolve it; the next owner records the "
                         "resolution.", code="QUESTION_ASKER_CANNOT_RESOLVE",
                         question_id=question_id)
    if q["next_owner_person_id"] and \
            actor.person_id != q["next_owner_person_id"]:
        raise validation("This question is owned by its named next "
                         "owner.", code="NOT_NEXT_OWNER",
                         question_id=question_id,
                         next_owner_person_id=q["next_owner_person_id"])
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
    # Insertion order (rowid), not the random id: same-second questions
    # must read back in the order they were raised (ADR 19).
    out["questions"] = [dict(r) for r in store.q(
        "SELECT * FROM review_questions WHERE review_id=? "
        "ORDER BY created_at, rowid",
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
                   "ORDER BY created_at, rowid", (revision_id,))
    out = []
    for r in rows:
        d = dict(r)
        d["next_action"] = ("SUPPLY_EVIDENCE" if d["category"] == "missing_evidence"
                            else "RESPOND_TO_OBJECTION")
        out.append(d)
    return out
