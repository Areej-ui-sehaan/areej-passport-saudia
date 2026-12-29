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

import json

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
INVENTORY_FORMAT = "bp-section63-support/1.0"

#: Facts about the device that produced a source document.  Each is stored with
#: its own state, because "unknown" and "not supplied" and "declared without a
#: source" are three different things and A19 requires them to stay distinct.
DEVICE_FACT_FIELDS = ("capture_device", "app_version", "os_version",
                      "clock_source", "time_offset")
#: Where a device fact would have come from.  A value with no declared source is
#: not a fact, so it stays unknown with a reason.
DEVICE_FACT_SOURCES = {"issuer_declaration", "provider_evidence",
                       "document_metadata", "recorder_statement"}
DEVICE_FACT_STATES = {"known", "unknown"}

#: How an external document reached the platform.  The channel is a fact the
#: recorder does know; the issuer's own system is not.
ORDER_CHANNELS = {"portal_download", "email_attachment", "hand_delivery",
                  "provider_api", "postal_copy"}
#: What the issuer identity rests on: the document's own metadata, the provider,
#: or the recorder's statement about a document they hold.
ISSUER_IDENTITY_SOURCES = {"document_metadata", "provider_evidence",
                           "recorder_statement"}

#: The four components the PRD asks the inventory to separate, with the
#: limitation the PRD attaches to each.  The wording is the point: it says what
#: the preserved fact cannot show.
INVENTORY_COMPONENTS = {
    "origin": {
        "asks": "Identifiers, system or device facts actually known, custodian and ordinary workflow.",
        "limitation": ("A screenshot does not establish the originating system's "
                       "operation."),
    },
    "production": {
        "asks": ("Operator, software version, cutoff, selection criteria, relevant "
                 "device identifiers and reproduction procedure."),
        "limitation": ("A contractor cannot attest to a laboratory's internal system."),
    },
    "integrity": {
        "asks": ("Hash profile, values, report, originals, proof and transformation "
                 "history."),
        "limitation": "Each derivative has an independent digest.",
    },
    "certificate_support": {
        "asks": ("Separate party and expert information, references to facts, names "
                 "of responsible signers and execution status."),
        "limitation": ("Never prefill a declaration of truth, assume expert findings "
                       "or invent a signature."),
    },
}
CERTIFICATION_REFUSED = (
    "This inventory assembles the facts a responsible person or expert may rely "
    "on; the platform does not certify a computer output, does not determine "
    "admissibility and does not sign, execute or complete a statutory "
    "certificate on anyone's behalf.")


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


def _normalise_device_facts(value, *, source: str = "") -> dict:
    """Turn a caller's device facts into per-field states.  Never infers.

    * absent → every field ``unknown`` with reason ``NOT_SUPPLIED``;
    * a field given a value but no declared source → ``unknown`` with reason
      ``NO_DECLARED_SOURCE`` (an unsourced value is not a fact);
    * an unrecognised field name is refused rather than stored;
    * a legacy free-text value is kept as a statement, and the structured facts
      stay unknown (``UNSTRUCTURED_DECLARATION``) — a sentence cannot be checked
      field by field.
    """
    if value is None or value == "" or value == "unknown":
        return {"source": "not_supplied", "coarse": "unknown",
                "facts": {f: {"state": "unknown", "reason": "NOT_SUPPLIED"}
                          for f in DEVICE_FACT_FIELDS},
                "unknown": list(DEVICE_FACT_FIELDS),
                "declaration": ""}
    if isinstance(value, str):
        return {"source": source or "recorder_statement", "coarse": value,
                "facts": {f: {"state": "unknown",
                              "reason": "UNSTRUCTURED_DECLARATION"}
                          for f in DEVICE_FACT_FIELDS},
                "unknown": list(DEVICE_FACT_FIELDS), "declaration": value}
    if not isinstance(value, dict):
        raise validation("device_facts must be an object of per-field facts.",
                         allowed=list(DEVICE_FACT_FIELDS))
    unknown_fields = sorted(set(value) - set(DEVICE_FACT_FIELDS))
    if unknown_fields:
        raise validation("device_facts names fields this platform does not "
                         "record.", code="UNKNOWN_DEVICE_FACT",
                         field=unknown_fields[0], allowed=list(DEVICE_FACT_FIELDS))
    facts, unknown = {}, []
    for field in DEVICE_FACT_FIELDS:
        entry = value.get(field)
        if entry in (None, "", {}):
            facts[field] = {"state": "unknown", "reason": "NOT_SUPPLIED"}
            unknown.append(field)
            continue
        if isinstance(entry, dict):
            raw, declared = entry.get("value"), (entry.get("source") or source)
        else:
            raw, declared = entry, source
        if raw in (None, "", "unknown"):
            facts[field] = {"state": "unknown", "reason": "NOT_SUPPLIED"}
            unknown.append(field)
            continue
        if declared not in DEVICE_FACT_SOURCES:
            facts[field] = {"state": "unknown", "reason": "NO_DECLARED_SOURCE"}
            unknown.append(field)
            continue
        facts[field] = {"state": "known", "value": str(raw), "source": declared}
    known = len(DEVICE_FACT_FIELDS) - len(unknown)
    return {"source": source or "mixed", "facts": facts, "unknown": unknown,
            "coarse": ("known" if not unknown else
                       "unknown" if not known else "partial"),
            "declaration": ""}


