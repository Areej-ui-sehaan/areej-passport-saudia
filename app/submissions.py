"""PR-13 Submission packet, sealing and tracking.

The packet is the exact byte scope later signing binds to: a canonical
manifest (parties, assets, quantity as decimal strings, declarations,
evidence inventory sorted by artefact id, custody summary, omissions,
policy digest, destination) hashed with SHA-256.  Sealing is idempotent —
a retry after a lost response returns the one sealed submission — and a
sealed revision is immutable (successors carry corrections).  Dispatch,
reviewer receipt and official filing are tracked as separate facts; none
implies another.  See docs/what-and-why/06-submission-and-signing.md.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from . import auth, cases, custody, policies, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_iso, canonical_json, sha256_hex, parse_instant, iso_z

ATTESTATION_TEXT = "I attest to the submission identified below."


def _revision_or_404(store: Store, revision_id) -> dict:
    row = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _submission_or_404(store: Store, submission_id) -> dict:
    row = store.q1("SELECT * FROM submissions WHERE id=?", (submission_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


# ------------------------------------------------------------------ manifest
def build_manifest(store: Store, revision_id, *, destination="",
                   declared_omissions=None, policy_version_id=None) -> dict:
    rev = _revision_or_404(store, revision_id)
    batch = store.q1("SELECT * FROM batches WHERE id=?", (rev["batch_id"],))
    project_id = batch["project_id"]
    parties = [{"party_role": p["party_role"],
                "organisation_id": p["organisation_id"],
                "person_id": p["person_id"],
                "delegation_ref": p["delegation_ref"],
                "resolved": p["resolved"]}
               for p in projects.party_map(store, project_id)]
    prof = store.q1(
        "SELECT p.facility_id, p.programme, p.phase, v.receiving_point, v.route "
        "FROM authority_profile_versions v JOIN authority_profiles p "
        "ON p.id=v.profile_id WHERE p.project_id=? ORDER BY v.version_no DESC "
        "LIMIT 1", (project_id,))
    q = store.q1("SELECT * FROM batch_quantities WHERE revision_id=?", (revision_id,))
    assets = [dict(r) for r in store.q(
        "SELECT facility_id,asset_type,external_id,alias FROM batch_assets "
        "WHERE revision_id=? ORDER BY asset_type, external_id", (revision_id,))]
    decls = [dict(r) for r in store.q(
        "SELECT additive_name,product_id,supplier,sds_version,reported_amount,"
        "unit,source,completeness_assertion,restricted_ref,status FROM "
        "batch_declarations WHERE revision_id=? ORDER BY additive_name",
        (revision_id,))]
    inventory = []
    for ev in store.q("SELECT * FROM evidence_files WHERE batch_revision_id=? "
                      "ORDER BY id", (revision_id,)):
        entry = {"artefact_id": ev["id"], "issuer": ev["issuer"],
                 "report_id": ev["report_id"],
                 "immutable_version": ev["immutable_version"],
                 "raw_digest": ev["raw_digest"], "media_type": ev["media_type"],
                 "file_length": ev["file_length"],
                 "scan_status": ev["scan_status"],
                 "review_status": ev["review_status"],
                 "supersedes_id": ev["supersedes_id"]}
        entry["signed_artefacts"] = [dict(r) for r in store.q(
            "SELECT id,artefact_kind,issuer_org_id,raw_digest,validation_status "
            "FROM signed_artefacts WHERE evidence_file_id=? ORDER BY id",
            (ev["id"],))]
        inventory.append(entry)
    comp = custody.custody_completeness(store, revision_id)
    manifest = {
        "case_id": batch["id"], "batch_id": batch["id"],
        "project_id": project_id,
        "revision_id": rev["id"], "revision": rev["revision_no"],
        "parent_revision_id": rev["parent_revision_id"],
        "kind": rev["kind"], "change_reason": rev["change_reason"],
        "source": rev["source"], "physical_boundary": rev["physical_boundary"],
        "event_purpose": batch["event_purpose"],
        "responsible_person_id": batch["responsible_person_id"],
        "opening_litres": batch["opening_litres"],
        "opening_state": batch["opening_state"],
        "parties": parties,
        "declaration_assertion": _declaration_assertion(store, revision_id),
        "scope": dict(prof) if prof else None,
        "assets": assets,
        "quantity": dict(q) if q else None,
        "declarations": decls,
        "evidence_inventory": inventory,
        "custody": {"complete": comp["complete"],
                    "unresolved_sample_ids": comp["unresolved_sample_ids"],
                    "sample_count": comp["sample_count"]},
        "omissions": list(declared_omissions or []),
        "destination": destination or "",
        "policy_version_id": policy_version_id,
        "policy_digest": policies.policy_digest(store, policy_version_id)
        if policy_version_id else None,
        "attestation": ATTESTATION_TEXT,
    }
    return manifest


def _declaration_assertion(store, revision_id):
    """The revision's explicit declaration assertion, bound into the
    manifest (ADR 18) — seal refuses without one (PR-07), so the sealed
    packet proves WHICH assertion (none/complete, on what basis, by whom)
    the signer attested to, not just that some assertion existed."""
    row = store.q1(
        "SELECT assertion,basis,asserted_by_person,asserted_by_org,"
        "created_at FROM batch_declaration_assertions WHERE revision_id=?",
        (revision_id,))
    if row is None:
        return None
    return {"assertion": row["assertion"], "basis": row["basis"],
            "asserted_by_person": row["asserted_by_person"],
            "asserted_by_org": row["asserted_by_org"],
            "asserted_at": row["created_at"]}


def _validate_omissions(declared_omissions):
    """Declared omissions are shaped facts (ADR 18): a list of
    {item, reason} with both non-empty, normalised to that shape so the
    sealed packet and the retry-coherence comparison agree byte-wise."""
    if not declared_omissions:
        return []
    if not isinstance(declared_omissions, list):
        raise ApiError(422, "DECLARED_OMISSIONS_INVALID",
                       "declared_omissions must be a list of {item, reason}")
    normalised = []
    for entry in declared_omissions:
        if not isinstance(entry, dict):
            raise ApiError(422, "DECLARED_OMISSIONS_INVALID",
                           "each declared omission needs item and reason")
        item = str(entry.get("item") or "").strip()
        reason = str(entry.get("reason") or "").strip()
        if not item or not reason:
            raise ApiError(422, "DECLARED_OMISSIONS_INVALID",
                           "each declared omission needs item and reason")
        normalised.append({"item": item, "reason": reason})
    return normalised


def _tracking_time(value, field):
    """Tracking timestamps are instants, not dates or free text (ADR 18):
    an explicit UTC offset is required, the value is normalised to UTC
    Z, and a future timestamp is refused rather than stored as fact."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return now_iso()
    instant = parse_instant(value, field)
    if instant > datetime.now(timezone.utc):
        raise ApiError(422, "TIME_INCONSISTENT",
                       f"{field} is in the future and cannot be recorded "
                       "as fact.", missing_field=field)
    return iso_z(instant)


