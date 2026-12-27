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
from datetime import timedelta

from . import auth, export_package, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_dt, now_iso, parse_instant

PURPOSES = {"PUBLIC_AUTHORITY", "SHARED_REVIEW", "LIMITED_PARTNER"}
CLASSIFICATIONS = {"restricted", "shared", "releasable"}
DECISIONS = {"APPROVED", "REJECTED"}

#: The statutory clauses a public-authority release can rely on (PRD 23,
#: Right to Information record class: "Support exemptions, severability and
#: relevant third-party procedures under sections 8, 10 and 11").  A withheld
#: category must name one of these, so "restricted" never means "because we
#: said so".
RTI_CLAUSES = {
    "8(1)(a)": "sovereignty, integrity, security, strategic, scientific or "
               "economic interests of the State",
    "8(1)(b)": "publication forbidden by a court or tribunal",
    "8(1)(c)": "breach of the privilege of Parliament or a State legislature",
    "8(1)(d)": "commercial confidence, trade secret or intellectual property "
               "(unless a larger public interest warrants disclosure)",
    "8(1)(e)": "information held in a fiduciary relationship",
    "8(1)(f)": "information received in confidence from a foreign government",
    "8(1)(g)": "danger to the life or physical safety of any person",
    "8(1)(h)": "impediment to an investigation, apprehension or prosecution",
    "8(1)(i)": "Cabinet papers",
    "8(1)(j)": "personal information with no relationship to any public "
               "activity or interest",
    "9": "disclosure would infringe copyright",
}
#: s.8(2): a public-interest override that *releases* material instead of
#: withholding it.  It is a decision basis, never an exemption in its own right.
PUBLIC_INTEREST_CLAUSE = "8(2)"
SEVERABILITY_CLAUSE = "10"
THIRD_PARTY_CLAUSE = "11"
CAPACITIES = {"PUBLIC_INFORMATION_OFFICER", "RECORDS_OFFICER"}
SEVERABILITIES = {"FULL_RELEASE", "PARTIAL_RELEASE", "WITHHELD_IN_FULL"}
MARK_TREATMENTS = {"MARK_RECORDED_NOT_DETERMINATIVE", "MARK_SUPERSEDED_BY_CLAUSE"}
THIRD_PARTY_OUTCOMES = {"NO_OBJECTION", "OBJECTION", "WAIVED"}
#: s.11: written notice within five days, representation within ten days.
NOTICE_DAYS = 5
REPRESENTATION_DAYS = 10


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


def _exemption_rows(store: Store, review_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM disclosure_exemptions WHERE review_id=? ORDER BY category",
        (review_id,))]


def list_exemptions(store: Store, actor: Actor, review_id) -> list:
    """The exemptions a review relies on, so a reader can check the basis."""
    review = _review_or_404(store, review_id)
    export_package.get_package(store, actor, review["package_id"])
    return _exemption_rows(store, review_id)


def _third_party_rows(store: Store, review_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM disclosure_third_parties WHERE review_id=? "
        "ORDER BY organisation_id", (review_id,))]


def list_third_parties(store: Store, actor: Actor, review_id) -> list:
    review = _review_or_404(store, review_id)
    export_package.get_package(store, actor, review["package_id"])
    return _third_party_rows(store, review_id)


def _public(store: Store, row: dict) -> dict:
    out = dict(row)
    out["categories"] = json.loads(out.pop("categories_json") or "[]")
    out["decision_basis"] = json.loads(out.pop("decision_basis_json") or "[]")
    out["status"] = out.get("status")
    out["exemptions"] = _exemption_rows(store, row["id"])
    out["third_parties"] = _third_party_rows(store, row["id"])
    return out


