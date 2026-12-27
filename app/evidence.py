"""PR-10 Immutable lab evidence and PR-37 independent lab verification.

Evidence files are immutable versions: a corrected report is a new version
linked via `supersedes_id`, never an overwrite, so both byte streams (digest +
result text) are preserved and a diff can be shown.  Importing a correction
flags decisions taken against the superseded version for review (the audit
event carries `flagged_for_review`; signing in later iterations consumes it).

Lab scope is verified independently of the issuer's claim: a certificate is
only believed for a reported matrix when the certificate is date-valid at the
report time AND its scope rows include that matrix.  An out-of-scope report is
preserved as evidence of what was submitted, but it cannot satisfy a mandatory
evidence test, and an ordinary custody split record can never stand in for the
required official reference (certificate attestation).  See ADR 03; ADR 15
hardens the import start state, human-review gate and decision flagging.
"""
from __future__ import annotations

import json
from datetime import datetime, time, timezone

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_iso, now_dt, parse_instant, parse_date, iso_z, sha256_hex

SCAN_STATUSES = {"quarantined", "scanned", "cleared"}
DIFF_FIELDS = ("issuer", "report_id", "issue_time", "amendment_link", "method",
               "result_text", "qualifier", "unit", "reporting_limit",
               "analyst_or_org", "review_status", "provenance", "raw_digest",
               "media_type", "file_length", "scan_status")


# ------------------------------------------------------------------ helpers
def _public_row(row) -> dict:
    """Never hand raw stored bytes to an API response (PR-24 retains them
    for export only); expose whether the original bytes exist instead."""
    out = dict(row)
    out["original_bytes_retained"] = out.pop("content_blob", None) is not None
    return out


def _evidence_or_404(store: Store, evidence_id) -> dict:
    row = store.q1("SELECT * FROM evidence_files WHERE id=?", (evidence_id,))
    if not row:
        raise concealed_not_found()
    return _public_row(row)


def _require_evidence_access(store: Store, actor: Actor, ev: dict) -> dict:
    """Revision-linked evidence inherits batch visibility.  Unlinked pilot
    evidence is visible to any authenticated actor (no case data is linked),
    matching the PR-1 fixture posture; signing iterations tighten this."""
    if ev.get("batch_revision_id"):
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (ev["batch_revision_id"],))
        if not rev:
            raise concealed_not_found()
        cases.require_batch_access(store, actor, rev["batch_id"])
    return ev


def describe_bytes(raw_content) -> tuple[str, int]:
    if isinstance(raw_content, (bytes, bytearray)):
        data = bytes(raw_content)
    else:
        data = str(raw_content).encode("utf-8")
    return sha256_hex(data), len(data)