def manifest_digest(manifest: dict) -> str:
    return sha256_hex(canonical_json(manifest))


def build_packet(store: Store, actor: Actor, revision_id, *, destination="",
                 declared_omissions=None, event_class=None) -> dict:
    rev = _revision_or_404(store, revision_id)
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    existing = store.q1("SELECT * FROM submissions WHERE revision_id=?",
                        (revision_id,))
    if existing is not None:
        # Sealed revision (ADR 18): the packet IS the stored manifest and
        # check run sealed at submission time.  Recomputing from live
        # parties/evidence would present a different digest than the
        # sealed byte scope while claiming sealed, and would write a
        # fresh check run for a revision that can no longer change.
        manifest = json.loads(existing["manifest_json"] or "{}")
        run = (policies.get_run(store, actor, existing["check_run_id"])
               if existing["check_run_id"] else None)
        return {"revision_id": revision_id, "batch_id": batch["id"],
                "project_id": batch["project_id"],
                "manifest": manifest,
                "manifest_digest": existing["manifest_digest"],
                "policy_version_id": existing["policy_version_id"],
                "policy_digest": manifest.get("policy_digest"),
                "check_run": run,
                "included_files": manifest.get("evidence_inventory") or [],
                "declared_omissions": json.loads(
                    existing["declared_omissions_json"] or "[]"),
                "unresolved_advisory": json.loads(
                    existing["unresolved_advisory_json"] or "[]"),
                "attestation": existing["attestation_text"],
                "destination": existing["destination"],
                "sealed": True,
                "submission_id": existing["id"],
                "sealed_manifest_digest": existing["manifest_digest"]}
    run = policies.run_checks(store, actor, revision_id=revision_id,
                              stage="SUBMISSION", checklist="contractor",
                              event_class=event_class)
    manifest = build_manifest(store, revision_id, destination=destination,
                              declared_omissions=declared_omissions,
                              policy_version_id=run["policy_version_id"])
    digest = manifest_digest(manifest)
    existing = store.q1("SELECT * FROM submissions WHERE revision_id=?",
                        (revision_id,))
    return {"revision_id": revision_id, "batch_id": batch["id"],
            "project_id": batch["project_id"],
            "manifest": manifest, "manifest_digest": digest,
            "policy_version_id": run["policy_version_id"],
            "policy_digest": manifest["policy_digest"],
            "check_run": run,
            "included_files": manifest["evidence_inventory"],
            "declared_omissions": list(declared_omissions or []),
            "unresolved_advisory": run["unresolved_advisory"],
            "attestation": ATTESTATION_TEXT, "destination": destination or "",
            "sealed": existing is not None,
            "submission_id": existing["id"] if existing else None,
            "sealed_manifest_digest": existing["manifest_digest"] if existing else None}