def _recorder_role(actor: Actor) -> str:
    roles = set(actor.roles or set())
    if roles & {"contractor_preparer", "contractor_signatory"}:
        return "CONTRACTOR"
    if roles & {"utility_reviewer", "utility_decision_officer", "records_officer"}:
        return "UTILITY"
    if "laboratory_contributor" in roles:
        return "LABORATORY"
    return "UNKNOWN"


def _record_refusal(store: Store, actor: Actor, *, artefact_kind, attempted_issuer,
                    reason_code, detail, batch_revision_id=None, note="") -> None:
    """Keep the attempt, then refuse it.  A rule that only raises leaves no
    trace that anybody tried (PR-38/A19)."""
    refusal_id = new_id("REF")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO artefact_refusals(id,artefact_kind,attempted_issuer_org_id,"
            "recorder_person_id,recorder_org_id,reason_code,detail,"
            "batch_revision_id,note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (refusal_id, (artefact_kind or "").upper(), str(attempted_issuer or ""),
             actor.person_id, actor.acting_org_id, reason_code, detail,
             batch_revision_id or None, note or "", now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="SIGNED_ARTEFACT_REFUSED",
                           entity_type="signed_artefact", entity_id=refusal_id,
                           payload={"artefact_kind": (artefact_kind or "").upper(),
                                    "attempted_issuer_org_id": str(attempted_issuer or ""),
                                    "recorder_person_id": actor.person_id,
                                    "reason_code": reason_code})


def register_signed_artefact(store: Store, actor: Actor, *, artefact_kind,
                             issuer_org_id, issuer_ref="", raw_digest=None,
                             raw_content=None, media_type="", provider_ref="",
                             certificate_chain_digest="", device_facts=None,
                             device_facts_source="", evidence_file_id=None,
                             signature_id=None, batch_revision_id=None,
                             note="", issuer_identity_source="",
                             received_via="", received_at=None, order_ref="",
                             order_issued_at=None) -> dict:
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
        _record_refusal(store, actor, artefact_kind=kind, attempted_issuer=issuer_org_id,
                        reason_code="RECORDER_CANNOT_BE_ISSUER",
                        detail=("The acting organisation is the recorder and was "
                                "named as the issuer of an external artefact."),
                        batch_revision_id=batch_revision_id, note=note)
        raise ApiError(422, "RECORDER_CANNOT_BE_ISSUER",
                       "The recorder cannot become the issuer of this external "
                       "artefact; record the actual issuing authority.",
                       next_actions=["NAME_EXTERNAL_ISSUER"])
    if kind == "PARTY_ATTESTATION" and issuer_org_id != actor.acting_org_id:
        _record_refusal(store, actor, artefact_kind=kind, attempted_issuer=issuer_org_id,
                        reason_code="ATTESTATION_FOR_OTHER_PARTY",
                        detail="A party attestation named an organisation other "
                               "than the acting organisation.",
                        batch_revision_id=batch_revision_id, note=note)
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
    facts = _normalise_device_facts(device_facts, source=device_facts_source)
    if kind in EXTERNAL_KINDS and not issuer_identity_source:
        # Conservative default: the recorder typed the issuer name unless the
        # caller says the document's own metadata or a provider supplied it.
        issuer_identity_source = ("document_metadata" if raw_content is not None
                                  else "recorder_statement")
    if issuer_identity_source and issuer_identity_source not in ISSUER_IDENTITY_SOURCES:
        raise validation("issuer_identity_source is not recognised.",
                         code="UNKNOWN_IDENTITY_SOURCE",
                         allowed=sorted(ISSUER_IDENTITY_SOURCES))
    if received_via and received_via not in ORDER_CHANNELS:
        raise validation("received_via is not a recognised channel.",
                         code="UNKNOWN_CHANNEL", allowed=sorted(ORDER_CHANNELS))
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
            "batch_revision_id,note,created_at,content_blob,device_facts_json,"
            "device_facts_source,issuer_identity_source,received_via,received_at,"
            "recorder_role,order_ref,order_issued_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?, 'pending', ?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (art_id, kind, issuer_org_id, issuer_ref or "", actor.person_id,
             actor.acting_org_id, evidence_file_id or None, signature_id or None,
             digest, media_type or "", file_length, provider_ref or "",
             certificate_chain_digest or "", facts["coarse"],
             batch_revision_id or None, note or "", now_iso(), content_blob,
             json.dumps(facts, sort_keys=True), facts["source"],
             issuer_identity_source or "", received_via or "",
             received_at or now_iso(), _recorder_role(actor), order_ref or "",
             order_issued_at or None))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="SIGNED_ARTEFACT_RECORDED", entity_type="signed_artefact",
                           entity_id=art_id,
                           payload={"artefact_kind": kind,
                                    "issuer_org_id": issuer_org_id,
                                    "recorder_person_id": actor.person_id,
                                    "recorder_can_be_issuer": False,
                                    "issuer_identity_source": issuer_identity_source or "",
                                    "device_facts_state": facts["coarse"],
                                    "unknown_device_facts": facts["unknown"]})
    return get_signed_artefact(store, actor, art_id)