def _clean_exemptions(exemptions, categories) -> tuple:
    """Split requested categories into withheld and released-by-override."""
    by_category = {}
    for item in exemptions or []:
        if not isinstance(item, dict):
            raise validation("Each exemption must be an object.")
        category = str(item.get("category") or "").strip().upper()
        if category not in categories:
            raise validation(
                "An exemption must name a category the review withholds.",
                code="EXEMPTION_NOT_IN_SCOPE", category=category)
        if category in by_category:
            raise validation("Duplicate exemption for a category.",
                             code="EXEMPTION_DUPLICATED", category=category)
        clause = str(item.get("clause") or "").strip()
        if clause not in RTI_CLAUSES:
            raise validation(
                "clause must be a Right to Information exemption the pilot "
                "supports.", code="RTI_CLAUSE_UNKNOWN", clause=clause,
                allowed=sorted(RTI_CLAUSES))
        basis = str(item.get("basis") or "").strip()
        if not basis:
            raise missing_basis(f"basis (why {category} falls under {clause})")
        override = bool(item.get("public_interest_override"))
        override_basis = str(item.get("override_basis") or "").strip()
        if override and not override_basis:
            # s.8(2) is a reasoned override, never a checkbox.
            raise missing_basis("override_basis (public interest under s.8(2))")
        by_category[category] = {"category": category, "clause": clause,
                                 "basis": basis,
                                 "public_interest_override": override,
                                 "override_basis": override_basis}
    return by_category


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
                       designated_reviewer_person, designated_reviewer_org=None,
                       exemptions=None, third_parties=None) -> dict:
    package = export_package.get_package(store, actor, package_id)
    if package["profile"] != "FULL":
        raise validation("A derivative must be reviewed against a FULL package.",
                         code="DERIVATIVE_SOURCE_INVALID")
    auth.check_action(store, actor, "search", project_id=package["project_id"])
    purpose = (purpose or "").upper()
    if purpose not in PURPOSES:
        raise validation("purpose is not recognised.", allowed=sorted(PURPOSES))
    # ``None`` means "the pilot's default omission set"; an explicit empty
    # list means "release everything" - the s.10 full-release case.
    if categories is None:
        categories = sorted(export_package.REDACTION_CATEGORIES)
    categories = sorted({str(c).upper() for c in categories})
    unknown = set(categories) - export_package.REDACTION_CATEGORIES
    if unknown:
        raise validation("Unknown omission categories.",
                         allowed=sorted(export_package.REDACTION_CATEGORIES))
    authority_ref = str(authority_ref or "").strip()
    if purpose == "PUBLIC_AUTHORITY" and not authority_ref:
        # The applicable procedure must be named; the service cannot infer it.
        raise missing_basis("authority_ref (applicable disclosure procedure)")
    # PRD 23 (Public-authority disclosure): every withheld category names the
    # exemption it relies on, and a s.8(2) public-interest override releases
    # the material rather than withholding it.
    exemption_by_category = _clean_exemptions(exemptions, set(categories))
    if purpose == "PUBLIC_AUTHORITY":
        missing = [category for category in categories
                   if category not in exemption_by_category]
        if missing:
            raise validation(
                "A public-authority disclosure must name the exemption each "
                "withheld category relies on.", code="EXEMPTION_REQUIRED",
                categories=missing, allowed_clauses=sorted(RTI_CLAUSES))
    released_by_override = sorted(
        category for category, item in exemption_by_category.items()
        if item["public_interest_override"])
    withheld_categories = sorted(set(categories) - set(released_by_override))
    third_parties = [str(org).strip() for org in (third_parties or []) if str(org).strip()]
    third_party_procedure = "NOTICE_SERVED" if third_parties else "NONE_RECORDED"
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
    project_id = package["project_id"]
    party_orgs = {p["organisation_id"] for p in projects.party_map(store, project_id)
                  if p.get("organisation_id")}
    for org_id in third_parties:
        if org_id not in party_orgs:
            raise validation(
                "A third party must be a party of the project whose information "
                "is at issue.", code="THIRD_PARTY_UNKNOWN", organisation_id=org_id)
        if org_id == reviewer_org:
            raise validation(
                "The receiving authority cannot also be the third party.",
                code="THIRD_PARTY_IS_REVIEWER", organisation_id=org_id)
        if org_id == actor.acting_org_id:
            raise validation("Notice is not served on the requester.",
                             code="THIRD_PARTY_IS_REQUESTER",
                             organisation_id=org_id)
    # Which parties the pilot can *see* carry information relating to someone
    # other than the requester.  The requester may still record that no
    # third-party procedure applies; that assertion is then part of the
    # decision basis rather than an invisible default.
    detected = sorted(party_orgs - {actor.acting_org_id, reviewer_org})
    capacity = ("PUBLIC_INFORMATION_OFFICER" if purpose == "PUBLIC_AUTHORITY"
                else "RECORDS_OFFICER")
    review_id = new_id("DRV")
    now = now_iso()
    representation_due = (now_dt() + timedelta(days=REPRESENTATION_DAYS)).isoformat(
        timespec="seconds").replace("+00:00", "Z")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO disclosure_reviews(id,package_id,requested_by_person,"
            "requested_by_org,purpose,authority_ref,categories_json,"
            "designated_reviewer_person,designated_reviewer_org,status,"
            "reviewer_capacity,third_party_procedure,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?, 'requested',?,?,?)",
            (review_id, package_id, actor.person_id, actor.acting_org_id, purpose,
             authority_ref, json.dumps(withheld_categories),
             reviewer["id"], reviewer_org, capacity, third_party_procedure, now))
        for category, item in sorted(exemption_by_category.items()):
            conn.execute(
                "INSERT INTO disclosure_exemptions(id,review_id,category,clause,"
                "basis,public_interest_override,override_basis,recorded_by_person,"
                "recorded_by_org,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (new_id("DEX"), review_id, category, item["clause"],
                 item["basis"], 1 if item["public_interest_override"] else 0,
                 item["override_basis"], reviewer["id"], reviewer_org, now))
        for index, org_id in enumerate(third_parties):
            conn.execute(
                "INSERT INTO disclosure_third_parties(id,review_id,"
                "organisation_id,notice_ref,notice_served_at,"
                "representation_due_at,created_at) VALUES(?,?,?,?,?,?,?)",
                (new_id("DTP"), review_id, org_id,
                 f"RTI s.11 notice {review_id}/{index + 1}", now,
                 representation_due, now))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="DISCLOSURE_REVIEW_REQUESTED",
                           entity_type="disclosure_review", entity_id=review_id,
                           payload={"purpose": purpose,
                                    "categories": withheld_categories,
                                    "released_by_override": released_by_override,
                                    "authority_ref": authority_ref,
                                    "package_id": package_id,
                                    "designated_reviewer": reviewer["id"],
                                    "reviewer_capacity": capacity,
                                    "third_party_procedure": third_party_procedure,
                                    "third_parties": third_parties,
                                    "third_parties_detected": detected})
    out = _public(store, _review_or_404(store, review_id))
    out["released_by_override"] = released_by_override
    out["third_parties_detected"] = detected
    return out


