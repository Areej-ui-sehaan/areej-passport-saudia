"""PR-15 Signature challenges and PR-16 typed decisions.

Signing flow: the server derives the signer from the authenticated session
(never a client-supplied identity), presents the exact scope and statement,
and binds a short-lived single-use challenge to the manifest digest.  At
completion it rechecks MFA, mandate (`check_action`), expiry, single-use and
freshness: if a successor revision exists or the previewed bytes changed,
finalization fails with `412 REVISION_SUPERSEDED` and the signer must inspect
the new version.  Refusal is recorded as a first-class outcome.
Challenges bind sealed packets only, with server-bounded TTLs and
server-derived delegation evidence (ADR 20).

Decisions keep intents distinct: a receipt is never an authorisation, an
external authorisation needs a distinct issuer (the recorder cannot become
the issuer), independent verification, and every condition met before it can
be relied on.  See docs/what-and-why/06-submission-and-signing.md.
"""
from __future__ import annotations

import hmac
import json
from datetime import timedelta

from . import auth, cases, holds as holdsvc, policies, projects, submissions
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .policies import _norm_bound
from .util import new_id, new_token, now_iso, now_dt, parse_instant, \
    canonical_json, sha256_hex, token_hash, iso_z

INTENTS = {"SUBMITTER_ATTESTATION", "RECEIPT_ACKNOWLEDGEMENT",
           "DECISION_VERIFICATION"}
STATEMENTS = {
    "SUBMITTER_ATTESTATION": "I attest to the submission identified below.",
    "RECEIPT_ACKNOWLEDGEMENT": "I acknowledge receipt of this revision for review.",
    "DECISION_VERIFICATION": "I confirm the external decision identified below "
                             "and the scope of my verification.",
}
DECISION_INTENTS = {"RECEIPT", "REQUEST_CHANGES", "REFUSAL", "TREATMENT_RETEST",
                    "DIVERSION", "EXTERNAL_AUTHORISATION"}
ROLE_PREFERENCE = ["contractor_signatory", "utility_decision_officer",
                   "utility_reviewer", "org_admin", "project_admin",
                   "contractor_preparer", "records_officer"]


def _require_mfa(actor: Actor):
    if not actor.mfa_verified:
        raise ApiError(403, "MFA_REQUIRED",
                       "Signing requires reauthentication with strong MFA.",
                       next_actions=["REAUTHENTICATE_WITH_MFA"])


def _ttl_minutes(value):
    """Challenge TTL is server-bounded (ADR 20): a whole number of
    minutes in 1..30 (digit strings accepted).  Garbage refuses
    validation instead of crashing int() (500) or minting unbounded /
    born-expired challenges."""
    if isinstance(value, bool):
        raise validation("ttl_minutes must be a whole number of minutes.")
    try:
        ttl = int(value)
    except (TypeError, ValueError):
        raise validation("ttl_minutes must be a whole number of minutes.")
    if isinstance(value, float) and value != ttl:
        raise validation("ttl_minutes must be a whole number of minutes.")
    if ttl < 1 or ttl > 30:
        raise validation("ttl_minutes must be between 1 and 30 minutes.",
                         ttl_minutes=value)
    return ttl