def import_external_order(store: Store, actor: Actor, *, issuer_org_id,
                          order_ref, received_via, raw_content=None,
                          raw_digest=None, issuer_ref="", order_issued_at=None,
                          media_type="application/pdf", device_facts=None,
                          device_facts_source="", issuer_identity_source="",
                          batch_revision_id=None, note="") -> dict:
    """Import a regulator's order with a contractor account (PR-38/A19).

    The contractor is the **recorder** and can never be the issuer: naming its
    own organisation as the issuing authority is refused *and recorded*
    (``artefact_refusals``), so the attempt is visible in the inventory instead
    of vanishing into a failed request.  What the recorder does know — the
    reference, when it was received and through which channel — is kept; the
    source device's facts are kept only if somebody declared them.
    """
    if not (order_ref or "").strip():
        raise missing_basis("order_ref (the authority's own reference)")
    if received_via not in ORDER_CHANNELS:
        raise validation("received_via is required for an imported external order.",
                         code="UNKNOWN_CHANNEL", field="received_via",
                         allowed=sorted(ORDER_CHANNELS))
    issuer = str(issuer_org_id or "").strip()
    if not issuer:
        raise missing_basis("issuer_org_id (the authority that issued the order)")
    if not store.q1("SELECT id FROM organisations WHERE id=?", (issuer,)):
        raise validation("The named issuing authority is not a known organisation.",
                         code="UNKNOWN_ISSUER", field="issuer_org_id")
    return register_signed_artefact(
        store, actor, artefact_kind="REGULATOR_ISSUED_DOCUMENT",
        issuer_org_id=issuer, issuer_ref=issuer_ref or order_ref,
        raw_content=raw_content, raw_digest=raw_digest,
        media_type=media_type or "application/pdf",
        device_facts=device_facts, device_facts_source=device_facts_source,
        issuer_identity_source=issuer_identity_source,
        received_via=received_via, received_at=now_iso(),
        order_ref=order_ref.strip(), order_issued_at=order_issued_at,
        batch_revision_id=batch_revision_id, note=note)


def _device_facts_of(art: dict) -> dict:
    raw = art.get("device_facts_json")
    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except ValueError:
            pass
    return {"facts": {f: {"state": "unknown", "reason": "NOT_SUPPLIED"}
                      for f in DEVICE_FACT_FIELDS},
            "unknown": list(DEVICE_FACT_FIELDS), "coarse": "unknown",
            "source": "not_supplied", "declaration": ""}


def _verification_view(art: dict) -> dict:
    """What was verified, what remains unknown, and why the two differ."""
    facts = _device_facts_of(art)
    unknown = [f for f in DEVICE_FACT_FIELDS
               if (facts.get("facts", {}).get(f, {}).get("state") != "known")]
    recorder_is_issuer = bool(art.get("issuer_org_id")
                              and art.get("recorder_org_id")
                              and art["issuer_org_id"] == art["recorder_org_id"]
                              and art.get("artefact_kind") in EXTERNAL_KINDS)
    return {
        "status": art.get("validation_status"),
        "verified_by": art.get("validated_by_person"),
        "verified_at": art.get("validated_at"),
        "recorder_is_issuer": recorder_is_issuer,
        "issuer_identity_source": art.get("issuer_identity_source") or "",
        "device_facts": facts.get("facts", {}),
        "device_facts_state": facts.get("coarse") or "unknown",
        "source_device_unknown": bool(unknown),
        "unknown_device_facts": unknown,
        "statement": ("Verification records that an independent authorised person "
                      "checked the supplied bytes and their identifiers. It does "
                      "not establish the issuing authority's own system, and an "
                      "unknown device fact stays unknown."),
    }