# --------------------------------------------------------------- evidence files
def record_evidence_file(store: Store, actor: Actor, *, issuer, report_id,
                         issue_time=None, amendment_link="", method="",
                         result_text="", qualifier="", unit="",
                         reporting_limit="", analyst_or_org="", provenance="",
                         raw_digest=None, raw_content=None, media_type="",
                         file_length=None,
                         review_status="pending", scan_status="quarantined",
                         batch_revision_id=None, supersedes_id=None,
                         immutable_version=None) -> dict:
    if not issuer or not str(issuer).strip():
        raise missing_basis("issuer")
    if not report_id or not str(report_id).strip():
        raise missing_basis("report_id")
    if scan_status not in SCAN_STATUSES:
        raise validation("scan_status is not recognised.",
                         allowed=sorted(SCAN_STATUSES))
    if review_status not in {"pending", "in_review", "accepted", "rejected",
                             "superseded"}:
        raise validation("review_status is not recognised.")
    digest = None
    computed_length = 0
    if raw_content is not None:
        digest, computed_length = describe_bytes(raw_content)
    supplied = str(raw_digest).strip().lower() if raw_digest else None
    if supplied and digest and supplied != digest:
        # The computed digest of the received bytes is authoritative; a
        # caller-supplied digest that disagrees would anchor the registry
        # to bytes that were never received (ADR 15).
        raise validation("raw_digest does not match the received content.",
                         code="DIGEST_MISMATCH")
    if not digest:
        digest = supplied
    if not digest:
        raise missing_basis("raw_content or raw_digest")
    if file_length is not None:
        try:
            file_length = int(file_length)
        except (TypeError, ValueError):
            raise validation("file_length must be a non-negative integer.",
                             code="FILE_LENGTH_INVALID")
        if file_length < 0:
            raise validation("file_length must be a non-negative integer.",
                             code="FILE_LENGTH_INVALID")
    else:
        file_length = computed_length
    issued = parse_instant(str(issue_time), "issue_time") if issue_time else None
    if issued is not None and issued > now_dt():
        raise validation("issue_time cannot be in the future.",
                         code="TIME_INCONSISTENT", field="issue_time")
    if immutable_version is not None and int(immutable_version) < 1:
        raise validation("immutable_version must be a positive integer.",
                         code="IMMUTABLE_VERSION_INVALID")

    project_id = None
    if batch_revision_id:
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (batch_revision_id,))
        if not rev:
            raise concealed_not_found()
        cases.require_unsealed(dict(rev))
        batch = cases.require_batch_access(store, actor, rev["batch_id"])
        project_id = batch["project_id"]
    auth.check_action(store, actor, "evidence_record", project_id=project_id)

    if supersedes_id:
        # The correction chain is same-report and visibility-checked before
        # any linkage answer is given (concealed 404 for other cases).
        prior_pre = _require_evidence_access(
            store, actor, _evidence_or_404(store, supersedes_id))
        if (prior_pre["issuer"] != str(issuer).strip()
                or prior_pre["report_id"] != str(report_id).strip()):
            raise validation(
                "supersedes_id belongs to a different report; a correction "
                "supersedes a version of the same issuer + report_id.",
                code="SUPERSEDES_MISMATCH")
    flagged: list = []
    flagged_decisions: list = []
    # The original bytes are retained with the record so an export can ship
    # the originals rather than only their digests (PR-24).  Legacy rows
    # recorded before this iteration verify as reference-only, honestly.
    content_blob = None
    if raw_content is not None:
        content_blob = (bytes(raw_content) if isinstance(raw_content, (bytes, bytearray))
                        else str(raw_content).encode("utf-8"))
    with store.tx() as conn:
        if supersedes_id:
            already = conn.execute(
                "SELECT id FROM evidence_files WHERE supersedes_id=?",
                (supersedes_id,)).fetchone()
            if already:
                raise validation(
                    "This version has already been superseded; import the "
                    "correction as superseding the correction.",
                    code="EVIDENCE_ALREADY_SUPERSEDED")
        prior = None
        if supersedes_id:
            prior = conn.execute("SELECT * FROM evidence_files WHERE id=?",
                                 (supersedes_id,)).fetchone()
            if not prior:
                raise validation("supersedes_id does not resolve to evidence.",
                                 missing_field="supersedes_id")
            flagged = [supersedes_id]
        if immutable_version is None:
            row = conn.execute(
                "SELECT COALESCE(MAX(immutable_version),0) AS mx FROM evidence_files "
                "WHERE issuer=? AND report_id=?",
                (str(issuer).strip(), str(report_id).strip())).fetchone()
            immutable_version = int(row["mx"]) + 1
        existing = conn.execute(
            "SELECT * FROM evidence_files WHERE issuer=? AND report_id=? "
            "AND immutable_version=?",
            (str(issuer).strip(), str(report_id).strip(), immutable_version)).fetchone()
        if existing:
            if existing["raw_digest"] == digest and not supersedes_id:
                # Byte-identical re-import: idempotent no-op, nothing duplicated.
                return {**get_evidence_file(store, actor, existing["id"]),
                        "duplicate": True, "flagged_for_review": [],
                        "flagged_decision_ids": []}
            raise validation(
                "This immutable version already exists with different bytes; "
                "import the correction as a new version superseding it.",
                code="EVIDENCE_VERSION_CONFLICT",
                existing_evidence_id=existing["id"],
                immutable_version=immutable_version)
        ev_id = new_id("EVD")
        # Start state is server-forced (ADR 15): imports always land
        # quarantined/pending below, whatever the caller supplied.
        conn.execute(
            "INSERT INTO evidence_files(id,issuer,report_id,issue_time,"
            "amendment_link,method,result_text,qualifier,unit,reporting_limit,"
            "analyst_or_org,review_status,provenance,raw_digest,media_type,"
            "file_length,scan_status,immutable_version,supersedes_id,"
            "batch_revision_id,recorded_by,created_at,content_blob) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ev_id, str(issuer).strip(), str(report_id).strip(),
             iso_z(issued) if issued else None, amendment_link or "",
             method or "", result_text or "", qualifier or "", unit or "",
             reporting_limit or "", analyst_or_org or "",
             "pending", provenance or "", digest, media_type or "",
             file_length, "quarantined", int(immutable_version),
             supersedes_id or None, batch_revision_id or None,
             actor.person_id, now_iso(), content_blob))
        if prior and prior["review_status"] != "superseded":
            conn.execute(
                "UPDATE evidence_files SET review_status='superseded' WHERE id=?",
                (supersedes_id,))
        if prior and prior["batch_revision_id"]:
            # ADR 15: decisions that relied on the superseded version are
            # flagged in the same transaction; a verified authorisation's
            # reliance is downgraded immediately so current reliance stops
            # before any new verification happens.
            dec_rows = conn.execute(
                "SELECT id, reliance_status, flagged_evidence_json FROM "
                "decisions WHERE revision_id=? ORDER BY created_at, id",
                (prior["batch_revision_id"],)).fetchall()
            for dec in dec_rows:
                flagged_ids = json.loads(dec["flagged_evidence_json"] or "[]")
                if supersedes_id not in flagged_ids:
                    flagged_ids.append(supersedes_id)
                reliance = dec["reliance_status"]
                if reliance == "verified_external_authorisation":
                    reliance = "flagged_for_review"
                conn.execute(
                    "UPDATE decisions SET flagged_for_review=1, "
                    "flagged_evidence_json=?, reliance_status=? WHERE id=?",
                    (json.dumps(flagged_ids, sort_keys=True), reliance, dec["id"]))
                flagged_decisions.append(dec["id"])
                store.append_event(
                    conn, organisation_id=actor.acting_org_id,
                    project_id=project_id, actor_person_id=actor.person_id,
                    action="DECISION_FLAGGED_FOR_REVIEW", entity_type="decision",
                    entity_id=dec["id"],
                    payload={"evidence_id": supersedes_id,
                             "superseded_by": ev_id,
                             "reliance_status": reliance})
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="EVIDENCE_RECORDED", entity_type="evidence_file",
                           entity_id=ev_id,
                           payload={"issuer": str(issuer).strip(),
                                    "report_id": str(report_id).strip(),
                                    "immutable_version": int(immutable_version),
                                    "raw_digest": digest,
                                    "supersedes_id": supersedes_id or None,
                                    "flagged_for_review": flagged,
                                    "requires_decision_review": bool(flagged)})
    out = get_evidence_file(store, actor, ev_id)
    out["duplicate"] = False
    out["flagged_for_review"] = flagged
    out["requires_decision_review"] = bool(flagged)
    out["flagged_decision_ids"] = flagged_decisions
    return out