# ------------------------------------------------------------------ sealing
def seal_revision(store: Store, actor: Actor, *, revision_id, destination="",
                  declared_omissions=None, event_class=None) -> dict:
    rev = _revision_or_404(store, revision_id)
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "submission_seal",
                      project_id=batch["project_id"])
    destination = (destination or "").strip()
    omissions = _validate_omissions(declared_omissions)
    existing = store.q1("SELECT * FROM submissions WHERE revision_id=?",
                        (revision_id,))
    if existing:
        # Lost-response retry (ADR 18): identical parameters return the
        # sealed submission; changed destination/omissions refuse rather
        # than silently swapping the packet downstream signers bound to.
        if (existing["destination"] != destination
                or json.loads(existing["declared_omissions_json"] or "[]")
                != omissions):
            raise ApiError(422, "SUBMISSION_ALREADY_SEALED",
                           "Revision already sealed with different "
                           "destination/declared omissions; corrections "
                           "are successor revisions.",
                           submission_id=existing["id"],
                           sealed_revision_id=revision_id,
                           sealed_destination=existing["destination"])
        out = get_submission(store, actor, existing["id"])
        out["duplicate"] = True
        return out
    if not destination:
        raise missing_basis("destination")
    packet = build_packet(store, actor, revision_id, destination=destination,
                          declared_omissions=omissions,
                          event_class=event_class)
    run = packet["check_run"]
    if run["blocked"]:
        raise validation(
            "Submission checks block sealing this revision.",
            code="SUBMISSION_BLOCKED", blockers=run["blockers"],
            check_run_id=run["check_run_id"],
            next_owner="Preparer / policy resolver")
    sub_id = new_id("SUB")
    now = now_iso()
    try:
        with store.tx() as conn:
            conn.execute(
                "INSERT INTO submissions(id,revision_id,batch_id,project_id,"
                "policy_version_id,check_run_id,destination,"
                "declared_omissions_json,unresolved_advisory_json,"
                "attestation_text,manifest_json,manifest_digest,status,"
                "sealed_by_person,sealed_at,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sub_id, revision_id, batch["id"], batch["project_id"],
                 run["policy_version_id"], run["check_run_id"],
                 destination or "",
                 json.dumps(omissions, sort_keys=True),
                 json.dumps(packet["unresolved_advisory"], sort_keys=True),
                 ATTESTATION_TEXT,
                 json.dumps(packet["manifest"], sort_keys=True),
                 packet["manifest_digest"], "sealed",
                 actor.person_id, now, now))
            conn.execute(
                "UPDATE batch_revisions SET manifest_digest=?, sealed_at=? "
                "WHERE id=?", (packet["manifest_digest"], now, revision_id))
            store.append_event(conn, organisation_id=actor.acting_org_id,
                               project_id=batch["project_id"],
                               actor_person_id=actor.person_id,
                               action="SUBMISSION_SEALED", entity_type="submission",
                               entity_id=sub_id,
                               payload={"revision_id": revision_id,
                                        "manifest_digest": packet["manifest_digest"],
                                        "policy_version_id": run["policy_version_id"],
                                        "check_run_id": run["check_run_id"]})
    except sqlite3.IntegrityError:
        # Concurrent seal of the same revision (ADR 18): the UNIQUE
        # constraint collapsed the race — return the winner when the
        # parameters agree, refuse when they do not.
        existing = store.q1("SELECT * FROM submissions WHERE revision_id=?",
                            (revision_id,))
        if existing:
            if (existing["destination"] != destination
                    or json.loads(existing["declared_omissions_json"] or "[]")
                    != omissions):
                raise ApiError(422, "SUBMISSION_ALREADY_SEALED",
                               "Revision already sealed with different "
                               "destination/declared omissions; corrections "
                               "are successor revisions.",
                               submission_id=existing["id"],
                               sealed_revision_id=revision_id,
                               sealed_destination=existing["destination"])
            out = get_submission(store, actor, existing["id"])
            out["duplicate"] = True
            return out
        raise
    out = get_submission(store, actor, sub_id)
    out["duplicate"] = False
    return out


