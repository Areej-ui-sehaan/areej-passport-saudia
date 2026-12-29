"""PR-41: the minimum production decision record, and gate evidence by owner.

The PRD's §32 asks for two things that are easy to mistake for reporting:

1. **one row per required decision**, carrying the legal entity, acting role,
   decision type, verified source, controlling clause, physical scope, reporting
   basis, effective time, current validity, open conditions, receiver evidence
   mode, status reason and next reviewer — with every row referencing the same
   current proposal *or* an explicitly applicable standing determination, and a
   single mandatory row with unknown status preventing a positive external
   summary;
2. **gate evidence by owner** — G1…G5, each with the accountable reviewer who
   may sign it and the record that gate requires.

Two failure modes motivate the shape:

* A sentence beats a table when nobody has to be accountable for it.  "Site,
  network and receiver are in order" is a sentence; the reviewer who wrote it
  cannot be found a year later, and the receiver line may be missing while the
  site line is repeated.  So the record is one row per decision, with a
  `next_reviewer_role` on the row itself: the gap is assigned, not narrated.
* The example in the PRD is the test: a reviewer who sees a current site consent,
  a network agreement and a missing receiver obligation must see the two
  approvals *beside* the missing record, and the next task must belong to the
  reviewer who can verify **receiver** scope.  Asking the contractor to upload
  the site consent again does not resolve that gap — so a row satisfies only its
  own obligation, and `external_summary` names the remedy per row rather than one
  generic "more evidence required".

The record never becomes a permission.  It reports what is on file, against the
same proposal, and says what is missing; the decision to discharge remains the
one PR-34's assessment and the authority's own instruments describe.
"""
from __future__ import annotations

import json

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import iso_z, new_id, now_dt, now_iso, parse_instant

#: The decisions every case must be able to show a row for.  The receiver is a
#: required decision in its own right: PRD §32 makes "missing receiver record"
#: a distinct gap, not a footnote on the site consent.
REQUIRED_DECISIONS = ("site", "network", "destination")

#: The row's thirteen fields, named once so the report, the CLI and the tests
#: cannot drift.  Every one is a recorded value or an explicit `UNKNOWN`.
RECORD_FIELDS = (
    "legal_entity",            # the organisation that holds the decision
    "acting_role",             # the role it acted in (a party role)
    "decision_type",           # consent / network agreement / receiver acceptance …
    "verified_source",         # {kind, id, verified} of the document behind it
    "controlling_clause",      # the clause or condition that controls the decision
    "physical_scope",          # parcel, point, phase, stream
    "reporting_basis",         # the basis on which the quantity is reported
    "effective_time",          # from (and to) when the decision speaks
    "current_validity",        # CURRENT / EXPIRED / NOT_YET_EFFECTIVE at `at`
    "open_conditions",         # unmet conditions carried by the decision
    "receiver_evidence_mode",  # how the receiver's acceptance arrives
    "status_reason",           # why the row has the status it has
    "next_reviewer",           # who owns the remaining work on this row
)

DECISION_TYPES = ("CONSENT", "NETWORK_AGREEMENT", "RECEIVER_ACCEPTANCE",
                  "EXEMPTION", "VERIFIED_INAPPLICABLE")

RECEIVER_MODES = ("RECEIVER_LETTER", "JOINT_SIGNATURE", "PORTAL_ACKNOWLEDGEMENT",
                  "WEIGHBRIDGE_SLIP", "NONE_RECORDED")

SOURCE_KINDS = ("instrument", "decision", "evidence_doc", "scope_finding")

#: The role that can close a gap on each obligation.  This is the whole point of
#: the "next task" field: a missing receiver record belongs to the receiver, and
#: cannot be closed by re-uploading a site consent.
NEXT_REVIEWER = {
    "site": "ehs_lead",
    "network": "network_controller",
    "destination": "destination_operator",
}

#: What actually closes a missing row.  Keeping the remedy per obligation means a
#: reader cannot be told "supply evidence" and left to guess which evidence.
REMEDY = {
    "site": {"action": "OBTAIN_CURRENT_SITE_CONSENT",
             "satisfied_by": "a current consent or exemption order for this "
                             "site, scoped to this phase and stream",
             "not_satisfied_by": ["a network agreement",
                                  "the receiver's letter"]},
    "network": {"action": "OBTAIN_CURRENT_NETWORK_BASIS",
                "satisfied_by": "a network agreement or a verified "
                                "inapplicability for this connection",
                "not_satisfied_by": ["the site consent",
                                     "a receiver acknowledgement"]},
    "destination": {"action": "VERIFY_RECEIVER_SCOPE",
                    "satisfied_by": "a receiver acceptance for this receiving "
                                    "point, or a verified statement that the "
                                    "receiver obligation does not arise",
                    "not_satisfied_by": ["another upload of the site consent",
                                         "the network agreement",
                                         "asking the contractor for the same "
                                         "documents again"]},
}

#: What a row may report.  `UNKNOWN` is a placeholder row, never a stored status:
#: a stored row always knows what it is, even when what it is is `NOT_CURRENT`.
STATUSES = ("APPROVED_ON_RECORD", "CONDITIONAL", "NOT_CURRENT", "UNKNOWN")

#: G1–G5, each with the roles that may sign it and the record it demands.  The
#: signer list is the "accountable reviewer" column of the PRD; the items are its
#: "required record" column, as data, so a gate cannot pass on a summary.
GATES = {
    "G1": {
        "name": "discovery",
        # Party roles, resolved against the project: the site's EHS lead and the
        # holder that speaks for the site legally.  Two signatures, two people.
        "signers": ("ehs_lead", "consent_holder"),
        "signer_kind": "party",
        # G1's six facts live in a discovery record (PR-42); the gate cites it
        # rather than accepting six words in its place.
        "requires_refs": True,
        "accountable": "Site EHS lead and authorised legal reviewer",
        "items": ("current_holding_entity", "phase", "operative_instruments",
                  "exemption_basis", "receiver_mode", "accepted_reporting_route"),
    },
    "G2": {
        "name": "core workflow",
        "signers": ("contractor_signatory", "contractor_preparer"),
        "signer_kind": "app_role",
        # G2's eight items are executed artefacts (PR-43): a workflow record
        # carries A14–A18's results, the mapping set, the date tests and the
        # reconciliation, and the gate cites it.
        "requires_refs": True,
        "accountable": "Product and engineering leads",
        "items": ("a14_result", "a15_result", "a16_result", "a17_result",
                  "a18_result", "field_mappings", "effective_date_tests",
                  "double_entry_reconciliation"),
    },
    "G3": {
        "name": "signed history",
        "signers": ("records_officer",),
        "signer_kind": "app_role",
        "accountable": "Independent records reviewer",
        "items": ("a19_result", "verified_native_document",
                  "deliberately_incomplete_package", "proof_history_survives_withdrawal"),
        # G3's items are examinations of this archive (PR-44); the gate cites
        # the record that says what they found.
        "requires_refs": True,
        "independent_of_preparer": True,
    },
    "G4": {
        "name": "shadow observation",
        "signers": ("org_admin", "utility_decision_officer"),
        "signer_kind": "app_role",
        "accountable": "Security, privacy and duty owners",
        "items": ("a20_result", "a21_result", "contact_drill",
                  "applicable_notification_clocks", "language_comprehension",
                  "availability_fallback", "unresolved_issues_register"),
        # G4's items are observations of the running arrangements (PR-45); the
        # gate cites the record that says what the observation saw.
        "requires_refs": True,
    },
    "G5": {
        "name": "next project",
        "signers": ("utility_decision_officer", "records_officer"),
        "signer_kind": "app_role",
        "accountable": "Buyer and receiving reviewer",
        "items": ("case_counts_by_participation_mode", "measured_burden",
                  "price_realised", "next_project_policy_approval"),
        # G5's items are observations of what a project delivered and what the
        # next one will run under (PR-46); the gate cites that record.
        "requires_refs": True,
    },
}

GATE_ORDER = ("G1", "G2", "G3", "G4", "G5")

#: The acceptances that must be re-run with every affected release, and before a
#: new state or a materially different receiver is activated (PRD §32).  Naming
#: the module that replays each one keeps the rule executable rather than
#: aspirational.
RERUN_ACCEPTANCES = {
    "A14": {"row": "PR-33", "replay": "python3 -m app.authority instruments",
            "subject": "instrument scope and validity"},
    "A15": {"row": "PR-34", "replay": "python3 -m app.authority scope",
            "subject": "site, network and destination obligations"},
    "A16": {"row": "PR-35", "replay": "python3 -m app.quantities a16",
            "subject": "quantity grouping and reporting windows"},
    "A17": {"row": "PR-36", "replay": "python3 -m app.transport a17",
            "subject": "dispatch, custody and destination proof"},
    "A18": {"row": "PR-37", "replay": "python3 -m app.evidence a18",
            "subject": "laboratory scope and recognition"},
    "A19": {"row": "PR-38", "replay": "python3 -m app.native_evidence a19",
            "subject": "native signed evidence and the section 63 inventory"},
    "A20": {"row": "PR-39", "replay": "python3 -m app.incidents a20",
            "subject": "separated incident clocks and retention"},
    "A21": {"row": "PR-40", "replay": "python3 -m app.field a21",
            "subject": "offline receipt and participation"},
}

TRIGGERS = ("RELEASE_CHANGE", "NEW_STATE", "MATERIALLY_DIFFERENT_RECEIVER")


# --------------------------------------------------------------------- helpers --
def _batch(store: Store, actor: Actor, batch_id) -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    return dict(batch)


