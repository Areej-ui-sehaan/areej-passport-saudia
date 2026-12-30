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

#: PR-37: what a requirement can be about.  A laboratory scope, a statutory
#: record and a contractual custody chain are three different questions and are
#: answered by three different bodies of evidence.
REQUIREMENT_KINDS = ("laboratory_scope", "statutory", "contractual")

#: Recognition outcomes, most severe first.  "unrecorded" is not a failure of
#: the certificate; it is the absence of an independent fact about the lab.
RECOGNITION_STATES = ("withdrawn", "expired", "not_yet", "unrecorded", "recognised")

#: Documented deficiency codes.  A free-text reason is still required beside the
#: code, because "OTHER" alone tells a later reader nothing.
DEFICIENCY_CODES = ("SCOPE_EXCLUDED", "CERTIFICATE_EXPIRED", "RECOGNITION_LAPSED",
                    "PARAMETER_NOT_COVERED", "METHOD_NOT_COVERED",
                    "ATTACHMENT_ILLEGIBLE", "REPORT_LINK_MISSING",
                    "ISSUER_UNVERIFIED", "OTHER")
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
                         immutable_version=None, sampled_at=None,
                         tested_at=None) -> dict:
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
    # PR-37: the dates a scope applies to are the sampling and test dates, not
    # the date the paperwork moved.  Both are stored when supplied and are never
    # inferred from the issue time.
    sampled = parse_instant(str(sampled_at), "sampled_at") if sampled_at else None
    tested = parse_instant(str(tested_at), "tested_at") if tested_at else None
    for field, moment in (("sampled_at", sampled), ("tested_at", tested)):
        if moment is not None and moment > now_dt():
            raise validation(f"{field} cannot be in the future.",
                             code="TIME_INCONSISTENT", field=field)
    if sampled is not None and tested is not None and tested < sampled:
        raise validation("tested_at cannot precede sampled_at.",
                         code="TIME_INCONSISTENT", field="tested_at")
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
            "batch_revision_id,recorded_by,created_at,content_blob,sampled_at,"
            "tested_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ev_id, str(issuer).strip(), str(report_id).strip(),
             iso_z(issued) if issued else None, amendment_link or "",
             method or "", result_text or "", qualifier or "", unit or "",
             reporting_limit or "", analyst_or_org or "",
             "pending", provenance or "", digest, media_type or "",
             file_length, "quarantined", int(immutable_version),
             supersedes_id or None, batch_revision_id or None,
             actor.person_id, now_iso(), content_blob,
             iso_z(sampled) if sampled else None,
             iso_z(tested) if tested else None))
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
    # `ev` is already public (the blob became `original_bytes_retained`); running
    # the projection twice would report False for bytes that are in fact held.
    out = dict(ev)
    out["superseded_by"] = [dict(r) for r in store.q(
        "SELECT id, immutable_version, raw_digest FROM evidence_files "
        "WHERE supersedes_id=?", (evidence_id,))]
    out["attestations"] = [dict(r) for r in store.q(
        "SELECT * FROM evidence_attestations WHERE evidence_id=?", (evidence_id,))]
    # PR-37: what is wrong with this report is part of reading it.
    out["deficiencies"] = deficiencies_for(store, "evidence", evidence_id)
    out["official_references"] = list_official_references(store, evidence_id=evidence_id)
    out["is_statutory_record"] = any(r["is_statutory"]
                                     for r in out["official_references"])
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
                           reviewer="", discrepancy="", follow_up="",
                           laboratory_id=None, accreditation_ref="") -> dict:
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
    if laboratory_id:
        got = _laboratory_or_404(store, laboratory_id)
        if not str(accreditation_ref or "").strip():
            # The certificate sits against a recognised lab, so the accreditation
            # it is issued under has to be named rather than assumed.
            raise missing_basis("accreditation_ref (the recognition the "
                                "certificate is issued under)")
        if (str(accreditation_ref).strip() != got["accreditation_ref"]):
            raise validation(
                "accreditation_ref does not match the recognition on file for "
                "this laboratory; a certificate cannot cite a recognition the "
                "register does not hold.",
                code="ACCREDITATION_MISMATCH", laboratory_id=laboratory_id,
                on_record=got["accreditation_ref"],
                cited=str(accreditation_ref).strip())
    cert_id = new_id("CERT")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO lab_certificates(id,certificate_number,"
            "scope_attachment_digest,valid_from,valid_to,source_checked,reviewer,"
            "discrepancy,follow_up,status,recorded_by,created_at,laboratory_id,"
            "accreditation_ref) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cert_id, str(certificate_number).strip(), scope_attachment_digest or "",
             v_from, v_to, source_checked or "", reviewer or actor.person_id,
             discrepancy or "", follow_up or "", "recorded", actor.person_id,
             now_iso(), laboratory_id or None,
             str(accreditation_ref or "").strip()))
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
                                    "scope_matrices": [s["matrix"] for s in scopes],
                                    "laboratory_id": laboratory_id or None})
    return get_lab_certificate(store, actor, cert_id)


def get_lab_certificate(store: Store, actor: Actor, certificate_id) -> dict:
    row = store.q1("SELECT * FROM lab_certificates WHERE id=?", (certificate_id,))
    if not row:
        raise concealed_not_found()
    out = dict(row)
    out["scopes"] = [dict(r) for r in store.q(
        "SELECT * FROM lab_certificate_scopes WHERE certificate_id=? ORDER BY matrix",
        (certificate_id,))]
    out["deficiencies"] = deficiencies_for(store, "certificate", certificate_id)
    out["is_statutory_record"] = False
    return out