def get_signed_artefact(store: Store, actor: Actor, artefact_id) -> dict:
    art = _artefact_or_404(store, artefact_id)
    if art.get("batch_revision_id"):
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (art["batch_revision_id"],))
        if rev:
            cases.require_batch_access(store, actor, rev["batch_id"])
    art["verification"] = _verification_view(art)
    return art


def verify_signed_artefact(store: Store, actor: Actor, artefact_id) -> dict:
    art = _artefact_or_404(store, artefact_id)
    project_id = None
    if art.get("batch_revision_id"):
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (art["batch_revision_id"],))
        project_id = cases.require_batch_access(store, actor, rev["batch_id"])["project_id"]
    auth.check_action(store, actor, "native_evidence_verify", project_id=project_id)
    if (art["artefact_kind"] in EXTERNAL_KINDS
            and art["issuer_org_id"] == art["recorder_org_id"]):
        raise ApiError(422, "RECORDER_CANNOT_BE_ISSUER",
                       "This artefact's recorder organisation is also its named "
                       "issuer, so it cannot be verified as an external record; "
                       "record the actual issuing authority.",
                       next_actions=["NAME_EXTERNAL_ISSUER"])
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
                        batch_revision_id=None, as_of=None) -> dict:
    """Read-only support inventory (PR-38).  Deterministic in artefact ids and
    digests: re-export, including after provider key rotation, returns the same
    inventory and never replaces an earlier proof.

    ``as_of`` (``{"cutoff_seq": n, "cutoff_time": iso}``) restricts the listing to
    what existed at a committed sequence and pins ``generated_at`` to that
    instant, which is how the export package can contain this file without
    breaking its determinism contract.
    """
    cutoff_time = (as_of or {}).get("cutoff_time")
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
        refusals = store.q("SELECT * FROM artefact_refusals WHERE "
                           "batch_revision_id=? ORDER BY created_at, id",
                           (batch_revision_id,))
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
        refusals = [r for r in store.q("SELECT * FROM artefact_refusals "
                                       "ORDER BY created_at, id")
                    if r["recorder_org_id"] == actor.acting_org_id
                    or _visible_artefact(store, actor, {"batch_revision_id":
                                                        r["batch_revision_id"]})]
    if cutoff_time:
        rows = [r for r in rows if (r["created_at"] or "") <= cutoff_time]
        refusals = [r for r in refusals if (r["created_at"] or "") <= cutoff_time]

    for r in rows:
        d = _public_row(r)
        d["recorder_is_issuer"] = bool(d["recorder_org_id"] == d["issuer_org_id"]
                                       and d["artefact_kind"] in EXTERNAL_KINDS)
        d["verification"] = _verification_view(d)
        d["device_facts_detail"] = d["verification"]["device_facts"]
        artefacts.append(d)

    unknown_device = [{"artefact_id": a["id"], "artefact_kind": a["artefact_kind"],
                       "unknown": a["verification"]["unknown_device_facts"],
                       "reason": "The source device's facts were not supplied, or "
                                 "were supplied without a declared source; they "
                                 "stay unknown rather than being inferred."}
                      for a in artefacts if a["verification"]["source_device_unknown"]]
    no_bytes = [a["id"] for a in artefacts if not a.get("original_bytes_retained")]
    party_orgs = {}
    for a in artefacts:
        if a["artefact_kind"] == "PARTY_ATTESTATION":
            party_orgs.setdefault(a["issuer_org_id"], []).append(a["id"])

    components = {
        "origin": {
            **INVENTORY_COMPONENTS["origin"],
            "preserved": [{"artefact_id": a["id"],
                           "recorder_person_id": a["recorder_person_id"],
                           "recorder_org_id": a["recorder_org_id"],
                           "recorder_role": a.get("recorder_role") or "",
                           "issuer_org_id": a["issuer_org_id"],
                           "issuer_identity_source": a.get("issuer_identity_source") or "",
                           "received_via": a.get("received_via") or "",
                           "received_at": a.get("received_at"),
                           "order_ref": a.get("order_ref") or ""} for a in artefacts],
            "unknown": [{"artefact_id": u["artefact_id"], "fields": u["unknown"]}
                        for u in unknown_device],
        },
        "production": {
            **INVENTORY_COMPONENTS["production"],
            "preserved": [{"artefact_id": a["id"],
                           "production_facts": {k: v for k, v in
                                                a["device_facts_detail"].items()
                                                if v.get("state") == "known"}}
                          for a in artefacts
                          if any(v.get("state") == "known"
                                 for v in a["device_facts_detail"].values())],
            "unknown": [{"artefact_id": u["artefact_id"],
                         "fields": [f for f in u["unknown"]
                                    if f in ("app_version", "os_version",
                                             "clock_source", "time_offset")]}
                        for u in unknown_device],
            "selection": {"batch_revision_id": batch_revision_id,
                          "artefact_count": len(artefacts),
                          "cutoff_time": cutoff_time,
                          "reproduction": ("Re-run this listing with the same "
                                           "revision and cutoff; artefact ids and "
                                           "digests are stable.")},
        },
        "integrity": {
            **INVENTORY_COMPONENTS["integrity"],
            "preserved": [{"artefact_id": a["id"], "kind": a["artefact_kind"],
                           "raw_digest": a["raw_digest"],
                           "media_type": a.get("media_type") or "",
                           "file_length": a.get("file_length"),
                           "original_bytes_retained": a["original_bytes_retained"],
                           "validation_status": a["validation_status"],
                           "validated_by": a.get("validated_by_person"),
                           "validated_at": a.get("validated_at")}
                          for a in artefacts],
            "unknown": [{"artefact_id": i, "detail": "Only a digest was supplied; "
                                                     "the bytes themselves are not held."}
                        for i in no_bytes],
        },
        "certificate_support": {
            **INVENTORY_COMPONENTS["certificate_support"],
            "preserved": {
                "party_attestations": len(party_orgs),
                "verifications": [{"artefact_id": a["id"],
                                   "verified_by": a.get("validated_by_person"),
                                   "verified_at": a.get("validated_at"),
                                   "status": a["validation_status"]}
                                  for a in artefacts],
                "signed_records": [dict(s) for s in sigs],
            },
            "unknown": {
                "executed_statutory_certificate": None,
                "expert_findings": None,
                "declaration_of_truth": None,
                "responsible_signer_names": "recorded only where a signature or "
                                            "attestation exists",
            },
            "execution_status": "NOT_EXECUTED",
        },
    }

    # Key history is a *current* view: a key's status changes when it is
    # retired, so including it in an inventory built at a committed cutoff would
    # make the same sequence export differently before and after a rotation.
    # The key that signed an export is in its signer evidence; the live listing
    # shows the whole history (PR-38/A19).
    keys = (_key_history(store, artefacts) if not cutoff_time else
            {"keys": [], "rotations": [],
             "omitted": ("Key history is a current view and is omitted from an "
                         "export built at a committed cutoff; the signing key that "
                         "produced this package is recorded in "
                         "proof/signer-evidence.json.")})
    core = {
        "format_version": INVENTORY_FORMAT,
        "batch_revision_id": batch_revision_id,
        "cutoff_time": cutoff_time,
        "artefacts": [{"id": a["id"], "artefact_kind": a["artefact_kind"],
                       "issuer_org_id": a["issuer_org_id"],
                       "recorder_person_id": a["recorder_person_id"],
                       "recorder_org_id": a["recorder_org_id"],
                       "raw_digest": a["raw_digest"],
                       "validation_status": a["validation_status"],
                       "device_facts_state": a["verification"]["device_facts_state"]}
                      for a in artefacts],
        "refusals": [{"id": r["id"], "artefact_kind": r["artefact_kind"],
                      "attempted_issuer_org_id": r["attempted_issuer_org_id"],
                      "recorder_person_id": r["recorder_person_id"],
                      "reason_code": r["reason_code"]}
                     for r in refusals],
    }
    return {
        "format_version": INVENTORY_FORMAT,
        "batch_revision_id": batch_revision_id,
        "as_of": cutoff_time,
        "disclaimer": DISCLAIMER,
        "certification": {"claimed": False,
                          "executed_statutory_certificate": False,
                          "expert_findings_present": False,
                          "statement": CERTIFICATION_REFUSED},
        "components": components,
        "counts": {"artefacts": len(artefacts),
                   "by_kind": {k: len([a for a in artefacts
                                       if a["artefact_kind"] == k])
                               for k in sorted(KINDS)},
                   "verified": len([a for a in artefacts
                                    if a["validation_status"] == "verified"]),
                   "pending": len([a for a in artefacts
                                   if a["validation_status"] != "verified"]),
                   "refused_attempts": len(refusals)},
        "signed_artefacts": artefacts,
        "native_signed_documents": [a for a in artefacts
                                    if a["artefact_kind"] == "NATIVE_SIGNED_DOCUMENT"],
        "provider_proofs": [a for a in artefacts
                            if a["artefact_kind"] == "PROVIDER_PROOF"],
        "regulator_issued_documents": [a for a in artefacts
                                       if a["artefact_kind"] == "REGULATOR_ISSUED_DOCUMENT"],
        "party_attestations": [a for a in artefacts
                               if a["artefact_kind"] == "PARTY_ATTESTATION"],
        "party_attestations_by_organisation": party_orgs,
        "party_attestations_are_party_specific": True,
        "refused_attempts": [dict(r) for r in refusals],
        "signing_keys": keys,
        "signatures_and_refusals": [dict(s) for s in sigs],
        "external_decisions": [dict(d) for d in decs],
        "evidence_file_ids": ev_ids,
        "missing_device_facts": [a["id"] for a in artefacts
                                 if a["verification"]["source_device_unknown"]],
        "unknown_source_device_facts": unknown_device,
        "inventory_digest": _inventory_digest(core),
        "generated_at": cutoff_time or now_iso(),
    }