def current_proposal(store: Store, batch_id) -> dict | None:
    """The case's current proposal: its latest revision.

    "Every row references the same current proposal" only means something if
    "current" is one identifiable thing — the newest revision of the case — rather
    than whichever revision a row happened to be written against.
    """
    row = store.q1(
        "SELECT id, revision_no, created_at FROM batch_revisions "
        "WHERE batch_id=? ORDER BY revision_no DESC, created_at DESC LIMIT 1",
        (batch_id,))
    return dict(row) if row else None


def _validity(effective_from, effective_to, at) -> str:
    start = parse_instant(effective_from, "effective_from")
    end = parse_instant(effective_to, "effective_to") if effective_to else None
    if at < start:
        return "NOT_YET_EFFECTIVE"
    if end is not None and at >= end:
        return "EXPIRED"
    return "CURRENT"


def _source(store: Store, kind: str, source_id: str) -> dict:
    """Resolve the document a row cites, and say whether it is verified."""
    if kind == "instrument":
        row = store.q1("SELECT * FROM instruments WHERE id=?", (source_id,))
        if row is None:
            return {}
        cancelled = row["instrument_status"] == "cancelled"
        superseded = bool(row["superseded_by_instrument_id"])
        # An instrument is verified when it carries its own verification or when
        # an independent officer has verified a scope finding that cites it —
        # the same standard PR-33/PR-34 apply, not a second one invented here.
        verified_finding = store.q1(
            "SELECT id FROM scope_findings WHERE instrument_id=? AND "
            "verification_status='verified' AND decision IN "
            "('satisfied','verified_inapplicable')", (source_id,))
        verified = bool(row["verified_at"] or verified_finding) \
            and not cancelled and not superseded
        return {"kind": kind, "id": source_id, "verified": verified,
                "verified_at": row["verified_at"],
                "cancelled": cancelled, "superseded": superseded,
                "issuer_ref": row["issuer_ref"],
                "instrument_type": row["instrument_type"],
                "holder_org_id": row["holder_org_id"],
                "clause_ref": row["source_ref"],
                "parcel_ref": row["parcel_ref"], "point_ref": row["point_ref"],
                "phase": row["phase"], "stream_category": row["stream_category"],
                "effective_from": row["printed_valid_from"],
                "effective_to": row["printed_valid_to"]}
    if kind == "decision":
        row = store.q1("SELECT * FROM decisions WHERE id=?", (source_id,))
        if row is None:
            return {}
        verified = (row["verification_status"] == "verified"
                    and bool(row["is_authorisation"]))
        return {"kind": kind, "id": source_id, "verified": verified,
                "issuer_ref": row["issuer_ref"],
                "issuer_org_id": row["issuer_org_id"],
                "external_ref": row["external_ref"],
                "clause_ref": row["point_ref"] or row["external_ref"],
                "effective_from": row["effective_from"] or row["created_at"],
                "effective_to": row["effective_to"]}
    if kind == "evidence_doc":
        row = store.q1("SELECT * FROM evidence_docs WHERE id=?", (source_id,))
        if row is None:
            return {}
        return {"kind": kind, "id": source_id,
                "verified": bool(row["verified"]),
                "issuer_ref": row["issuer_ref"],
                "clause_ref": row["source_ref"],
                "phase": row["phase"], "point_ref": row["point_ref"],
                "stream_category": row["stream_category"],
                "effective_from": row["valid_from"] or row["created_at"],
                "effective_to": row["valid_to"]}
    if kind == "scope_finding":
        row = store.q1("SELECT * FROM scope_findings WHERE id=?", (source_id,))
        if row is None:
            return {}
        return {"kind": kind, "id": source_id,
                "verified": str(row["verification_status"] or "recorded") == "verified",
                "clause_ref": row["basis_ref"],
                "effective_from": row["created_at"], "effective_to": None}
    raise validation("source_kind is not recognised.", code="SOURCE_KIND_UNKNOWN",
                     allowed=list(SOURCE_KINDS))


def _determination_applies(store: Store, determination: dict, row: dict,
                           at) -> tuple:
    """Whether a standing determination covers this row's scope and moment.

    A standing basis is not a blank cheque: it must name the same obligation,
    cover the row's parcel, point, phase and stream, sit inside its own window,
    and belong to the same holder.  Anything else is `STANDING_NOT_APPLICABLE`
    and the row cannot lean on it.
    """
    reasons = []
    if determination["obligation"] != row["obligation"]:
        reasons.append("STANDING_OBLIGATION_MISMATCH")
    for field in ("parcel_ref", "point_ref", "phase", "stream_category"):
        if determination[field] and row.get(field) and \
                determination[field] != row.get(field):
            reasons.append(f"STANDING_SCOPE_MISMATCH_{field.upper()}")
        if determination[field] and not row.get(field):
            reasons.append(f"STANDING_SCOPE_UNSTATED_{field.upper()}")
    if determination["holder_org_id"] and \
            determination["holder_org_id"] != row.get("legal_entity_org_id"):
        reasons.append("STANDING_HOLDER_MISMATCH")
    try:
        if at < parse_instant(determination["valid_from"], "valid_from"):
            reasons.append("STANDING_NOT_YET_EFFECTIVE")
        if determination["valid_to"] and \
                at >= parse_instant(determination["valid_to"], "valid_to"):
            reasons.append("STANDING_OUT_OF_WINDOW")
    except ApiError:
        reasons.append("STANDING_WINDOW_UNREADABLE")
    return (not reasons), reasons


# ------------------------------------------------------------- the record rows --
def declare_standing_determination(store: Store, actor: Actor, *, project_id,
                                   obligation, issuer_org_id, reference,
                                   clause_ref, decision_type, valid_from,
                                   valid_to=None, jurisdiction="",
                                   holder_org_id="", parcel_ref="",
                                   point_ref="", phase="", stream_category="",
                                   receiver_evidence_mode="") -> dict:
    auth.check_action(store, actor, "assessment_run", project_id=project_id)
    if obligation not in REQUIRED_DECISIONS:
        raise validation("obligation is not recognised.",
                         code="OBLIGATION_UNKNOWN", allowed=list(REQUIRED_DECISIONS))
    if decision_type not in DECISION_TYPES:
        raise validation("decision_type is not recognised.",
                         code="DECISION_TYPE_UNKNOWN", allowed=list(DECISION_TYPES))
    if receiver_evidence_mode and receiver_evidence_mode not in RECEIVER_MODES:
        raise validation("receiver_evidence_mode is not recognised.",
                         code="RECEIVER_MODE_UNKNOWN", allowed=list(RECEIVER_MODES))
    if not str(reference or "").strip():
        raise missing_basis("reference")
    if not str(clause_ref or "").strip():
        raise missing_basis("clause_ref")
    if store.q1("SELECT id FROM organisations WHERE id=?", (issuer_org_id,)) is None:
        raise validation("issuer_org_id does not resolve to an organisation.",
                         code="LEGAL_ENTITY_UNKNOWN", issuer_org_id=issuer_org_id)
    from_instant = parse_instant(valid_from, "valid_from")
    to_instant = parse_instant(valid_to, "valid_to") if valid_to else None
    if to_instant is not None and to_instant <= from_instant:
        raise validation("valid_to must be after valid_from.")
    determination_id = new_id("STD")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO standing_determinations(id,project_id,obligation,"
            "issuer_org_id,reference,clause_ref,decision_type,jurisdiction,"
            "holder_org_id,parcel_ref,point_ref,phase,stream_category,"
            "receiver_evidence_mode,valid_from,valid_to,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (determination_id, project_id, obligation, issuer_org_id,
             str(reference).strip(), str(clause_ref).strip(), decision_type,
             jurisdiction, holder_org_id, parcel_ref, point_ref, phase,
             stream_category, receiver_evidence_mode, iso_z(from_instant),
             iso_z(to_instant) if to_instant else None, actor.person_id,
             now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id,
            action="STANDING_DETERMINATION_DECLARED",
            entity_type="standing_determination", entity_id=determination_id,
            payload={"obligation": obligation, "reference": reference,
                     "clause_ref": clause_ref, "decision_type": decision_type,
                     "valid_from": iso_z(from_instant),
                     "valid_to": iso_z(to_instant) if to_instant else None})
    return _determination_view(store.q1(
        "SELECT * FROM standing_determinations WHERE id=?", (determination_id,)))


def _determination_view(row) -> dict:
    return {"determination_id": row["id"], "project_id": row["project_id"],
            "obligation": row["obligation"],
            "issuer_org_id": row["issuer_org_id"],
            "reference": row["reference"], "clause_ref": row["clause_ref"],
            "decision_type": row["decision_type"],
            "jurisdiction": row["jurisdiction"],
            "holder_org_id": row["holder_org_id"],
            "parcel_ref": row["parcel_ref"], "point_ref": row["point_ref"],
            "phase": row["phase"],
            "stream_category": row["stream_category"],
            "receiver_evidence_mode": row["receiver_evidence_mode"],
            "valid_from": row["valid_from"], "valid_to": row["valid_to"],
            "recorded_by": row["recorded_by"],
            "created_at": row["created_at"]}


def standing_determinations(store: Store, actor: Actor, project_id) -> list:
    rows = store.q("SELECT * FROM standing_determinations WHERE project_id=? "
                   "ORDER BY obligation, valid_from, rowid", (project_id,))
    return [_determination_view(row) for row in rows]


