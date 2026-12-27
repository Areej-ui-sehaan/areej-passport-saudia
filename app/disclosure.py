"""PR-27 restricted, shared and releasable fields (PRD 10 / 23, A09).

Three things stay separate:

* the **register** classifies fields per project (restricted / shared /
  releasable) with the authority for the classification;
* a **disclosure review** records who asked, the applicable procedure, the
  designated reviewer and their decision — a sensitive public-authority
  release needs a second, independent check;
* a **signed derivative** is built only from an approved review, records the
  authority for each omission and the identity of the original package, and
  can never claim original completeness.

Public-authority disclosures go to the designated reviewer, not to whoever
holds the file: the reviewer must be a different person from the requester
and must be the project's designated reviewer where one is named (ADR 32).
"""
from __future__ import annotations

import json

from . import auth, export_package, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso

PURPOSES = {"PUBLIC_AUTHORITY", "SHARED_REVIEW", "LIMITED_PARTNER"}
CLASSIFICATIONS = {"restricted", "shared", "releasable"}
DECISIONS = {"APPROVED", "REJECTED"}


def _review_or_404(store: Store, review_id) -> dict:
    row = store.q1("SELECT * FROM disclosure_reviews WHERE id=?", (review_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _person_with_org(store: Store, person_id, org_id=None):
    row = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
    if not row or row["status"] != "active":
        raise validation("The designated reviewer does not resolve to an active person.",
                         code="PERSON_UNRESOLVED",
                         designated_reviewer_person=person_id)
    memberships = store.q(
        "SELECT organisation_id, role FROM memberships WHERE person_id=? AND "
        "status='active'", (person_id,))
    if not memberships:
        raise validation("The designated reviewer has no active membership.",
                         code="PERSON_UNRESOLVED")
    if org_id and org_id not in {m["organisation_id"] for m in memberships}:
        raise validation("The designated reviewer is not a member of the receiving "
                         "organisation.", code="PERSON_ORG_MISMATCH")
    return dict(row), memberships


def _can_restrict(store: Store, person_id, org_id) -> bool:
    return bool(store.q1(
        "SELECT id FROM grants WHERE person_id=? AND organisation_id=? AND "
        "revoked_at IS NULL AND actions_json LIKE '%restricted_disclosure_access%'",
        (person_id, org_id)))


def _public(store: Store, row: dict) -> dict:
    out = dict(row)
    out["categories"] = json.loads(out.pop("categories_json") or "[]")
    out["status"] = out.get("status")
    return out


# -------------------------------------------------------------------- register
def define_field_classification(store: Store, actor: Actor, project_id, *,
                                field_ref, classification, reason="",
                                authority_ref="") -> dict:
    auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "disclosure_review", project_id=project_id)
    field_ref = str(field_ref or "").strip()
    if not field_ref or "." not in field_ref:
        raise validation("field_ref must be '<record_class>.<field>'.",
                         missing_field="field_ref")
    classification = (classification or "").lower()
    if classification not in CLASSIFICATIONS:
        raise validation("classification is not recognised.",
                         allowed=sorted(CLASSIFICATIONS))
    if not str(reason or "").strip():
        raise missing_basis("reason (basis for the classification)")
    if not str(authority_ref or "").strip():
        raise missing_basis("authority_ref (authority for the classification)")
    existing = store.q1("SELECT * FROM field_classifications WHERE project_id=? AND "
                        "field_ref=?", (project_id, field_ref))
    if existing:
        same = (existing["classification"] == classification
                and existing["reason"] == str(reason).strip()
                and existing["authority_ref"] == str(authority_ref).strip())
        if same:
            out = dict(existing)
            out["duplicate"] = True
            return out
        raise validation(
            "This field already carries a different classification; supersede it "
            "with a reviewed change rather than silently reclassifying.",
            code="CLASSIFICATION_CONFLICT", field_ref=field_ref)
    row_id = new_id("FCL")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO field_classifications(id,project_id,field_ref,classification,"
            "reason,authority_ref,defined_by_person,defined_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (row_id, project_id, field_ref, classification, str(reason).strip(),
             str(authority_ref).strip(), actor.person_id, actor.acting_org_id,
             now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="FIELD_CLASSIFIED", entity_type="field_classification",
                           entity_id=row_id,
                           payload={"field_ref": field_ref,
                                    "classification": classification,
                                    "authority_ref": str(authority_ref).strip()})
    out = dict(store.q1("SELECT * FROM field_classifications WHERE id=?", (row_id,)))
    out["duplicate"] = False
    return out


def list_field_classifications(store: Store, actor: Actor, project_id) -> list:
    auth.accessible_project_or_404(store, actor, project_id)
    # Materialise the pilot baseline register before listing, so an
    # unclassified contact field is never silently absent (PR-27).
    export_package._register(store, project_id)
    rows = store.q(
        "SELECT * FROM field_classifications WHERE project_id=? OR project_id IS NULL "
        "ORDER BY field_ref", (project_id,))
    return [dict(r) for r in rows]


def classification_map(store: Store, project_id) -> dict:
    return {r["field_ref"]: r for r in export_package._register(store, project_id)}


# ------------------------------------------------------------- review request
def request_disclosure(store: Store, actor: Actor, package_id, *, purpose,
                       authority_ref="", categories=None,
                       designated_reviewer_person, designated_reviewer_org=None) -> dict:
    package = export_package.get_package(store, actor, package_id)
    if package["profile"] != "FULL":
        raise validation("A derivative must be reviewed against a FULL package.",
                         code="DERIVATIVE_SOURCE_INVALID")
    auth.check_action(store, actor, "search", project_id=package["project_id"])
    purpose = (purpose or "").upper()
    if purpose not in PURPOSES:
        raise validation("purpose is not recognised.", allowed=sorted(PURPOSES))
    categories = sorted({str(c).upper() for c in (categories or [])})
    if not categories:
        categories = sorted(export_package.REDACTION_CATEGORIES)
    unknown = set(categories) - export_package.REDACTION_CATEGORIES
    if unknown:
        raise validation("Unknown omission categories.",
                         allowed=sorted(export_package.REDACTION_CATEGORIES))
    authority_ref = str(authority_ref or "").strip()
    if purpose == "PUBLIC_AUTHORITY" and not authority_ref:
        # The applicable procedure must be named; the service cannot infer it.
        raise missing_basis("authority_ref (applicable disclosure procedure)")
    reviewer, memberships = _person_with_org(store, designated_reviewer_person,
                                             designated_reviewer_org)
    reviewer_org = designated_reviewer_org or memberships[0]["organisation_id"]
    if reviewer["id"] == actor.person_id:
        raise ApiError(422, "REVIEWER_CANNOT_BE_REQUESTER",
                       "Disclosure review is a separate act from requesting it.",
                       next_actions=["NAME_ANOTHER_DESIGNATED_REVIEWER"])
    if not _can_restrict(store, reviewer["id"], reviewer_org):
        raise validation("The designated reviewer has no restricted-disclosure grant.",
                         code="REVIEWER_NOT_AUTHORISED",
                         designated_reviewer_person=reviewer["id"])
    # Where the project names a designated reviewer, only that party reviews.
    parties = {p["party_role"]: p for p in projects.party_map(store, package["project_id"])}
    designated = parties.get("designated_reviewer") or {}
    if designated.get("resolved"):
        if designated.get("person_id") and designated["person_id"] != reviewer["id"]:
            raise ApiError(422, "NOT_THE_DESIGNATED_REVIEWER",
                           "Public-authority disclosure is reviewed by the project's "
                           "designated reviewer.", next_actions=["ROUTE_TO_DESIGNATED_REVIEWER"])
        if designated.get("organisation_id") and \
                designated["organisation_id"] != reviewer_org:
            raise ApiError(422, "NOT_THE_DESIGNATED_REVIEWER",
                           "Public-authority disclosure is reviewed by the project's "
                           "designated reviewer.", next_actions=["ROUTE_TO_DESIGNATED_REVIEWER"])
    review_id = new_id("DRV")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO disclosure_reviews(id,package_id,requested_by_person,"
            "requested_by_org,purpose,authority_ref,categories_json,"
            "designated_reviewer_person,designated_reviewer_org,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?, 'requested', ?)",
            (review_id, package_id, actor.person_id, actor.acting_org_id, purpose,
             authority_ref, json.dumps(categories),
             reviewer["id"], reviewer_org, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=package["project_id"],
                           actor_person_id=actor.person_id,
                           action="DISCLOSURE_REVIEW_REQUESTED",
                           entity_type="disclosure_review", entity_id=review_id,
                           payload={"purpose": purpose, "categories": categories,
                                    "authority_ref": authority_ref,
                                    "package_id": package_id,
                                    "designated_reviewer": reviewer["id"]})
    return _public(store, _review_or_404(store, review_id))


def decide_disclosure(store: Store, actor: Actor, review_id, *, decision,
                      decision_ref="", second_check_person=None) -> dict:
    review = _review_or_404(store, review_id)
    package = export_package.get_package(store, actor, review["package_id"])
    auth.check_action(store, actor, "disclosure_review",
                      project_id=package["project_id"])
    if actor.person_id != review["designated_reviewer_person"]:
        raise ApiError(403, "NOT_THE_DESIGNATED_REVIEWER",
                       "Only the designated reviewer can decide this disclosure.",
                       next_actions=["ROUTE_TO_DESIGNATED_REVIEWER"])
    if review["status"] != "requested":
        raise validation("This disclosure review is already decided.",
                         code="REVIEW_ALREADY_DECIDED")
    decision = (decision or "").upper()
    if decision not in DECISIONS:
        raise validation("decision must be APPROVED or REJECTED.",
                         allowed=sorted(DECISIONS))
    decision_ref = str(decision_ref or "").strip()
    if not decision_ref:
        raise missing_basis("decision_ref (review record)")
    second = None
    if decision == "APPROVED" and review["purpose"] in {"PUBLIC_AUTHORITY",
                                                       "SHARED_REVIEW"}:
        second = str(second_check_person or "").strip()
        if not second:
            raise ApiError(422, "SECOND_CHECK_REQUIRED",
                           "A sensitive release needs an independent second check.",
                           next_actions=["ASSIGN_SECOND_CHECKER"])
        if second in {review["requested_by_person"], actor.person_id}:
            raise ApiError(422, "SECOND_CHECK_NOT_INDEPENDENT",
                           "The second checker must be independent of both the "
                           "requester and the reviewer.",
                           next_actions=["ASSIGN_SECOND_CHECKER"])
        _person_with_org(store, second)
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE disclosure_reviews SET status=?, decision_ref=?, "
            "decided_by_person=?, decided_by_org=?, decided_at=?, "
            "second_check_person=?, second_check_at=? WHERE id=?",
            ("approved" if decision == "APPROVED" else "rejected", decision_ref,
             actor.person_id, actor.acting_org_id, now, second,
             now if second else None, review_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=package["project_id"],
                           actor_person_id=actor.person_id,
                           action="DISCLOSURE_REVIEW_DECIDED",
                           entity_type="disclosure_review", entity_id=review_id,
                           payload={"decision": decision, "decision_ref": decision_ref,
                                    "second_check_person": second,
                                    "categories": json.loads(
                                        review["categories_json"] or "[]")})
    return _public(store, _review_or_404(store, review_id))


def build_derivative(store: Store, actor: Actor, review_id, *, as_of_seq=None) -> dict:
    review = _review_or_404(store, review_id)
    if review["status"] != "approved":
        raise validation("The disclosure review has not approved this derivative.",
                         code="DISCLOSURE_NOT_APPROVED")
    categories = json.loads(review["categories_json"] or "[]")
    package = export_package.build_package(
        store, actor, project_id=store.q1(
            "SELECT project_id FROM export_packages WHERE id=?",
            (review["package_id"],))["project_id"],
        as_of_seq=as_of_seq, profile="REDACTED",
        derivative_of_package_id=review["package_id"],
        redaction_categories=categories,
        authority_ref=review["authority_ref"],
        disclosure_review_id=review["id"])
    if review["derivative_package_id"] != package["package_id"]:
        # An approved review authorises one derivative identity; a rebuild is a
        # new package and the review must be recorded against it explicitly.
        with store.tx() as conn:
            conn.execute("UPDATE disclosure_reviews SET derivative_package_id=? "
                         "WHERE id=?", (package["package_id"], review["id"]))
    return package


def get_review(store: Store, actor: Actor, review_id) -> dict:
    review = _review_or_404(store, review_id)
    export_package.get_package(store, actor, review["package_id"])
    return _public(store, review)


def list_reviews(store: Store, actor: Actor, *, package_id) -> list:
    export_package.get_package(store, actor, package_id)
    rows = store.q("SELECT * FROM disclosure_reviews WHERE package_id=? "
                   "ORDER BY created_at, id", (package_id,))
    return [_public(store, dict(r)) for r in rows]
