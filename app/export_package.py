"""PR-24 export and PR-27 disclosure-aware derivatives (PRD 10 / 16 / 23).

A package is built **as of a committed sequence** (``as_of_seq``, an
``audit_events.seq``) and contains what a reviewer needs without the
vendor: a machine-readable inventory, original bytes where the store holds
them, signed manifests and signatures, decisions, delegation evidence,
receipts, disputed entries, the ordered audit journal and a readable
chronology.

Determinism is a contract, not an accident (ADR 29):

* the **signed content** (case, events, proof records, readable files and
  every supplied object) is serialised deterministically and hashed into
  ``content_digest``;
* **packaging** (package id, packaging time, archive timestamp and the
  detached signature record) lives outside that digest, so exporting the
  same committed sequence twice yields identical signed content hashes even
  though the packaging dates differ;
* object names are opaque and derived from content digests, never from the
  export run.

A redacted derivative (PR-27) never claims original completeness: it records
the original package it derives from, the authorised omission categories and
the identifiers removed, and it withholds original bytes because document
metadata cannot be inspected by this service.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets

from . import auth, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, validation, missing_basis
from .util import canonical_json, new_id, now_iso, sha256_hex

FORMAT_VERSION = "batch-passport-export/1"
PROFILES = {"FULL", "REDACTED"}
COMPLETENESS = {"ORIGINAL_COMPLETE", "ORIGINAL_INCOMPLETE", "DECLARED_OMISSIONS"}
PACKAGE_PURPOSE = "ARCHIVE_PACKAGE"
TIMESTAMP_PURPOSE = "ARCHIVE_TIMESTAMP"
REDACTION_CATEGORIES = {"CONTACT_DETAILS", "HIDDEN_METADATA", "ORIGINAL_BYTES"}

#: Tables exported into ``case/case.json`` mapped to the audit ``entity_type``
#: their rows are journalled under.  A row is in scope when its entity event
#: sequence is at or below the cutoff (ADR 29); rows that were never
#: journalled fall back to their ``created_at``.
TABLE_ENTITY = {
    "batches": "batch",
    "batch_revisions": "batch_revision",
    "samples": "sample",
    "custody_handoffs": "custody_handoff",
    "evidence_files": "evidence_file",
    "consignments": "consignment",
    "policy_versions": "policy_version",
    "check_runs": "check_run",
    "check_exceptions": "check_exception",
    "submissions": "submission",
    "reviews": "review",
    "review_questions": "review_question",
    "signing_challenges": "signing_challenge",
    "signatures": "signature",
    "decisions": "decision",
    "signed_artefacts": "signed_artefact",
    "holds": "hold",

    "execution_reports": "execution_report",
    "closeout_runs": "closeout_run",
    "followup_definitions": "followup_definition",
    "followup_assignments": "followup_assignment",
    "disputes": "dispute",
    "status_snapshots": "status_snapshot",
    "authority_profiles": "authority_profile",
    "authority_profile_versions": "authority_profile",
    "instruments": "instrument",
    "scope_findings": "scope_finding",
    "route_assessments": "route_assessment",
    "grants": "grant",
}

#: Pilot baseline for the disclosure register (PR-27).  The register itself
#: (``field_classifications``) is authoritative; these defaults only
#: materialise the baseline for a project the first time it is asked for, so
#: a derivative can never silently include an unclassified contact field.
DEFAULT_FIELD_CLASSIFICATIONS = [
    ("person.email", "restricted", "Contact detail; minimise on disclosure.",
     "Privacy register (fictional pilot)"),
    ("hold.contact_ref", "restricted", "Named contact route for a stop report.",
     "Privacy register (fictional pilot)"),
    ("hold.contact_route", "restricted", "Named contact route for a stop report.",
     "Privacy register (fictional pilot)"),
    ("escalation_notice.recipient_ref", "restricted", "Recipient contact detail.",
     "Privacy register (fictional pilot)"),
    ("evidence_file.provenance", "restricted", "Free-text provenance may carry contacts.",
     "Privacy register (fictional pilot)"),
    ("signed_artefact.device_facts", "restricted", "Device metadata can identify a person.",
     "Privacy register (fictional pilot)"),
    ("signed_artefact.provider_ref", "restricted", "Provider transaction reference.",
     "Privacy register (fictional pilot)"),
    ("decision.note", "shared", "Decision note is part of the shared record.",
     "Records schedule (fictional pilot)"),
    ("decision.external_ref", "releasable", "Public instrument reference.",
     "Records schedule (fictional pilot)"),
    ("batch.opening_litres", "shared", "Quantities are shared with both parties.",
     "Records schedule (fictional pilot)"),
]


# --------------------------------------------------------------------- utils
def _json_bytes(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False).encode("utf-8")


def _md(text) -> bytes:
    return text.encode("utf-8") if isinstance(text, str) else text


def _rows(store: Store, sql, params=()) -> list[dict]:
    return [dict(r) for r in store.q(sql, params)]


def _cutoff(store: Store, as_of_seq=None) -> tuple[int, str]:
    head = store.q1("SELECT seq, recorded_at FROM audit_events ORDER BY seq DESC LIMIT 1")
    if head is None:
        raise validation("The audit journal is empty; nothing is committed for export.",
                         code="NO_COMMITTED_SEQUENCE")
    if as_of_seq is None:
        return int(head["seq"]), head["recorded_at"]
    if isinstance(as_of_seq, bool):
        raise validation("as_of_seq must be a committed audit sequence number.")
    if isinstance(as_of_seq, float) and as_of_seq != int(as_of_seq):
        raise validation("as_of_seq must be a committed audit sequence number.")
    try:
        seq = int(as_of_seq)
    except (TypeError, ValueError):
        raise validation("as_of_seq must be a committed audit sequence number.")
    row = store.q1("SELECT seq, recorded_at FROM audit_events WHERE seq=?", (seq,))
    if row is None:
        raise validation(
            "as_of_seq is not a committed sequence; an uncommitted cutoff cannot be exported.",
            code="CUTOFF_NOT_COMMITTED", as_of_seq=seq)
    return int(row["seq"]), row["recorded_at"]


def resolve_cutoff(store: Store, as_of_seq=None) -> tuple[int, str]:
    """Public cutoff resolution: ``(seq, recorded_at)`` for a committed
    sequence, or ``as_of_seq``/head when omitted.

    Export jobs freeze this at request time so a later assembly builds the
    package for the cutoff the requester asked for, not for whatever the
    journal head happens to be when the job runs (PRD 17, PR-25 amendment).
    """
    return _cutoff(store, as_of_seq)


def _scope_map(store: Store, cutoff_seq: int) -> dict:
    """Every journalled entity's event sequence, including events after the
    cutoff: knowing a row's event exists but is later is what excludes it,
    even when both writes share a recorded second (ADR 29)."""
    out = {}
    for r in store.q("SELECT seq, entity_type, entity_id FROM audit_events ORDER BY seq"):
        out[(r["entity_type"], r["entity_id"])] = int(r["seq"])
    return out


def _in_scope(row: dict, entity_type: str, seqmap: dict, cutoff_seq: int,
              cutoff_time: str) -> bool:
    # Entity rows resolve against their own journal event, so two records
    # written in the same recorded second still honour a sequence cutoff.
    key = (entity_type, row.get("id"))
    if key in seqmap:
        return seqmap[key] <= cutoff_seq
    created = row.get("created_at") or row.get("recorded_at") or ""
    return bool(created) and created <= cutoff_time


def _filter(rows: list[dict], table: str, seqmap: dict, cutoff_seq: int,
            cutoff_time: str) -> list[dict]:
    entity = TABLE_ENTITY.get(table)
    if not entity:
        return rows
    return [r for r in rows if _in_scope(r, entity, seqmap, cutoff_seq, cutoff_time)]


def _person_view(store: Store, person_id) -> dict | None:
    if not person_id:
        return None
    row = store.q1("SELECT id, display_name, email FROM persons WHERE id=?", (person_id,))
    if not row:
        return None
    mems = _rows(store, "SELECT organisation_id, role FROM memberships "
                        "WHERE person_id=? AND status='active' "
                        "ORDER BY organisation_id, role", (person_id,))
    return {"person_id": row["id"], "display_name": row["display_name"],
            "email": row["email"], "acting_organisations": mems}


def _party_orgs(parties: list[dict]) -> set:
    return {p["organisation_id"] for p in parties if p.get("organisation_id")}


# ------------------------------------------------------------------- signing
def _active_key(store: Store, org_id: str, purpose: str) -> dict | None:
    row = store.q1("SELECT * FROM signer_keys WHERE org_id=? AND purpose=? AND "
                   "status='active' ORDER BY generation DESC, created_at DESC "
                   "LIMIT 1", (org_id, purpose))
    return dict(row) if row else None


def _signer_key(store: Store, actor: Actor, org_id: str, purpose: str) -> dict:
    """The organisation's current key for this purpose.

    Provisioning happens once; afterwards the *active* generation is used and a
    retired one is never re-used for new bytes (PR-38/A19).  If every key of the
    purpose has been retired, signing is refused rather than improvised — a
    rotation is an explicit, recorded act.
    """
    active = _active_key(store, org_id, purpose)
    if active:
        return active
    if store.q1("SELECT id FROM signer_keys WHERE org_id=? AND purpose=?",
                (org_id, purpose)):
        raise ApiError(422, "SIGNING_KEY_RETIRED",
                       "Every key this organisation holds for this purpose is "
                       "retired; rotate a key explicitly before signing.",
                       next_actions=["ROTATE_SIGNING_KEY"])
    secret = secrets.token_hex(32)
    key_id = new_id("KEY")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO signer_keys(id,org_id,person_id,purpose,secret,key_digest,"
            "status,created_at,generation) VALUES(?,?,?,?,?,?, 'active', ?, 1)",
            (key_id, org_id, actor.person_id, purpose, secret,
             sha256_hex(secret.encode("utf-8")), now_iso()))
    return dict(store.q1("SELECT * FROM signer_keys WHERE id=?", (key_id,)))


def public_key(row: dict) -> dict:
    """Key facts that may be shown to a reader: never the secret."""
    return {"key_id": row["id"], "org_id": row["org_id"],
            "purpose": row["purpose"],
            "generation": row.get("generation") or 1,
            "key_digest": row["key_digest"], "status": row["status"],
            "created_at": row["created_at"],
            "rotated_from": row.get("rotated_from") or "",
            "valid_to": row.get("valid_to"),
            "retired_at": row.get("retired_at"),
            "rotation_basis_ref": row.get("rotation_basis_ref") or ""}


def signing_key_history(store: Store, actor: Actor, *, org_id: str | None = None,
                        purpose: str | None = None) -> dict:
    """Every key the organisation holds, with its rotations.

    Old keys stay listed after rotation because signatures made with them are
    still evidence; their archived trust evidence must remain resolvable
    (PRD 16 / PR-25).
    """
    org_id = org_id or actor.acting_org_id
    if org_id != actor.acting_org_id and "verifier_admin" not in (actor.roles or set()):
        auth.check_action(store, actor, "verifier_admin")
    sql = "SELECT * FROM signer_keys WHERE org_id=?"
    params = [org_id]
    if purpose:
        sql += " AND purpose=?"
        params.append(purpose)
    rows = [_public_row_key(r) for r in store.q(sql + " ORDER BY purpose, generation, created_at",
                                                tuple(params))]
    rotations = [dict(r) for r in store.q(
        "SELECT * FROM key_rotations WHERE org_id=? ORDER BY created_at, id",
        (org_id,))]
    return {"org_id": org_id, "keys": rows, "rotations": rotations,
            "active": [k for k in rows if k["status"] == "active"],
            "retired": [k for k in rows if k["status"] == "retired"],
            "kept_for_verification": sorted({k["key_id"] for k in rows})}


def _public_row_key(row) -> dict:
    return public_key(dict(row))


def rotate_signing_key(store: Store, actor: Actor, *, org_id: str | None = None,
                       purpose: str = PACKAGE_PURPOSE, basis_ref: str = "",
                       effective_from: str | None = None) -> dict:
    """Retire the active key and issue the next generation (PR-38/A19).

    The old key is not deleted: ``valid_to`` records when it stopped being used
    for new bytes, so a package signed before the rotation still resolves under
    the archived trust evidence.  A re-export after rotation therefore differs in
    its signature (and packaging) but not in its signed content.
    """
    org_id = org_id or actor.acting_org_id
    if org_id != actor.acting_org_id:
        raise ApiError(422, "CROSS_ORG_KEY_ROTATION",
                       "A signing key is rotated by the organisation that holds "
                       "it, never on its behalf.",
                       next_actions=["ASK_THE_HOLDING_ORGANISATION"])
    if not (basis_ref or "").strip():
        raise missing_basis("basis_ref (why this key is being rotated)")
    auth.check_action(store, actor, "key_rotate")
    current = _active_key(store, org_id, purpose)
    if not current:
        raise ApiError(422, "NO_ACTIVE_SIGNING_KEY",
                       "There is no active key of this purpose to rotate.",
                       next_actions=["PROVISION_SIGNING_KEY"])
    changed_at = effective_from or now_iso()
    secret = secrets.token_hex(32)
    new_key_id = new_id("KEY")
    rotation_id = new_id("ROT")
    generation = int(current.get("generation") or 1) + 1
    with store.tx() as conn:
        conn.execute(
            "UPDATE signer_keys SET status='retired', valid_to=?, retired_at=?, "
            "rotation_basis_ref=? WHERE id=?",
            (changed_at, now_iso(), basis_ref, current["id"]))
        conn.execute(
            "INSERT INTO signer_keys(id,org_id,person_id,purpose,secret,key_digest,"
            "status,created_at,generation,rotated_from) "
            "VALUES(?,?,?,?,?,?, 'active', ?,?,?)",
            (new_key_id, org_id, actor.person_id, purpose, secret,
             sha256_hex(secret.encode("utf-8")), changed_at, generation,
             current["id"]))
        conn.execute(
            "INSERT INTO key_rotations(id,org_id,purpose,retired_key_id,new_key_id,"
            "basis_ref,rotated_by_person,effective_from,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (rotation_id, org_id, purpose, current["id"], new_key_id, basis_ref,
             actor.person_id, changed_at, now_iso()))
        store.append_event(conn, organisation_id=org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="SIGNING_KEY_ROTATED",
                           entity_type="signer_key", entity_id=new_key_id,
                           payload={"rotation_id": rotation_id,
                                    "retired_key_id": current["id"],
                                    "generation": generation,
                                    "purpose": purpose, "basis_ref": basis_ref,
                                    "effective_from": changed_at})
    retired = public_key(dict(store.q1("SELECT * FROM signer_keys WHERE id=?",
                                       (current["id"],))))
    return {"rotation_id": rotation_id, "org_id": org_id, "purpose": purpose,
            "effective_from": changed_at,
            "retired_key": retired,
            "new_key": public_key(dict(store.q1("SELECT * FROM signer_keys WHERE id=?",
                                                (new_key_id,)))),
            "basis_ref": basis_ref,
            "note": ("Earlier signatures remain verifiable with the retired key's "
                     "archived material; re-exporting does not re-sign them.")}


def key_material(store: Store, key_id: str) -> dict | None:
    """Verification material for the *administrative* trust channel.

    The pilot profile is a symmetric demo key; the production profile is a
    JWS public key.  Either way the verifier never reads this from the
    archive — it is handed over out of band (PRD 16, PR-25).
    """
    row = store.q1("SELECT * FROM signer_keys WHERE id=?", (key_id,))
    if not row:
        return None
    return {"key_id": row["id"], "org_id": row["org_id"],
            "purpose": row["purpose"], "key": row["secret"],
            "key_digest": row["key_digest"], "algorithm": "HMAC-SHA256-PILOT",
            # The verifier resolves trust at the stated signing instant, so the
            # policy states when this key existed (PRD 16 / PR-25).  A rotated
            # key keeps its validity window: "used for new bytes until X" is
            # not "untrustworthy after X".
            "valid_from": row["created_at"],
            "valid_to": row["valid_to"],
            # Retirement stops new signatures; it does not repudiate the ones
            # already made, so it is never reported as a revocation.
            "revoked_at": None,
            "status": row["status"],
            "generation": row["generation"] or 1,
            "rotated_from": row["rotated_from"] or "",
            "retired_at": row["retired_at"]}


def trust_policy(store: Store, key_ids) -> dict:
    policy = {"keys": {}, "tsa": {}}
    for key_id in key_ids:
        material = key_material(store, key_id)
        if not material:
            continue
        bucket = "tsa" if material["purpose"] == TIMESTAMP_PURPOSE else "keys"
        policy[bucket][key_id] = material
    return policy


def _sign(secret: str, payload: dict) -> str:
    return hmac.new(secret.encode("utf-8"), canonical_json(payload),
                    hashlib.sha256).hexdigest()


def signature_input(content_digest: str) -> dict:
    return {"content_digest": content_digest, "format_version": FORMAT_VERSION,
            "purpose": PACKAGE_PURPOSE}


def timestamp_input(content_digest: str, timestamped_at: str) -> dict:
    return {"content_digest": content_digest, "timestamped_at": timestamped_at,
            "format_version": FORMAT_VERSION, "purpose": TIMESTAMP_PURPOSE}


# ------------------------------------------------------- disclosure register
def _register(store: Store, project_id) -> list[dict]:
    rows = _rows(store, "SELECT * FROM field_classifications WHERE project_id=?"
                        " OR project_id IS NULL ORDER BY field_ref", (project_id,))
    if not rows:
        with store.tx() as conn:
            for field_ref, classification, reason, authority in DEFAULT_FIELD_CLASSIFICATIONS:
                conn.execute(
                    "INSERT OR IGNORE INTO field_classifications(id,project_id,field_ref,"
                    "classification,reason,authority_ref,defined_by_person,defined_by_org,"
                    "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (new_id("FCL"), None, field_ref, classification, reason, authority,
                     "system", "system", now_iso()))
        rows = _rows(store, "SELECT * FROM field_classifications WHERE project_id=?"
                            " OR project_id IS NULL ORDER BY field_ref", (project_id,))
    return rows


def restricted_keys(store: Store, project_id) -> set:
    """Field names a derivative must never contain (PR-27)."""
    keys = set()
    for row in _register(store, project_id):
        if row["classification"] == "restricted":
            keys.add(row["field_ref"].split(".", 1)[-1])
    # A contact detail stays restricted even where the register has not yet
    # classified that particular record class.
    keys |= {"email", "contact_ref", "contact_route", "recipient_ref"}
    return keys


# ----------------------------------------------------------------- redaction
WITHHELD = "[WITHHELD]"


def _redact(obj, restricted: set):
    if isinstance(obj, dict):
        return {k: (WITHHELD if k in restricted and obj[k] not in (None, "")
                    else _redact(v, restricted))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(v, restricted) for v in obj]
    return obj


# --------------------------------------------------------------- case record
def _collect_case(store: Store, project: dict, project_id: str, batch_id,
                  seqmap: dict, cutoff_seq: int, cutoff_time: str) -> dict:
    parties = projects.party_map(store, project_id)
    party_orgs = _party_orgs(parties)

    def q(table, sql, params=()):
        return _filter(_rows(store, sql, params), table, seqmap, cutoff_seq, cutoff_time)

    batches = q("batches", "SELECT * FROM batches WHERE project_id=? ORDER BY id",
                (project_id,))
    if batch_id:
        batches = [b for b in batches if b["id"] == batch_id]
    batch_ids = [b["id"] for b in batches]
    marks = ",".join("?" for _ in batch_ids) or "NULL"
    revisions = q("batch_revisions", f"SELECT * FROM batch_revisions WHERE batch_id IN "
                                     f"({marks}) ORDER BY batch_id, revision_no",
                  tuple(batch_ids))
    out_batches = []
    for batch in batches:
        mine = [r for r in revisions if r["batch_id"] == batch["id"]]
        revs = []
        for rev in mine:
            qty = store.q1("SELECT * FROM batch_quantities WHERE revision_id=?",
                           (rev["id"],))
            assertion = store.q1("SELECT * FROM batch_declaration_assertions "
                                 "WHERE revision_id=?", (rev["id"],))
            revs.append({
                **rev,
                "assets": _rows(store, "SELECT * FROM batch_assets WHERE revision_id=?"
                                       " ORDER BY asset_type, external_id", (rev["id"],)),
                "quantity": dict(qty) if qty else None,
                "declarations": q("batch_declarations",
                                  "SELECT * FROM batch_declarations WHERE revision_id=?"
                                  " ORDER BY additive_name", (rev["id"],)),
                "declaration_assertion": dict(assertion) if assertion else None,
                "signed_artefacts": _rows(
                    store, "SELECT id,artefact_kind,issuer_org_id,issuer_ref,"
                           "recorder_person_id,recorder_org_id,evidence_file_id,"
                           "signature_id,raw_digest,media_type,file_length,provider_ref,"
                           "certificate_chain_digest,validation_status,validated_by_person,"
                           "validated_at,device_facts,note,created_at FROM signed_artefacts "
                           "WHERE batch_revision_id=? ORDER BY id", (rev["id"],)),
            })
        rev_marks = ",".join("?" for _ in mine) or "NULL"
        samples = q("samples", f"SELECT * FROM samples WHERE batch_revision_id IN "
                               f"({rev_marks}) ORDER BY id", tuple(r["id"] for r in mine))
        for sample in samples:
            sample["handoffs"] = q(
                "custody_handoffs", "SELECT * FROM custody_handoffs WHERE sample_id=?"
                                    " ORDER BY created_at, id", (sample["id"],))
        consignments = q("consignments", "SELECT * FROM consignments WHERE batch_id=?"
                                         " ORDER BY id", (batch["id"],))
        for cons in consignments:
            cons["receipts"] = q(
                "consignment_receipts", "SELECT * FROM consignment_receipts WHERE "
                                        "consignment_id=? ORDER BY created_at, id",
                (cons["id"],))
            cons["waste_documents"] = q(
                "waste_documents", "SELECT * FROM waste_documents WHERE consignment_id=?"
                                   " ORDER BY id", (cons["id"],))
            # PR-36: the receiver's own record, without which a receipt closes
            # nothing, belongs in the package beside the receipt it proves.
            cons["destination_proofs"] = q(
                "consignment_proofs", "SELECT * FROM consignment_proofs WHERE "
                                      "consignment_id=? ORDER BY created_at, id",
                (cons["id"],))
            cons["rejection_dispositions"] = q(
                "rejection_dispositions", "SELECT * FROM rejection_dispositions WHERE "
                                          "consignment_id=? ORDER BY created_at, id",
                (cons["id"],))
        holds_rows = q("holds", "SELECT * FROM holds WHERE batch_id=? ORDER BY id",
                       (batch["id"],))
        hold_ids = [h["id"] for h in holds_rows]
        hmarks = ",".join("?" for _ in hold_ids) or "NULL"
        field_confs = _rows(
            store, f"SELECT * FROM hold_field_confirmations WHERE hold_id IN ({hmarks})"
                   f" ORDER BY id", tuple(hold_ids))
        notices = [n for n in _rows(store, "SELECT * FROM escalation_notices WHERE "
                                            "batch_id=? ORDER BY id", (batch["id"],))
                   if n["hold_id"] in hold_ids or n["hold_id"] is None]
        notice_ids = [n["id"] for n in notices]
        nmarks = ",".join("?" for _ in notice_ids) or "NULL"
        attempts = _rows(store, f"SELECT * FROM escalation_attempts WHERE notice_id IN "
                                f"({nmarks}) ORDER BY id", tuple(notice_ids))
        assignments = q("followup_assignments",
                        "SELECT * FROM followup_assignments WHERE batch_id=? ORDER BY id",
                        (batch["id"],))
        amarks = ",".join("?" for _ in assignments) or "NULL"
        outcomes = _rows(store, f"SELECT * FROM followup_outcomes WHERE assignment_id IN "
                                f"({amarks}) ORDER BY id",
                         tuple(a["id"] for a in assignments))
        out_batches.append({
            "batch": batch,
            "revisions": revs,
            "splits": q("batch_splits", "SELECT * FROM batch_splits WHERE "
                                        "parent_batch_id=? ORDER BY id", (batch["id"],)),
            "samples": samples,
            "consignments": consignments,
            "holds": holds_rows,
            "hold_field_confirmations": field_confs,
            "escalation_notices": notices,
            "escalation_attempts": attempts,
            "execution_reports": q(
                "execution_reports", "SELECT * FROM execution_reports WHERE batch_id=?"
                                     " ORDER BY id", (batch["id"],)),
            "closeout_runs": q("closeout_runs", "SELECT * FROM closeout_runs WHERE "
                                                "batch_id=? ORDER BY id", (batch["id"],)),
            "followup_definitions": q(
                "followup_definitions",
                "SELECT * FROM followup_definitions WHERE project_id=? ORDER BY code",
                (project_id,)),
            "followup_assignments": assignments,
            "followup_outcomes": outcomes,
            "disputes": q("disputes", "SELECT * FROM disputes WHERE batch_id=?"
                                      " ORDER BY id", (batch["id"],)),
            "dispute_evidence": _rows(
                store, "SELECT e.* FROM dispute_evidence e JOIN disputes d ON "
                       "d.id=e.dispute_id WHERE d.batch_id=? ORDER BY e.id",
                (batch["id"],)),
            "status_snapshots": q(
                "status_snapshots", "SELECT * FROM status_snapshots WHERE batch_id=?"
                                    " ORDER BY id", (batch["id"],)),
        })

    profiles = q("authority_profiles", "SELECT * FROM authority_profiles WHERE "
                                       "project_id=? ORDER BY id", (project_id,))
    profile_ids = [p["id"] for p in profiles]
    pmarks = ",".join("?" for _ in profile_ids) or "NULL"
    versions = q("authority_profile_versions",
                 f"SELECT * FROM authority_profile_versions WHERE profile_id IN "
                 f"({pmarks}) ORDER BY profile_id, version_no", tuple(profile_ids))
    version_ids = [v["id"] for v in versions]
    vmarks = ",".join("?" for _ in version_ids) or "NULL"
    authority = {
        "profiles": profiles,
        "versions": versions,
        "instruments": q("instruments", f"SELECT * FROM instruments WHERE id IN "
                                        f"(SELECT instrument_id FROM scope_findings WHERE "
                                        f"profile_version_id IN ({vmarks})) ORDER BY id",
                         tuple(version_ids)),
        "findings": q("scope_findings", f"SELECT * FROM scope_findings WHERE "
                                        f"profile_version_id IN ({vmarks}) ORDER BY id",
                      tuple(version_ids)),
        "assessments": q("route_assessments", f"SELECT * FROM route_assessments WHERE "
                                              f"profile_version_id IN ({vmarks}) ORDER BY id",
                         tuple(version_ids)),
        "evidence_docs": q("evidence_docs", f"SELECT * FROM evidence_docs WHERE "
                                            f"profile_version_id IN ({vmarks}) ORDER BY id",
                           tuple(version_ids)),
    }

    if party_orgs:
        pm = ",".join("?" for _ in party_orgs)
        policies = q("policy_versions", f"SELECT * FROM policy_versions WHERE owner_org_id "
                                        f"IN ({pm}) ORDER BY policy_key, version_no",
                     tuple(sorted(party_orgs)))
    else:
        policies = []
    policy_ids = [p["id"] for p in policies]
    pmarks = ",".join("?" for _ in policy_ids) or "NULL"
    rules = _rows(store, f"SELECT * FROM policy_rules WHERE policy_version_id IN ({pmarks})"
                         f" ORDER BY policy_version_id, rule_code", tuple(policy_ids))
    runs = q("check_runs", f"SELECT * FROM check_runs WHERE policy_version_id IN "
                           f"({pmarks}) ORDER BY id", tuple(policy_ids))
    exceptions = q("check_exceptions", "SELECT * FROM check_exceptions ORDER BY id")

    # Only people who belong to a participating organisation are named; an
    # unrelated organisation's staff is never collected into a package.
    people = set()
    for batch in batches:
        for key in ("responsible_person_id", "created_by_person"):
            if batch.get(key):
                people.add(batch[key])
    for rev in revisions:
        if rev.get("created_by_person"):
            people.add(rev["created_by_person"])
    for party in parties:
        if party.get("person_id"):
            people.add(party["person_id"])
    participants = []
    for pid in sorted(people):
        view = _person_view(store, pid)
        if not view:
            continue
        orgs = {m["organisation_id"] for m in view["acting_organisations"]}
        if party_orgs and not (orgs & party_orgs):
            continue
        participants.append(view)

    return {
        "project": project,
        "parties": parties,
        "participants": participants,
        "authority": authority,
        "batches": out_batches,
        "policies": {"versions": policies,
                     "rules": rules,
                     "check_runs": runs,
                     "check_exceptions": [e for e in exceptions
                                          if e["revision_id"] in
                                          {r["id"] for r in revisions}]},
        "grants": q("grants", "SELECT * FROM grants WHERE project_id=? OR project_id IS NULL"
                              " ORDER BY id", (project_id,)),
    }


def _collect_proof(store: Store, case: dict, batch_ids: list[str], seqmap: dict,
                   cutoff_seq: int, cutoff_time: str) -> dict:
    def q(table, sql, params=()):
        return _filter(_rows(store, sql, params), table, seqmap, cutoff_seq, cutoff_time)

    marks = ",".join("?" for _ in batch_ids) or "NULL"
    submissions = q("submissions", f"SELECT s.* FROM submissions s JOIN batch_revisions r "
                                   f"ON r.id=s.revision_id WHERE r.batch_id IN ({marks})"
                                   f" ORDER BY s.id", tuple(batch_ids))
    manifests = [{
        "submission_id": sub["id"], "revision_id": sub["revision_id"],
        "manifest_digest": sub["manifest_digest"],
        "manifest": json.loads(sub["manifest_json"] or "{}"),
        "destination": sub["destination"], "sealed_at": sub["sealed_at"],
        "declared_omissions": json.loads(sub["declared_omissions_json"] or "[]"),
        "policy_version_id": sub["policy_version_id"],
        "check_run_id": sub["check_run_id"],
        "attestation_text": sub["attestation_text"],
    } for sub in submissions]
    rev_ids = [s["revision_id"] for s in submissions]
    rmarks = ",".join("?" for _ in rev_ids) or "NULL"
    signatures = q("signatures", f"SELECT * FROM signatures WHERE revision_id IN ({rmarks})"
                                  f" ORDER BY signed_at, id", tuple(rev_ids))
    challenges = q("signing_challenges",
                   f"SELECT id,revision_id,submission_id,manifest_digest,intent,role_ref,"
                   f"statement,delegation_ref,status,expires_at,consumed_at,actor_person_id,"
                   f"actor_org_id,created_at FROM signing_challenges WHERE revision_id IN "
                   f"({rmarks}) ORDER BY created_at, id", tuple(rev_ids))
    decisions = q("decisions", f"SELECT d.* FROM decisions d JOIN batch_revisions r ON "
                               f"r.id=d.revision_id WHERE r.batch_id IN ({marks}) ORDER BY d.id",
                  tuple(batch_ids))
    receipts = {
        "submissions": [{
            "submission_id": s["id"], "destination": s["destination"],
            "dispatch_ref": s["dispatch_ref"], "dispatched_at": s["dispatched_at"],
            "reviewer_receipt_ref": s["reviewer_receipt_ref"],
            "reviewer_receipt_at": s["reviewer_receipt_at"],
            "reviewer_received_by_person": s.get("reviewer_received_by_person"),
            "official_receipt_ref": s["official_receipt_ref"],
            "official_receipt_at": s["official_receipt_at"],
            "official_received_by_person": s.get("official_received_by_person"),
        } for s in submissions],
        "consignments": [{
            "batch_id": b["batch"]["id"], "consignment_id": c["id"],
            "dispatch_ref": c["dispatch_ref"], "dispatched_at": c["dispatched_at"],
            "receipts": [{"receipt_ref": r["receipt_ref"],
                          "accepted_litres": r["accepted_litres"],
                          "returned_litres": r["returned_litres"],
                          "rejected_litres": r["rejected_litres"],
                          "recorded_by": r["recorded_by"],
                          "created_at": r["created_at"]} for r in c["receipts"]],
        } for b in case["batches"] for c in b["consignments"]],
        "custody": [{
            "batch_id": b["batch"]["id"], "sample_id": s["id"],
            "handoffs": [{"handoff_id": h["id"], "acceptance_ref": h["acceptance_ref"],
                          "receipt_status": h["receipt_status"],
                          "recipient_org": h["recipient_org"],
                          "created_at": h["created_at"]} for h in s["handoffs"]],
        } for b in case["batches"] for s in b["samples"]],
    }
    delegations = {
        "parties": [{"party_role": p["party_role"],
                     "organisation_id": p["organisation_id"],
                     "person_id": p["person_id"],
                     "delegation_ref": p["delegation_ref"],
                     "source_ref": p["source_ref"]} for p in case["parties"]],
        "grants": [{"grant_id": g["id"], "organisation_id": g["organisation_id"],
                    "person_id": g["person_id"], "project_id": g["project_id"],
                    "role": g["role"], "actions": json.loads(g["actions_json"] or "[]"),
                    "starts_at": g["starts_at"], "expires_at": g["expires_at"],
                    "delegation_ref": g["delegation_ref"],
                    "issuer_person_id": g["issuer_person_id"],
                    "revoked_at": g["revoked_at"]} for g in case["grants"]],
    }
    disputes = [{
        "dispute_id": d["id"], "batch_id": d["batch_id"],
        "target_type": d["target_type"], "target_id": d["target_id"],
        "challenger_person_id": d["challenger_person_id"],
        "challenger_org_id": d["challenger_org_id"],
        "counterstatement": d["counterstatement"],
        "independent_reviewer_person_id": d["independent_reviewer_person_id"],
        "status": d["status"], "outcome": d["outcome"],
        "resolution_text": d["resolution_text"],
        "resolved_by_person": d["resolved_by_person"],
        "resolved_at": d["resolved_at"],
        "reopened_closeout": bool(d["reopened_closeout"]),
        "closeout_run_id": d["closeout_run_id"],
        "evidence": [{"evidence_ref": e["evidence_ref"],
                      "evidence_kind": e["evidence_kind"],
                      "added_by_person": e["added_by_person"],
                      "created_at": e["created_at"]}
                     for b in case["batches"] if b["batch"]["id"] == d["batch_id"]
                     for e in b["dispute_evidence"] if e["dispute_id"] == d["id"]],
        "notifications": json.loads(d["notifications_json"] or "[]"),
        "created_at": d["created_at"],
    } for b in case["batches"] for d in b["disputes"]]
    return {"manifests": manifests, "signatures": signatures,
            "challenges": challenges, "decisions": decisions,
            "receipts": receipts, "delegations": delegations, "disputes": disputes}


# ------------------------------------------------------------------- objects
def _object_row(row: dict, category: str, withheld: bool, used: set) -> dict:
    digest = row["raw_digest"]
    path = f"objects/{category}/{digest}.bin"
    n = 2
    while path in used:
        path = f"objects/{category}/{digest}-{n}.bin"
        n += 1
    used.add(path)
    blob = row.get("content_blob")
    if withheld:
        return {"path": path, "logical_id": row["id"], "entry_kind": "object",
                "inclusion": "withheld", "category": "ORIGINAL_BYTES",
                "digest": digest, "length": int(row.get("file_length") or 0),
                "content": b""}
    if blob is None:
        return {"path": path, "logical_id": row["id"], "entry_kind": "object",
                "inclusion": "reference_only", "category": "ORIGINAL_NOT_RETAINED",
                "digest": digest, "length": int(row.get("file_length") or 0),
                "content": b""}
    content = bytes(blob)
    return {"path": path, "logical_id": row["id"], "entry_kind": "object",
            "inclusion": "supplied", "category": "", "digest": sha256_hex(content),
            "length": len(content), "content": content}


def collect_objects(store: Store, case: dict, redacted: bool) -> list[dict]:
    """Original bytes under opaque names, mapped back by the inventory."""
    used: set = set()
    out: list[dict] = []
    revision_decls = {rev["id"]: (rev.get("declarations") or [])
                      for b in case["batches"] for rev in b["revisions"]}
    revisions = [rev["id"] for b in case["batches"] for rev in b["revisions"]]
    for rev_id in revisions:
        for ev in _rows(store, "SELECT * FROM evidence_files WHERE batch_revision_id=?"
                               " ORDER BY id", (rev_id,)):
            restricted = any((d.get("status") == "restricted") or d.get("restricted_ref")
                             for d in revision_decls.get(rev_id, []))
            out.append(_object_row(ev, "evidence", redacted or restricted, used))
        for art in _rows(store, "SELECT * FROM signed_artefacts WHERE "
                                "batch_revision_id=? ORDER BY id", (rev_id,)):
            out.append(_object_row(art, "artefacts", redacted, used))
    return out


# ------------------------------------------------------------------ readable
def chronology_markdown(events: list[dict], people: dict, restricted: set) -> bytes:
    lines = ["# Chronology (readable)", "",
             "Effective time is the event's recorded time; historical status is",
             "shown as recorded and never as a statement of current authority.", "",
             "| Seq | Recorded (UTC) | Actor | Action | Entity | Detail |",
             "| --- | --- | --- | --- | --- | --- |"]
    for ev in events:
        actor = people.get(ev.get("actor_person_id")) or ev.get("actor_person_id") or "-"
        payload = ev.get("payload") or {}
        bits = []
        for key in sorted(payload):
            value = payload[key]
            if key in restricted:
                value = WITHHELD
            if isinstance(value, (dict, list)):
                value = json.dumps(value, sort_keys=True)
            bits.append(f"{key}={value}")
        detail = "; ".join(bits).replace("|", "\\|")
        lines.append(f"| {ev['seq']} | {ev['recorded_at']} | {actor} | {ev['action']} | "
                     f"{ev['entity_type']}:{ev['entity_id']} | {detail} |")
    lines.append("")
    return _md("\n".join(lines))


def decisions_markdown(decisions: list[dict]) -> bytes:
    lines = ["# Decisions (readable)", "",
             "A receipt is not a permission. Reliance is a separate, derived state.", "",
             "| Decision | Intent | Issuer org | External ref | Window | Verified | Reliance |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for d in decisions:
        window = f"{d.get('effective_from') or '-'} to {d.get('effective_to') or '-'}"
        lines.append(f"| {d['id']} | {d['intent']} | {d['issuer_org_id']} | "
                     f"{str(d.get('external_ref') or '').replace('|', '/')} | {window} | "
                     f"{d['verification_status']} | {d.get('reliance_status') or ''} |")
    lines += ["", "Conditions are recorded with their fulfilment state; an unmet or",
              "unverified condition withholds reliance.", ""]
    return _md("\n".join(lines))


def disputes_markdown(disputes: list[dict]) -> bytes:
    lines = ["# Disputed entries (readable)", "",
             "A dispute reopens review without rewriting the signed facts it challenges.", ""]
    if not disputes:
        lines.append("No disputed entries are in scope for this cutoff.")
    for d in disputes:
        lines += [f"## {d['dispute_id']}", "",
                  f"- Batch: {d['batch_id']}",
                  f"- Target: {d['target_type']} {d['target_id']}",
                  f"- Challenger organisation: {d['challenger_org_id']}",
                  f"- Status: {d['status']} / outcome: {d['outcome'] or '-'}",
                  f"- Reopened closeout: {'yes' if d['reopened_closeout'] else 'no'}",
                  f"- Counterstatement: {d['counterstatement'] or '-'}",
                  f"- Resolution: {d['resolution_text'] or '-'}"]
        if d["evidence"]:
            lines += ["- Evidence on record:"] + [
                f"  - {e['evidence_kind']}: {e['evidence_ref']} ({e['added_by_person']})"
                for e in d["evidence"]]
        lines.append("")
    lines.append("")
    return _md("\n".join(lines))


def inventory_markdown(entries: list[dict]) -> bytes:
    lines = ["# Inventory (readable)", "",
             "The machine-readable inventory is index.json. Only entries marked",
             "supplied are present as bytes; withheld and reference-only entries",
             "are declared limitations of this package. Packaging-time material",
             "(detached signature, archive timestamp, signer evidence) is listed",
             "in index.json and does not form part of the signed content.", "",
             "| Path | Logical ID | Kind | Inclusion | Length | SHA-256 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for e in entries:
        lines.append(f"| {e['path']} | {e['logical_id']} | {e['entry_kind']} | "
                     f"{e['inclusion']} | {e['length']} | {e['digest']} |")
    lines.append("")
    return _md("\n".join(lines))


def scope_markdown(view: dict) -> bytes:
    scope = view["scope"]
    lines = ["# Scope and restrictions", "",
             f"- Format: {view['format_version']}",
             f"- Case: project {view['case']['project_id']}"
             + (f", batch {view['case']['batch_ids'][0]}"
                if len(view["case"]["batch_ids"]) == 1
                else f", batches {', '.join(view['case']['batch_ids']) or '(none)'}"),
             f"- Cutoff: committed sequence {view['cutoff_seq']} "
             f"(recorded at {view['cutoff_recorded_at']})",
             f"- Profile: {scope['profile']}",
             f"- Completeness claim: {view['completeness']}",
             f"- Claims original completeness: "
             f"{'yes' if view['claims_original_completeness'] else 'no'}",
             "", "## Included", "",
             "Original bytes where the store retained them, the ordered audit journal",
             "with its previous digests, signed manifests and signatures, decisions,",
             "delegation evidence, receipts, disputed entries and this readable record.",
             "", "## Restrictions", ""]
    for line in scope["restrictions"]:
        lines.append(f"- {line}")
    if scope.get("derivative_of"):
        lines += ["", "## Derivative identity", "",
                  f"- Original package: {scope['derivative_of']['package_id']}",
                  f"- Original content digest: {scope['derivative_of']['content_digest']}",
                  f"- Authorisation: {scope.get('authority_ref') or '-'}",
                  f"- Disclosure review: {scope.get('disclosure_review_id') or '-'}"]
    if scope["omissions"]:
        lines += ["", "## Omissions", "",
                  "| Category | Authorised by | Review |", "| --- | --- | --- |"]
        for o in scope["omissions"]:
            lines.append(f"| {o['category']} | {o.get('authority_ref') or '-'} | "
                         f"{o.get('disclosure_review_id') or '-'} |")
    lines += ["", "## Not claimed", "",
              "This package is a bounded technical record. It does not determine",
              "admissibility or weight in any forum and it cannot show that a",
              "physical event occurred or did not occur.", ""]
    return _md("\n".join(lines))


def verify_markdown() -> bytes:
    return _md("""# Offline verification instructions