def record_row(store: Store, actor: Actor, *, batch_id, obligation,
               legal_entity_org_id, acting_role, decision_type, source_kind,
               source_id, clause_ref, reporting_basis, effective_from,
               receiver_evidence_mode, parcel_ref="", point_ref="", phase="",
               stream_category="", effective_to=None, conditions=(),
               next_reviewer_role=None, revision_id=None,
               standing_determination_id=None, at=None) -> dict:
    """Record one required decision, against the current proposal or a standing basis."""
    batch = _batch(store, actor, batch_id)
    auth.check_action(store, actor, "assessment_run", project_id=batch["project_id"])
    if obligation not in REQUIRED_DECISIONS:
        raise validation("obligation is not recognised.",
                         code="OBLIGATION_UNKNOWN", allowed=list(REQUIRED_DECISIONS))
    if decision_type not in DECISION_TYPES:
        raise validation("decision_type is not recognised.",
                         code="DECISION_TYPE_UNKNOWN", allowed=list(DECISION_TYPES))
    if receiver_evidence_mode not in RECEIVER_MODES:
        raise validation("receiver_evidence_mode is not recognised.",
                         code="RECEIVER_MODE_UNKNOWN", allowed=list(RECEIVER_MODES))
    from .projects import PARTY_ROLES
    if acting_role not in PARTY_ROLES:
        raise validation("acting_role is not a party role.",
                         code="ACTING_ROLE_UNKNOWN", allowed=list(PARTY_ROLES))
    entity = store.q1("SELECT id, legal_name, display_name FROM organisations "
                      "WHERE id=?", (legal_entity_org_id,))
    if entity is None:
        raise validation("legal_entity_org_id does not resolve to an organisation.",
                         code="LEGAL_ENTITY_UNKNOWN",
                         legal_entity_org_id=legal_entity_org_id)
    for value, field in ((clause_ref, "clause_ref"),
                         (reporting_basis, "reporting_basis"),
                         (effective_from, "effective_from")):
        if not str(value or "").strip():
            raise missing_basis(field)
    physical = {key: str(value or "").strip() for key, value in
                (("parcel_ref", parcel_ref), ("point_ref", point_ref),
                 ("phase", phase), ("stream_category", stream_category))}
    if not any(physical.values()):
        raise validation(
            "A row must name its physical scope: the parcel, the point, the "
            "phase or the stream it speaks to.",
            code="PHYSICAL_SCOPE_MISSING",
            fields=["parcel_ref", "point_ref", "phase", "stream_category"])

    # --- the reference rule: the same current proposal, or a standing basis ---
    proposal = current_proposal(store, batch_id)
    if revision_id is None and standing_determination_id is None:
        raise validation(
            "A row must reference the current proposal or a standing "
            "determination; a row that references nothing cannot be told apart "
            "from a row that references the wrong thing.",
            code="REFERENCE_REQUIRED",
            current_proposal=proposal["id"] if proposal else None)
    if revision_id is not None:
        if proposal is None or revision_id != proposal["id"]:
            raise validation(
                "The row references a revision that is not the case's current "
                "proposal.", code="PROPOSAL_NOT_CURRENT",
                current_proposal=proposal["id"] if proposal else None,
                referenced_revision=revision_id)
    if standing_determination_id is not None:
        determination = store.q1("SELECT * FROM standing_determinations WHERE id=?",
                                 (standing_determination_id,))
        if determination is None or determination["project_id"] != batch["project_id"]:
            raise concealed_not_found()
        probe = {"obligation": obligation, "legal_entity_org_id": legal_entity_org_id,
                 **physical}
        ok, reasons = _determination_applies(
            store, dict(determination), probe, at or now_dt())
        if not ok:
            raise validation(
                "The standing determination does not cover this row's scope or "
                "window.", code="STANDING_NOT_APPLICABLE", reasons=reasons,
                determination_id=standing_determination_id)
    if revision_id is not None and standing_determination_id is not None:
        raise validation("A row references one proposal or one standing basis, "
                         "not both.", code="REFERENCE_AMBIGUOUS")

    source = _source(store, source_kind, source_id)
    if not source:
        raise concealed_not_found()
    if not source["verified"]:
        raise validation(
            "The cited source is not verified; an unverified source proves a "
            "claim, not a decision.", code="SOURCE_NOT_VERIFIED",
            source_kind=source_kind, source_id=source_id,
            detail=("cancelled" if source.get("cancelled") else
                    "superseded" if source.get("superseded") else "unverified"))

    moment = at or now_dt()
    validity = _validity(effective_from, effective_to, moment)
    open_conditions = [{"code": str(c.get("code") or "CONDITION"),
                        "met": bool(c.get("met")),
                        "detail": str(c.get("detail") or "")}
                       for c in (conditions or [])]
    unmet = [c for c in open_conditions if not c["met"]]
    reviewer = next_reviewer_role or NEXT_REVIEWER[obligation]
    if reviewer not in PARTY_ROLES:
        raise validation("next_reviewer_role is not a party role.",
                         code="ACTING_ROLE_UNKNOWN", allowed=list(PARTY_ROLES))

    if validity != "CURRENT":
        status, reason = "NOT_CURRENT", f"VALIDITY_{validity}"
    elif unmet:
        status, reason = "CONDITIONAL", "OPEN_CONDITIONS"
    else:
        status, reason = "APPROVED_ON_RECORD", "EVIDENCE_ON_FILE_AND_CURRENT"

    row_id = new_id("DRR")
    with store.tx() as conn:
        # A later row for the same obligation supersedes the earlier one: the
        # record keeps both, and only one of them can be current.
        previous = store.q(
            "SELECT id FROM decision_record_rows WHERE batch_id=? AND "
            "obligation=? AND superseded_by IS NULL", (batch_id, obligation))
        for old in previous:
            conn.execute("UPDATE decision_record_rows SET superseded_by=? "
                         "WHERE id=?", (row_id, old["id"]))
        conn.execute(
            "INSERT INTO decision_record_rows(id,batch_id,project_id,obligation,"
            "legal_entity_org_id,legal_entity_name,acting_role,decision_type,"
            "source_kind,source_id,source_verified,clause_ref,parcel_ref,"
            "point_ref,phase,stream_category,reporting_basis,effective_from,"
            "effective_to,validity_state,conditions_json,receiver_evidence_mode,"
            "status,status_reason,next_reviewer_role,proposal_revision_id,"
            "standing_determination_id,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row_id, batch_id, batch["project_id"], obligation,
             legal_entity_org_id, entity["legal_name"], acting_role,
             decision_type, source_kind, source_id, 1 if source["verified"] else 0,
             str(clause_ref).strip(), physical["parcel_ref"],
             physical["point_ref"], physical["phase"],
             physical["stream_category"], str(reporting_basis).strip(),
             iso_z(parse_instant(effective_from, "effective_from")),
             iso_z(parse_instant(effective_to, "effective_to")) if effective_to else None,
             validity, json.dumps(open_conditions, sort_keys=True),
             receiver_evidence_mode, status, reason, reviewer, revision_id,
             standing_determination_id, actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=batch["project_id"], actor_person_id=actor.person_id,
            action="DECISION_RECORD_ROW_RECORDED",
            entity_type="decision_record_row", entity_id=row_id,
            payload={"obligation": obligation, "decision_type": decision_type,
                     "source_kind": source_kind, "source_id": source_id,
                     "status": status, "status_reason": reason,
                     "proposal_revision_id": revision_id,
                     "standing_determination_id": standing_determination_id,
                     "supersedes": [old["id"] for old in previous]})
    return _row_view(store.q1("SELECT * FROM decision_record_rows WHERE id=?",
                             (row_id,)))


def _row_view(row) -> dict:
    conditions = json.loads(row["conditions_json"] or "[]")
    physical = {"parcel_ref": row["parcel_ref"], "point_ref": row["point_ref"],
                "phase": row["phase"],
                "stream_category": row["stream_category"]}
    physical_stated = {key: value for key, value in physical.items() if value}
    reference = ("CURRENT_PROPOSAL" if row["proposal_revision_id"]
                 else "STANDING_DETERMINATION")
    return {
        "row_id": row["id"],
        "batch_id": row["batch_id"],
        "obligation": row["obligation"],
        # --- the thirteen fields ---
        "legal_entity": {"organisation_id": row["legal_entity_org_id"],
                         "name": row["legal_entity_name"]},
        "acting_role": row["acting_role"],
        "decision_type": row["decision_type"],
        "verified_source": {"kind": row["source_kind"], "id": row["source_id"],
                            "verified": bool(row["source_verified"])},
        "controlling_clause": row["clause_ref"],
        "physical_scope": physical_stated,
        "reporting_basis": row["reporting_basis"],
        "effective_time": {"from": row["effective_from"],
                           "to": row["effective_to"]},
        "current_validity": row["validity_state"],
        "open_conditions": conditions,
        "receiver_evidence_mode": row["receiver_evidence_mode"],
        "status_reason": row["status_reason"],
        "next_reviewer": row["next_reviewer_role"],
        # --- provenance ---
        "reference": reference,
        "proposal_revision_id": row["proposal_revision_id"],
        "standing_determination_id": row["standing_determination_id"],
        "status": row["status"],
        "superseded_by": row["superseded_by"],
        "recorded_by": row["recorded_by"],
        "recorded_at": row["created_at"],
        "fields_recorded": sum(1 for key in RECORD_FIELDS if _field_present(row, key)),
        "fields_required": len(RECORD_FIELDS),
    }