def _public_submission(row: dict) -> dict:
    out = dict(row)
    out["manifest"] = json.loads(out.pop("manifest_json") or "{}")
    out["declared_omissions"] = json.loads(out.pop("declared_omissions_json") or "[]")
    out["unresolved_advisory"] = json.loads(out.pop("unresolved_advisory_json") or "[]")
    return out


def get_submission(store: Store, actor: Actor, submission_id) -> dict:
    row = _submission_or_404(store, submission_id)
    cases.require_batch_access(store, actor, row["batch_id"])
    return _public_submission(row)


def get_submission_for_revision(store: Store, revision_id) -> dict | None:
    row = store.q1("SELECT * FROM submissions WHERE revision_id=?", (revision_id,))
    return _public_submission(dict(row)) if row else None


# ------------------------------------------------------------------ tracking
def _track(store, actor, submission_id, *, action, updates: dict, payload: dict,
           auth_action="receipt_record"):
    row = _submission_or_404(store, submission_id)
    batch = cases.require_batch_access(store, actor, row["batch_id"])
    auth.check_action(store, actor, auth_action, project_id=batch["project_id"])
    sets = ", ".join(f"{k}=?" for k in updates)
    with store.tx() as conn:
        conn.execute(f"UPDATE submissions SET {sets} WHERE id=?",
                     (*updates.values(), submission_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action=action, entity_type="submission",
                           entity_id=submission_id, payload=payload)
    return get_submission(store, actor, submission_id)


def record_dispatch(store: Store, actor: Actor, submission_id, *, dispatch_ref,
                    destination="", dispatched_at=None) -> dict:
    if not dispatch_ref or not str(dispatch_ref).strip():
        raise missing_basis("dispatch_ref")
    row = _submission_or_404(store, submission_id)
    batch = cases.require_batch_access(store, actor, row["batch_id"])
    auth.check_action(store, actor, "submission_dispatch",
                      project_id=batch["project_id"])
    dest = (destination or "").strip()
    if dest and dest != row["destination"]:
        # Dispatch must go to the destination sealed in the packet
        # (ADR 18) — silently rewriting it would diverge the tracking
        # record from the manifest signers bound to.
        raise validation("Dispatch destination does not match the sealed "
                         "destination.", code="DISPATCH_DESTINATION_MISMATCH",
                         sealed_destination=row["destination"])
    if row["dispatch_status"] != "not_dispatched":
        # Lost-response retry of the same dispatch is a no-op.
        if row["dispatch_ref"] == str(dispatch_ref).strip():
            out = get_submission(store, actor, submission_id); out["duplicate"] = True
            return out
        raise validation("This submission was already dispatched under another "
                         "reference.", code="ALREADY_DISPATCHED")
    when = _tracking_time(dispatched_at, "dispatched_at")
    out = _track(store, actor, submission_id, action="SUBMISSION_DISPATCHED",
                 updates={"status": "dispatched", "dispatch_status": "dispatched",
                          "dispatch_ref": str(dispatch_ref).strip(),
                          "destination": row["destination"],
                          "dispatched_at": when,
                          "dispatched_by_person": actor.person_id},
                 auth_action="submission_dispatch",
                 payload={"dispatch_ref": str(dispatch_ref).strip()})
    out["duplicate"] = False
    return out


def record_reviewer_receipt(store: Store, actor: Actor, submission_id, *,
                            receipt_ref, received_at=None) -> dict:
    if not receipt_ref or not str(receipt_ref).strip():
        raise missing_basis("receipt_ref")
    ref = str(receipt_ref).strip()
    row = _submission_or_404(store, submission_id)
    batch = cases.require_batch_access(store, actor, row["batch_id"])
    auth.check_action(store, actor, "receipt_record",
                      project_id=batch["project_id"])
    if row["dispatch_status"] != "dispatched":
        raise validation("Reviewer receipt cannot precede dispatch.",
                         code="NOT_DISPATCHED")
    # Terminal receipt (ADR 18): a same-reference replay is a lost-
    # response no-op; a different reference would rewrite history.
    if row["reviewer_receipt_status"] == "received":
        if row["reviewer_receipt_ref"] == ref:
            out = get_submission(store, actor, submission_id)
            out["duplicate"] = True
            return out
        raise validation("Reviewer receipt already recorded under another "
                         "reference.", code="RECEIPT_ALREADY_RECORDED",
                         recorded_ref=row["reviewer_receipt_ref"])
    clash = store.q1("SELECT id FROM submissions WHERE "
                     "reviewer_receipt_ref=? AND id<>?",
                     (ref, submission_id))
    if clash:
        raise validation("Receipt reference already used by another "
                         "submission.", code="DUPLICATE_RECEIPT_REF",
                         conflicting_submission_id=clash["id"])
    when = _tracking_time(received_at, "received_at")
    out = _track(store, actor, submission_id, action="REVIEWER_RECEIPT_RECORDED",
                 updates={"reviewer_receipt_status": "received",
                          "reviewer_receipt_ref": ref,
                          "reviewer_receipt_at": when,
                          "reviewer_received_by_person": actor.person_id},
                 payload={"receipt_ref": ref,
                          "official_ref": row["official_receipt_ref"]})
    out["duplicate"] = False
    return out


def record_official_receipt(store: Store, actor: Actor, submission_id, *,
                            official_ref, received_at=None) -> dict:
    if not official_ref or not str(official_ref).strip():
        raise missing_basis("official_ref")
    ref = str(official_ref).strip()
    row = _submission_or_404(store, submission_id)
    batch = cases.require_batch_access(store, actor, row["batch_id"])
    auth.check_action(store, actor, "receipt_record",
                      project_id=batch["project_id"])
    # Official filing follows dispatch (ADR 18) but stays independent of
    # reviewer receipt — neither fact implies the other.
    if row["dispatch_status"] != "dispatched":
        raise validation("Official receipt cannot precede dispatch.",
                         code="NOT_DISPATCHED")
    if row["official_receipt_status"] == "received":
        if row["official_receipt_ref"] == ref:
            out = get_submission(store, actor, submission_id)
            out["duplicate"] = True
            return out
        raise validation("Official receipt already recorded under another "
                         "reference.", code="RECEIPT_ALREADY_RECORDED",
                         recorded_ref=row["official_receipt_ref"])
    clash = store.q1("SELECT id FROM submissions WHERE "
                     "official_receipt_ref=? AND id<>?",
                     (ref, submission_id))
    if clash:
        raise validation("Receipt reference already used by another "
                         "submission.", code="DUPLICATE_RECEIPT_REF",
                         conflicting_submission_id=clash["id"])
    when = _tracking_time(received_at, "received_at")
    out = _track(store, actor, submission_id, action="OFFICIAL_RECEIPT_RECORDED",
                 updates={"official_receipt_status": "received",
                          "official_receipt_ref": ref,
                          "official_receipt_at": when,
                          "official_received_by_person": actor.person_id},
                 payload={"official_ref": ref,
                          "reviewer_receipt_ref": row["reviewer_receipt_ref"]})
    out["duplicate"] = False
    return out


# ------------------------------------------------------------------ compare
def compare_revisions(store: Store, actor: Actor, from_revision_id,
                      to_revision_id) -> dict:
    a = cases.get_revision(store, actor, from_revision_id)
    b = cases.get_revision(store, actor, to_revision_id)
    if a["batch_id"] != b["batch_id"]:
        raise validation("Compared revisions must belong to the same batch.",
                         code="COMPARE_DIFFERENT_BATCHES")
    diffs = []

    def add(area, key, before, after):
        if before != after:
            diffs.append({"area": area, "key": key, "before": before, "after": after})

    for f in ("revision_no", "kind", "change_reason", "source", "physical_boundary"):
        add("revision", f, a.get(f), b.get(f))
    qa, qb = a.get("quantity") or {}, b.get("quantity") or {}
    for f in sorted(set(qa) | set(qb)):
        add("quantity", f, qa.get(f), qb.get(f))

    def asset_key(x):
        return (x["facility_id"], x["asset_type"], x["external_id"])
    aa = {asset_key(x): x.get("alias", "") for x in a["assets"]}
    bb = {asset_key(x): x.get("alias", "") for x in b["assets"]}
    for k in sorted(set(aa) | set(bb)):
        add("assets", "|".join(k), aa.get(k), bb.get(k))

    def decl_key(x):
        return x["additive_name"]
    da = {decl_key(x): x for x in a["declarations"]}
    db = {decl_key(x): x for x in b["declarations"]}
    for k in sorted(set(da) | set(db)):
        va = {f: da[k][f] for f in ("status", "reported_amount", "unit",
              "supplier", "sds_version")} if k in da else None
        vb = {f: db[k][f] for f in ("status", "reported_amount", "unit",
              "supplier", "sds_version")} if k in db else None
        add("declarations", k, va, vb)
    ea = store.q("SELECT id,raw_digest FROM evidence_files WHERE "
                 "batch_revision_id=? ORDER BY id", (from_revision_id,))
    eb = store.q("SELECT id,raw_digest FROM evidence_files WHERE "
                 "batch_revision_id=? ORDER BY id", (to_revision_id,))
    add("evidence_inventory", "artefact_digests",
        {r["id"]: r["raw_digest"] for r in ea},
        {r["id"]: r["raw_digest"] for r in eb})
    aa_assert = a.get("declaration_assertion") or {}
    bb_assert = b.get("declaration_assertion") or {}
    add("declaration_assertion", "assertion",
        aa_assert.get("assertion"), bb_assert.get("assertion"))
    # PR-08 (ADR 13): kind is preparer-attested; surface physical edits
    # hiding under an administrative label instead of gating them (a
    # transcription fix legitimately edits a physical field).
    physical = sorted({d["area"] for d in diffs} &
                      {"quantity", "assets", "declarations"})
    return {"batch_id": a["batch_id"],
            "from_revision_id": from_revision_id,
            "to_revision_id": to_revision_id,
            "from_revision_no": a["revision_no"],
            "to_revision_no": b["revision_no"],
            "changed": bool(diffs), "diffs": diffs,
            "physical_areas_changed": physical,
            "administrative_with_physical_change": bool(
                b.get("kind") == "administrative" and physical)}