def _inventory_digest(core: dict) -> str:
    """Stable over the artefacts and refusals, not over when it was read."""
    from .util import canonical_json, sha256_hex
    return sha256_hex(canonical_json(core))


def _key_history(store: Store, artefacts: list) -> dict:
    """Public key facts for the organisations behind these artefacts.

    Listed, never depended on: the inventory digest excludes this block, so a
    rotation cannot change what the inventory says about the evidence itself.
    """
    from . import export_package
    orgs = sorted({a["recorder_org_id"] for a in artefacts if a.get("recorder_org_id")}
                  | {a["issuer_org_id"] for a in artefacts if a.get("issuer_org_id")})
    keys = [export_package.public_key(dict(row))
            for row in store.q("SELECT * FROM signer_keys "
                               "ORDER BY org_id, purpose, generation")
            if row["org_id"] in orgs]
    rotations = [dict(r) for r in
                 store.q("SELECT * FROM key_rotations ORDER BY created_at, id")
                 if r["org_id"] in orgs]
    return {"keys": keys, "rotations": rotations,
            "note": ("A retired key keeps its validity window so signatures made "
                     "before the rotation stay verifiable; a rotation does not "
                     "replace an earlier artefact or signature.")}


def _visible_artefact(store, actor, row) -> bool:
    row = dict(row)          # sqlite3.Row has no .get()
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