def _field_present(row, field) -> bool:
    if field == "legal_entity":
        return bool(row["legal_entity_org_id"] and row["legal_entity_name"])
    if field == "verified_source":
        return bool(row["source_kind"] and row["source_id"])
    if field == "physical_scope":
        return any(row[key] for key in
                   ("parcel_ref", "point_ref", "phase", "stream_category"))
    if field == "effective_time":
        return bool(row["effective_from"])
    if field == "open_conditions":
        return True                     # "none" is a value, not a blank
    return bool(row[{"acting_role": "acting_role", "decision_type": "decision_type",
                     "controlling_clause": "clause_ref",
                     "reporting_basis": "reporting_basis",
                     "current_validity": "validity_state",
                     "receiver_evidence_mode": "receiver_evidence_mode",
                     "status_reason": "status_reason",
                     "next_reviewer": "next_reviewer_role"}[field]])


def rows(store: Store, actor: Actor, batch_id, *, include_superseded=False) -> list:
    batch = _batch(store, actor, batch_id)
    auth.check_action(store, actor, "search", project_id=batch["project_id"])
    sql = ("SELECT * FROM decision_record_rows WHERE batch_id=? "
           + ("" if include_superseded else "AND superseded_by IS NULL ")
           + "ORDER BY obligation, created_at, rowid")
    return [_row_view(row) for row in store.q(sql, (batch_id,))]


def _placeholder(obligation: str, *, proposal_id, reason: str,
                 reason_code: str) -> dict:
    remedy = REMEDY[obligation]
    return {
        "row_id": None,
        "batch_id": None,
        "obligation": obligation,
        "legal_entity": {"organisation_id": None, "name": None},
        "acting_role": None,
        "decision_type": None,
        "verified_source": {"kind": None, "id": None, "verified": False},
        "controlling_clause": None,
        "physical_scope": {},
        "reporting_basis": None,
        "effective_time": {"from": None, "to": None},
        "current_validity": "UNKNOWN",
        "open_conditions": [],
        "receiver_evidence_mode": "NONE_RECORDED",
        "status_reason": reason_code,
        "next_reviewer": NEXT_REVIEWER[obligation],
        "reference": "CURRENT_PROPOSAL" if proposal_id else "NONE",
        "proposal_revision_id": proposal_id,
        "standing_determination_id": None,
        "status": "UNKNOWN",
        "superseded_by": None,
        "recorded_by": None,
        "recorded_at": None,
        "fields_recorded": 0,
        "fields_required": len(RECORD_FIELDS),
        "reason": reason,
    }


def minimum_record(store: Store, actor: Actor, batch_id, *, at=None) -> dict:
    """One row per required decision — the recorded ones, and the gaps by name."""
    batch = _batch(store, actor, batch_id)
    auth.check_action(store, actor, "search", project_id=batch["project_id"])
    moment = at or now_dt()
    proposal = current_proposal(store, batch_id)
    recorded = [_row_view(row) for row in store.q(
        "SELECT * FROM decision_record_rows WHERE batch_id=? AND "
        "superseded_by IS NULL ORDER BY obligation, created_at, rowid",
        (batch_id,))]
    determin = [_determination_view(row) for row in store.q(
        "SELECT * FROM standing_determinations WHERE project_id=? "
        "ORDER BY obligation, valid_from", (batch["project_id"],))]

    selected, excluded = {}, []
    for row in recorded:
        if row["reference"] == "CURRENT_PROPOSAL":
            if proposal and row["proposal_revision_id"] == proposal["id"]:
                selected.setdefault(row["obligation"], row)
            else:
                excluded.append(dict(row, excluded_reason="PROPOSAL_NOT_CURRENT",
                                     current_proposal=proposal["id"] if proposal else None))
            continue
        determination = next((d for d in determin if
                              d["determination_id"] == row["standing_determination_id"]),
                             None)
        if determination is None:
            excluded.append(dict(row, excluded_reason="STANDING_MISSING"))
            continue
        ok, reasons = _determination_applies(
            store, determination, {"obligation": row["obligation"],
                                   "parcel_ref": row["physical_scope"].get("parcel_ref", ""),
                                   "point_ref": row["physical_scope"].get("point_ref", ""),
                                   "phase": row["physical_scope"].get("phase", ""),
                                   "stream_category": row["physical_scope"].get("stream_category", ""),
                                   "legal_entity_org_id":
                                       row["legal_entity"]["organisation_id"]},
            moment)
        if not ok:
            excluded.append(dict(row, excluded_reason="STANDING_NOT_APPLICABLE",
                                 reasons=reasons))
        else:
            selected.setdefault(row["obligation"], row)

    out_rows, missing, next_tasks = [], [], []
    for obligation in REQUIRED_DECISIONS:
        row = selected.get(obligation)
        if row is None:
            placeholder = _placeholder(
                obligation, proposal_id=proposal["id"] if proposal else None,
                reason=("No decision row is recorded for this obligation against "
                        "the current proposal or an applicable standing "
                        "determination."),
                reason_code="NO_ROW_FOR_THIS_DECISION")
            placeholder["batch_id"] = batch_id
            out_rows.append(placeholder)
            missing.append(obligation)
            next_tasks.append(_next_task(obligation, placeholder))
            continue
        out_rows.append(row)
        if row["status"] != "APPROVED_ON_RECORD":
            next_tasks.append(_next_task(obligation, row))

    # A row written against an older proposal is a different claim from a missing
    # row, so it is reported separately rather than silently re-used.
    for item in excluded:
        next_tasks.append(_next_task(item["obligation"], item,
                                     extra_reason=item["excluded_reason"]))
    complete = all(row["status"] == "APPROVED_ON_RECORD" for row in out_rows)
    return {
        "batch_id": batch_id,
        "project_id": batch["project_id"],
        "proposal_revision_id": proposal["id"] if proposal else None,
        "rows": out_rows,
        "missing": missing,
        "unknown_rows": [row["obligation"] for row in out_rows
                         if row["status"] == "UNKNOWN"],
        "complete": complete,
        "next_tasks": next_tasks,
        "excluded_rows": excluded,
        "integrity": {
            "one_row_per_required_decision": len(out_rows) == len(REQUIRED_DECISIONS),
            "required": list(REQUIRED_DECISIONS),
            "same_current_proposal_or_applicable_standing": bool(
                proposal is not None and
                all(row["reference"] in {"CURRENT_PROPOSAL",
                                         "STANDING_DETERMINATION"}
                    for row in out_rows)),
            "never_grants_permission": (
                "This record reports the decisions on file. It is not a consent, "
                "a permission to discharge, or a filing."),
        },
        "evaluated_at": iso_z(moment),
    }


def _next_task(obligation: str, row: dict, extra_reason: str = "") -> dict:
    remedy = REMEDY[obligation]
    reason = extra_reason or row.get("status_reason") or ""
    return {
        "obligation": obligation,
        "owner_role": row.get("next_reviewer") or NEXT_REVIEWER[obligation],
        "action": remedy["action"],
        "reason": reason,
        "satisfied_by": remedy["satisfied_by"],
        "not_satisfied_by": list(remedy["not_satisfied_by"]),
        "row_id": row.get("row_id"),
    }


def external_summary(store: Store, actor: Actor, batch_id, *, at=None) -> dict:
    """The summary a reviewer may show outside — positive only if nothing is unknown."""
    record = minimum_record(store, actor, batch_id, at=at)
    approved = [row for row in record["rows"]
                if row["status"] == "APPROVED_ON_RECORD"]
    blocked = [row for row in record["rows"] if row["status"] != "APPROVED_ON_RECORD"]
    sentences = []
    for row in record["rows"]:
        if row["status"] == "APPROVED_ON_RECORD":
            sentences.append(
                f"{row['obligation'].capitalize()}: approved on record — "
                f"{row['legal_entity']['name']} as {row['acting_role']}, "
                f"{row['decision_type']}, source {row['verified_source']['id']}, "
                f"clause {row['controlling_clause']}, valid from "
                f"{row['effective_time']['from']} ({row['status_reason']}).")
        elif row["status"] == "UNKNOWN":
            remedy = REMEDY[row["obligation"]]
            sentences.append(
                f"{row['obligation'].capitalize()}: no record is on file for "
                f"this decision ({row['status_reason']}). The next task belongs "
                f"to {row['next_reviewer']} ({remedy['action']}), and it is not "
                f"closed by {', '.join(remedy['not_satisfied_by'][:2])}.")
        else:
            sentences.append(
                f"{row['obligation'].capitalize()}: {row['status'].lower()} — "
                f"{row['status_reason']}; next reviewer {row['next_reviewer']}.")
    positive = bool(approved) and not blocked
    return {
        "batch_id": batch_id,
        "positive": positive,
        "verdict": ("ALL_REQUIRED_DECISIONS_ON_RECORD" if positive
                    else "EXTERNAL_SUMMARY_WITHHELD"),
        "approved_rows": [row["obligation"] for row in approved],
        "blocking_rows": [{"obligation": row["obligation"],
                           "status": row["status"],
                           "status_reason": row["status_reason"],
                           "next_reviewer": row["next_reviewer"]}
                          for row in blocked],
        "sentences": sentences,
        "summary": " ".join(sentences),
        "next_tasks": record["next_tasks"],
        "proposal_revision_id": record["proposal_revision_id"],
        "one_unknown_row_blocks_a_positive_summary": bool(record["unknown_rows"]),
        "never_grants_permission": record["integrity"]["never_grants_permission"],
        "generated_at": now_iso(),
    }