# ------------------------------------------------- laboratory recognition (37)
def _laboratory_or_404(store: Store, laboratory_id) -> dict:
    row = store.q1("SELECT * FROM laboratories WHERE id=?", (laboratory_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def record_laboratory(store: Store, actor: Actor, *, name, accreditation_ref,
                      scopes, recognised_from=None, recognised_to=None,
                      organisation_id=None) -> dict:
    """Register a laboratory as recognised for a period and a set of matrices.

    Recognition is a fact the platform holds, not something read off a
    certificate's letterhead: the certificate cites it, and verification checks
    it at the date of the test (PRD §13).
    """
    if not str(name or "").strip():
        raise missing_basis("name")
    if not str(accreditation_ref or "").strip():
        raise missing_basis("accreditation_ref")
    if not scopes:
        raise missing_basis("scopes")
    for scope in scopes:
        if not str(scope.get("matrix") or "").strip():
            raise missing_basis("scopes[].matrix")
    if organisation_id:
        auth.resolve_party_refs(store, None, organisation_id,
                                org_field="organisation_id")
    v_from = _parse_cert_bound(recognised_from, "recognised_from")
    v_to = _parse_cert_bound(recognised_to, "recognised_to", is_end=True)
    if v_from and v_to and str(v_from) > str(v_to):
        raise validation("recognised_from cannot follow recognised_to.",
                         code="TIME_INCONSISTENT", field="recognised_from")
    auth.check_action(store, actor, "evidence_record")
    lab_id = new_id("LAB")
    with store.tx() as conn:
        dup = conn.execute(
            "SELECT id FROM laboratories WHERE name=? AND accreditation_ref=?",
            (str(name).strip(), str(accreditation_ref).strip())).fetchone()
        if dup:
            raise validation(
                "This laboratory and accreditation are already on the register.",
                code="LABORATORY_ALREADY_RECORDED", laboratory_id=dup["id"])
        conn.execute(
            "INSERT INTO laboratories(id,name,accreditation_ref,organisation_id,"
            "recognised_from,recognised_to,status,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (lab_id, str(name).strip(), str(accreditation_ref).strip(),
             organisation_id or None, v_from, v_to, "recognised",
             actor.person_id, now_iso()))
        for scope in scopes:
            conn.execute(
                "INSERT OR IGNORE INTO laboratory_recognitions(laboratory_id,"
                "matrix,parameter,method) VALUES(?,?,?,?)",
                (lab_id, str(scope["matrix"]).strip(),
                 str(scope.get("parameter") or "").strip(),
                 str(scope.get("method") or "").strip()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="LABORATORY_RECOGNISED", entity_type="laboratory",
                           entity_id=lab_id,
                           payload={"name": str(name).strip(),
                                    "accreditation_ref": str(accreditation_ref).strip(),
                                    "matrices": [str(s["matrix"]).strip() for s in scopes],
                                    "recognised_from": v_from, "recognised_to": v_to})
    return get_laboratory(store, actor, lab_id)


def get_laboratory(store: Store, actor: Actor, laboratory_id) -> dict:
    out = _laboratory_or_404(store, laboratory_id)
    out["scopes"] = [dict(r) for r in store.q(
        "SELECT * FROM laboratory_recognitions WHERE laboratory_id=? "
        "ORDER BY matrix", (laboratory_id,))]
    return out


def list_laboratories(store: Store, actor: Actor) -> list:
    return [get_laboratory(store, actor, r["id"]) for r in store.q(
        "SELECT id FROM laboratories ORDER BY created_at, id")]


def withdraw_laboratory_recognition(store: Store, actor: Actor, laboratory_id, *,
                                    basis_ref) -> dict:
    """Withdraw recognition.  Certificates already issued stay recorded; what
    changes is that they no longer prove anything from this moment on."""
    lab = _laboratory_or_404(store, laboratory_id)
    if not str(basis_ref or "").strip():
        raise missing_basis("basis_ref (the withdrawal basis)")
    if lab["status"] == "withdrawn":
        raise validation("This recognition is already withdrawn.",
                         code="RECOGNITION_ALREADY_WITHDRAWN",
                         laboratory_id=laboratory_id)
    auth.check_action(store, actor, "evidence_verify")
    with store.tx() as conn:
        conn.execute("UPDATE laboratories SET status='withdrawn', "
                     "withdraw_basis_ref=? WHERE id=?",
                     (str(basis_ref).strip(), laboratory_id))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="LABORATORY_RECOGNITION_WITHDRAWN",
                           entity_type="laboratory", entity_id=laboratory_id,
                           payload={"basis_ref": str(basis_ref).strip()})
    return get_laboratory(store, actor, laboratory_id)


def laboratory_recognition_at(store: Store, laboratory_id, as_of) -> dict:
    """Was this laboratory recognised for this matrix on this date?"""
    lab = _laboratory_or_404(store, laboratory_id)
    reasons = []
    state = "recognised"
    if lab["status"] == "withdrawn":
        state = "withdrawn"
        reasons.append("LAB_RECOGNITION_WITHDRAWN")
    v_from = _bound_instant(lab["recognised_from"])
    v_to = _bound_instant(lab["recognised_to"], is_end=True)
    if v_from and as_of < v_from:
        state = state if state != "recognised" else "not_yet"
        reasons.append("LAB_RECOGNITION_NOT_YET_VALID")
    if v_to and as_of > v_to:
        state = state if state not in ("recognised", "not_yet") else "expired"
        reasons.append("LAB_RECOGNITION_EXPIRED")
    return {"laboratory_id": laboratory_id, "name": lab["name"],
            "accreditation_ref": lab["accreditation_ref"], "status": state,
            "reasons": reasons, "as_of": iso_z(as_of),
            "recognised_from": lab["recognised_from"],
            "recognised_to": lab["recognised_to"],
            "withdraw_basis_ref": lab["withdraw_basis_ref"] or None}


def _recognition_covers(store: Store, laboratory_id, matrix, parameter, method) -> bool:
    wanted = str(matrix or "").strip().lower()
    for row in store.q("SELECT * FROM laboratory_recognitions WHERE laboratory_id=?",
                       (laboratory_id,)):
        if row["matrix"].strip().lower() != wanted:
            continue
        if parameter and row["parameter"] and \
                row["parameter"].strip().lower() != str(parameter).strip().lower():
            continue
        if method and row["method"] and \
                row["method"].strip().lower() != str(method).strip().lower():
            continue
        return True
    return False


# --------------------------------------- statutory records vs custody (37) ----
def record_official_reference(store: Store, actor: Actor, *, requirement_kind,
                              reference, statutory_basis="", issuer_ref="",
                              issued_at=None, exceptions_text="",
                              document_digest="", evidence_id=None,
                              batch_id=None, lead_id=None) -> dict:
    """Record a statutory record (or state plainly that the reference is only a
    contractual one).

    A statutory record names the provision it is given under — a Water Act
    section, a rule, a prescribed form — and its issuer.  A contractual record is
    a contract or delegation reference and is stored as *not statutory* so the
    mandatory test can say which of the two it is looking at.

    ``lead_id`` exists to refuse (PR-59): a published minute, a committee item or an
    association's page is a discovery lead, and a lead is not a statutory record.  The
    parameter is here so that the mistake is named in the product's own words instead of
    being made silently with a citation string.
    """
    if lead_id:
        from . import leads as _leads
        _leads.cite_for(store, actor, lead_id, purpose="official_reference")
    kind = str(requirement_kind or "").strip().lower()
    if kind not in ("statutory", "contractual"):
        raise validation("requirement_kind must be statutory or contractual.",
                         field="requirement_kind",
                         allowed=["statutory", "contractual"])
    if not str(reference or "").strip():
        raise missing_basis("reference")
    if kind == "statutory" and not str(statutory_basis or "").strip():
        raise missing_basis("statutory_basis (the provision the record is given "
                            "under, e.g. Water Act 1974 s.21)")
    if not evidence_id and not batch_id:
        raise missing_basis("evidence_id or batch_id (what the record is about)")
    if evidence_id:
        _require_evidence_access(store, actor, _evidence_or_404(store, evidence_id))
    if batch_id:
        cases.require_batch_access(store, actor, batch_id)
    auth.check_action(store, actor, "evidence_record")
    issued = parse_instant(str(issued_at), "issued_at") if issued_at else None
    ref_id = new_id("REF")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO official_references(id,requirement_kind,statutory_basis,"
            "issuer_ref,reference,issued_at,exceptions_text,document_digest,"
            "evidence_id,batch_id,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (ref_id, kind, str(statutory_basis or "").strip(),
             str(issuer_ref or "").strip(), str(reference).strip(),
             iso_z(issued) if issued else None, str(exceptions_text or ""),
             str(document_digest or ""), evidence_id or None, batch_id or None,
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="OFFICIAL_REFERENCE_RECORDED",
                           entity_type="official_reference", entity_id=ref_id,
                           payload={"requirement_kind": kind,
                                    "reference": str(reference).strip(),
                                    "statutory_basis": str(statutory_basis or "").strip(),
                                    "issuer_ref": str(issuer_ref or "").strip()})
    return {"id": ref_id, "requirement_kind": kind,
            "is_statutory": kind == "statutory",
            "statutory_basis": str(statutory_basis or "").strip(),
            "issuer_ref": str(issuer_ref or "").strip(),
            "reference": str(reference).strip(),
            "issued_at": iso_z(issued) if issued else None,
            "exceptions_text": str(exceptions_text or ""),
            "evidence_id": evidence_id, "batch_id": batch_id}


def list_official_references(store: Store, *, evidence_id=None, batch_id=None) -> list:
    if evidence_id:
        rows = store.q("SELECT * FROM official_references WHERE evidence_id=? "
                       "ORDER BY created_at, id", (evidence_id,))
    elif batch_id:
        rows = store.q("SELECT * FROM official_references WHERE batch_id=? "
                       "ORDER BY created_at, id", (batch_id,))
    else:
        rows = store.q("SELECT * FROM official_references ORDER BY created_at, id")
    return [{**dict(r), "is_statutory": r["requirement_kind"] == "statutory"}
            for r in rows]


def _statutory_reference_for(store: Store, ev: dict) -> dict | None:
    rows = store.q("SELECT * FROM official_references WHERE evidence_id=? AND "
                   "requirement_kind='statutory' ORDER BY created_at, id",
                   (ev["id"],))
    if rows:
        return {**dict(rows[0]), "is_statutory": True}
    if ev.get("batch_revision_id"):
        rev = store.q1("SELECT batch_id FROM batch_revisions WHERE id=?",
                       (ev["batch_revision_id"],))
        if rev:
            rows = store.q("SELECT * FROM official_references WHERE batch_id=? "
                           "AND requirement_kind='statutory' ORDER BY created_at, id",
                           (rev["batch_id"],))
            if rows:
                return {**dict(rows[0]), "is_statutory": True}
    return None


def _contractual_custody_for(store: Store, ev: dict) -> dict | None:
    """The custody chain that exists for this evidence's case, if any."""
    if not ev.get("batch_revision_id"):
        return None
    from . import custody          # lazy: custody imports cases, not evidence
    handoffs = store.q(
        "SELECT h.id, h.sample_id FROM custody_handoffs h JOIN samples s "
        "ON s.id=h.sample_id WHERE s.batch_revision_id=? ORDER BY h.created_at, h.id",
        (ev["batch_revision_id"],))
    if not handoffs:
        return None
    return {"handoff_ids": [h["id"] for h in handoffs],
            "sample_ids": sorted({h["sample_id"] for h in handoffs}),
            "record_kind": "CONTRACTUAL_CUSTODY"}


# ------------------------------------------------------- deficiencies (37) ----
def _deficiency_subject_or_404(store: Store, subject_type, subject_id) -> dict:
    if subject_type == "evidence":
        return _evidence_or_404(store, subject_id)
    if subject_type == "certificate":
        row = store.q1("SELECT * FROM lab_certificates WHERE id=?", (subject_id,))
        if not row:
            raise concealed_not_found()
        return dict(row)
    raise validation("subject_type must be evidence or certificate.",
                     field="subject_type", allowed=["evidence", "certificate"])


def record_deficiency(store: Store, actor: Actor, *, subject_type, subject_id,
                      code, reason, detail="", source_ref="") -> dict:
    """Document a deficiency.  It is preserved: nothing deletes it later."""
    subject = _deficiency_subject_or_404(store, subject_type, subject_id)
    code = str(code or "").strip().upper()
    if code not in DEFICIENCY_CODES:
        raise validation("code is not a recognised deficiency code.",
                         code="UNKNOWN_DEFICIENCY_CODE", field="code",
                         allowed=list(DEFICIENCY_CODES))
    if not str(reason or "").strip():
        raise missing_basis("reason")
    auth.check_action(store, actor, "evidence_record")
    deficiency_id = new_id("DEF")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO evidence_deficiencies(id,subject_type,subject_id,code,"
            "reason,detail,source_ref,raised_by,created_at,preserved) "
            "VALUES(?,?,?,?,?,?,?,?,?,1)",
            (deficiency_id, subject_type, subject_id, code, str(reason).strip(),
             str(detail or ""), str(source_ref or ""), actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="EVIDENCE_DEFICIENCY_RECORDED",
                           entity_type=f"{subject_type}_deficiency",
                           entity_id=deficiency_id,
                           payload={"subject_type": subject_type,
                                    "subject_id": subject_id, "code": code,
                                    "reason": str(reason).strip(),
                                    "preserved": True,
                                    "subject_found": bool(subject)})
    return get_deficiency(store, actor, deficiency_id)


def get_deficiency(store: Store, actor: Actor, deficiency_id) -> dict:
    row = store.q1("SELECT * FROM evidence_deficiencies WHERE id=?", (deficiency_id,))
    if not row:
        raise concealed_not_found()
    return _public_deficiency(dict(row))


def _public_deficiency(row: dict) -> dict:
    out = dict(row)
    out["open"] = out["resolved_at"] is None
    out["preserved"] = bool(out["preserved"])
    return out


def deficiencies_for(store: Store, subject_type, subject_id) -> list:
    return [_public_deficiency(dict(r)) for r in store.q(
        "SELECT * FROM evidence_deficiencies WHERE subject_type=? AND subject_id=? "
        "ORDER BY created_at, id", (subject_type, subject_id))]


def resolve_deficiency(store: Store, actor: Actor, deficiency_id, *,
                       resolved_by_reference) -> dict:
    """Close a deficiency against a reference.  The row stays in the history."""
    row = store.q1("SELECT * FROM evidence_deficiencies WHERE id=?", (deficiency_id,))
    if not row:
        raise concealed_not_found()
    if row["resolved_at"]:
        raise validation("This deficiency is already resolved.",
                         code="DEFICIENCY_ALREADY_RESOLVED",
                         resolved_by_reference=row["resolved_by_reference"])
    if not str(resolved_by_reference or "").strip():
        raise missing_basis("resolved_by_reference")
    auth.check_action(store, actor, "evidence_verify")
    with store.tx() as conn:
        conn.execute("UPDATE evidence_deficiencies SET resolved_at=?, "
                     "resolved_by_reference=? WHERE id=?",
                     (now_iso(), str(resolved_by_reference).strip(), deficiency_id))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="EVIDENCE_DEFICIENCY_RESOLVED",
                           entity_type=f"{row['subject_type']}_deficiency",
                           entity_id=deficiency_id,
                           payload={"resolved_by_reference":
                                    str(resolved_by_reference).strip(),
                                    "preserved": True})
    return get_deficiency(store, actor, deficiency_id)


def _as_of_for(store: Store, ev: dict, as_of=None) -> tuple:
    """The date a certificate's scope applies to, and what that date is.

    A scope applies to the sample and the test, not to the moment the paperwork
    moved.  The basis is reported with the answer so a reader can see whether the
    check used the sampling date, the test date, the issue date, or an explicit
    date the caller supplied.
    """
    if isinstance(as_of, datetime):
        return as_of.astimezone(timezone.utc), "stated"
    if as_of is not None and str(as_of).strip():
        return parse_instant(str(as_of), "as_of"), "stated"
    for field, basis in (("sampled_at", "sampled"), ("tested_at", "tested")):
        if ev.get(field):
            return parse_instant(ev[field], field), basis
    if ev.get("issue_time"):
        return parse_instant(ev["issue_time"], "issue_time"), "issued"
    return now_dt(), "recorded"


def verify_lab_scope(store: Store, evidence_id, certificate_id, matrix_reported,
                     *, parameter="", method="", as_of=None,
                     require_recognition=False) -> dict:
    """PR-37 independent verification: dates, scope, and — separately — the
    laboratory's recognition, each checked at the date of the test.

    Scope and recognition are deliberately two answers.  A certificate can cover
    a matrix and still come from a laboratory that was not recognised for it on
    the day the sample was analysed; folding the two together would let a
    well-scoped letterhead vouch for itself.
    """
    ev = store.q1("SELECT * FROM evidence_files WHERE id=?", (evidence_id,))
    if not ev:
        raise concealed_not_found()
    cert = store.q1("SELECT * FROM lab_certificates WHERE id=?", (certificate_id,))
    if not cert:
        raise concealed_not_found()
    as_of_dt, as_of_basis = _as_of_for(store, dict(ev), as_of)
    reasons = []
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

    # Recognition is checked at the same date, from the register rather than from
    # the certificate.  An unrecorded laboratory is not accused of anything; it
    # simply has no independent standing, which a statutory requirement needs.
    recognition_reasons = []
    if cert["laboratory_id"]:
        recognition = laboratory_recognition_at(store, cert["laboratory_id"], as_of_dt)
        recognition_reasons.extend(recognition["reasons"])
        if recognition["status"] == "recognised" and not _recognition_covers(
                store, cert["laboratory_id"], matrix_reported, parameter, method):
            recognition_reasons.append("RECOGNITION_SCOPE_MISMATCH")
        recognition["covers_matrix"] = not recognition_reasons
    else:
        recognition = {"laboratory_id": None, "name": None, "accreditation_ref": "",
                       "status": "unrecorded", "reasons": [],
                       "as_of": iso_z(as_of_dt), "recognised_from": None,
                       "recognised_to": None, "covers_matrix": False}
        recognition_reasons.append("LAB_RECOGNITION_UNRECORDED")
    recognition["reasons"] = recognition_reasons
    if require_recognition:
        reasons.extend(recognition_reasons)
    return {"status": "in_scope" if not reasons else "out_of_scope",
            "reasons": reasons, "certificate_id": certificate_id,
            "certificate_number": cert["certificate_number"],
            "matrix_reported": matrix_reported,
            "as_of": iso_z(as_of_dt), "as_of_basis": as_of_basis,
            "recognition": recognition,
            "recognition_established": not recognition_reasons,
            "scope": {"matched": matched,
                      "valid_from": cert["valid_from"],
                      "valid_to": cert["valid_to"],
                      "reasons": [r for r in reasons if r.startswith("CERTIFICATE")
                                  or r == "MATRIX_NOT_IN_SCOPE"]}}


def attest_evidence(store: Store, actor: Actor, *, evidence_id, certificate_id,
                    matrix_reported, parameter="", method="",
                    sampled_at=None, require_recognition=False) -> dict:
    """Attest that a certificate covers a reported matrix.

    The verifier must be somebody other than the person who recorded the
    certificate and the person who uploaded the report: an attestation is an
    independent check, and a self-check is not one (the same rule the pilot
    applies to decisions and to withdrawal).
    """
    ev = _require_evidence_access(store, actor, _evidence_or_404(store, evidence_id))
    cert = store.q1("SELECT * FROM lab_certificates WHERE id=?", (certificate_id,))
    if not cert:
        raise concealed_not_found()
    project_id = _evidence_project(store, actor, ev)
    if ev["review_status"] == "superseded":
        raise validation("A superseded evidence version cannot be attested.",
                         code="EVIDENCE_SUPERSEDED")
    auth.check_action(store, actor, "evidence_verify", project_id=project_id)
    if actor.person_id == ev["recorded_by"]:
        raise ApiError(403, "VERIFIER_MUST_DIFFER",
                       "The person who recorded this evidence cannot verify it; "
                       "scope verification is an independent check.",
                       next_actions=["ASK_ANOTHER_OFFICER"],
                       field="recorded_by", verifier=actor.person_id)
    if actor.person_id == cert["recorded_by"]:
        raise ApiError(403, "VERIFIER_MUST_DIFFER",
                       "The person who recorded the certificate cannot verify it; "
                       "a scope claim is not its own evidence.",
                       next_actions=["ASK_ANOTHER_OFFICER"],
                       field="certificate.recorded_by", verifier=actor.person_id)
    verdict = verify_lab_scope(store, evidence_id, certificate_id, matrix_reported,
                               parameter=parameter, method=method,
                               as_of=sampled_at,
                               require_recognition=require_recognition)
    att_id = new_id("ATT")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO evidence_attestations(id,evidence_id,certificate_id,"
            "matrix_reported,status,created_at,verified_by,verified_by_org,as_of,"
            "as_of_basis,recognition_status,reasons_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (att_id, evidence_id, certificate_id, matrix_reported or "",
             verdict["status"], now_iso(), actor.person_id, actor.acting_org_id,
             verdict["as_of"], verdict["as_of_basis"],
             verdict["recognition"]["status"],
             json.dumps(verdict["reasons"], sort_keys=True)))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="EVIDENCE_ATTESTED", entity_type="evidence_file",
                           entity_id=evidence_id,
                           payload={"certificate_id": certificate_id,
                                    "matrix_reported": matrix_reported,
                                    "status": verdict["status"],
                                    "as_of": verdict["as_of"],
                                    "as_of_basis": verdict["as_of_basis"],
                                    "recognition_status": verdict["recognition"]["status"],
                                    "reasons": verdict["reasons"]})
    return {"attestation_id": att_id, "evidence_id": evidence_id,
            "certificate_id": certificate_id, "matrix_reported": matrix_reported,
            "status": verdict["status"], "verification": verdict}


