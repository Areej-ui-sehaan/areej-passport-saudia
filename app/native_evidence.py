"""PR-38 Native signed evidence, provider proof and party attestations.

Four artefact kinds stay distinct because their trust paths differ: a native
signed document (its own container), a provider proof (transaction receipt),
a regulator-issued document, and a party attestation.  The recorder is always
stored separately from the issuer — for external kinds the recorder cannot
become the issuer, and a party can only attest for itself.  Verification is
an independent act.  The section-63 support inventory lists everything
without claiming certification, and re-running it (e.g. after key rotation)
returns identical artefact ids/digests: it mints no replacement proofs.
See docs/what-and-why/07-native-signed-evidence.md.
"""
from __future__ import annotations

from . import auth, cases, evidence as evidence_mod
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_iso

KINDS = {"NATIVE_SIGNED_DOCUMENT", "PROVIDER_PROOF",
         "REGULATOR_ISSUED_DOCUMENT", "PARTY_ATTESTATION"}
EXTERNAL_KINDS = {"NATIVE_SIGNED_DOCUMENT", "REGULATOR_ISSUED_DOCUMENT"}
DISCLAIMER = ("Support inventory only. This listing does not certify any "
              "artefact under section 63 of the Bharatiya Sakshya Adhiniyam "
              "or any other law; verification status is shown per item.")


def _public_row(row) -> dict:
    out = dict(row)
    out["original_bytes_retained"] = out.pop("content_blob", None) is not None
    return out


def _artefact_or_404(store: Store, artefact_id) -> dict:
    row = store.q1("SELECT * FROM signed_artefacts WHERE id=?", (artefact_id,))
    if not row:
        raise concealed_not_found()
    return _public_row(row)


def _project_for_revision(store: Store, revision_id):
    if not revision_id:
        return None
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    return rev["batch_id"]


def register_signed_artefact(store: Store, actor: Actor, *, artefact_kind,
                             issuer_org_id, issuer_ref="", raw_digest=None,
                             raw_content=None, media_type="", provider_ref="",
                             certificate_chain_digest="", device_facts="unknown",
                             evidence_file_id=None, signature_id=None,
                             batch_revision_id=None, note="") -> dict:
    kind = (artefact_kind or "").upper()
    if kind not in KINDS:
        raise validation("artefact_kind is not recognised.",
                         allowed=sorted(KINDS))
    if not issuer_org_id or not str(issuer_org_id).strip():
        raise missing_basis("issuer_org_id")
    issuer_org_id = str(issuer_org_id).strip()
    project_id = None
    if batch_revision_id:
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (batch_revision_id,))
        if not rev:
            raise concealed_not_found()
        batch = cases.require_batch_access(store, actor, rev["batch_id"])
        project_id = batch["project_id"]
    auth.check_action(store, actor, "native_evidence_record",
                      project_id=project_id)
    if kind in EXTERNAL_KINDS and issuer_org_id == actor.acting_org_id:
        raise ApiError(422, "RECORDER_CANNOT_BE_ISSUER",
                       "The recorder cannot become the issuer of this external "
                       "artefact; record the actual issuing authority.",
                       next_actions=["NAME_EXTERNAL_ISSUER"])
    if kind == "PARTY_ATTESTATION" and issuer_org_id != actor.acting_org_id:
        raise ApiError(422, "ATTESTATION_FOR_OTHER_PARTY",
                       "A party attestation can only be issued for the acting "
                       "organisation itself.",
                       next_actions=["USE_OWN_ORGANISATION_AS_ISSUER"])
    if kind == "PROVIDER_PROOF" and issuer_org_id == actor.acting_org_id \
            and not provider_ref:
        raise validation("A provider proof needs a provider reference distinct "
                         "from the platform itself.", field="provider_ref")
    digest = None
    file_length = 0
    if raw_content is not None:
        digest, file_length = evidence_mod.describe_bytes(raw_content)
    if raw_digest:
        digest = str(raw_digest).strip().lower()
    if not digest:
        raise missing_basis("raw_content or raw_digest")
    art_id = new_id("ART")
    content_blob = None
    if raw_content is not None:
        content_blob = (bytes(raw_content) if isinstance(raw_content, (bytes, bytearray))
                        else str(raw_content).encode("utf-8"))
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO signed_artefacts(id,artefact_kind,issuer_org_id,"
            "issuer_ref,recorder_person_id,recorder_org_id,evidence_file_id,"
            "signature_id,raw_digest,media_type,file_length,provider_ref,"
            "certificate_chain_digest,validation_status,device_facts,"
            "batch_revision_id,note,created_at,content_blob) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?, 'pending', ?,?,?,?,?)",
            (art_id, kind, issuer_org_id, issuer_ref or "", actor.person_id,
             actor.acting_org_id, evidence_file_id or None, signature_id or None,
             digest, media_type or "", file_length, provider_ref or "",
             certificate_chain_digest or "", device_facts or "unknown",
             batch_revision_id or None, note or "", now_iso(), content_blob))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="SIGNED_ARTEFACT_RECORDED", entity_type="signed_artefact",
                           entity_id=art_id,
                           payload={"artefact_kind": kind,
                                    "issuer_org_id": issuer_org_id,
                                    "recorder_person_id": actor.person_id,
                                    "recorder_can_be_issuer": False})
    return get_signed_artefact(store, actor, art_id)