# ---------------------------------------------------------------- the gates ----
def _holds_role(store: Store, actor: Actor, role: str, *, project_id=None) -> bool:
    """Whether the actor can sign in this role.

    An application role comes from the actor's membership.  A *party* role (G1)
    comes from the project: either the person is named in that party role, or
    they act for the organisation that holds it.  Resolving both keeps the PRD's
    "site EHS lead" from becoming an invented application role nobody holds.
    """
    if role in actor.roles:
        return True
    if project_id is None:
        return False
    rows = store.q("SELECT organisation_id, person_id FROM project_parties "
                   "WHERE project_id=? AND party_role=?", (project_id, role))
    for row in rows:
        if row["person_id"] and row["person_id"] == actor.person_id:
            return True
        if row["organisation_id"] and row["organisation_id"] == actor.acting_org_id:
            return True
    return False


def gate_definitions() -> dict:
    return {gate: {"gate": gate, **definition} for gate, definition in GATES.items()}


#: Gates whose items cite a record rather than a bare item name.  The table is
#: the one the record lives in; the module is the one that knows how to read it.
_REF_GATE_SOURCES = {
    "G1": {"table": "discovery_records", "module": "discovery"},
    "G2": {"table": "workflow_records", "module": "workflow"},
    "G3": {"table": "signed_history_records", "module": "signed_history"},
    "G4": {"table": "shadow_observation_records", "module": "shadow_observation"},
    "G5": {"table": "next_project_records", "module": "next_project"},
}


def _resolve_evidence_items(store: Store, definition: dict, items, evidence_items,
                            project_id) -> list:
    """Turn each gate item into a reference, and refuse what cannot resolve."""
    required = list(definition["items"])
    supplied = [str(item).strip() for item in (items or []) if str(item).strip()]
    if evidence_items is None:
        if definition.get("requires_refs"):
            raise validation(
                "This gate's items must cite the records that prove them; a list "
                "of item names is not evidence.",
                code="GATE_EVIDENCE_UNRESOLVED", gate=definition["gate"],
                required_items=required)
        return []
    resolved = []
    seen = set()
    for entry in evidence_items:
        entry = entry if isinstance(entry, dict) else {}
        item = str(entry.get("item") or "").strip()
        if item not in required:
            raise validation(
                "The gate's evidence names an item this gate does not require.",
                code="GATE_EVIDENCE_UNRECOGNISED", gate=definition["gate"],
                unrecognised=[item])
        ref = entry.get("ref")
        if not ref:
            raise validation(
                "A gate item without a reference is a claim, not evidence.",
                code="GATE_EVIDENCE_UNRESOLVED", gate=definition["gate"],
                unresolved=[item])
        seen.add(item)
        resolved.append({"item": item, "ref": str(ref),
                         "kind": entry.get("kind") or "record"})
    missing = sorted(set(required) - seen)
    if missing:
        raise validation(
            "The gate's evidence does not resolve every required item.",
            code="GATE_EVIDENCE_INCOMPLETE", gate=definition["gate"],
            missing=missing, required=required)
    spec = _REF_GATE_SOURCES.get(definition["gate"])
    if spec is not None:
        # A gate whose items are facts cites records: they must exist, be the
        # project's current record, and still carry every fact the gate attests.
        from . import (discovery, next_project, shadow_observation,
                       signed_history, workflow)
        module = {"discovery": discovery, "workflow": workflow,
                  "signed_history": signed_history,
                  "shadow_observation": shadow_observation,
                  "next_project": next_project}[spec["module"]]
        refs = sorted({entry["ref"] for entry in resolved})
        current_row = module._current_record_row(store, project_id)
        current = current_row["id"] if current_row is not None else None
        for ref in refs:
            row = store.q1("SELECT * FROM %s WHERE id=?" % spec["table"], (ref,))
            if row is None:
                raise validation(
                    "A %s item cites a record that does not exist."
                    % definition["gate"], code="GATE_EVIDENCE_UNRESOLVED",
                    gate=definition["gate"], unresolved=[ref])
            if row["superseded_by"]:
                raise validation(
                    "A %s item cites a record that has been superseded; cite the "
                    "current one." % definition["gate"],
                    code="GATE_EVIDENCE_STALE", gate=definition["gate"],
                    record_id=ref, superseded_by=row["superseded_by"],
                    current_record_id=current)
            if current and ref != current:
                raise validation(
                    "A %s item cites a record that is not the project's current "
                    "record." % definition["gate"],
                    code="GATE_EVIDENCE_STALE", gate=definition["gate"],
                    record_id=ref, current_record_id=current)
            if definition["gate"] == "G1":
                record = discovery._record_with_instruments(store, row)
                if record["missing_items"]:
                    raise validation(
                        "The discovery record does not carry every fact G1 "
                        "requires.", code="G1_EVIDENCE_INCOMPLETE_FIELDS",
                        gate="G1", record_id=ref, missing=record["missing_items"])
            elif definition["gate"] == "G2":
                failing = json.loads(row["failing_items_json"] or "[]")
                if failing:
                    raise validation(
                        "The core workflow record has failing items; a failed "
                        "acceptance is work to do, not a result to sign.",
                        code="G2_EVIDENCE_INCOMPLETE", gate="G2",
                        record_id=ref, failing_items=failing,
                        owners=list(definition["signers"]))
            elif definition["gate"] == "G3":
                not_run = json.loads(row["not_run_json"] or "[]")
                if not_run:
                    raise validation(
                        "The signed-history record has items that examined "
                        "nothing; an archive that was not examined cannot be "
                        "attested.", code="G3_EVIDENCE_NOT_RUN", gate="G3",
                        record_id=ref, not_run=not_run,
                        owners=list(definition["signers"]))
                failing = json.loads(row["failing_items_json"] or "[]")
                if failing:
                    raise validation(
                        "The signed-history record has failing items; a broken "
                        "archive is work to do, not a result to sign.",
                        code="G3_EVIDENCE_INCOMPLETE", gate="G3",
                        record_id=ref, failing_items=failing,
                        owners=list(definition["signers"]))
            elif definition["gate"] == "G4":
                # G4 follows G2's rule: an observation that examined nothing is
                # named in `nothing_checked` and does not block — an incident
                # that has not happened cannot be observed.  What does block is
                # an arrangement the observation watched fail.
                failing = json.loads(row["failing_items_json"] or "[]")
                if failing:
                    raise validation(
                        "The shadow-observation record has failing items; an "
                        "arrangement that failed is work to do, not a result to "
                        "sign.", code="G4_EVIDENCE_INCOMPLETE", gate="G4",
                        record_id=ref, failing_items=failing,
                        nothing_checked=json.loads(
                            row["nothing_checked_json"] or "[]"),
                        owners=list(definition["signers"]))
            else:
                # G5 follows the same rule as G4: a project with nothing counted
                # has nothing realised, and saying so does not block.  What
                # blocks is a delivery claim the observation watched fail — an
                # unmeasured case, a price agreed after the fact, or a next
                # project carrying a permission it never earned.
                failing = json.loads(row["failing_items_json"] or "[]")
                if failing:
                    raise validation(
                        "The next-project record has failing items; a delivery "
                        "claim that failed is work to do, not a result to sign.",
                        code="G5_EVIDENCE_INCOMPLETE", gate="G5",
                        record_id=ref, failing_items=failing,
                        nothing_checked=json.loads(
                            row["nothing_checked_json"] or "[]"),
                        owners=list(definition["signers"]))
    return resolved