def mandatory_evidence_test(store: Store, actor: Actor, evidence_id, *,
                            required_matrix, parameter="", method="",
                            requirement_kind="laboratory_scope",
                            require_recognition=None,
                            sampled_at=None, minimum_level=None) -> dict:
    """PR-37: satisfied only by a cleared file with an in-scope official
    reference (verified certificate).  A custody split record is not an
    official reference; an out-of-scope certificate preserves the report but
    fails this test.

    ``minimum_level`` (PR-58) names a rung on the evidence-level scale the artefact
    must have reached; the test then reports the level it saw and, when the artefact
    is below it, a blocker naming both — instead of leaving the answer inside a
    rationale sentence.

    ``requirement_kind`` says which question is being asked:

    * ``laboratory_scope`` — does a verified certificate cover the matrix?
    * ``statutory`` — the same, *and* is the laboratory recognised at the date of
      the test, *and* is there a statutory record under a named provision?  A
      contractual custody record is named as such and refused
      (``CUSTODY_RECORD_IS_NOT_A_STATUTORY_RECORD``), never counted as one.
    * ``contractual`` — is the custody chain complete?  A statutory record does
      not answer this question either.
    """
    if requirement_kind not in REQUIREMENT_KINDS:
        raise validation("requirement_kind is not recognised.",
                         field="requirement_kind", allowed=list(REQUIREMENT_KINDS))
    if require_recognition is None:
        require_recognition = requirement_kind == "statutory"
    ev = _require_evidence_access(store, actor, _evidence_or_404(store, evidence_id))
    blockers = []
    deficiencies = deficiencies_for(store, "evidence", evidence_id)

    if requirement_kind == "contractual":
        # A contractual requirement is about the chain of custody; a statutory
        # record and a lab certificate do not stand in for one either.
        if not ev["batch_revision_id"]:
            blockers.append({"code": "CONTRACTUAL_CUSTODY_UNAVAILABLE",
                             "message": "This report is not linked to a case, so "
                                        "there is no custody chain to test."})
        else:
            from . import custody
            samples = store.q("SELECT id FROM samples WHERE batch_revision_id=?",
                              (ev["batch_revision_id"],))
            if not samples:
                # A report with no sample behind it has no contractual chain to
                # test; "every sample is accepted" is vacuously true and would
                # otherwise read as satisfied.
                blockers.append({
                    "code": "CUSTODY_RECORD_MISSING",
                    "message": "No sample custody record exists for this report's "
                               "case, so there is no contractual chain to rely on."})
            else:
                comp = custody.custody_completeness(store, ev["batch_revision_id"])
                if not comp["complete"]:
                    blockers.extend(comp["blockers"])
            level = None
            if minimum_level:
                from . import evidence_levels
                level = evidence_levels.level_requirement(
                    store, actor, evidence_id, minimum_level)
                if not level["satisfied"]:
                    blockers.append({
                        "code": "EVIDENCE_BELOW_REQUIRED_LEVEL",
                        "message": ("The evidence has not reached the level this "
                                    "policy requires."),
                        "required_level": level["required_level"],
                        "evidence_level": level["level"],
                        "missing_rungs": level["missing"],
                        "next_action": level["next_action"]})
            return {"evidence_id": evidence_id, "required_matrix": required_matrix,
                    "requirement_kind": requirement_kind,
                    "evidence_level": level,
                    "satisfied": not (blockers or [d for d in deficiencies if d["open"]]),
                    "basis": "CONTRACTUAL_CUSTODY" if not blockers else None,
                    "blockers": blockers
                    + _deficiency_blockers(deficiencies),
                    "deficiencies": deficiencies, "report_preserved": True,
                    "official_reference": None,
                    "scope": None}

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
    recognition_failures = []
    best_scope = None
    for att in store.q("SELECT * FROM evidence_attestations WHERE evidence_id=?",
                       (evidence_id,)):
        verdict = verify_lab_scope(store, evidence_id, att["certificate_id"],
                                   required_matrix, parameter=parameter,
                                   method=method, as_of=sampled_at,
                                   require_recognition=require_recognition)
        best_scope = best_scope or verdict
        if verdict["status"] == "in_scope":
            in_scope = True
        else:
            saw_out_of_scope.append({"certificate_id": att["certificate_id"],
                                     "reasons": verdict["reasons"]})
        if not verdict["recognition_established"]:
            recognition_failures.append({
                "certificate_id": att["certificate_id"],
                "laboratory": verdict["recognition"]["name"],
                "recognition_status": verdict["recognition"]["status"],
                "reasons": verdict["recognition"]["reasons"]})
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
    if require_recognition and recognition_failures:
        blockers.append({
            "code": "LAB_RECOGNITION_NOT_ESTABLISHED",
            "message": "The laboratory was not independently recognised for this "
                       "matrix at the date of the test; the certificate's own "
                       "letterhead does not establish recognition.",
            "laboratories": recognition_failures})

    official_reference = _statutory_reference_for(store, ev)
    custody_chain = None
    if requirement_kind == "statutory" and official_reference is None:
        custody_chain = _contractual_custody_for(store, ev)
        if custody_chain:
            blockers.append({
                "code": "CUSTODY_RECORD_IS_NOT_A_STATUTORY_RECORD",
                "message": "The only record behind this report is a contractual "
                           "custody chain; a statutory record names the provision "
                           "it is given under and cannot be replaced by a "
                           "handover.",
                "record_kind": custody_chain["record_kind"],
                "handoff_ids": custody_chain["handoff_ids"]})
        else:
            blockers.append({
                "code": "MISSING_OFFICIAL_REFERENCE",
                "message": "A statutory requirement needs a record under a named "
                           "provision (issuer and basis); none is on record."})
    # Deficiencies documented against the certificates this report relies on
    # travel with the test: a later corrected certificate does not erase them.
    seen_ids = {d["id"] for d in deficiencies}
    for att in store.q("SELECT DISTINCT certificate_id FROM evidence_attestations "
                       "WHERE evidence_id=?", (evidence_id,)):
        for d in deficiencies_for(store, "certificate", att["certificate_id"]):
            if d["id"] not in seen_ids:
                seen_ids.add(d["id"])
                deficiencies.append(d)
    blockers.extend(_deficiency_blockers(deficiencies))
    level = None
    if minimum_level:
        from . import evidence_levels
        level = evidence_levels.level_requirement(store, actor, evidence_id,
                                                  minimum_level)
        if not level["satisfied"]:
            blockers.append({
                "code": "EVIDENCE_BELOW_REQUIRED_LEVEL",
                "message": ("The evidence has not reached the level this policy "
                            "requires; the artefact is preserved and the rule "
                            "cannot rely on it yet."),
                "required_level": level["required_level"],
                "evidence_level": level["level"],
                "missing_rungs": level["missing"],
                "next_action": level["next_action"]})
    return {"evidence_id": evidence_id, "required_matrix": required_matrix,
            "requirement_kind": requirement_kind,
            "require_recognition": require_recognition,
            "evidence_level": level,
            "satisfied": not blockers, "blockers": blockers,
            "deficiencies": deficiencies,
            "deficiencies_preserved": True,
            "official_reference": official_reference,
            "custody_chain": custody_chain,
            "scope": best_scope,
            "report_preserved": True}