def _challenge_or_404(store: Store, challenge_id) -> dict:
    row = store.q1("SELECT * FROM signing_challenges WHERE id=?", (challenge_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _delegation_ref(store: Store, actor: Actor, project_id, role_ref) -> str:
    grant = auth.active_grant(store, person_id=actor.person_id,
                              organisation_id=actor.acting_org_id,
                              project_id=project_id, action="signing_complete")
    if grant:
        return grant["delegation_ref"]
    for party in projects.party_map(store, project_id):
        wanted = {"contractor_signatory": "preparer"}.get(role_ref, role_ref)
        if party["party_role"] == wanted and party["delegation_ref"]:
            return party["delegation_ref"]
    return f"membership:{actor.acting_org_id}:{role_ref}"


def _scope_summary(store: Store, revision_id) -> dict:
    row = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    q = store.q1("SELECT * FROM batch_quantities WHERE revision_id=?", (revision_id,))
    ev_count = store.q1("SELECT COUNT(*) AS n FROM evidence_files WHERE "
                        "batch_revision_id=?", (revision_id,))["n"]
    return {"revision_id": revision_id,
            "revision_no": row["revision_no"] if row else None,
            "quantity": ({"requested_raw": q["requested_raw"],
                          "requested_litres": q["requested_litres"],
                          "state": q["state"]} if q else None),
            "asset_count": store.q1("SELECT COUNT(*) AS n FROM batch_assets "
                                    "WHERE revision_id=?", (revision_id,))["n"],
            "declaration_count": store.q1(
                "SELECT COUNT(*) AS n FROM batch_declarations WHERE "
                "revision_id=?", (revision_id,))["n"],
            "evidence_file_count": ev_count}



def signing_preview(store: Store, actor: Actor, revision_id, intent) -> dict:
    intent = (intent or "").upper()
    if intent not in INTENTS:
        raise validation("intent is not recognised.", allowed=sorted(INTENTS))
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    sub = submissions.get_submission_for_revision(store, revision_id)
    if sub:
        digest = sub["manifest_digest"]
        context = {"destination": sub["destination"],
                   "declared_omissions": sub["declared_omissions"],
                   "policy_version_id": sub["policy_version_id"]}
    else:
        pol = policies.active_policy(store, event_class=batch.get("event_purpose") or "")
        context = {"destination": "", "declared_omissions": [],
                   "policy_version_id": pol["id"] if pol else None}
        manifest = submissions.build_manifest(
            store, revision_id, destination=context["destination"],
            declared_omissions=context["declared_omissions"],
            policy_version_id=context["policy_version_id"])
        digest = submissions.manifest_digest(manifest)
    return {"revision_id": revision_id, "batch_id": batch["id"],
            "intent": intent, "statement": STATEMENTS[intent],
            "manifest_digest": digest, "submission_id": sub["id"] if sub else None,
            "signer_person_id": actor.person_id,
            "signer_org_id": actor.acting_org_id,
            "roles": sorted(actor.roles), "packet_context": context,
            "scope": _scope_summary(store, revision_id)}


def create_challenge(store: Store, actor: Actor, *, revision_id, intent,
                     role_ref="", destination="", declared_omissions=None,
                     delegation_ref="", ttl_minutes=10) -> dict:
    # destination/declared_omissions/delegation_ref are accepted for
    # caller compatibility but never trusted (ADR 20): the bound bytes
    # are the sealed packet and delegation is derived server-side.
    _require_mfa(actor)
    intent = (intent or "").upper()
    if intent not in INTENTS:
        raise validation("intent is not recognised.", allowed=sorted(INTENTS))
    ttl = _ttl_minutes(ttl_minutes)
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    # Sealed-only binding (ADR 20): a challenge binds the sealed packet,
    # never a live draft manifest that seal would later recompute.
    sealed = submissions.get_submission_for_revision(store, revision_id)
    if sealed is None:
        raise ApiError(422, "REVISION_NOT_SEALED",
                       "Signing challenges bind the sealed packet; "
                       "seal this revision before signing.",
                       revision_id=revision_id)
    if rev["revision_no"] != batch["current_revision_no"]:
        latest = store.q1("SELECT id, revision_no FROM batch_revisions "
                          "WHERE batch_id=? ORDER BY revision_no DESC "
                          "LIMIT 1", (rev["batch_id"],))
        raise ApiError(409, "REVISION_SUPERSEDED",
                       "This revision was replaced; preview the current "
                       "version before signing.",
                       next_actions=["OPEN_DIFF", "REVIEW_CURRENT"],
                       current_revision=latest["revision_no"],
                       current_revision_id=latest["id"],
                       revision_id=revision_id)
    auth.check_action(store, actor, "signing_challenge",
                      project_id=batch["project_id"])
    role_ref = (role_ref or "").strip()
    if role_ref and role_ref not in actor.roles:
        raise validation("role_ref is not a role held by the signer in the "
                         "acting organisation.", field="role_ref")
    if not role_ref:
        role_ref = next((r for r in ROLE_PREFERENCE if r in actor.roles),
                        sorted(actor.roles)[0] if actor.roles else "")
    preview = signing_preview(store, actor, revision_id, intent)
    context = preview["packet_context"]
    # §18: bind the preview to the covering scope epochs so completion can
    # tell whether a protective hold landed after this preview.
    try:
        ctx_epochs = holdsvc.batch_context(store, batch, revision_id)
        context["scope_epochs"] = holdsvc.current_epochs(
            store, holdsvc.candidate_tuples(ctx_epochs))
    except Exception:
        context["scope_epochs"] = {}
    deleg = _delegation_ref(store, actor, batch["project_id"], role_ref)
    token = new_token()
    chal_id = new_id("CHAL")
    expires = now_dt() + timedelta(minutes=ttl)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO signing_challenges(id,token_hash,revision_id,"
            "submission_id,manifest_digest,intent,role_ref,statement,"
            "delegation_ref,packet_context_json,actor_person_id,actor_org_id,"
            "status,expires_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?)",
            (chal_id, token_hash(token), revision_id, preview["submission_id"],
             preview["manifest_digest"], intent, role_ref, STATEMENTS[intent],
             deleg, json.dumps(context, sort_keys=True),
             actor.person_id, actor.acting_org_id,
             iso_z(expires), now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="SIGNING_CHALLENGE_CREATED", entity_type="signing_challenge",
                           entity_id=chal_id,
                           payload={"intent": intent, "role_ref": role_ref,
                                    "manifest_digest": preview["manifest_digest"]})
    return {"challenge_id": chal_id, "challenge_token": token, "intent": intent,
            "role_ref": role_ref, "statement": STATEMENTS[intent],
            "manifest_digest": preview["manifest_digest"],
            "revision_id": revision_id, "submission_id": preview["submission_id"],
            "signer_person_id": actor.person_id,
            "signer_org_id": actor.acting_org_id, "delegation_ref": deleg,
            "expires_at": iso_z(expires), "scope": preview["scope"]}


def _freshness_check(store: Store, chal: dict) -> tuple[str, dict]:
    """Return (digest, batch). Raise 412 if superseded or bytes changed."""
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (chal["revision_id"],))
    batch = store.q1("SELECT * FROM batches WHERE id=?", (rev["batch_id"],))
    latest = store.q1("SELECT id, revision_no FROM batch_revisions WHERE "
                      "batch_id=? ORDER BY revision_no DESC LIMIT 1",
                      (rev["batch_id"],))
    if batch["current_revision_no"] != rev["revision_no"]:
        with store.tx() as conn:
            conn.execute("UPDATE signing_challenges SET status='stale' WHERE id=?",
                         (chal["id"],))
        raise ApiError(412, "REVISION_SUPERSEDED",
                       "This revision was replaced after the signing preview. "
                       "Review the changes before signing.",
                       next_actions=["OPEN_DIFF", "REVIEW_CURRENT"],
                       current_revision=latest["revision_no"],
                       current_revision_id=latest["id"])
    # Sealed-only challenges (ADR 20): the bound digest must still equal
    # the sealed submission's digest at completion time.
    sub = store.q1("SELECT manifest_digest FROM submissions WHERE id=?",
                   (chal["submission_id"],))
    digest = sub["manifest_digest"] if sub else chal["manifest_digest"]
    if digest != chal["manifest_digest"]:
        with store.tx() as conn:
            conn.execute("UPDATE signing_challenges SET status='stale' WHERE id=?",
                         (chal["id"],))
        raise ApiError(412, "REVISION_SUPERSEDED",
                       "The previewed content changed after the signing preview.",
                       next_actions=["OPEN_DIFF", "REVIEW_CURRENT"],
                       current_revision=rev["revision_no"],
                       current_revision_id=rev["id"])
    return digest, dict(batch)


def _load_usable_challenge(store, actor, chal, token) -> dict:
    if token is None or not hmac.compare_digest(token_hash(str(token)),
                                                 chal["token_hash"]):
        raise ApiError(403, "CHALLENGE_INVALID",
                       "The signing challenge reference is not valid.",
                       next_actions=["REQUEST_NEW_CHALLENGE"])
    if (actor.person_id, actor.acting_org_id) != (chal["actor_person_id"],
                                                  chal["actor_org_id"]):
        raise ApiError(403, "SIGNER_MISMATCH",
                       "Only the authenticated signer who previewed this scope "
                       "may complete this challenge.",
                       next_actions=["REQUEST_NEW_CHALLENGE"])
    _require_mfa(actor)
    if chal["status"] != "pending":
        raise ApiError(409, "CHALLENGE_ALREADY_USED",
                       "This single-use signing challenge was already used.",
                       next_actions=["REQUEST_NEW_CHALLENGE"])
    if parse_instant(chal["expires_at"], "expires_at") <= now_dt():
        with store.tx() as conn:
            conn.execute("UPDATE signing_challenges SET status='expired' WHERE id=?",
                         (chal["id"],))
        raise ApiError(422, "CHALLENGE_EXPIRED",
                       "The signing challenge expired; preview the current "
                       "scope again.", next_actions=["REQUEST_NEW_CHALLENGE"])
    return chal


def _block_for_holds(store: Store, actor: Actor, batch, revision_id, *, action,
                     entity_type, entity_id, extra_payload=None):
    """§18 race guard: a covering protective hold committed before this
    positive confirmation wins for current reliance.  The attempt itself is
    audited so both the hold and the attempted action remain reconstructible.
    Receipt acknowledgements are not positive confirmations and may proceed."""
    covering = holdsvc.covering_holds(store, batch, revision_id=revision_id)
    if not covering:
        return
    hold_ids = [h["id"] for h in covering]
    payload = {"hold_ids": hold_ids, "blocked_for_current_reliance": True}
    payload.update(extra_payload or {})
    with store.tx() as conn:
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id, action=action,
                           entity_type=entity_type, entity_id=entity_id,
                           payload=payload)
    raise ApiError(409, "HOLD_ACTIVE",
                   "A protective hold covers this scope and wins for current "
                   "reliance; the confirmation was not recorded as a positive act.",
                   next_actions=["USE_DIRECT_CONTACT", "AWAIT_HOLD_REVIEW"],
                   hold_ids=hold_ids, current_status="HELD")


def complete_signing(store: Store, actor: Actor, *, challenge_id,
                     challenge_token, provider_name="", provider_proof_ref="") -> dict:
    chal = _load_usable_challenge(store, actor, _challenge_or_404(store, challenge_id),
                                  challenge_token)
    digest, batch = _freshness_check(store, chal)
    auth.check_action(store, actor, "signing_complete", project_id=batch["project_id"])
    if chal["intent"] != "RECEIPT_ACKNOWLEDGEMENT":
        # Audit-and-stale the challenge inside _block_for_holds' caller-visible
        # failure: mark stale first via a dedicated transaction.
        covering_now = holdsvc.covering_holds(store, batch,
                                              revision_id=chal["revision_id"])
        if covering_now:
            with store.tx() as conn:
                conn.execute("UPDATE signing_challenges SET status='stale' WHERE id=?",
                             (challenge_id,))
            _block_for_holds(store, actor, batch, chal["revision_id"],
                             action="SIGNING_BLOCKED_BY_HOLD",
                             entity_type="signing_challenge", entity_id=challenge_id,
                             extra_payload={"intent": chal["intent"]})
    proof_src = {"challenge_id": chal["id"], "token_hash": chal["token_hash"],
                 "signer": actor.person_id, "org": actor.acting_org_id,
                 "manifest_digest": digest, "intent": chal["intent"],
                 "provider_proof_ref": provider_proof_ref or ""}
    proof_digest = sha256_hex(canonical_json(proof_src))
    sig_id = new_id("SIG")
    now = now_iso()
    with store.tx() as conn:
        cur = conn.execute("SELECT status FROM signing_challenges WHERE id=?",
                           (challenge_id,)).fetchone()
        if cur["status"] != "pending":
            raise ApiError(409, "CHALLENGE_ALREADY_USED",
                           "This single-use signing challenge was already used.",
                           next_actions=["REQUEST_NEW_CHALLENGE"])
        conn.execute(
            "INSERT INTO signatures(id,challenge_id,revision_id,submission_id,"
            "manifest_digest,intent,outcome,signer_person_id,signer_org_id,"
            "role_ref,delegation_ref,statement,provider_name,provider_proof_ref,"
            "proof_digest,signed_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sig_id, chal["id"], chal["revision_id"], chal["submission_id"],
             digest, chal["intent"], "signed", actor.person_id, actor.acting_org_id,
             chal["role_ref"], chal["delegation_ref"], chal["statement"],
             provider_name or "", provider_proof_ref or "", proof_digest, now, now))
        conn.execute(
            "UPDATE signing_challenges SET status='consumed', consumed_at=? WHERE id=?",
            (now, challenge_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="SIGNATURE_RECORDED", entity_type="signature",
                           entity_id=sig_id,
                           payload={"intent": chal["intent"], "outcome": "signed",
                                    "manifest_digest": digest,
                                    "proof_digest": proof_digest})
    return {"signature_id": sig_id, "challenge_id": challenge_id,
            "revision_id": chal["revision_id"], "submission_id": chal["submission_id"],
            "manifest_digest": digest, "intent": chal["intent"],
            "outcome": "signed", "signer_person_id": actor.person_id,
            "signer_org_id": actor.acting_org_id, "role_ref": chal["role_ref"],
            "delegation_ref": chal["delegation_ref"],
            "statement": chal["statement"], "provider_name": provider_name or "",
            "provider_proof_ref": provider_proof_ref or "",
            "proof_digest": proof_digest, "signed_at": now}


def refuse_signing(store: Store, actor: Actor, *, challenge_id, reason,
                   challenge_token=None) -> dict:
    chal = _challenge_or_404(store, challenge_id)
    if challenge_token is not None:
        chal = _load_usable_challenge(store, actor, chal, challenge_token)
    else:
        if (actor.person_id, actor.acting_org_id) != (chal["actor_person_id"],
                                                      chal["actor_org_id"]):
            raise ApiError(403, "SIGNER_MISMATCH",
                           "Only the previewing signer may refuse this challenge.",
                           next_actions=["REQUEST_NEW_CHALLENGE"])
        _require_mfa(actor)
        if chal["status"] != "pending":
            raise ApiError(409, "CHALLENGE_ALREADY_USED",
                           "This challenge was already finalised.",
                           next_actions=["REQUEST_NEW_CHALLENGE"])
    if not reason or not str(reason).strip():
        raise missing_basis("reason")
    sig_id = new_id("SIG")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO signatures(id,challenge_id,revision_id,submission_id,"
            "manifest_digest,intent,outcome,signer_person_id,signer_org_id,"
            "role_ref,delegation_ref,statement,refusal_reason,signed_at,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sig_id, chal["id"], chal["revision_id"], chal["submission_id"],
             chal["manifest_digest"], chal["intent"], "refused",
             actor.person_id, actor.acting_org_id, chal["role_ref"],
             chal["delegation_ref"], chal["statement"], str(reason).strip(),
             now, now))
        conn.execute(
            "UPDATE signing_challenges SET status='refused', consumed_at=? WHERE id=?",
            (now, challenge_id))
        rev = conn.execute("SELECT batch_id FROM batch_revisions WHERE id=?",
                           (chal["revision_id"],)).fetchone()
        batch = conn.execute("SELECT project_id FROM batches WHERE id=?",
                             (rev["batch_id"],)).fetchone()
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="SIGNATURE_REFUSED", entity_type="signature",
                           entity_id=sig_id,
                           payload={"intent": chal["intent"],
                                    "reason": str(reason).strip()})
    return {"signature_id": sig_id, "challenge_id": challenge_id,
            "revision_id": chal["revision_id"], "intent": chal["intent"],
            "outcome": "refused", "refusal_reason": str(reason).strip(),
            "signer_person_id": actor.person_id, "refused_at": now}