def record_gate_evidence(store: Store, actor: Actor, *, release_ref, gate, items,
                         evidence_ref, signer_role=None, evidence_items=None,
                         case_batch_id=None, project_id=None, at=None) -> dict:
    """Record one gate's evidence, signed by the role accountable for it."""
    gate = str(gate or "").upper()
    if gate not in GATES:
        raise validation("gate is not recognised.", code="GATE_UNKNOWN",
                         allowed=list(GATES))
    definition = GATES[gate]
    if not str(release_ref or "").strip():
        raise missing_basis("release_ref")
    if not str(evidence_ref or "").strip():
        raise missing_basis("evidence_ref")
    supplied = {str(item).strip() for item in (items or []) if str(item).strip()}
    required = set(definition["items"])
    missing = sorted(required - supplied)
    if missing:
        raise validation(
            "The gate's evidence does not cover every required item; a gate "
            "cannot pass on a summary.", code="GATE_EVIDENCE_INCOMPLETE",
            gate=gate, missing=missing, required=sorted(required))
    unknown = sorted(supplied - required)
    if unknown:
        raise validation("The gate's evidence names items this gate does not "
                         "require.", code="GATE_EVIDENCE_UNRECOGNISED",
                         gate=gate, unrecognised=unknown)
    resolved_items = _resolve_evidence_items(
        store, {**definition, "gate": gate}, sorted(supplied), evidence_items,
        project_id)
    existing = [dict(row) for row in store.q(
        "SELECT * FROM decision_release_gates WHERE release_ref=? AND gate=? "
        "ORDER BY recorded_at, rowid", (release_ref, gate))]
    signed_roles = {row["signer_role"]: row for row in existing}
    candidates = [r for r in definition["signers"]
                  if _holds_role(store, actor, r, project_id=project_id)]
    if not candidates:
        raise ApiError(
            403, "GATE_REVIEWER_NOT_ACCOUNTABLE",
            f"{gate} ({definition['name']}) must be signed by the accountable "
            f"reviewer, not by a role that is unavailable for this release.",
            next_actions=["ASK_ACCOUNTABLE_REVIEWER"],
            gate=gate, accountable=definition["accountable"],
            accountable_roles=list(definition["signers"]))
    requested = str(signer_role or "").strip()
    if requested and requested not in definition["signers"]:
        raise validation(
            "signer_role is not an accountable role for this gate.",
            code="GATE_ROLE_UNKNOWN", gate=gate,
            allowed=list(definition["signers"]))
    if requested and requested not in candidates:
        raise ApiError(
            403, "GATE_REVIEWER_NOT_ACCOUNTABLE",
            f"{requested} is not a role this signer holds for {gate}.",
            next_actions=["ASK_ACCOUNTABLE_REVIEWER"], gate=gate,
            accountable_roles=list(definition["signers"]))
    prior = sorted(r for r, row in signed_roles.items()
                   if row["signer_person_id"] == actor.person_id)
    if requested and prior and requested not in prior:
        # One person cannot be two signatures: the second signature is the
        # control, so it has to come from somebody else.
        raise ApiError(
            422, "SAME_PERSON_CANNOT_HOLD_TWO_ROLES",
            "One person cannot sign two accountable roles for one gate; the "
            "second signature is the control.",
            next_actions=["ASK_INDEPENDENT_SIGNER"], gate=gate,
            signer=actor.person_id, roles=sorted(set(prior) | {requested}))
    if requested:
        role = requested
    elif prior:
        role = prior[0]                    # re-signing your own role replaces it
    else:
        unsigned = [r for r in candidates if r not in signed_roles]
        role = unsigned[0] if unsigned else candidates[0]
    if role in signed_roles and \
            signed_roles[role]["signer_person_id"] != actor.person_id:
        raise ApiError(
            409, "GATE_ROLE_ALREADY_SIGNED",
            f"{role} has already signed {gate} for this release; a role signs "
            f"once, and a second person in the same role is not a second check.",
            next_actions=["ASK_A_DIFFERENT_ROLE"],
            gate=gate, role=role,
            signed_by=signed_roles[role]["signer_person_id"])
    if definition.get("independent_of_preparer") and case_batch_id:
        # "Independent records reviewer" means independent *of the person who
        # sealed the case*: a reviewer who signed the packet is not a second
        # pair of eyes on it.
        sealed = store.q1("SELECT sealed_by_person FROM submissions WHERE "
                          "batch_id=? ORDER BY created_at DESC", (case_batch_id,))
        if sealed and sealed["sealed_by_person"] == actor.person_id:
            raise ApiError(
                403, "GATE_SIGNER_IS_RECORDER",
                "The gate's signer sealed this case; an independent reviewer "
                "must sign the records gate.",
                next_actions=["ASK_INDEPENDENT_REVIEWER"], gate=gate,
                batch_id=case_batch_id)
    moment = at or now_dt()
    gate_id = new_id("GTE")
    with store.tx() as conn:
        if role in signed_roles:
            # Re-signing your own role replaces it, so an extended item list does
            # not leave two half-signatures behind.
            conn.execute("DELETE FROM decision_release_gates WHERE id=?",
                         (signed_roles[role]["id"],))
        conn.execute(
            "INSERT INTO decision_release_gates(id,release_ref,gate,"
            "signer_person_id,signer_role,items_json,evidence_ref,state,"
            "recorded_at,evidence_items_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (gate_id, release_ref, gate, actor.person_id, role,
             json.dumps(sorted(supplied)), str(evidence_ref).strip(),
             "RECORDED", iso_z(moment), json.dumps(resolved_items)))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="RELEASE_GATE_EVIDENCE_RECORDED",
            entity_type="decision_release_gate", entity_id=gate_id,
            payload={"release_ref": release_ref, "gate": gate,
                     "role": role, "items": sorted(supplied),
                     "evidence_ref": evidence_ref})
    return {"gate_id": gate_id, "release_ref": release_ref, "gate": gate,
            "name": definition["name"], "signer_person_id": actor.person_id,
            "signer_role": role, "items": sorted(supplied),
            "evidence_items": resolved_items,
            "evidence_ref": str(evidence_ref).strip(), "state": "RECORDED",
            "recorded_at": iso_z(moment)}


def record_release_trigger(store: Store, actor: Actor, *, release_ref, trigger,
                           reason, at=None) -> dict:
    """A release change, a new state or a materially different receiver."""
    trigger = str(trigger or "").upper()
    if trigger not in TRIGGERS:
        raise validation("trigger is not recognised.", code="TRIGGER_UNKNOWN",
                         allowed=list(TRIGGERS))
    if not str(reason or "").strip():
        raise missing_basis("reason")
    auth.check_action(store, actor, "assessment_run")
    moment = at or now_dt()
    trigger_id = new_id("RTR")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO decision_release_triggers(id,release_ref,trigger,"
            "reason,recorded_by,recorded_at) VALUES(?,?,?,?,?,?)",
            (trigger_id, str(release_ref).strip(), trigger, str(reason).strip(),
             actor.person_id, iso_z(moment)))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="RELEASE_TRIGGER_RECORDED",
            entity_type="decision_release_trigger", entity_id=trigger_id,
            payload={"release_ref": release_ref, "trigger": trigger,
                     "reason": reason,
                     "rerun": list(RERUN_ACCEPTANCES)})
    return release_state(store, actor, release_ref)


def release_state(store: Store, actor: Actor, release_ref) -> dict:
    """Whether this release may go out, and what is missing if not."""
    gates = {}
    gate_rows = store.q("SELECT * FROM decision_release_gates WHERE release_ref=? "
                        "ORDER BY recorded_at, rowid", (release_ref,))
    triggers = store.q("SELECT * FROM decision_release_triggers WHERE "
                       "release_ref=? ORDER BY recorded_at, rowid", (release_ref,))
    last_trigger = triggers[-1]["recorded_at"] if triggers else None
    for gate in GATE_ORDER:
        definition = GATES[gate]
        signed = [row for row in gate_rows if row["gate"] == gate]
        stale = bool(last_trigger and signed and
                     signed[-1]["recorded_at"] <= last_trigger)
        covered = set()
        for row in signed:
            covered |= set(json.loads(row["items_json"] or "[]"))
        missing_items = sorted(set(definition["items"]) - covered)
        roles = sorted({row["signer_role"] for row in signed})
        required_roles = list(definition["signers"])
        unsigned_roles = [r for r in required_roles if r not in roles]
        gates[gate] = {
            "gate": gate, "name": definition["name"],
            "accountable": definition["accountable"],
            "signers": roles, "required_roles": required_roles,
            "unsigned_roles": unsigned_roles,
            "missing_items": missing_items,
            "evidence_refs": [row["evidence_ref"] for row in signed],
            "evidence_items": [entry for row in signed
                               for entry in json.loads(
                                   row["evidence_items_json"] or "[]")],
            "recorded": bool(signed),
            "stale": stale,
            "satisfied": (bool(signed) and not missing_items and not stale
                          and not unsigned_roles),
            "recorded_at": signed[-1]["recorded_at"] if signed else None,
        }
    missing_gates = [gate for gate, entry in gates.items()
                     if not entry["satisfied"]]
    rerun = []
    if triggers:
        rerun = [{"acceptance": key, **value} for key, value in
                 RERUN_ACCEPTANCES.items()]
    state = "READY_FOR_RELEASE" if not missing_gates else "HOLD"
    return {
        "release_ref": release_ref,
        "state": state,
        "gates": gates,
        "missing_gates": missing_gates,
        "triggers": [{"trigger": row["trigger"], "reason": row["reason"],
                      "recorded_at": row["recorded_at"]} for row in triggers],
        "rerun_required": rerun,
        "rerun_rule": ("Run A14–A21 with every affected release and before "
                       "activating a new state or a materially different "
                       "receiver."),
        "summary": ("Every gate has its accountable signer and every required "
                    "item." if state == "READY_FOR_RELEASE" else
                    f"Held: {', '.join(missing_gates)} not satisfied."),
    }


def rerun_matrix() -> dict:
    """A14–A21, and the three events that require them again."""
    return {"acceptances": {key: dict(value) for key, value in
                            RERUN_ACCEPTANCES.items()},
            "triggers": {
                "RELEASE_CHANGE": "any affected release of the product",
                "NEW_STATE": "activating a new state",
                "MATERIALLY_DIFFERENT_RECEIVER": ("activating a materially "
                                                  "different receiver"),
            },
            "rule": ("A new project may reuse data structures and fixture logic. "
                     "It may not inherit a prior site's discharge permissions.")}


# --------------------------------------------------------- structure reuse ----
def structure_template(store: Store, actor: Actor, project_id) -> dict:
    """What a new project may reuse: structure, roles and fixture logic only."""
    project = store.q1("SELECT * FROM projects WHERE id=?", (project_id,))
    if project is None:
        raise concealed_not_found()
    from .projects import accessible_project_or_404
    accessible_project_or_404(store, actor, project_id)
    parties = [dict(row) for row in store.q(
        "SELECT party_role AS role, organisation_id, person_id, delegation_ref "
        "FROM project_parties WHERE project_id=? ORDER BY party_role",
        (project_id,))]
    return {
        "source_project_id": project_id,
        "programme": project["programme"],
        "party_roles": [row["role"] for row in parties],
        "parties": parties,
        "field_mappings_from": "authority profile structure (PR-33/PR-34)",
        "reusable": ["data structures", "fixture logic", "field mappings",
                     "policy shapes"],
        "never_reusable": ["instruments", "standing determinations",
                           "authorisations", "route assessments",
                           "decision record rows"],
        "rule": ("A new project may reuse data structures and fixture logic. It "
                 "may not inherit a prior site's discharge permissions."),
    }