def section63_markdown(inventory: dict) -> bytes:
    """The readable form of the support inventory (PRD §10, PR-38).

    It leads with what it does **not** say: a reader who skims this file should
    still see that no certification is claimed and no certificate is executed.
    """
    inv = inventory
    lines = ["# Section 63 support inventory (readable)", "",
             "**Not a certificate.** " + inv["certification"]["statement"], "",
             f"Format: {inv['format_version']}",
             f"Batch revision: {inv.get('batch_revision_id') or 'all visible'}",
             f"Cutoff: {inv.get('as_of') or 'current'}",
             "", "## What this cannot show", ""]
    for name, comp in inv["components"].items():
        lines.append(f"* **{name.replace('_', ' ').title()}** — {comp['limitation']}")
    lines += ["", "## Artefacts", "",
              "| Artefact | Kind | Issuer | Recorder | Digest | Verification | Device facts |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for a in inv["signed_artefacts"]:
        lines.append(f"| {a['id']} | {a['artefact_kind']} | {a['issuer_org_id']} | "
                     f"{a['recorder_person_id']} ({a['recorder_org_id']}) | "
                     f"{(a['raw_digest'] or '')[:16]}… | {a['validation_status']} | "
                     f"{a['verification']['device_facts_state']} |")
    if inv["refused_attempts"]:
        lines += ["", "## Refused attempts (kept, not hidden)", ""]
        for r in inv["refused_attempts"]:
            lines.append(f"* {r['artefact_kind']} recorded by {r['recorder_person_id']} "
                         f"naming {r['attempted_issuer_org_id'] or '(none)'} as issuer — "
                         f"{r['reason_code']}")
    unknown = inv["unknown_source_device_facts"]
    lines += ["", "## Unknown source-device facts", ""]
    if unknown:
        for u in unknown:
            lines.append(f"* {u['artefact_id']}: {', '.join(u['unknown'])} — unknown.")
    else:
        lines.append("* Every listed artefact declared a source for each device fact.")
    lines += ["", "## Keys", ""]
    for k in inv["signing_keys"]["keys"]:
        lines.append(f"* {k['key_id']} ({k['org_id']}, {k['purpose']}, generation "
                     f"{k['generation']}) — {k['status']}")
    lines += ["", f"Inventory digest: `{inv['inventory_digest']}`", ""]
    return ("\n".join(lines)).encode("utf-8")


def a19_replay(store: Store) -> dict:  # pragma: no cover - used by the CLI
    """PR-38/A19 from zero on a throwaway store.

    Four artefact kinds recorded separately, an external order imported by a
    contractor who cannot become its issuer (and whose attempt is kept), a
    re-export after a key rotation that reproduces the signed content but not the
    signature, and source-device facts that stay unknown.
    """
    from . import cases, export_package, projects
    from .auth import actor_from_token, create_session
    from .seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA, seed_demo

    if not store.q1("SELECT id FROM projects LIMIT 1"):
        seed_demo(store)

    def as_actor(person, org):
        return actor_from_token(store, create_session(
            store, person_id=person, acting_org_id=org, mfa_verified=True)["token"])

    admin = as_actor(FARAH, EPC_ORG)
    contractor = as_actor(ASHA, EPC_ORG)
    officer = as_actor(MEERA, "ORG-UTIL-DEMO")
    records = as_actor(KABIR, "ORG-UTIL-DEMO")
    pid = store.q1("SELECT id FROM projects WHERE programme='IN-MH-TTC-DEMO'")["id"]
    projects.set_party(store, admin, pid, "ehs_lead",
                       {"organisation_id": EPC_ORG,
                        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    batch = cases.create_batch(store, contractor, project_id=pid,
                               opening_litres_raw="12 kL", opening_state="measured",
                               event_purpose="COMMISSIONING_DISCHARGE",
                               responsible_person_id=ASHA)
    rev = batch["revisions"][0]["id"]

    # 1. The contractor imports the authority's order: recorder, never issuer.
    order = import_external_order(
        store, contractor, issuer_org_id=ISSUER_ORG,
        order_ref="MPCB-W-31/2026 (fictional)", issuer_ref="Consent order (fictional)",
        order_issued_at="2026-10-09T00:00:00+05:30",
        received_via="portal_download",
        raw_content=b"fictional external order bytes (A19)",
        batch_revision_id=rev,
        note="Downloaded from the portal; source device not supplied (fictional)")
    refused = None
    try:
        import_external_order(store, contractor, issuer_org_id=EPC_ORG,
                              order_ref="SELF-1 (fictional)",
                              received_via="portal_download",
                              raw_content=b"contractor-laundered order (fictional)",
                              batch_revision_id=rev)
    except ApiError as exc:
        refused = {"code": exc.code, "status": exc.status}

    # 2. The other three kinds, each its own object with its own trust path.
    native = register_signed_artefact(
        store, officer, artefact_kind="NATIVE_SIGNED_DOCUMENT",
        issuer_org_id=ISSUER_ORG, issuer_ref="Signed stop notice (fictional)",
        raw_content=b"native container (fictional) A19",
        certificate_chain_digest="chain-digest-a19", media_type="application/pkcs7",
        batch_revision_id=rev)
    proof = register_signed_artefact(
        store, officer, artefact_kind="PROVIDER_PROOF",
        issuer_org_id="ORG-PROVIDER-DEMO", provider_ref="PROV-A19 (fictional)",
        raw_content=b"provider transaction receipt (fictional)",
        device_facts={"capture_device": {"value": "Provider HSM (fictional)",
                                        "source": "provider_evidence"}},
        device_facts_source="provider_evidence",
        batch_revision_id=rev)
    attestation = register_signed_artefact(
        store, contractor, artefact_kind="PARTY_ATTESTATION",
        issuer_org_id=EPC_ORG, issuer_ref="Party statement (fictional)",
        raw_content=b"party attestation bytes (fictional)", batch_revision_id=rev)

    # 3. Verification is independent: the recorder cannot verify their own
    # import.  Two refusals, because "may not verify at all" and "must not verify
    # their own work" are different answers.
    no_permission = None
    try:
        verify_signed_artefact(store, contractor, order["id"])
    except ApiError as exc:
        no_permission = exc.code
    second_order = import_external_order(
        store, admin, issuer_org_id=ISSUER_ORG,
        order_ref="MPCB-W-32/2026 (fictional)", received_via="email_attachment",
        raw_content=b"second fictional order (A19)", batch_revision_id=rev,
        note="Imported by the contractor's administrator (fictional)")
    self_verify_refused = None
    try:
        verify_signed_artefact(store, admin, second_order["id"])
    except ApiError as exc:
        self_verify_refused = exc.code
    verified = verify_signed_artefact(store, records, order["id"])

    # 4. Re-export after a key rotation: same signed content, new signature.
    first = export_package.build_package(store, admin, project_id=pid, retain=False)
    rotation = export_package.rotate_signing_key(
        store, admin, basis_ref="Scheduled rotation after provider handover (fictional)")
    second = export_package.build_package(store, admin, project_id=pid,
                                         as_of_seq=first["as_of_seq"], retain=False)
    from . import verify as verifier
    history = export_package.signing_key_history(store, admin)
    policy = {"keys": {}, "tsa": {}}
    for key in history["keys"]:
        material = export_package.key_material(store, key["key_id"])
        bucket = "tsa" if material["purpose"] != export_package.PACKAGE_PURPOSE else "keys"
        policy[bucket][material["key_id"]] = material
    old_outcome = verifier.verify_files(first["files"], trust_policy=policy)
    new_outcome = verifier.verify_files(second["files"], trust_policy=policy)

    inventory = section63_inventory(store, officer, batch_revision_id=rev)
    return {
        "order": order, "second_order": second_order, "refused": refused,
        "self_verify_refused": self_verify_refused,
        "no_permission_refused": no_permission,
        "verified_status": verified["validation_status"],
        "kinds": {"native": native["id"], "provider_proof": proof["id"],
                  "external_order": order["id"], "party_attestation": attestation["id"]},
        "rotation": rotation,
        "first_package": {"package_id": first["package_id"],
                          "content_digest": first["content_digest"],
                          "key_id": first["signature"]["key_id"]},
        "second_package": {"package_id": second["package_id"],
                           "content_digest": second["content_digest"],
                           "key_id": second["signature"]["key_id"]},
        "same_signed_content": first["content_digest"] == second["content_digest"],
        "different_signature": first["signature"]["key_id"] != second["signature"]["key_id"],
        "old_package_outcome": old_outcome["outcome"],
        "new_package_outcome": new_outcome["outcome"],
        "inventory": inventory,
    }


def _print_a19(result: dict) -> None:  # pragma: no cover - used by the CLI
    order = result["order"]
    print("contractor imported an external order")
    print("  artefact:", order["id"], order["artefact_kind"])
    print("  issuer:", order["issuer_org_id"], "| recorder:", order["recorder_person_id"],
          "(" + order["recorder_org_id"] + ", " + (order.get("recorder_role") or "") + ")")
    print("  received via:", order.get("received_via"), "| order ref:",
          order.get("order_ref"))
    print("  issuer identity rests on:", order.get("issuer_identity_source"))
    print("  device facts:", order["verification"]["device_facts_state"],
          "unknown:", ", ".join(order["verification"]["unknown_device_facts"]))
    print("recorder names itself as issuer ->", result["refused"])
    print("refused attempts kept in the inventory:",
          len(result["inventory"]["refused_attempts"]),
          [r["reason_code"] for r in result["inventory"]["refused_attempts"]])
    print("recorder without verify permission ->", result["no_permission_refused"])
    print("recorder who holds verify, verifying own import ->",
          result["self_verify_refused"])
    print("independent verification ->", result["verified_status"])
    rot = result["rotation"]
    print("key rotation:", rot["retired_key"]["key_id"], "->", rot["new_key"]["key_id"],
          "(generation " + str(rot["new_key"]["generation"]) + ", basis: "
          + rot["basis_ref"] + ")")
    print("re-export after rotation: same signed content =",
          result["same_signed_content"],
          "| different signature =", result["different_signature"])
    print("  old package verifies:", result["old_package_outcome"],
          "| new package verifies:", result["new_package_outcome"])
    inv = result["inventory"]
    print("section 63 support inventory (not a certificate):",
          "certification claimed =", inv["certification"]["claimed"])
    print("  kinds:", {k: v for k, v in inv["counts"]["by_kind"].items() if v})
    print("  unknown source-device facts:", len(inv["unknown_source_device_facts"]))
    print("  inventory digest:", inv["inventory_digest"][:16] + "…")


def main(argv=None) -> int:  # pragma: no cover - used by the CLI
    import argparse
    import json as _json
    import sys
    from .db import Store

    parser = argparse.ArgumentParser(prog="python3 -m app.native_evidence")
    parser.add_argument("command", nargs="?", default="a19",
                        choices=["a19", "inventory", "keys"])
    parser.add_argument("--db", default=":memory:")
    parser.add_argument("--revision", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    store = Store(args.db)
    if args.command == "a19":
        result = a19_replay(store)
        if args.json:
            print(_json.dumps(result, indent=2, default=str))
        else:
            _print_a19(result)
        return 0
    from .seed import KABIR, seed_demo
    from .auth import actor_from_token, create_session
    if not store.q1("SELECT id FROM persons LIMIT 1"):
        seed_demo(store)
    actor = actor_from_token(store, create_session(
        store, person_id=KABIR, acting_org_id="ORG-UTIL-DEMO",
        mfa_verified=True)["token"])
    if args.command == "inventory":
        out = section63_inventory(store, actor,
                                  batch_revision_id=args.revision or None)
    else:
        from . import export_package
        out = export_package.signing_key_history(store, actor)
    if args.json:
        print(_json.dumps(out, indent=2, default=str))
    else:
        print(_json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(main())