# backwards-compatible alias
refuse_challenge = refuse_signing


def list_signatures(store: Store, actor: Actor, revision_id) -> list:
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    cases.require_batch_access(store, actor, rev["batch_id"])
    # Insertion order (rowid): same-second sign/refuse entries must read
    # back in the order they happened (ADR 20; cf. ADR 19).
    return [dict(r) for r in store.q(
        "SELECT * FROM signatures WHERE revision_id=? "
        "ORDER BY created_at, rowid",
        (revision_id,))]


# ------------------------------------------------------------------ decisions
def _decision_or_404(store: Store, decision_id) -> dict:
    row = store.q1("SELECT * FROM decisions WHERE id=?", (decision_id,))
    if not row:
        raise concealed_not_found()
    out = dict(row)
    out["conditions"] = json.loads(out.pop("conditions_json") or "[]")
    out["is_authorisation"] = bool(out["is_authorisation"])
    # ADR 15: correction flag reads as a bool plus the superseded evidence
    # IDs that raised it (raw 0/1/2 state is re-read inside verify_decision).
    out["flagged_evidence_ids"] = json.loads(
        out.pop("flagged_evidence_json", "[]") or "[]")
    out["flagged_for_review"] = bool(out.pop("flagged_for_review", 0))
    return out


def _norm_conditions(conditions) -> list:
    out = []
    for c in conditions or []:
        if not c.get("code") or not c.get("description"):
            raise missing_basis("conditions[].code/description")
        out.append({"code": str(c["code"]).strip(),
                    "description": str(c["description"]).strip(),
                    "met": bool(c.get("met", False))})
    return out