def create_from_template(store: Store, actor: Actor, *, template, name,
                         programme="") -> dict:
    """Create a project from a template — structure yes, permissions never."""
    from . import projects
    parties = {}
    for row in template.get("parties", []):
        if not (row.get("organisation_id") or row.get("person_id")):
            continue            # a declared-but-empty role stays empty
        party = {}
        if row.get("organisation_id"):
            party["organisation_id"] = row["organisation_id"]
        if row.get("person_id"):
            party["person_id"] = row["person_id"]
        if row.get("delegation_ref"):
            party["delegation_ref"] = row["delegation_ref"]
        parties[row["role"]] = party
    project = projects.create_project(store, actor, name=name,
                                     programme=programme, parties=parties)
    inherited = {
        "instruments": store.q1("SELECT COUNT(*) AS n FROM instruments WHERE "
                                "profile_version_id IN (SELECT v.id FROM "
                                "authority_profile_versions v JOIN "
                                "authority_profiles p ON p.id=v.profile_id "
                                "WHERE p.project_id=?)", (project["id"],))["n"],
        "standing_determinations": store.q1(
            "SELECT COUNT(*) AS n FROM standing_determinations WHERE project_id=?",
            (project["id"],))["n"],
        "decision_record_rows": store.q1(
            "SELECT COUNT(*) AS n FROM decision_record_rows WHERE project_id=?",
            (project["id"],))["n"],
    }
    return {"project": project,
            "template_source": template["source_project_id"],
            "permissions_inherited": False,
            "inherited_counts": inherited,
            "carried_over": list(template.get("reusable", [])),
            "not_carried_over": list(template.get("never_reusable", [])),
            "rule": template["rule"]}


# ------------------------------------------------------------------- replay --
def _actor_for(store: Store, person_id: str) -> Actor:
    from . import auth as authsvc
    return authsvc.Actor(
        person_id=person_id,
        display_name=store.q1("SELECT display_name FROM persons WHERE id=?",
                              (person_id,))["display_name"],
        email="", acting_org_id=store.q1(
            "SELECT organisation_id FROM memberships WHERE person_id=? AND "
            "status='active' ORDER BY organisation_id", (person_id,))["organisation_id"],
        roles={row["role"] for row in store.q(
            "SELECT role FROM memberships WHERE person_id=? AND status='active'",
            (person_id,))},
        mfa_verified=True, session_id="replay")