def _deficiency_blockers(deficiencies: list) -> list:
    """An open deficiency blocks reliance; a resolved one stays as history."""
    open_items = [d for d in deficiencies if d["open"]]
    if not open_items:
        return []
    return [{"code": "DEFICIENCY_PRESERVED",
             "message": "A documented deficiency is open against this evidence "
                        "or the certificate it relies on; the report is preserved "
                        "but cannot be relied upon until it is resolved.",
             "deficiencies": [{"id": d["id"], "subject_type": d["subject_type"],
                               "subject_id": d["subject_id"], "code": d["code"],
                               "reason": d["reason"]} for d in open_items]}]


# ----------------------------------------------------------------------- CLI --
def a18_replay(store: Store) -> dict:  # pragma: no cover - used by the CLI
    """PR-37/A18 from zero on a throwaway store.

    A valid certificate whose scope excludes the reported matrix: the report is
    preserved, the mandatory evidence test fails, and the contractual custody
    chain that exists beside it is named as such rather than accepted as the
    statutory record.
    """
    from . import custody, projects
    from .auth import actor_from_token, create_session
    from .seed import ASHA, FARAH, MEERA, seed_demo

    if not store.q1("SELECT id FROM projects LIMIT 1"):
        seed_demo(store)

    def as_actor(person, org):
        return actor_from_token(store, create_session(
            store, person_id=person, acting_org_id=org, mfa_verified=True)["token"])

    admin = as_actor(FARAH, "ORG-EPC-DEMO")
    preparer = as_actor(ASHA, "ORG-EPC-DEMO")
    officer = as_actor(MEERA, "ORG-UTIL-DEMO")
    pid = store.q1("SELECT id FROM projects WHERE programme='IN-MH-TTC-DEMO'")["id"]
    projects.set_party(store, admin, pid, "ehs_lead",
                       {"organisation_id": "ORG-EPC-DEMO",
                        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    batch = cases.create_batch(store, preparer, project_id=pid,
                               opening_litres_raw="12 kL", opening_state="measured",
                               event_purpose="COMMISSIONING_DISCHARGE",
                               responsible_person_id=ASHA)
    rev = batch["revisions"][0]["id"]
    laboratory = record_laboratory(
        store, preparer, name="Konkan Analytical (fictional)",
        accreditation_ref="NABL-ACC-77 (fictional)",
        recognised_from="2026-01-01", recognised_to="2027-12-31",
        scopes=[{"matrix": "DRINKING_WATER", "parameter": "pH"}])
    certificate = record_lab_certificate(
        store, preparer, certificate_number="CERT-A18-1 (fictional)",
        valid_from="2026-01-01", valid_to="2026-12-31",
        scopes=[{"matrix": "DRINKING_WATER", "parameter": "pH"}],
        laboratory_id=laboratory["id"],
        accreditation_ref=laboratory["accreditation_ref"],
        source_checked="NABL directory checked (fictional)")
    report = record_evidence_file(
        store, preparer, issuer="Konkan Analytical (fictional)",
        report_id="RPT-A18-1 (fictional)", issue_time="2026-10-09T10:00:00+05:30",
        sampled_at="2026-10-07T16:40:00+05:30", method="APHA 4500-H",
        result_text="pH 7.1", unit="pH units",
        raw_content=b"A18 report bytes (fictional)",
        batch_revision_id=rev)
    set_scan_status(store, officer, report["id"], "cleared")
    set_review_status(store, officer, report["id"], "accepted")
    sample = custody.create_sample(
        store, preparer, batch_revision_id=rev,
        collection_actor="Field technician (fictional)",
        source_time="2026-10-07T16:40:00+05:30", seal_ref="SEAL-A18 (fictional)")
    custody.record_handoff(store, preparer, sample_id=sample["id"],
                           sender_assertion="Handed to courier (fictional)")
    attestation = attest_evidence(
        store, officer, evidence_id=report["id"], certificate_id=certificate["id"],
        matrix_reported="WASTEWATER")
    scope_test = mandatory_evidence_test(
        store, officer, report["id"], required_matrix="WASTEWATER")
    statutory_test = mandatory_evidence_test(
        store, officer, report["id"], required_matrix="WASTEWATER",
        requirement_kind="statutory")
    reference = record_official_reference(
        store, preparer, requirement_kind="statutory",
        statutory_basis="Water Act 1974 s.21 (fictional citation)",
        issuer_ref="MPCB (fictional)", reference="MPCB-W-21/2026 (fictional)",
        issued_at="2026-10-12T11:00:00+05:30", evidence_id=report["id"])
    statutory_after = mandatory_evidence_test(
        store, officer, report["id"], required_matrix="WASTEWATER",
        requirement_kind="statutory")
    return {"laboratory": laboratory, "certificate": certificate,
            "report": report, "attestation": attestation,
            "scope_test": scope_test, "statutory_test": statutory_test,
            "official_reference": reference, "statutory_after": statutory_after,
            "report_after": get_evidence_file(store, officer, report["id"])}


def _print_a18(out: dict) -> None:  # pragma: no cover - used by the CLI
    lab = out["laboratory"]
    cert = out["certificate"]
    report = out["report"]
    verdict = out["attestation"]["verification"]
    print(f"laboratory: {lab['name']} {lab['accreditation_ref']} "
          f"recognised {lab['recognised_from']} to {lab['recognised_to']} "
          f"for {', '.join(s['matrix'] for s in lab['scopes'])}")
    print(f"certificate: {cert['certificate_number']} "
          f"{cert['valid_from']} to {cert['valid_to']} "
          f"scope {', '.join(s['matrix'] for s in cert['scopes'])} "
          f"(valid at the test date)")
    print(f"report: {report['report_id']} sampled {report['sampled_at']} "
          f"matrix reported WASTEWATER")
    print(f"verification: {verdict['status']} at {verdict['as_of']} "
          f"({verdict['as_of_basis']} date) reasons {', '.join(verdict['reasons'])}")
    print(f"  recognition: {verdict['recognition']['status']} "
          f"{', '.join(verdict['recognition']['reasons']) or 'no issue'}")
    for label, test in (("scope test", out["scope_test"]),
                        ("statutory test", out["statutory_test"]),
                        ("statutory test after the record", out["statutory_after"])):
        codes = [b["code"] for b in test["blockers"]]
        print(f"{label}: satisfied={test['satisfied']} blockers {codes or 'none'}")
    print(f"  custody chain offered as a statutory record: "
          f"{(out['statutory_test'].get('custody_chain') or {}).get('record_kind')}")
    print(f"  statutory record: {out['official_reference']['reference']} "
          f"under {out['official_reference']['statutory_basis']}")
    preserved = (out["report_after"]["original_bytes_retained"]
                 and out["report_after"]["raw_digest"] == report["raw_digest"])
    print(f"report preserved: {preserved} "
          f"(digest {report['raw_digest'][:12]}…)")


def _cli(argv=None) -> int:  # pragma: no cover - exercised by the CLI test
    import argparse
    import sys

    from .auth import actor_from_token, create_session
    from .db import Store as _Store
    from .seed import KABIR, UTIL_ORG, seed_demo

    parser = argparse.ArgumentParser(prog="python3 -m app.evidence")
    parser.add_argument("command", nargs="?", choices=["a18", "verdict"],
                        default="a18")
    parser.add_argument("target", nargs="?")
    parser.add_argument("--db", default="data/pilot.db")
    parser.add_argument("--matrix", default="")
    parser.add_argument("--as-of", default="")
    parser.add_argument("--evidence", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    store = _Store(args.db)
    if not store.q1("SELECT id FROM projects LIMIT 1"):
        seed_demo(store)
    session = create_session(store, person_id=KABIR, acting_org_id=UTIL_ORG,
                             mfa_verified=True)
    actor = actor_from_token(store, session["token"])
    if args.command == "a18":
        out = a18_replay(_Store(":memory:"))
        if args.json:
            print(json.dumps(out, indent=2, sort_keys=True, default=str))
        else:
            _print_a18(out)
        return 0
    if not args.target:
        print("A certificate id is required.", file=sys.stderr)
        return 2
    evidence_id = args.evidence
    if not evidence_id:
        row = store.q1("SELECT id FROM evidence_files ORDER BY rowid LIMIT 1")
        if not row:
            print("No evidence file is recorded; pass --evidence or import one.",
                  file=sys.stderr)
            return 2
        evidence_id = row["id"]
    try:
        verdict = verify_lab_scope(store, evidence_id, args.target,
                                   args.matrix, as_of=args.as_of or None)
    except ApiError as error:
        print(f"REFUSED {error.code}: {error.message}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(verdict, indent=2, sort_keys=True, default=str))
    else:
        print(f"{verdict['status']} at {verdict['as_of']} "
              f"({verdict['as_of_basis']}) reasons "
              f"{', '.join(verdict['reasons']) or 'none'}")
        print(f"recognition: {verdict['recognition']['status']} "
              f"{', '.join(verdict['recognition']['reasons']) or 'no issue'}")
    return 0 if verdict["status"] == "in_scope" else 3


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