def record_decision(store: Store, actor: Actor, *, revision_id, intent,
                    issuer_org_id, submission_id=None, issuer_person_id=None,
                    issuer_ref="", external_ref="", point_ref="",
                    quantity_basis="", effective_from=None, effective_to=None,
                    conditions=None, note="") -> dict:
    intent = (intent or "").upper()
    if intent not in DECISION_INTENTS:
        raise validation("decision intent is not recognised.",
                         allowed=sorted(DECISION_INTENTS))
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "decision_record", project_id=batch["project_id"])
    if not issuer_org_id or not str(issuer_org_id).strip():
        raise missing_basis("issuer_org_id")
    is_auth = intent == "EXTERNAL_AUTHORISATION"
    if is_auth:
        if not external_ref or not str(external_ref).strip():
            raise missing_basis("external_ref")
        if str(issuer_org_id) == actor.acting_org_id or \
                (issuer_person_id and issuer_person_id == actor.person_id):
            raise ApiError(422, "RECORDER_CANNOT_BE_ISSUER",
                           "The recorder cannot become the issuer of an external "
                           "authorisation; name the actual issuing authority.",
                           next_actions=["NAME_EXTERNAL_ISSUER"])
        _block_for_holds(store, actor, batch, revision_id,
                         action="DECISION_BLOCKED_BY_HOLD",
                         entity_type="decision",
                         entity_id=external_ref or "external_authorisation",
                         extra_payload={"intent": intent,
                                        "external_ref": external_ref or ""})
    conds = _norm_conditions(conditions)
    unmet = [c for c in conds if not c["met"]]
    if is_auth:
        reliance = "blocked_conditions" if unmet else "pending_verification"
    elif intent == "RECEIPT":
        reliance = "recorded_receipt_only"
    else:
        reliance = "recorded"
    dec_id = new_id("DEC")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO decisions(id,revision_id,submission_id,intent,"
            "is_authorisation,issuer_org_id,issuer_person_id,issuer_ref,"
            "recorder_person_id,recorder_org_id,external_ref,point_ref,"
            "quantity_basis,effective_from,effective_to,conditions_json,"
            "verification_status,reliance_status,note,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (dec_id, revision_id, submission_id or None, intent, 1 if is_auth else 0,
             str(issuer_org_id).strip(), issuer_person_id or None, issuer_ref or "",
             actor.person_id, actor.acting_org_id, external_ref or "",
             point_ref or "", quantity_basis or "",
             _norm_bound(effective_from, "effective_from"),
             _norm_bound(effective_to, "effective_to", is_end=True),
             json.dumps(conds, sort_keys=True), "pending", reliance,
             note or "", now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="DECISION_RECORDED", entity_type="decision",
                           entity_id=dec_id,
                           payload={"intent": intent, "is_authorisation": is_auth,
                                    "reliance_status": reliance,
                                    "external_ref": external_ref or ""})
    return get_decision(store, actor, dec_id)