def get_evidence_file(store: Store, actor: Actor, evidence_id) -> dict:
    ev = _require_evidence_access(store, actor, _evidence_or_404(store, evidence_id))
    out = _public_row(ev)
    out["superseded_by"] = [dict(r) for r in store.q(
        "SELECT id, immutable_version, raw_digest FROM evidence_files "
        "WHERE supersedes_id=?", (evidence_id,))]
    out["attestations"] = [dict(r) for r in store.q(
        "SELECT * FROM evidence_attestations WHERE evidence_id=?", (evidence_id,))]
    return out


def list_evidence_files(store: Store, actor: Actor, batch_revision_id=None) -> list:
    if batch_revision_id:
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (batch_revision_id,))
        if not rev:
            raise concealed_not_found()
        cases.require_batch_access(store, actor, rev["batch_id"])
        rows = store.q("SELECT * FROM evidence_files WHERE batch_revision_id=? "
                       "ORDER BY created_at, id", (batch_revision_id,))
        return [_public_row(r) for r in rows]
    rows = store.q("SELECT * FROM evidence_files ORDER BY created_at, id")
    out = []
    for r in rows:
        try:
            _require_evidence_access(store, actor, dict(r))
        except ApiError:
            continue  # invisible rows only; real faults must surface
        out.append(_public_row(r))
    return out


SCAN_RANK = {"quarantined": 0, "scanned": 1, "cleared": 2}
# Human review transitions (ADR 15).  "superseded" is system-only (set by a
# correction import) and "accepted" is manually terminal.
REVIEW_TRANSITIONS = {
    "pending": {"in_review", "accepted", "rejected"},
    "in_review": {"accepted", "rejected"},
    "rejected": {"in_review"},
    "accepted": set(),
    "superseded": set(),
}