def get_signed_artefact(store: Store, actor: Actor, artefact_id) -> dict:
    art = _artefact_or_404(store, artefact_id)
    if art.get("batch_revision_id"):
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (art["batch_revision_id"],))
        if rev:
            cases.require_batch_access(store, actor, rev["batch_id"])
    return art


def verify_signed_artefact(store: Store, actor: Actor, artefact_id) -> dict:
    art = _artefact_or_404(store, artefact_id)
    project_id = None
    if art.get("batch_revision_id"):
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (art["batch_revision_id"],))
        project_id = cases.require_batch_access(store, actor, rev["batch_id"])["project_id"]
    auth.check_action(store, actor, "native_evidence_verify", project_id=project_id)
    if actor.person_id == art["recorder_person_id"]:
        raise ApiError(403, "VERIFIER_MUST_DIFFER",
                       "The recorder cannot verify their own recorded artefact; "
                       "an independent authorised person must verify it.",
                       next_actions=["ASK_INDEPENDENT_VERIFIER"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE signed_artefacts SET validation_status='verified', "
            "validated_by_person=?, validated_at=? WHERE id=?",
            (actor.person_id, now_iso(), artefact_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="SIGNED_ARTEFACT_VERIFIED", entity_type="signed_artefact",
                           entity_id=artefact_id,
                           payload={"artefact_kind": art["artefact_kind"]})
    return get_signed_artefact(store, actor, artefact_id)


def section63_inventory(store: Store, actor: Actor, *,
                        batch_revision_id=None) -> dict:
    """Read-only support inventory (PR-38).  Deterministic in artefact ids and
    digests: re-export, including after provider key rotation, returns the same
    inventory and never replaces an earlier proof."""
    artefacts = []
    if batch_revision_id:
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (batch_revision_id,))
        if not rev:
            raise concealed_not_found()
        cases.require_batch_access(store, actor, rev["batch_id"])
        rows = store.q("SELECT * FROM signed_artefacts WHERE "
                       "batch_revision_id=? ORDER BY created_at, id",
                       (batch_revision_id,))
        sigs = store.q("SELECT * FROM signatures WHERE revision_id=? "
                       "ORDER BY created_at, id", (batch_revision_id,))
        decs = store.q("SELECT id,intent,issuer_org_id,recorder_person_id,"
                       "external_ref,verification_status,reliance_status "
                       "FROM decisions WHERE revision_id=? ORDER BY created_at, id",
                       (batch_revision_id,))
        ev_ids = [r["id"] for r in store.q(
            "SELECT id FROM evidence_files WHERE batch_revision_id=?",
            (batch_revision_id,))]
    else:
        rows = store.q("SELECT * FROM signed_artefacts ORDER BY created_at, id")
        sigs = list(store.q("SELECT * FROM signatures ORDER BY created_at, id"))
        keep = []
        for s in sigs:
            rev = store.q1("SELECT batch_id FROM batch_revisions WHERE id=?",
                           (s["revision_id"],))
            if rev:
                try:
                    cases.require_batch_access(store, actor, rev["batch_id"])
                    keep.append(s)
                except Exception:
                    continue
        sigs = keep
        decs = store.q("SELECT id,intent,issuer_org_id,recorder_person_id,"
                       "external_ref,verification_status,reliance_status,revision_id "
                       "FROM decisions ORDER BY created_at, id")
        decs = [d for d in decs if _visible_decision(store, actor, d)]
        ev_ids = [r["id"] for r in store.q("SELECT id FROM evidence_files")]
        rows = [r for r in rows if _visible_artefact(store, actor, r)]
    for r in rows:
        d = _public_row(r)
        d["recorder_is_issuer"] = (d["recorder_org_id"] == d["issuer_org_id"]
                                   and d["artefact_kind"] in EXTERNAL_KINDS)
        artefacts.append(d)
    return {"batch_revision_id": batch_revision_id,
            "disclaimer": DISCLAIMER,
            "signed_artefacts": artefacts,
            "native_signed_documents": [a for a in artefacts
                                        if a["artefact_kind"] == "NATIVE_SIGNED_DOCUMENT"],
            "provider_proofs": [a for a in artefacts
                                if a["artefact_kind"] == "PROVIDER_PROOF"],
            "regulator_issued_documents": [a for a in artefacts
                                           if a["artefact_kind"] == "REGULATOR_ISSUED_DOCUMENT"],
            "party_attestations": [a for a in artefacts
                                   if a["artefact_kind"] == "PARTY_ATTESTATION"],
            "signatures_and_refusals": [dict(s) for s in sigs],
            "external_decisions": [dict(d) for d in decs],
            "evidence_file_ids": ev_ids,
            "missing_device_facts": [a["id"] for a in artefacts
                                     if a["device_facts"] == "unknown"],
            "generated_at": now_iso()}


def _visible_artefact(store, actor, row) -> bool:
    if not row.get("batch_revision_id"):
        return True
    rev = store.q1("SELECT batch_id FROM batch_revisions WHERE id=?",
                   (row["batch_revision_id"],))
    if not rev:
        return False
    try:
        cases.require_batch_access(store, actor, rev["batch_id"])
        return True
    except Exception:
        return False


def _visible_decision(store, actor, row) -> bool:
    rev = store.q1("SELECT batch_id FROM batch_revisions WHERE id=?",
                   (row["revision_id"],))
    if not rev:
        return False
    try:
        cases.require_batch_access(store, actor, rev["batch_id"])
        return True
    except Exception:
        return False