def verify_decision(store: Store, actor: Actor, decision_id) -> dict:
    dec = _decision_or_404(store, decision_id)
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (dec["revision_id"],))
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "decision_verify", project_id=batch["project_id"])
    if actor.person_id == dec["recorder_person_id"]:
        raise ApiError(403, "VERIFIER_MUST_DIFFER",
                       "The recorder cannot verify their own recorded decision; "
                       "an independent authorised officer must verify it.",
                       next_actions=["ASK_INDEPENDENT_VERIFIER"])
    if dec["is_authorisation"]:
        _block_for_holds(store, actor, batch, dec["revision_id"],
                         action="DECISION_VERIFICATION_BLOCKED_BY_HOLD",
                         entity_type="decision", entity_id=decision_id,
                         extra_payload={"intent": dec["intent"]})
    unmet = [c for c in dec["conditions"] if not c.get("met")]
    if dec["is_authorisation"]:
        reliance = "blocked_conditions" if unmet else "verified_external_authorisation"
    else:
        reliance = dec["reliance_status"]
    # ADR 15 two-step protocol: a flagged decision's first verify surfaces
    # the flag and withholds authorisation reliance (state 1 -> 2); the
    # confirming verify, after the correction has been reviewed, clears
    # the flag (2 -> 0) and restores normal reliance.
    raw = store.q1("SELECT flagged_for_review FROM decisions WHERE id=?",
                   (decision_id,))
    flag_state = int(raw["flagged_for_review"] or 0) if raw else 0
    flag_json = None  # None keeps the stored evidence list (COALESCE below)
    if flag_state == 1:
        if dec["is_authorisation"]:
            reliance = "flagged_for_review"
        flag_state = 2
    elif flag_state == 2:
        flag_state, flag_json = 0, "[]"
    with store.tx() as conn:
        conn.execute(
            "UPDATE decisions SET verification_status='verified', "
            "verified_by_person=?, verified_at=?, reliance_status=?, "
            "flagged_for_review=?, "
            "flagged_evidence_json=COALESCE(?, flagged_evidence_json) WHERE id=?",
            (actor.person_id, now_iso(), reliance, flag_state, flag_json,
             decision_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="DECISION_VERIFIED", entity_type="decision",
                           entity_id=decision_id,
                           payload={"intent": dec["intent"],
                                    "reliance_status": reliance,
                                    "flagged_for_review": flag_state > 0,
                                    "flag_state": flag_state})
    return get_decision(store, actor, decision_id)


def get_decision(store: Store, actor: Actor, decision_id) -> dict:
    dec = _decision_or_404(store, decision_id)
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (dec["revision_id"],))
    cases.require_batch_access(store, actor, rev["batch_id"])
    return dec


def list_decisions(store: Store, actor: Actor, revision_id) -> list:
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    cases.require_batch_access(store, actor, rev["batch_id"])
    return [_decision_or_404(store, r["id"]) for r in store.q(
        "SELECT id FROM decisions WHERE revision_id=? ORDER BY created_at, id",
        (revision_id,))]