The verifier is a checksum-pinned release; it needs no vendor account and no
network access.

1. Load `index.json` and validate the format version, duplicate paths,
   required entries and declared limits.
2. Recompute the signed content digest from the entries marked
   `signed_content: true` and compare it with `index.content_digest`.
3. Verify `proof/index-signature.json` against a trust policy handed over
   through an independent administrative channel. A key that appears only
   inside this archive is not trusted. Resolve the policy entry that was
   valid at the stated signing instant (`signed_at`), not simply the newest
   one, and report a key that was not valid then as an explicit unknown.
4. Resolve timestamp trust from the same policy. Missing timestamp trust is
   reported as an explicit unknown, never as verified.
5. Check every supplied file's length and SHA-256 digest before use.
6. Rebuild the event digests and links in `events/events.json`, report gaps
   separately and compare the archive head with a checkpoint witnessed
   outside the archive. Report the newest externally witnessed sequence and
   whether it covers the cutoff: a witnessed prefix does not make the events
   after it witnessed.
7. Report separate verdicts for files, signer identity, time evidence,
   history completeness and freshness.

Expected outcomes: `VERIFIED_WITHIN_SCOPE`, `LIMITED_BY_SCOPE`, `INCOMPLETE`,
`FAILED_INTEGRITY`, `INDETERMINATE_TRUST`, `HISTORICAL_ONLY` or `INVALID`.
An intact but outdated export cannot indicate current authority.
""")


# -------------------------------------------------------------------- build
def _derivative_source(store: Store, project_id, derivative_of_package_id,
                       disclosure_review_id, categories, authority_ref):
    original = store.q1("SELECT * FROM export_packages WHERE id=?",
                        (derivative_of_package_id,))
    if not original:
        raise concealed_not_found()
    if original["profile"] != "FULL":
        raise validation("A derivative must derive from a FULL package.",
                         code="DERIVATIVE_SOURCE_INVALID")
    if original["project_id"] != project_id:
        raise concealed_not_found()
    review = None
    if disclosure_review_id:
        review = store.q1("SELECT * FROM disclosure_reviews WHERE id=?",
                          (disclosure_review_id,))
        if not review or review["package_id"] != derivative_of_package_id:
            raise concealed_not_found()
        if review["status"] != "approved":
            raise validation("The disclosure review has not approved this omission.",
                             code="DISCLOSURE_NOT_APPROVED")
        approved = set(json.loads(review["categories_json"] or "[]"))
        if not set(categories) <= approved:
            raise validation("Requested omission categories are not covered by the "
                             "approved disclosure review.",
                             code="OMISSION_NOT_AUTHORISED")
        authority_ref = authority_ref or review["authority_ref"]
    if not authority_ref:
        raise missing_basis("authority_ref (authorisation for the omission)")
    return original, review, authority_ref


def build_package(store: Store, actor: Actor, *, project_id, batch_id=None,
                  as_of_seq=None, profile="FULL", derivative_of_package_id=None,
                  redaction_categories=None, authority_ref="",
                  disclosure_review_id=None, retain: bool = True) -> dict:
    profile = (profile or "FULL").upper()
    if profile not in PROFILES:
        raise validation("profile must be FULL or REDACTED.", allowed=sorted(PROFILES))
    project = auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "export_build", project_id=project_id)
    if batch_id:
        batch = store.q1("SELECT * FROM batches WHERE id=?", (batch_id,))
        if not batch or batch["project_id"] != project_id:
            raise concealed_not_found()

    categories = sorted({str(c).upper() for c in (redaction_categories or [])})
    if profile == "FULL":
        if categories or derivative_of_package_id or disclosure_review_id:
            raise validation("Derivative parameters only apply to a REDACTED package.",
                             code="SCOPE_MISMATCH")
        original = None
    else:
        if not derivative_of_package_id:
            raise missing_basis("derivative_of_package_id (original package)")
        if not categories:
            categories = ["CONTACT_DETAILS", "HIDDEN_METADATA", "ORIGINAL_BYTES"]
        unknown = set(categories) - REDACTION_CATEGORIES
        if unknown:
            raise validation("Unknown omission categories.",
                             allowed=sorted(REDACTION_CATEGORIES))
        original, _review, authority_ref = _derivative_source(
            store, project_id, derivative_of_package_id, disclosure_review_id,
            categories, authority_ref)

    # Keys are provisioned before the cutoff is read so issuing one cannot
    # move the committed head out from under the requested sequence.
    signer_key = _signer_key(store, actor, actor.acting_org_id, PACKAGE_PURPOSE)
    tsa_key = _signer_key(store, actor, actor.acting_org_id, TIMESTAMP_PURPOSE)

    cutoff_seq, cutoff_time = _cutoff(store, as_of_seq)
    seqmap = _scope_map(store, cutoff_seq)
    restricted = restricted_keys(store, project_id) if profile == "REDACTED" else set()

    case = _collect_case(store, project, project_id, batch_id, seqmap,
                         cutoff_seq, cutoff_time)
    if profile == "REDACTED":
        case = _redact(case, restricted)
    batch_ids = [b["batch"]["id"] for b in case["batches"]]
    proof_records = _collect_proof(store, case, batch_ids, seqmap, cutoff_seq, cutoff_time)
    objects = collect_objects(store, case, redacted=(profile == "REDACTED"))

    events_all = _rows(store, "SELECT * FROM audit_events WHERE seq<=? ORDER BY seq",
                       (cutoff_seq,))
    scoped_ids = {("project", project_id)}
    for b in case["batches"]:
        scoped_ids.add(("batch", b["batch"]["id"]))
        for rev in b["revisions"]:
            scoped_ids.add(("batch_revision", rev["id"]))
        for s in b["samples"]:
            scoped_ids.add(("sample", s["id"]))
        for c in b["consignments"]:
            scoped_ids.add(("consignment", c["id"]))
        for h in b["holds"]:
            scoped_ids.add(("hold", h["id"]))
        for d in b["disputes"]:
            scoped_ids.add(("dispute", d["id"]))
    for manifest in proof_records["manifests"]:
        scoped_ids.add(("submission", manifest["submission_id"]))
    for decision in proof_records["decisions"]:
        scoped_ids.add(("decision", decision["id"]))
    events = [ev for ev in events_all
              if (ev["entity_type"], ev["entity_id"]) in scoped_ids
              or ev["project_id"] == project_id]
    if profile == "REDACTED":
        events = [{**ev, "payload": _redact(json.loads(ev["payload_json"]), restricted)}
                  for ev in events]
    else:
        events = [{**ev, "payload": json.loads(ev["payload_json"])} for ev in events]
    gaps = []
    prev_seq = None
    for ev in events:
        if prev_seq is not None and ev["seq"] != prev_seq + 1:
            gaps.append({"after_seq": prev_seq, "before_seq": ev["seq"],
                         "events_not_in_scope": ev["seq"] - prev_seq - 1})
        prev_seq = ev["seq"]
    journal_head = events_all[-1]
    events_doc = {
        "format": "events_v1",
        "cutoff_seq": cutoff_seq,
        "journal_head_seq": cutoff_seq,
        "journal_head_digest": journal_head["digest"],
        "last_in_scope_seq": events[-1]["seq"] if events else None,
        "last_in_scope_digest": events[-1]["digest"] if events else None,
        "events": [{"seq": ev["seq"], "event_id": ev["event_id"],
                    "action": ev["action"], "entity_type": ev["entity_type"],
                    "entity_id": ev["entity_id"],
                    "actor_person_id": ev["actor_person_id"],
                    "organisation_id": ev["organisation_id"],
                    "project_id": ev["project_id"],
                    "recorded_at": ev["recorded_at"], "payload": ev["payload"],
                    "previous_digest": ev["previous_digest"],
                    "digest": ev["digest"]} for ev in events],
        "gaps": gaps,
        "note": ("Only events in scope for this case are included; gaps are reported "
                 "separately and the journal head commits to the whole journal."),
    }

    people = {p["person_id"]: p["display_name"] for p in case["participants"]}
    delegation = auth.active_grant(store, person_id=actor.person_id,
                                   organisation_id=actor.acting_org_id,
                                   project_id=project_id, action="export_build")
    if not delegation:
        for party in case["parties"]:
            if party["organisation_id"] == actor.acting_org_id and party["delegation_ref"]:
                delegation = {"delegation_ref": party["delegation_ref"]}
                break
    signer_evidence = {
        "key_id": signer_key["id"],
        "key_digest": signer_key["key_digest"],
        "algorithm": "HMAC-SHA256-PILOT",
        "purpose": PACKAGE_PURPOSE,
        "signer_person_id": actor.person_id,
        "signer_org_id": actor.acting_org_id,
        "delegation_ref": (delegation or {}).get("delegation_ref", ""),
        "delegation_grant_id": (delegation or {}).get("id"),
        "statement": ("This archive receipt commits to the package content digest. "
                      "It is not a statement by any decision issuer."),
        "trust_evidence": [{"kind": "organisation_key_registry",
                            "org_id": actor.acting_org_id,
                            "key_digest": signer_key["key_digest"]}],
    }

    files: dict[str, dict] = {}

    def add(path, kind, content: bytes, *, logical_id=None, signed=True,
            inclusion="supplied", category="", digest=None, length=None):
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        files[path] = {"path": path, "entry_kind": kind,
                       "logical_id": logical_id or path, "signed_content": signed,
                       "inclusion": inclusion, "category": category,
                       "length": len(data) if length is None else length,
                       "digest": sha256_hex(data) if digest is None else digest,
                       "content": data}
        return files[path]

    add("case/case.json", "record", _json_bytes(case),
        logical_id=f"case:{project_id}")
    add("proof/signed-manifests.json", "record", _json_bytes(proof_records["manifests"]))
    add("proof/signatures.json", "record", _json_bytes(
        {"signatures": proof_records["signatures"],
         "challenges": proof_records["challenges"]}))
    add("proof/decisions.json", "record", _json_bytes(proof_records["decisions"]))
    add("proof/delegations.json", "record", _json_bytes(proof_records["delegations"]))
    add("proof/receipts.json", "record", _json_bytes(proof_records["receipts"]))
    add("proof/disputes.json", "record", _json_bytes(proof_records["disputes"]))
    # Packaging/trust material, like the detached signature: it names the key
    # that signs the content, so it cannot sit inside the signed content
    # (PR-38/A19: re-exporting after a rotation must not change the signed
    # content digest).
    add("proof/signer-evidence.json", "trust", _json_bytes(signer_evidence),
        signed=False)
    add("events/events.json", "record", _json_bytes(events_doc))
    add("readable/chronology.md", "readable",
        chronology_markdown(events, people, restricted))
    add("readable/decisions.md", "readable", decisions_markdown(proof_records["decisions"]))
    add("readable/disputes.md", "readable", disputes_markdown(proof_records["disputes"]))
    add("readable/verify.md", "readable", verify_markdown())
    # PR-38: the section-63 *support* inventory travels with the package.  It is
    # built at the committed cutoff, so it is identical whenever the same
    # sequence is exported — including after a signing-key rotation, which is
    # exactly what A19 re-exports to show.
    from . import native_evidence as _native
    revision_ids = [rev["id"] for b in case["batches"] for rev in b["revisions"]]
    inventories = [_native.section63_inventory(
        store, actor, batch_revision_id=rev_id,
        as_of={"cutoff_seq": cutoff_seq, "cutoff_time": cutoff_time})
        for rev_id in revision_ids]
    add("proof/section63-support-inventory.json", "record",
        _json_bytes(inventories))
    add("readable/section63-support.md", "readable",
        b"\n\n".join(_native.section63_markdown(inv) for inv in inventories)
        or _native.section63_markdown({"format_version": _native.INVENTORY_FORMAT,
                                       "certification": {
                                           "statement": _native.CERTIFICATION_REFUSED},
                                       "components": _native.INVENTORY_COMPONENTS,
                                       "signed_artefacts": [], "refused_attempts": [],
                                       "unknown_source_device_facts": [],
                                       "signing_keys": {"keys": []},
                                       "inventory_digest": "",
                                       "batch_revision_id": None, "as_of": cutoff_time}))
    for obj in objects:
        add(obj["path"], "object", obj["content"],
            logical_id=obj["logical_id"], inclusion=obj["inclusion"],
            category=obj["category"], digest=obj["digest"], length=obj["length"])

    omissions = ([{"category": c, "authority_ref": authority_ref,
                   "disclosure_review_id": disclosure_review_id}
                  for c in categories] if profile == "REDACTED" else [])
    supplied = all(e["inclusion"] == "supplied"
                   for e in files.values() if e["entry_kind"] == "object")
    if profile == "REDACTED":
        completeness = "DECLARED_OMISSIONS"
    elif supplied:
        completeness = "ORIGINAL_COMPLETE"
    else:
        completeness = "ORIGINAL_INCOMPLETE"
    restrictions = [
        "Supplied bytes and record projections are limited to the case parties and "
        "the committed cutoff below.",
        "An intact but outdated package cannot show current authority; freshness is "
        "reported separately by the verifier.",
        "Verification is a bounded technical claim; admissibility and weight are for "
        "the applicable forum.",
    ]
    if profile == "REDACTED":
        restrictions.append(
            "This is a signed derivative, not the original: restricted contact details "
            "and hidden metadata are omitted and original bytes are withheld because "
            "document metadata cannot be inspected here.")
        restrictions.append("It cannot claim original completeness.")
    scope_view = {
        "format_version": FORMAT_VERSION,
        "case": {"project_id": project_id, "batch_ids": batch_ids},
        "cutoff_seq": cutoff_seq,
        "cutoff_recorded_at": cutoff_time,
        "completeness": completeness,
        "claims_original_completeness": profile != "REDACTED",
        "scope": {
            "profile": profile,
            "authority_ref": authority_ref,
            "disclosure_review_id": disclosure_review_id,
            "omissions": omissions,
            "derivative_of": ({"package_id": derivative_of_package_id,
                               "content_digest": original["content_digest"]}
                              if original else None),
            "restrictions": restrictions,
        },
    }
    add("readable/scope.md", "readable", scope_markdown(scope_view))
    # The readable inventory lists the *signed* entries only.  Packaging-time
    # material (the detached signature, the archive timestamp, the signer
    # evidence) is indexed in index.json: including its digests here would put
    # packaging dates and key generations inside `content_digest` and break the
    # determinism contract (PR-24/ADR 29) the moment a key is rotated.
    _listed = sorted((e for e in files.values() if e["signed_content"]),
                     key=lambda e: e["path"])
    add("readable/inventory.md", "readable", inventory_markdown(_listed))

    signed_entries = sorted((e for e in files.values() if e["signed_content"]),
                            key=lambda e: e["path"])
    content_core = {
        "format_version": FORMAT_VERSION,
        "case": scope_view["case"],
        "cutoff_seq": cutoff_seq,
        "scope": scope_view["scope"],
        "completeness": completeness,
        "claims_original_completeness": scope_view["claims_original_completeness"],
        "entries": [{"path": e["path"], "logical_id": e["logical_id"],
                     "entry_kind": e["entry_kind"], "length": e["length"],
                     "digest": e["digest"], "inclusion": e["inclusion"],
                     "category": e["category"]} for e in signed_entries],
    }
    content_digest = sha256_hex(canonical_json(content_core))
    signature_value = _sign(signer_key["secret"], signature_input(content_digest))

    package_id = new_id("PKG")
    created_at = now_iso()
    token = _sign(tsa_key["secret"], timestamp_input(content_digest, created_at))
    signature_doc = {
        "algorithm": "HMAC-SHA256-PILOT",
        "key_id": signer_key["id"], "key_digest": signer_key["key_digest"],
        "purpose": PACKAGE_PURPOSE, "content_digest": content_digest,
        "value": signature_value, "signer_person_id": actor.person_id,
        "signer_org_id": actor.acting_org_id, "signed_at": created_at,
        "format_version": FORMAT_VERSION,
    }
    timestamp_doc = {
        "tsa_key_id": tsa_key["id"], "tsa_key_digest": tsa_key["key_digest"],
        "algorithm": "HMAC-SHA256-PILOT", "token_digest": token,
        "timestamped_at": created_at, "content_digest": content_digest,
        "chain": [{"kind": "tsa_root", "key_id": tsa_key["id"],
                   "key_digest": tsa_key["key_digest"], "org_id": tsa_key["org_id"]}],
        "note": ("A timestamp supports a claim about when these bytes existed. "
                 "It cannot show when a physical event occurred."),
    }
    add("proof/index-signature.json", "trust", _json_bytes(signature_doc), signed=False)
    add("proof/timestamps.json", "trust", _json_bytes(timestamp_doc), signed=False)

    index = {
        "format_version": FORMAT_VERSION,
        "case": scope_view["case"],
        "cutoff_seq": cutoff_seq,
        "cutoff_recorded_at": cutoff_time,
        "scope": scope_view["scope"],
        "completeness": completeness,
        "claims_original_completeness": scope_view["claims_original_completeness"],
        "content_digest": content_digest,
        "entries": [{"path": e["path"], "logical_id": e["logical_id"],
                     "entry_kind": e["entry_kind"], "length": e["length"],
                     "digest": e["digest"], "inclusion": e["inclusion"],
                     "category": e["category"], "signed_content": e["signed_content"]}
                    for e in sorted(files.values(), key=lambda e: e["path"])],
        "packaging": {
            "package_id": package_id, "created_at": created_at,
            "created_by_person": actor.person_id,
            "created_by_org": actor.acting_org_id,
            "signature_path": "proof/index-signature.json",
            "timestamps_path": "proof/timestamps.json",
        },
    }
    index_bytes = _json_bytes(index)
    files["index.json"] = {"path": "index.json", "entry_kind": "inventory",
                           "logical_id": "index", "signed_content": False,
                           "inclusion": "supplied", "category": "",
                           "length": len(index_bytes),
                           "digest": sha256_hex(index_bytes), "content": index_bytes}

    if retain:
        with store.tx() as conn:
            conn.execute(
                "INSERT INTO export_packages(id,project_id,batch_id,as_of_seq,"
                "cutoff_recorded_at,profile,completeness,claims_original_completeness,"
                "content_digest,signature_value,signer_key_id,signer_person_id,"
                "signer_org_id,derivative_of_package_id,derivative_of_content_digest,"
                "redaction_categories_json,omissions_json,authority_ref,"
                "disclosure_review_id,created_by_person,created_by_org,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (package_id, project_id, batch_id, cutoff_seq, cutoff_time, profile,
                 completeness, 1 if profile != "REDACTED" else 0, content_digest,
                 signature_value, signer_key["id"], actor.person_id,
                 actor.acting_org_id, derivative_of_package_id,
                 original["content_digest"] if original else "",
                 json.dumps(categories), json.dumps(omissions), authority_ref,
                 disclosure_review_id, actor.person_id, actor.acting_org_id, created_at))
            for entry in files.values():
                conn.execute(
                    "INSERT INTO export_package_files(package_id,path,logical_id,"
                    "entry_kind,signed_content,inclusion,length,digest,content) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (package_id, entry["path"], entry["logical_id"],
                     entry["entry_kind"], 1 if entry["signed_content"] else 0,
                     entry["inclusion"], entry["length"], entry["digest"],
                     entry["content"]))
            conn.execute(
                "INSERT INTO archive_timestamps(id,package_id,content_digest,tsa_key_id,"
                "token_digest,timestamped_at,chain_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (new_id("TSA"), package_id, content_digest, tsa_key["id"], token,
                 created_at, json.dumps(timestamp_doc["chain"]), created_at))
            if disclosure_review_id:
                conn.execute("UPDATE disclosure_reviews SET derivative_package_id=? "
                             "WHERE id=?", (package_id, disclosure_review_id))
            store.append_event(
                conn, organisation_id=actor.acting_org_id, project_id=project_id,
                actor_person_id=actor.person_id,
                action="EXPORT_PACKAGE_BUILT", entity_type="export_package",
                entity_id=package_id,
                payload={"profile": profile, "as_of_seq": cutoff_seq,
                         "content_digest": content_digest,
                         "completeness": completeness,
                         "derivative_of": derivative_of_package_id,
                         "omissions": categories})
    return {
        "package_id": package_id, "project_id": project_id, "batch_id": batch_id,
        "as_of_seq": cutoff_seq, "cutoff_recorded_at": cutoff_time,
        "profile": profile, "completeness": completeness,
        "claims_original_completeness": profile != "REDACTED",
        "content_digest": content_digest,
        "signature": signature_doc, "timestamp": timestamp_doc,
        "index": json.loads(index_bytes.decode("utf-8")),
        "files": {path: entry["content"] for path, entry in files.items()
                  if entry["inclusion"] == "supplied"},
        "entries": index["entries"], "omissions": omissions, "created_at": created_at,
    }


# ------------------------------------------------------------------ retrieval
def get_package(store: Store, actor: Actor, package_id) -> dict:
    row = store.q1("SELECT * FROM export_packages WHERE id=?", (package_id,))
    if not row:
        raise concealed_not_found()
    auth.accessible_project_or_404(store, actor, row["project_id"])
    out = dict(row)
    out["redaction_categories"] = json.loads(out.pop("redaction_categories_json") or "[]")
    out["omissions"] = json.loads(out.pop("omissions_json") or "[]")
    out["claims_original_completeness"] = bool(out["claims_original_completeness"])
    out["files"] = load_files(store, package_id)
    out["index"] = (json.loads(out["files"]["index.json"].decode("utf-8"))
                    if "index.json" in out["files"] else None)
    out["entries"] = out["index"]["entries"] if out["index"] else []
    return out


def load_files(store: Store, package_id) -> dict:
    rows = store.q("SELECT path, content FROM export_package_files WHERE package_id=?"
                   " AND inclusion='supplied' ORDER BY path", (package_id,))
    return {r["path"]: bytes(r["content"]) for r in rows}


def list_packages(store: Store, actor: Actor, project_id) -> list:
    auth.accessible_project_or_404(store, actor, project_id)
    rows = store.q("SELECT id, profile, completeness, content_digest, as_of_seq, "
                   "derivative_of_package_id, created_at FROM export_packages "
                   "WHERE project_id=? ORDER BY created_at, id", (project_id,))
    return [dict(r) for r in rows]


def bundle_b64(files: dict) -> dict:
    return {path: base64.b64encode(data).decode("ascii")
            for path, data in sorted(files.items())}


def record_verification(store: Store, actor: Actor, package_id, result: dict) -> dict:
    """Persist one verification run (PRD 16 distinct outcomes, PR-25)."""
    import json as _json

    row_id = new_id("VRF")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO export_verifications(id,package_id,outcome,files_verdict,"
            "signer_verdict,time_verdict,history_verdict,freshness_verdict,"
            "scope_verdict,witnessed_seq,detail_json,verifier_version,"
            "verified_by_person,verified_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row_id, package_id, result["outcome"],
             result["verdicts"]["files"], result["verdicts"]["signer_identity"],
             result["verdicts"]["time_evidence"],
             result["verdicts"]["history_completeness"],
             result["verdicts"]["freshness"], result["verdicts"]["scope"],
             result.get("witnessed_seq"), _json.dumps(result, sort_keys=True),
             result["verifier_version"], actor.person_id, actor.acting_org_id,
             now_iso()))
        package = store.q1("SELECT project_id FROM export_packages WHERE id=?",
                           (package_id,))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=package["project_id"] if package else None,
                           actor_person_id=actor.person_id,
                           action="EXPORT_PACKAGE_VERIFIED",
                           entity_type="export_package", entity_id=package_id,
                           payload={"outcome": result["outcome"],
                                    "verifier_version": result["verifier_version"]})
    return dict(store.q1("SELECT * FROM export_verifications WHERE id=?", (row_id,)))