def pr41_replay(store: Store, actor: Actor, project_id=None) -> dict:  # pragma: no cover
    """Replay the decision record and the gates, and report each claim."""
    from . import projects
    from .seed import (ASHA, DEV_ORG, EPC_ORG, FARAH, KABIR, MEERA, NIKHIL,
                       ROHAN, UTIL_ORG)
    project_id = project_id or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    batch_id = store.q1("SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
                        (project_id,))["id"]
    proposal = current_proposal(store, batch_id)["id"]
    recorder = _actor_for(store, ROHAN)
    verified_doc = store.q1("SELECT id FROM evidence_docs WHERE verified=1 "
                            "ORDER BY created_at, rowid")["id"]

    def row(obligation, role, decision_type, **kw):
        args = dict(
            batch_id=batch_id, obligation=obligation,
            legal_entity_org_id=kw.pop("entity", EPC_ORG), acting_role=role,
            decision_type=decision_type, source_kind="evidence_doc",
            source_id=kw.pop("source", verified_doc),
            clause_ref="Condition 4 (fictional)",
            reporting_basis="monthly kL, IST reporting window",
            effective_from="2026-01-01T00:00:00Z",
            effective_to="2027-01-01T00:00:00Z",
            receiver_evidence_mode="NONE_RECORDED",
            parcel_ref="PARCEL-1 (fictional)", revision_id=proposal)
        args.update(kw)
        return record_row(store, recorder, **args)

    # 1. the PRD's own example: site and network on record, receiver missing.
    row("site", "consent_holder", "CONSENT", entity=DEV_ORG)
    row("network", "network_controller", "NETWORK_AGREEMENT", entity=UTIL_ORG)
    summary = external_summary(store, actor, batch_id)
    destination_task = [task for task in summary["next_tasks"]
                        if task["obligation"] == "destination"][0]

    # 2. a receiver row closes the gap — and it is the only thing that does.
    before = external_summary(store, actor, batch_id)
    receiver = row("destination", "destination_operator", "RECEIVER_ACCEPTANCE",
                   entity=UTIL_ORG, receiver_evidence_mode="RECEIVER_LETTER")
    after = external_summary(store, actor, batch_id)

    # 3. a standing determination carries a row only where it actually applies.
    determination = declare_standing_determination(
        store, actor, project_id=project_id, obligation="destination",
        issuer_org_id=EPC_ORG, reference="Standing receiver basis (fictional)",
        clause_ref="Clause 9 (fictional)", decision_type="RECEIVER_ACCEPTANCE",
        valid_from="2026-01-01T00:00:00Z", valid_to="2027-01-01T00:00:00Z",
        parcel_ref="PARCEL-1 (fictional)")
    elsewhere = None
    try:
        record_row(store, recorder, batch_id=batch_id, obligation="destination",
                   legal_entity_org_id=EPC_ORG, acting_role="destination_operator",
                   decision_type="RECEIVER_ACCEPTANCE", source_kind="evidence_doc",
                   source_id=verified_doc, clause_ref="Clause 9 (fictional)",
                   reporting_basis="monthly kL", effective_from="2026-01-01T00:00:00Z",
                   receiver_evidence_mode="RECEIVER_LETTER",
                   parcel_ref="PARCEL-OTHER (fictional)",
                   standing_determination_id=determination["determination_id"])
    except ApiError as exc:
        elsewhere = exc.code

    # 4. G1's six facts live in a discovery record; the gate cites that record.
    from . import discovery
    instrument_id = store.q1(
        "SELECT id FROM instruments WHERE instrument_status!='cancelled' AND "
        "superseded_by_instrument_id IS NULL ORDER BY id LIMIT 1")["id"]
    channel_id = store.q1("SELECT id FROM field_channels WHERE purpose='records' "
                          "ORDER BY id LIMIT 1")["id"]
    discovery_record = discovery.record_discovery(
        store, recorder, project_id=project_id, phase="PHASE-1",
        holding_entity_org_id=DEV_ORG, basis_kind="INSTRUMENTS",
        instrument_ids=[instrument_id], receiver_mode="RECEIVER_LETTER",
        reporting_route="INDUSTRIAL_NETWORK",
        reporting_route_channel_id=channel_id)

    # 4a2. G2's eight items are executed artefacts (PR-43); the gate cites the
    # record that carries them.
    from . import authority, workflow
    profile_row = store.q1("SELECT id FROM authority_profiles WHERE project_id=?",
                           (project_id,))
    g2_version = authority.supersede_profile(
        store, actor, profile_row["id"],
        change_reason="PR-41 replay G2 version (fictional)")["versions"][-1]["id"]
    g2_officer = _actor_for(store, MEERA)
    g2_stream = "INDUSTRIAL_COMMISSIONING"
    g2_instrument = authority.record_instrument(
        store, g2_officer, profile_version_id=g2_version,
        issuer_ref="MPCB-style issuer (fictional)", instrument_type="CTO",
        source_ref="Consent T-1 (fictional)", holder_org_id=EPC_ORG,
        parcel_ref="PLOT-DEMO-9 (fictional, Rabale)", phase="PHASE-1",
        point_ref="P-2", stream_category=g2_stream,
        jurisdiction="IN-MH (fictional)", validity_mode="fixed",
        printed_valid_from="2026-01-01", printed_valid_to="2027-12-31")
    for obligation in ("site", "network", "destination"):
        authority.record_finding(
            store, g2_officer, profile_version_id=g2_version,
            decision="satisfied", obligation=obligation,
            basis_ref=f"{obligation} basis (fictional)",
            instrument_id=g2_instrument["id"], phase="PHASE-1",
            point_ref="P-2", stream_category=g2_stream)
    mapping = workflow.record_field_mapping_set(
        store, recorder, project_id=project_id, source_system="site-logger",
        purpose="passport",
        entries=[{"source_field": f"col_{name}", "canonical_field": name,
                  "transform": "identity"}
                 for name in workflow.CANONICAL_FIELDS["passport"]])
    workflow_record = workflow.record_core_workflow(
        store, recorder, project_id=project_id, batch_id=batch_id)

    # 4a3. G3's four items are examinations of the archive (PR-44); the gate
    # cites the record that says what they found.
    from . import native_evidence, signed_history, signing
    from .seed import ISSUER_ORG
    for artefact in store.q(
            "SELECT id FROM signed_artefacts WHERE batch_revision_id IN "
            "(SELECT id FROM batch_revisions WHERE batch_id=?) AND "
            "validation_status!='verified'", (batch_id,)):
        native_evidence.verify_signed_artefact(store, _actor_for(store, KABIR),
                                               artefact["id"])
    g3_native = native_evidence.register_signed_artefact(
        store, _actor_for(store, MEERA), artefact_kind="NATIVE_SIGNED_DOCUMENT",
        issuer_org_id=ISSUER_ORG, issuer_ref="Signed stop notice (fictional)",
        raw_content=b"native container (fictional) PR-41 replay",
        certificate_chain_digest="chain-digest-pr41",
        media_type="application/pkcs7",
        batch_revision_id=store.q1(
            "SELECT id FROM batch_revisions WHERE batch_id=? ORDER BY revision_no "
            "DESC LIMIT 1", (batch_id,))["id"])
    native_evidence.verify_signed_artefact(store, _actor_for(store, KABIR),
                                           g3_native["id"])
    g3_decision = store.q1(
        "SELECT d.* FROM decisions d JOIN batch_revisions r ON r.id=d.revision_id "
        "WHERE r.batch_id=? AND d.is_authorisation=1 ORDER BY d.created_at LIMIT 1",
        (batch_id,))
    if g3_decision is not None and store.q1(
            "SELECT id FROM decision_withdrawals WHERE decision_id=?",
            (g3_decision["id"],)) is None:
        g3_withdrawal = signing.withdraw_decision(
            store, _actor_for(store, MEERA), g3_decision["id"],
            withdrawal_ref="WD-REPLAY (fictional)",
            issuer_org_id=g3_decision["issuer_org_id"],
            reason="Scope replaced by a later order (fictional)")
        signing.verify_withdrawal(store, _actor_for(store, KABIR),
                                  g3_withdrawal["id"])
    signed_history_record = signed_history.record_signed_history(
        store, _actor_for(store, KABIR), project_id=project_id, batch_id=batch_id)

    # 4a4. G4's seven items are observations of the running arrangements (PR-45);
    # the gate cites the record of the observation rather than the item names.
    from . import shadow_observation
    observation_record = shadow_observation.record_shadow_observation(
        store, actor, project_id=project_id, batch_id=batch_id)

    # 4a5. G5's four items are observations of what this project delivered and
    # what the next one will run under (PR-46); the gate cites that record.
    from . import next_project
    g5_next = create_from_template(
        store, actor, template=structure_template(store, actor, project_id),
        name="Next site (fictional)", programme="IN-MH-TTC-DEMO-2")["project"]["id"]
    g5_policy = next_project._next_policy(
        store, _actor_for(store, MEERA), _actor_for(store, ROHAN),
        "IN-MH-TTC-DEMO-2:COMMISSIONING")
    next_project.declare_terms(
        store, actor, project_id=project_id, next_project_id=g5_next,
        policy_version_id=g5_policy["id"], price_basis="PER_CASE",
        price_amount_inr="1200.00",
        price_basis_ref="Pilot rate card R-2 (fictional)",
        receiver_mode="RECEIVER_LETTER")
    for case_row in store.q("SELECT id FROM batches WHERE project_id=? ORDER BY id",
                            (project_id,)):
        next_project.record_burden(
            store, actor, project_id=project_id, batch_id=case_row["id"],
            organisation_id=EPC_ORG, role="contractor", active_minutes=45,
            waiting_minutes=20, basis_ref="Time log TL-1 (fictional)")
    next_project_record = next_project.record_next_project(
        store, actor, project_id=project_id)

    # 4b. the gates, each signed by the accountable reviewer.
    projects.set_party(store, actor, project_id, "ehs_lead", {
        "organisation_id": EPC_ORG,
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    projects.set_party(store, actor, project_id, "consent_holder", {
        "organisation_id": UTIL_ORG,
        "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    signatures = [("G1", FARAH, "ehs_lead"), ("G1", KABIR, "consent_holder"),
                  ("G2", NIKHIL, "contractor_signatory"),
                  ("G2", ASHA, "contractor_preparer"),
                  ("G3", KABIR, "records_officer"),
                  ("G4", FARAH, "org_admin"),
                  ("G4", MEERA, "utility_decision_officer"),
                  ("G5", MEERA, "utility_decision_officer"),
                  ("G5", KABIR, "records_officer")]
    cited = {"G1": (discovery_record, "discovery_record"),
             "G2": (workflow_record, "workflow_record"),
             "G3": (signed_history_record, "signed_history_record"),
             "G4": (observation_record, "shadow_observation_record"),
             "G5": (next_project_record, "next_project_record")}
    for gate, person, role in signatures:
        record, kind = cited.get(gate, (None, None))
        record_gate_evidence(
            store, _actor_for(store, person),
            release_ref="REL-REPLAY", gate=gate,
            items=list(GATES[gate]["items"]),
            evidence_items=([{"item": item, "ref": record["record_id"],
                              "kind": kind} for item in GATES[gate]["items"]]
                            if record is not None else None),
            evidence_ref=f"{gate}-evidence (fictional)",
            signer_role=role, project_id=project_id)
    ready = release_state(store, actor, "REL-REPLAY")

    # 5. a new state invalidates the evidence and demands A14–A21 again.
    after_trigger = record_release_trigger(
        store, actor, release_ref="REL-REPLAY", trigger="NEW_STATE",
        reason="Activating a second state (fictional)")

    # 6. a new project reuses the structure and inherits no permission.
    template = structure_template(store, actor, project_id)
    copied = create_from_template(store, actor, template=template,
                                  name="Second site (fictional)",
                                  programme="IN-MH-TTC-DEMO-2")

    record = minimum_record(store, actor, batch_id)
    checks = {
        "one_row_per_required_decision":
            len(record["rows"]) == len(REQUIRED_DECISIONS)
            and record["integrity"]["one_row_per_required_decision"],
        "every_row_names_all_thirteen_fields":
            all(item["fields_recorded"] == item["fields_required"]
                for item in record["rows"] if item["row_id"]),
        "site_and_network_sit_beside_the_missing_receiver":
            set(summary["approved_rows"]) == {"site", "network"}
            and [item["obligation"] for item in summary["blocking_rows"]]
            == ["destination"],
        "the_next_task_belongs_to_the_receiver_reviewer":
            destination_task["owner_role"] == "destination_operator"
            and destination_task["action"] == "VERIFY_RECEIVER_SCOPE",
        "a_repeated_site_consent_does_not_close_the_receiver_gap":
            "another upload of the site consent"
            in destination_task["not_satisfied_by"],
        "one_unknown_row_withholds_the_external_summary":
            not summary["positive"]
            and summary["verdict"] == "EXTERNAL_SUMMARY_WITHHELD",
        "the_receiver_row_makes_the_summary_positive":
            after["positive"] and not before["positive"],
        "a_row_needs_the_current_proposal_or_an_applicable_standing":
            elsewhere == "STANDING_NOT_APPLICABLE",
        "every_gate_has_its_accountable_signer": ready["state"] ==
            "READY_FOR_RELEASE" and not ready["missing_gates"],
        "a_new_state_forces_the_re_run":
            after_trigger["state"] == "HOLD"
            and len(after_trigger["rerun_required"]) == 8,
        "a_new_project_inherits_no_permission":
            copied["inherited_counts"] == {"instruments": 0,
                                           "standing_determinations": 0,
                                           "decision_record_rows": 0}
            and copied["permissions_inherited"] is False,
    }
    return {
        "checks": checks, "passed": all(checks.values()),
        "failed": sorted(k for k, v in checks.items() if not v),
        "proposal_revision_id": proposal,
        "summary_sentences": summary["sentences"],
        "next_task_destination": destination_task,
        "receiver_row_status": receiver["status"],
        "release_state": ready["state"],
        "release_after_trigger": after_trigger["state"],
        "rerun_required": [item["acceptance"] for item in
                           after_trigger["rerun_required"]],
        "inherited_counts": copied["inherited_counts"],
        "report": ("The decision record shows what is on file, per decision, and "
                   "names the reviewer who owns each gap; the gates are signed by "
                   "the accountable owners and A14–A21 run again for a new state."
                   if all(checks.values()) else
                   "The record or the gates do not hold; see the failed checks."),
    }


def _print_replay(result: dict) -> None:  # pragma: no cover
    for key, value in result["checks"].items():
        print(f"{'PASS' if value else 'FAIL'}  {key}")
    print("\nthe external summary:")
    for sentence in result["summary_sentences"]:
        print("  -", sentence)
    print("\nnext task (destination):", result["next_task_destination"]["action"],
          "→", result["next_task_destination"]["owner_role"])
    print("release state:", result["release_state"], "| after a new state:",
          result["release_after_trigger"])
    print("re-run:", ", ".join(result["rerun_required"]))
    print("new project inherited:", result["inherited_counts"])
    print("result:", result["report"])


def _cli(argv=None) -> int:  # pragma: no cover
    import argparse

    parser = argparse.ArgumentParser(prog="python3 -m app.decision_record")
    parser.add_argument("command", nargs="?", default="pr41",
                        choices=["pr41", "gates", "rerun"])
    parser.add_argument("--db", default="data/pilot.db")
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    parser.add_argument("--release", default="REL-1")
    parser.add_argument("--json", action="store_true")
    parser.epilog = ("`pr41` replays the minimum production decision record and "
                     "the release gates; pass --db :memory: for a throwaway run.")
    args = parser.parse_args(argv)
    if args.db == "data/pilot.db":
        args.db = ":memory:"      # the replay is from zero, never into the pilot
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db)
    seed_demo(store)
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=args.org, mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    if args.command == "gates":
        out = release_state(store, actor, args.release)
    elif args.command == "rerun":
        out = rerun_matrix()
    else:
        out = pr41_replay(store, actor)
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0 if out.get("passed", True) else 3
    if args.command == "pr41":
        _print_replay(out)
    elif args.command == "gates":
        print(f"release {out['release_ref']}: {out['state']}")
        for gate, entry in out["gates"].items():
            print(f"  {gate} {entry['name']:<20} signed {entry['signers']} "
                  f"missing items {entry['missing_items']}")
        print(out["summary"])
    else:
        for key, value in out["acceptances"].items():
            print(f"{key}  {value['row']}  {value['replay']}")
    return 0 if out.get("passed", True) else 3


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