def decide_disclosure(store: Store, actor: Actor, review_id, *, decision,
                      decision_ref="", second_check_person=None,
                      severability=None, severability_refusal="",
                      override_clause="", override_basis="",
                      mark_treatment=None) -> dict:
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
    now_dt_value = now_dt()
    now = now_iso()
    third_parties = _third_party_rows(store, review["id"])
    objections = [row for row in third_parties
                  if row["representation_outcome"] == "OBJECTION"]
    marked = [row for row in third_parties if row["confidentiality_mark"]]
    if decision == "APPROVED" and review["purpose"] == "PUBLIC_AUTHORITY":
        # s.11: notice, a representation window and a decision that considers
        # the representation - a release before the window closes is refused.
        for row in third_parties:
            if row["responded_at"] or row["waived_reason"]:
                continue
            if row["representation_due_at"] and parse_instant(
                    row["representation_due_at"], "representation_due_at") > now_dt_value:
                raise ApiError(422, "THIRD_PARTY_WINDOW_OPEN",
                               "A third party's representation window is still "
                               "open; the decision must wait for it or record a "
                               "waiver.",
                               next_actions=["WAIT_FOR_REPRESENTATION_OR_WAIVER"],
                               organisation_id=row["organisation_id"],
                               representation_due_at=row["representation_due_at"])
        if objections:
            override_clause = str(override_clause or "").strip()
            override_basis = str(override_basis or "").strip()
            if (override_clause not in RTI_CLAUSES
                    and override_clause != PUBLIC_INTEREST_CLAUSE) or not override_basis:
                # An objection is not a veto: it is answered on the statute.
                raise validation(
                    "A third-party objection is answered by citing the clause "
                    "and the reasons for releasing anyway.",
                    code="OBJECTION_OVERRIDE_REQUIRED",
                    objecting_organisations=sorted(
                        row["organisation_id"] for row in objections),
                    allowed_clauses=sorted(RTI_CLAUSES)
                    + [PUBLIC_INTEREST_CLAUSE])
        if marked:
            mark_treatment = str(mark_treatment or "").strip().upper()
            if mark_treatment not in MARK_TREATMENTS:
                # PRD 23: a private contractor's confidentiality mark is not an
                # automatic veto or release.
                raise validation(
                    "A confidentiality mark must be recorded with its clause-based "
                    "treatment; the mark alone decides nothing.",
                    code="MARK_IS_NOT_A_DECISION",
                    marked_organisations=sorted(
                        row["organisation_id"] for row in marked),
                    allowed=sorted(MARK_TREATMENTS))
            override_clause = str(override_clause or "").strip()
            if (mark_treatment == "MARK_SUPERSEDED_BY_CLAUSE"
                    and override_clause not in RTI_CLAUSES
                    and override_clause != PUBLIC_INTEREST_CLAUSE):
                raise validation(
                    "Superseding a mark needs the clause the release relies on.",
                    code="OVERRIDE_CLAUSE_REQUIRED",
                    allowed_clauses=sorted(RTI_CLAUSES))
        # s.10: severability - release what may be released, withhold only the
        # exempt part, and say so when no part can be severed.
        withheld = json.loads(review["categories_json"] or "[]")
        severability = (str(severability or "").strip().upper()
                        or ("PARTIAL_RELEASE" if withheld else "FULL_RELEASE"))
        if severability not in SEVERABILITIES:
            raise validation("severability is not recognised.",
                             allowed=sorted(SEVERABILITIES))
        severability_refusal = str(severability_refusal or "").strip()
        if severability == "FULL_RELEASE" and withheld:
            raise validation(
                "A full release cannot also withhold categories.",
                code="SEVERABILITY_MISMATCH", withheld=withheld)
        if severability == "PARTIAL_RELEASE" and not withheld:
            raise validation(
                "A partial release must name the part it withholds.",
                code="SEVERABILITY_MISMATCH", withheld=[])
        if severability == "WITHHELD_IN_FULL" and not severability_refusal:
            # The PRD asks for severability to be *supported*, so refusing to
            # sever is a reasoned decision, never a default.
            raise validation(
                "Withholding the whole record requires the reason severance is "
                "not possible.", code="SEVERABILITY_REASON_REQUIRED")
    basis = {
        "severability": severability if review["purpose"] == "PUBLIC_AUTHORITY"
        and decision == "APPROVED" else "",
        "severability_clause": SEVERABILITY_CLAUSE,
        "severability_refusal": severability_refusal,
        "third_party_clause": THIRD_PARTY_CLAUSE,
        "third_party_procedure": review["third_party_procedure"] or "NONE_RECORDED",
        "third_party_outcomes": [
            {"organisation_id": row["organisation_id"],
             "outcome": row["representation_outcome"],
             "confidentiality_mark": bool(row["confidentiality_mark"])}
            for row in third_parties],
        "override_clause": str(override_clause or "").strip(),
        "override_basis": str(override_basis or "").strip(),
        "mark_treatment": str(mark_treatment or "").strip().upper(),
        "exemptions": [{"category": row["category"], "clause": row["clause"],
                        "public_interest_override": bool(
                            row["public_interest_override"])}
                       for row in _exemption_rows(store, review["id"])],
    }
    with store.tx() as conn:
        conn.execute(
            "UPDATE disclosure_reviews SET status=?, decision_ref=?, "
            "decided_by_person=?, decided_by_org=?, decided_at=?, "
            "second_check_person=?, second_check_at=?, severability=?, "
            "severability_refusal=?, override_clause=?, override_basis=?, "
            "mark_treatment=?, decision_basis_json=? WHERE id=?",
            ("approved" if decision == "APPROVED" else "rejected", decision_ref,
             actor.person_id, actor.acting_org_id, now, second,
             now if second else None, basis["severability"],
             severability_refusal, basis["override_clause"],
             basis["override_basis"], basis["mark_treatment"],
             json.dumps(basis, sort_keys=True), review_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=package["project_id"],
                           actor_person_id=actor.person_id,
                           action="DISCLOSURE_REVIEW_DECIDED",
                           entity_type="disclosure_review", entity_id=review_id,
                           payload={"decision": decision, "decision_ref": decision_ref,
                                    "second_check_person": second,
                                    "severability": basis["severability"],
                                    "override_clause": basis["override_clause"],
                                    "mark_treatment": basis["mark_treatment"],
                                    "third_party_outcomes": basis[
                                        "third_party_outcomes"],
                                    "categories": json.loads(
                                        review["categories_json"] or "[]")})
    return _public(store, _review_or_404(store, review_id))


def _third_party_or_404(store: Store, review_id, organisation_id) -> dict:
    row = store.q1("SELECT * FROM disclosure_third_parties WHERE review_id=? AND "
                   "organisation_id=?", (review_id, organisation_id))
    if not row:
        raise concealed_not_found()
    return dict(row)

def _require_third_party_actor(store: Store, actor: Actor, review: dict,
                               organisation_id) -> dict:
    if actor.acting_org_id != organisation_id:
        raise ApiError(403, "NOT_THE_THIRD_PARTY",
                       "Only the organisation served with notice can answer it.",
                       next_actions=["ASK_SERVED_ORGANISATION"],
                       organisation_id=organisation_id)
    if review["status"] != "requested":
        raise validation("This disclosure review is already decided.",
                         code="REVIEW_ALREADY_DECIDED")
    return _third_party_or_404(store, review["id"], organisation_id)


def record_third_party_representation(store: Store, actor: Actor, review_id,
                                      organisation_id, *, representation_ref,
                                      outcome, basis="",
                                      confidentiality_mark=False) -> dict:
    """s.11: the third party's representation before the decision."""
    review = _review_or_404(store, review_id)
    export_package.get_package(store, actor, review["package_id"])
    row = _require_third_party_actor(store, actor, review, organisation_id)
    if row["responded_at"]:
        raise validation("This third party has already answered the notice.",
                         code="REPRESENTATION_ALREADY_RECORDED")
    outcome = str(outcome or "").upper()
    if outcome not in {"NO_OBJECTION", "OBJECTION"}:
        raise validation("outcome must be NO_OBJECTION or OBJECTION.",
                         allowed=["NO_OBJECTION", "OBJECTION"])
    representation_ref = str(representation_ref or "").strip()
    if not representation_ref:
        raise missing_basis("representation_ref")
    basis = str(basis or "").strip()
    if outcome == "OBJECTION" and not basis:
        raise missing_basis("basis (the objection, under a named clause)")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE disclosure_third_parties SET representation_ref=?, "
            "representation_outcome=?, objection_basis=?, confidentiality_mark=?,"
            " responded_at=? WHERE id=?",
            (representation_ref, outcome, basis,
             1 if confidentiality_mark else 0, now, row["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=store.q1(
                               "SELECT project_id FROM export_packages WHERE id=?",
                               (review["package_id"],))["project_id"],
                           actor_person_id=actor.person_id,
                           action="DISCLOSURE_THIRD_PARTY_REPRESENTATION",
                           entity_type="disclosure_third_party",
                           entity_id=row["id"],
                           payload={"review_id": review_id,
                                    "outcome": outcome,
                                    "representation_ref": representation_ref,
                                    "confidentiality_mark": bool(confidentiality_mark)})
    return _third_party_or_404(store, review_id, organisation_id)


def waive_third_party_notice(store: Store, actor: Actor, review_id,
                             organisation_id, *, reason="") -> dict:
    """A served organisation may waive its representation window in writing."""
    review = _review_or_404(store, review_id)
    export_package.get_package(store, actor, review["package_id"])
    row = _require_third_party_actor(store, actor, review, organisation_id)
    if row["responded_at"]:
        raise validation("This third party has already answered the notice.",
                         code="REPRESENTATION_ALREADY_RECORDED")
    reason = str(reason or "").strip()
    if not reason:
        raise missing_basis("reason (written waiver)")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE disclosure_third_parties SET representation_outcome='WAIVED',"
            " waived_reason=?, responded_at=? WHERE id=?",
            (reason, now, row["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=store.q1(
                               "SELECT project_id FROM export_packages WHERE id=?",
                               (review["package_id"],))["project_id"],
                           actor_person_id=actor.person_id,
                           action="DISCLOSURE_THIRD_PARTY_WAIVED",
                           entity_type="disclosure_third_party",
                           entity_id=row["id"],
                           payload={"review_id": review_id, "reason": reason})
    return _third_party_or_404(store, review_id, organisation_id)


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