def _evidence_project(store: Store, actor: Actor, ev: dict):
    """Sealed-revision guard + project scope for evidence mutations."""
    if not ev.get("batch_revision_id"):
        return None
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                   (ev["batch_revision_id"],))
    if not rev:
        raise concealed_not_found()
    cases.require_unsealed(dict(rev))
    return cases.require_batch_access(store, actor, rev["batch_id"])["project_id"]


def set_scan_status(store: Store, actor: Actor, evidence_id, scan_status) -> dict:
    if scan_status not in SCAN_STATUSES:
        raise validation("scan_status is not recognised.",
                         allowed=sorted(SCAN_STATUSES))
    ev = _require_evidence_access(store, actor, _evidence_or_404(store, evidence_id))
    project_id = _evidence_project(store, actor, ev)
    auth.check_action(store, actor, "evidence_verify", project_id=project_id)
    if SCAN_RANK[scan_status] < SCAN_RANK[ev["scan_status"]]:
        # Scan state only moves forward; re-quarantining a cleared file
        # would silently erase the clearance a rule may have relied on.
        raise validation("scan_status cannot move backwards.",
                         code="SCAN_STATUS_BACKWARD",
                         current=ev["scan_status"], requested=scan_status)
    if scan_status == ev["scan_status"]:
        return get_evidence_file(store, actor, evidence_id)  # idempotent
    with store.tx() as conn:
        conn.execute("UPDATE evidence_files SET scan_status=? WHERE id=?",
                     (scan_status, evidence_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="EVIDENCE_SCAN_STATUS", entity_type="evidence_file",
                           entity_id=evidence_id, payload={"scan_status": scan_status})
    return get_evidence_file(store, actor, evidence_id)


def set_review_status(store: Store, actor: Actor, evidence_id, review_status) -> dict:
    """PR-10 import review: a human verifies the extracted fields against
    the original; only their acceptance lets a rule use the file (ADR 15)."""
    ev = _require_evidence_access(store, actor, _evidence_or_404(store, evidence_id))
    project_id = _evidence_project(store, actor, ev)
    auth.check_action(store, actor, "evidence_verify", project_id=project_id)
    target = str(review_status or "").strip()
    if target not in REVIEW_TRANSITIONS:
        raise validation("review_status is not recognised.",
                         allowed=sorted(REVIEW_TRANSITIONS))
    if target == ev["review_status"]:
        return get_evidence_file(store, actor, evidence_id)  # idempotent
    if target not in REVIEW_TRANSITIONS[ev["review_status"]]:
        raise validation("review_status cannot move from "
                         f"{ev['review_status']} to {target} manually.",
                         code="REVIEW_TRANSITION_INVALID",
                         current=ev["review_status"], requested=target)
    with store.tx() as conn:
        conn.execute("UPDATE evidence_files SET review_status=? WHERE id=?",
                     (target, evidence_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="EVIDENCE_REVIEW_STATUS",
                           entity_type="evidence_file", entity_id=evidence_id,
                           payload={"review_status": target,
                                    "previous_status": ev["review_status"]})
    return get_evidence_file(store, actor, evidence_id)


def diff_evidence_files(store: Store, actor: Actor, evidence_id,
                        against_id=None) -> dict:
    """PR-10: show the difference between a corrected report and the version it
    supersedes (or an explicit counterpart).  Both versions are preserved."""
    current = _require_evidence_access(
        store, actor, _evidence_or_404(store, evidence_id))
    other_id = against_id or current.get("supersedes_id")
    if not other_id:
        raise missing_basis("against_id or a supersedes link")
    other = _require_evidence_access(
        store, actor, _evidence_or_404(store, other_id))
    diffs = []
    for field in DIFF_FIELDS:
        before, after = other.get(field), current.get(field)
        if before != after:
            diffs.append({"field": field, "before": before, "after": after})
    return {"evidence_id": evidence_id, "compared_against_id": other_id,
            "both_preserved": True,
            "raw_digest_changed": other.get("raw_digest") != current.get("raw_digest"),
            "diffs": diffs}


# --------------------------------------------------------------- lab certificates
def _parse_cert_bound(value, field, *, is_end=False):
    """Accept an instant or a date-only bound; dates stay dates (PRD 13)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = str(value).strip()
    if len(text) == 10 and text[4] == "-" and "T" not in text:
        return parse_date(text, field).isoformat()
    return iso_z(parse_instant(text, field))


def _bound_instant(value, *, is_end=False):
    if value is None:
        return None
    text = str(value)
    if len(text) == 10 and "T" not in text:
        d = parse_date(text, "certificate_bound")
        return datetime.combine(d, time.max if is_end else time.min,
                                tzinfo=timezone.utc)
    return parse_instant(text, "certificate_bound")


def record_lab_certificate(store: Store, actor: Actor, *, certificate_number,
                           scopes, valid_from=None, valid_to=None,
                           scope_attachment_digest="", source_checked="",
                           reviewer="", discrepancy="", follow_up="") -> dict:
    if not certificate_number or not str(certificate_number).strip():
        raise missing_basis("certificate_number")
    if not scopes:
        raise missing_basis("scopes")
    for s in scopes:
        if not s.get("matrix"):
            raise missing_basis("scopes[].matrix")
    v_from = _parse_cert_bound(valid_from, "valid_from")
    v_to = _parse_cert_bound(valid_to, "valid_to", is_end=True)
    auth.check_action(store, actor, "evidence_record")
    cert_id = new_id("CERT")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO lab_certificates(id,certificate_number,"
            "scope_attachment_digest,valid_from,valid_to,source_checked,reviewer,"
            "discrepancy,follow_up,status,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (cert_id, str(certificate_number).strip(), scope_attachment_digest or "",
             v_from, v_to, source_checked or "", reviewer or actor.person_id,
             discrepancy or "", follow_up or "", "recorded", actor.person_id,
             now_iso()))
        for s in scopes:
            conn.execute(
                "INSERT OR IGNORE INTO lab_certificate_scopes(certificate_id,matrix,"
                "parameter,method) VALUES(?,?,?,?)",
                (cert_id, str(s["matrix"]).strip(), (s.get("parameter") or "").strip(),
                 (s.get("method") or "").strip()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="LAB_CERTIFICATE_RECORDED", entity_type="lab_certificate",
                           entity_id=cert_id,
                           payload={"certificate_number": str(certificate_number).strip(),
                                    "scope_matrices": [s["matrix"] for s in scopes]})
    return get_lab_certificate(store, actor, cert_id)


def get_lab_certificate(store: Store, actor: Actor, certificate_id) -> dict:
    row = store.q1("SELECT * FROM lab_certificates WHERE id=?", (certificate_id,))
    if not row:
        raise concealed_not_found()
    out = dict(row)
    out["scopes"] = [dict(r) for r in store.q(
        "SELECT * FROM lab_certificate_scopes WHERE certificate_id=? ORDER BY matrix",
        (certificate_id,))]
    return out


def verify_lab_scope(store: Store, evidence_id, certificate_id, matrix_reported,
                     *, parameter="", method="", as_of=None) -> dict:
    """PR-37 independent verification: date-valid AND matrix in scope."""
    ev = store.q1("SELECT * FROM evidence_files WHERE id=?", (evidence_id,))
    if not ev:
        raise concealed_not_found()
    cert = store.q1("SELECT * FROM lab_certificates WHERE id=?", (certificate_id,))
    if not cert:
        raise concealed_not_found()
    reasons = []
    if as_of is None:
        as_of_dt = parse_instant(ev["issue_time"], "issue_time") if ev["issue_time"] else now_dt()
    elif isinstance(as_of, datetime):
        as_of_dt = as_of.astimezone(timezone.utc)
    else:
        as_of_dt = parse_instant(str(as_of), "as_of")
    v_from = _bound_instant(cert["valid_from"])
    v_to = _bound_instant(cert["valid_to"], is_end=True)
    if v_from and as_of_dt < v_from:
        reasons.append("CERTIFICATE_NOT_YET_VALID")
    if v_to and as_of_dt > v_to:
        reasons.append("CERTIFICATE_EXPIRED")
    wanted = (matrix_reported or "").strip().lower()
    scopes = store.q("SELECT * FROM lab_certificate_scopes WHERE certificate_id=?",
                     (certificate_id,))
    matched = False
    for s in scopes:
        if s["matrix"].strip().lower() != wanted:
            continue
        if parameter and s["parameter"] and s["parameter"].strip().lower() != parameter.strip().lower():
            continue
        if method and s["method"] and s["method"].strip().lower() != method.strip().lower():
            continue
        matched = True
        break
    if not matched:
        reasons.append("MATRIX_NOT_IN_SCOPE")
    return {"status": "in_scope" if not reasons else "out_of_scope",
            "reasons": reasons, "certificate_id": certificate_id,
            "certificate_number": cert["certificate_number"],
            "matrix_reported": matrix_reported,
            "as_of": iso_z(as_of_dt)}


def attest_evidence(store: Store, actor: Actor, *, evidence_id, certificate_id,
                    matrix_reported, parameter="", method="") -> dict:
    ev = _require_evidence_access(store, actor, _evidence_or_404(store, evidence_id))
    cert = store.q1("SELECT * FROM lab_certificates WHERE id=?", (certificate_id,))
    if not cert:
        raise concealed_not_found()
    project_id = _evidence_project(store, actor, ev)
    if ev["review_status"] == "superseded":
        raise validation("A superseded evidence version cannot be attested.",
                         code="EVIDENCE_SUPERSEDED")
    auth.check_action(store, actor, "evidence_verify", project_id=project_id)
    verdict = verify_lab_scope(store, evidence_id, certificate_id, matrix_reported,
                               parameter=parameter, method=method)
    att_id = new_id("ATT")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO evidence_attestations(id,evidence_id,certificate_id,"
            "matrix_reported,status,created_at) VALUES(?,?,?,?,?,?)",
            (att_id, evidence_id, certificate_id, matrix_reported or "",
             verdict["status"], now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="EVIDENCE_ATTESTED", entity_type="evidence_file",
                           entity_id=evidence_id,
                           payload={"certificate_id": certificate_id,
                                    "matrix_reported": matrix_reported,
                                    "status": verdict["status"],
                                    "reasons": verdict["reasons"]})
    return {"attestation_id": att_id, "evidence_id": evidence_id,
            "certificate_id": certificate_id, "matrix_reported": matrix_reported,
            "status": verdict["status"], "verification": verdict}


def mandatory_evidence_test(store: Store, actor: Actor, evidence_id, *,
                            required_matrix, parameter="", method="") -> dict:
    """PR-37: satisfied only by a cleared file with an in-scope official
    reference (verified certificate).  A custody split record is not an
    official reference; an out-of-scope certificate preserves the report but
    fails this test."""
    ev = _require_evidence_access(store, actor, _evidence_or_404(store, evidence_id))
    blockers = []
    if ev["scan_status"] != "cleared":
        blockers.append({"code": "EVIDENCE_NOT_CLEARED",
                         "message": "Evidence is quarantined/not cleared and "
                                    "cannot be relied upon.",
                         "scan_status": ev["scan_status"]})
    if ev["review_status"] == "superseded":
        blockers.append({"code": "EVIDENCE_SUPERSEDED",
                         "message": "This version was superseded by a corrected "
                                    "report; it is preserved but satisfies no rule.",
                         "review_status": ev["review_status"]})
    elif ev["review_status"] != "accepted":
        blockers.append({"code": "EVIDENCE_NOT_REVIEWED",
                         "message": "No human review has accepted this evidence; "
                                    "rules may not use it yet.",
                         "review_status": ev["review_status"]})
    in_scope = False
    saw_out_of_scope = []
    for att in store.q("SELECT * FROM evidence_attestations WHERE evidence_id=?",
                       (evidence_id,)):
        verdict = verify_lab_scope(store, evidence_id, att["certificate_id"],
                                   required_matrix, parameter=parameter,
                                   method=method)
        if verdict["status"] == "in_scope":
            in_scope = True
        else:
            saw_out_of_scope.append({"certificate_id": att["certificate_id"],
                                     "reasons": verdict["reasons"]})
    if not in_scope:
        if saw_out_of_scope:
            blockers.append({
                "code": "LAB_SCOPE_NOT_ESTABLISHED",
                "message": "No verified certificate covers the required matrix; "
                           "the report is preserved but cannot satisfy the "
                           "mandatory evidence requirement.",
                "attestations": saw_out_of_scope})
        else:
            blockers.append({
                "code": "MISSING_OFFICIAL_REFERENCE",
                "message": "A required official reference (verified lab "
                           "certificate) is missing; an ordinary split/custody "
                           "record cannot satisfy this check."})
    return {"evidence_id": evidence_id, "required_matrix": required_matrix,
            "satisfied": not blockers, "blockers": blockers,
            "report_preserved": True}
