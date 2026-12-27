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
from datetime import date, datetime, time, timedelta, timezone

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
    """Conditions are typed facts (ADR 21): a list of {code, description,
    met} with stripped non-empty code/description and unique codes.
    Malformed shapes refuse CONDITIONS_INVALID — never an AttributeError."""
    if conditions is None:
        return []
    if not isinstance(conditions, list):
        raise ApiError(422, "CONDITIONS_INVALID",
                       "conditions must be a list of {code, description, met}.")
    out, seen = [], set()
    for c in conditions:
        if not isinstance(c, dict):
            raise ApiError(422, "CONDITIONS_INVALID",
                           "each condition needs code and description.")
        code = str(c.get("code") or "").strip()
        description = str(c.get("description") or "").strip()
        if not code or not description:
            raise ApiError(422, "CONDITIONS_INVALID",
                           "each condition needs code and description.")
        if code in seen:
            raise ApiError(422, "CONDITIONS_INVALID",
                           "condition codes must be unique.",
                           condition_code=code)
        seen.add(code)
        out.append({"code": code, "description": description,
                    "met": bool(c.get("met", False))})
    return out


def _resolve_issuer_person(store, person_id, org_id):
    """Issuer person must be a real, active member of the issuer
    organisation (ADR 21; PR-05/PR-14 person-resolution pattern)."""
    person = store.q1("SELECT status FROM persons WHERE id=?", (person_id,))
    if not person or person["status"] != "active":
        raise validation("issuer_person_id does not resolve to an active "
                         "person.", code="ISSUER_PERSON_UNRESOLVED",
                         issuer_person_id=person_id)
    member = store.q1("SELECT id FROM memberships WHERE person_id=? "
                      "AND organisation_id=? AND status='active'",
                      (person_id, org_id))
    if member is None:
        raise validation("issuer_person_id is not an active member of "
                         "issuer_org_id.", code="ISSUER_PERSON_ORG_MISMATCH",
                         issuer_person_id=person_id, issuer_org_id=org_id)
    return person_id


def _bound_instant(value, *, is_end):
    """Normalised effective bound -> instant (ADR 21).  Date bounds are
    whole days: `from` at 00:00, `to` exclusive at next midnight."""
    if value is None:
        return None
    if "T" in value:
        return parse_instant(value, "effective bound")
    d = date.fromisoformat(value)
    if is_end:
        d = d + timedelta(days=1)
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


def _window_state(effective_from, effective_to):
    """active | expired | future at this moment (ADR 21)."""
    now = now_dt()
    to_i = _bound_instant(effective_to, is_end=True)
    if to_i is not None and now >= to_i:
        return "expired"
    from_i = _bound_instant(effective_from, is_end=False)
    if from_i is not None and now < from_i:
        return "future"
    return "active"


def _auth_reliance(window_state, unmet, *, verified):
    """External-authorisation reliance precedence (ADR 21): an expired
    window blocks first, then unmet conditions; a future window withholds
    reliance until a post-opening verification — never a timer upgrade."""
    if window_state == "expired":
        return "blocked_expired"
    if unmet:
        return "blocked_conditions"
    if not verified or window_state == "future":
        return "pending_verification"
    return "verified_external_authorisation"


def _reattest_conditions(recorded, supplied):
    """Verifier re-attestation must cover exactly the recorded codes
    (ADR 21); descriptions stay as recorded, only `met` is attested."""
    if not isinstance(supplied, list):
        raise ApiError(422, "CONDITIONS_MISMATCH",
                       "conditions must be a list of {code, met}.")
    by_code = {}
    for entry in supplied:
        if not isinstance(entry, dict):
            raise ApiError(422, "CONDITIONS_MISMATCH",
                           "conditions must be a list of {code, met}.")
        code = str(entry.get("code") or "").strip()
        if not code or code in by_code:
            raise ApiError(422, "CONDITIONS_MISMATCH",
                           "condition codes must be non-empty and unique.")
        by_code[code] = bool(entry.get("met", False))
    recorded_codes = {c["code"] for c in recorded}
    if set(by_code) != recorded_codes:
        raise ApiError(422, "CONDITIONS_MISMATCH",
                       "Re-attestation must cover exactly the recorded "
                       "condition codes.",
                       recorded_codes=sorted(recorded_codes),
                       supplied_codes=sorted(by_code))
    return [{**c, "met": by_code[c["code"]]} for c in recorded]


def record_decision(store: Store, actor: Actor, *, revision_id, intent,
                    issuer_org_id, submission_id=None, issuer_person_id=None,
                    issuer_ref="", external_ref="", point_ref="",
                    quantity_basis="", effective_from=None, effective_to=None,
                    conditions=None, note="", supersedes_decision_id=None) -> dict:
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
        external_ref = str(external_ref or "").strip()
        if not external_ref:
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
    # Issuer + packet linkage resolution (ADR 21): named parties must
    # resolve; a supplied submission must belong to this revision, and
    # an omitted one auto-links the revision's sealed packet if any.
    issuer_org = str(issuer_org_id).strip()
    if store.q1("SELECT id FROM organisations WHERE id=?",
                (issuer_org,)) is None:
        raise validation("issuer_org_id does not resolve to an organisation.",
                         code="ISSUER_ORG_UNKNOWN", issuer_org_id=issuer_org)
    if issuer_person_id:
        _resolve_issuer_person(store, issuer_person_id, issuer_org)
    if submission_id:
        sub_row = store.q1("SELECT revision_id FROM submissions WHERE id=?",
                           (submission_id,))
        if sub_row is None:
            raise concealed_not_found()
        if sub_row["revision_id"] != revision_id:
            raise validation("submission_id belongs to a different revision.",
                             code="SUBMISSION_REVISION_MISMATCH",
                             submission_id=submission_id,
                             revision_id=revision_id)
    else:
        sealed = submissions.get_submission_for_revision(store, revision_id)
        if sealed is not None:
            submission_id = sealed["id"]
    previous = _resolve_superseded_decision(store, revision_id,
                                            supersedes_decision_id)
    eff_from = _norm_bound(effective_from, "effective_from")
    eff_to = _norm_bound(effective_to, "effective_to", is_end=True)
    if eff_from is not None and eff_to is not None and \
            _bound_instant(eff_from, is_end=False) >= _bound_instant(
                eff_to, is_end=True):
        raise validation("effective_from must be before effective_to.",
                         code="EFFECTIVE_WINDOW_INVALID",
                         effective_from=eff_from, effective_to=eff_to)
    conds = _norm_conditions(conditions)
    if is_auth:
        # Lost-response retry of the same external recording for this
        # revision returns the existing decision (ADR 21).
        existing = store.q1(
            "SELECT id FROM decisions WHERE revision_id=? AND "
            "intent='EXTERNAL_AUTHORISATION' AND external_ref=? "
            "ORDER BY created_at, rowid LIMIT 1",
            (revision_id, external_ref))
        if existing is not None:
            out = get_decision(store, actor, existing["id"])
            out["duplicate"] = True
            return out
    unmet = [c for c in conds if not c["met"]]
    if is_auth:
        reliance = _auth_reliance(_window_state(eff_from, eff_to), unmet,
                                  verified=False)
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
            "verification_status,reliance_status,note,created_at,"
            "supersedes_decision_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (dec_id, revision_id, submission_id or None, intent, 1 if is_auth else 0,
             str(issuer_org_id).strip(), issuer_person_id or None, issuer_ref or "",
             actor.person_id, actor.acting_org_id, external_ref or "",
             point_ref or "", quantity_basis or "",
             eff_from, eff_to,
             json.dumps(conds, sort_keys=True), "pending", reliance,
             note or "", now_iso(),
             previous["id"] if previous else None))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="DECISION_RECORDED", entity_type="decision",
                           entity_id=dec_id,
                           payload={"intent": intent, "is_authorisation": is_auth,
                                    "reliance_status": reliance,
                                    "external_ref": external_ref or "",
                                    "supersedes_decision_id":
                                        previous["id"] if previous else None})
    return get_decision(store, actor, dec_id)



def _resolve_superseded_decision(store: Store, revision_id, supersedes_decision_id):
    """PRD §14: a later decision references the previous one.

    The previous decision must exist (in this project's reach — the caller has
    already passed the batch-access check for the revision it is writing to),
    must be verified (a pending decision is not relied on, so nothing needs
    replacing), must belong to the same batch, and may be superseded once: a
    second successor would leave two rows claiming to replace the same act.
    """
    if supersedes_decision_id is None or not str(supersedes_decision_id).strip():
        return None
    previous_id = str(supersedes_decision_id).strip()
    previous = store.q1("SELECT * FROM decisions WHERE id=?", (previous_id,))
    if previous is None:
        raise ApiError(422, "SUPERSEDES_UNKNOWN",
                       "The decision named as superseded does not exist.",
                       supersedes_decision_id=previous_id,
                       next_actions=["NAME_AN_EXISTING_DECISION"])
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                   (revision_id,))
    previous_rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                            (previous["revision_id"],))
    if previous_rev is None or rev is None or \
            previous_rev["batch_id"] != rev["batch_id"]:
        raise ApiError(422, "SUPERSEDES_OTHER_BATCH",
                       "A decision can only supersede a decision on the same "
                       "batch; a different case carries its own authority.",
                       supersedes_decision_id=previous_id,
                       next_actions=["NAME_A_DECISION_ON_THIS_BATCH"])
    if str(previous["verification_status"]) != "verified":
        raise ApiError(409, "SUPERSEDES_NOT_VERIFIED",
                       "Only a verified decision can be superseded; an "
                       "unverified decision is not relied on yet.",
                       supersedes_decision_id=previous_id,
                       verification_status=previous["verification_status"],
                       next_actions=["VERIFY_THEN_SUPERSEDE"])
    successor = store.q1(
        "SELECT id FROM decisions WHERE supersedes_decision_id=?",
        (previous_id,))
    if successor is not None:
        raise ApiError(409, "ALREADY_SUPERSEDED",
                       "That decision already has a successor; name the latest "
                       "decision in the chain instead.",
                       supersedes_decision_id=previous_id,
                       successor_decision_id=successor["id"],
                       next_actions=["NAME_THE_LATEST_DECISION"])
    return previous


def verify_decision(store: Store, actor: Actor, decision_id, *,
                    conditions=None) -> dict:
    dec = _decision_or_404(store, decision_id)
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (dec["revision_id"],))
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "decision_verify", project_id=batch["project_id"])
    if actor.person_id == dec["recorder_person_id"]:
        raise ApiError(403, "VERIFIER_MUST_DIFFER",
                       "The recorder cannot verify their own recorded decision; "
                       "an independent authorised officer must verify it.",
                       next_actions=["ASK_INDEPENDENT_VERIFIER"])
    if dec["issuer_person_id"] and \
            actor.person_id == dec["issuer_person_id"]:
        raise ApiError(403, "VERIFIER_IS_ISSUER",
                       "The issuer of an external authorisation cannot "
                       "verify it; verification must be independent.",
                       next_actions=["ASK_INDEPENDENT_VERIFIER"])
    if dec["is_authorisation"]:
        _block_for_holds(store, actor, batch, dec["revision_id"],
                         action="DECISION_VERIFICATION_BLOCKED_BY_HOLD",
                         entity_type="decision", entity_id=decision_id,
                         extra_payload={"intent": dec["intent"]})
    # Verifier condition re-attestation (ADR 21): the independent
    # verifier — never the recorder — attests fulfilment.
    conds = dec["conditions"]
    attested = []
    if conditions is not None:
        conds = _reattest_conditions(dec["conditions"], conditions)
        attested = [c["code"] for c in conds if c["met"]]
    unmet = [c for c in conds if not c.get("met")]
    if dec["is_authorisation"]:
        reliance = _auth_reliance(
            _window_state(dec["effective_from"], dec["effective_to"]),
            unmet, verified=True)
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
            "flagged_for_review=?, conditions_json=?, "
            "flagged_evidence_json=COALESCE(?, flagged_evidence_json) WHERE id=?",
            (actor.person_id, now_iso(), reliance, flag_state,
             json.dumps(conds, sort_keys=True), flag_json, decision_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="DECISION_VERIFIED", entity_type="decision",
                           entity_id=decision_id,
                           payload={"intent": dec["intent"],
                                    "reliance_status": reliance,
                                    "flagged_for_review": flag_state > 0,
                                    "flag_state": flag_state,
                                    "conditions_attested": attested})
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
    # Insertion order (rowid; ADR 21, cf. ADR 19/20).
    return [_decision_or_404(store, r["id"]) for r in store.q(
        "SELECT id FROM decisions WHERE revision_id=? "
        "ORDER BY created_at, rowid",
        (revision_id,))]


# ------------------------------------------------------- PRD §01/§14 --
# "A signed passport can document a refusal, a withdrawal or an unresolved
# disagreement just as clearly as an authorisation" (§01), and "a later
# decision references the previous one and carries its own authority" (§14).
# A withdrawal is thereby its own signed record: it names the decision it
# withdraws, it is issued by the authority that issued that decision, and it is
# verified independently before it changes anything — exactly like the decision
# it withdraws.
def withdraw_decision(store: Store, actor: Actor, decision_id, *,
                      withdrawal_ref, issuer_org_id, issuer_person_id=None,
                      reason="", effective_from=None) -> dict:
    """Record the issuer's withdrawal of an earlier authorisation."""
    dec = _decision_or_404(store, decision_id)
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                   (dec["revision_id"],))
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "decision_record",
                      project_id=batch["project_id"])
    if not dec["is_authorisation"]:
        raise ApiError(422, "ONLY_AUTHORISATION_CAN_BE_WITHDRAWN",
                       "Only an authorisation can be withdrawn; a refusal or a "
                       "diversion already says what it says.",
                       decision_id=decision_id, intent=dec["intent"])
    if dec["verification_status"] != "verified":
        raise ApiError(409, "DECISION_NOT_VERIFIED",
                       "An unverified decision is not relied on, so there is "
                       "nothing to withdraw yet.",
                       verification_status=dec["verification_status"],
                       next_actions=["VERIFY_THE_DECISION_FIRST"])
    ref = str(withdrawal_ref or "").strip()
    if not ref:
        raise missing_basis("withdrawal_ref")
    issuer = str(issuer_org_id or "").strip()
    if not issuer:
        raise missing_basis("issuer_org_id")
    if issuer == actor.acting_org_id or \
            (issuer_person_id and issuer_person_id == actor.person_id):
        raise ApiError(422, "RECORDER_CANNOT_BE_ISSUER",
                       "The recorder cannot become the issuer of a withdrawal; "
                       "the withdrawal must carry the decision issuer's own act.",
                       next_actions=["NAME_EXTERNAL_ISSUER"])
    if issuer != dec["issuer_org_id"] and \
            not (issuer_person_id and issuer_person_id == dec["issuer_person_id"]):
        raise ApiError(422, "ISSUER_MISMATCH",
                       "A withdrawal carries the authority that issued the "
                       "decision; name that issuer.",
                       decision_issuer_org_id=dec["issuer_org_id"],
                       supplied_issuer_org_id=issuer,
                       next_actions=["NAME_THE_DECISION_ISSUER"])
    if store.q1("SELECT id FROM organisations WHERE id=?", (issuer,)) is None:
        raise validation("issuer_org_id does not resolve to an organisation.",
                         code="ISSUER_ORG_UNKNOWN", issuer_org_id=issuer)
    if store.q1("SELECT id FROM decision_withdrawals WHERE decision_id=?",
                (decision_id,)):
        raise ApiError(409, "ALREADY_WITHDRAWN",
                       "That decision already carries a withdrawal on record.",
                       decision_id=decision_id)
    effective = _norm_bound(effective_from, "effective_from")
    withdrawal_id = new_id("WDW")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO decision_withdrawals(id,decision_id,revision_id,"
            "issuer_org_id,issuer_person_id,recorder_person_id,"
            "recorder_org_id,withdrawal_ref,reason,effective_from,"
            "verification_status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,"
            "'pending',?)",
            (withdrawal_id, decision_id, dec["revision_id"], issuer,
             issuer_person_id, actor.person_id, actor.acting_org_id, ref,
             str(reason or "").strip(), effective, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=batch["project_id"], actor_person_id=actor.person_id,
            action="DECISION_WITHDRAWN", entity_type="decision_withdrawal",
            entity_id=withdrawal_id,
            payload={"decision_id": decision_id,
                     "revision_id": dec["revision_id"],
                     "issuer_org_id": issuer, "withdrawal_ref": ref,
                     "effective_from": effective})
    return get_withdrawal(store, actor, withdrawal_id)


def _withdrawal_or_404(store: Store, withdrawal_id) -> dict:
    row = store.q1("SELECT * FROM decision_withdrawals WHERE id=?",
                   (withdrawal_id,))
    if row is None:
        raise concealed_not_found()
    return dict(row)


def get_withdrawal(store: Store, actor: Actor, withdrawal_id) -> dict:
    row = _withdrawal_or_404(store, withdrawal_id)
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                   (row["revision_id"],))
    cases.require_batch_access(store, actor, rev["batch_id"])
    return row


def verify_withdrawal(store: Store, actor: Actor, withdrawal_id, *,
                      outcome="verified") -> dict:
    """An independent officer verifies the issuer's withdrawal."""
    row = _withdrawal_or_404(store, withdrawal_id)
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                   (row["revision_id"],))
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "decision_verify",
                      project_id=batch["project_id"])
    status = str(outcome or "").strip().lower()
    if status not in {"verified", "rejected"}:
        raise validation("outcome must be verified or rejected.",
                         allowed=["rejected", "verified"])
    if row["verification_status"] != "pending":
        raise ApiError(409, "WITHDRAWAL_ALREADY_DECIDED",
                       "That withdrawal has already been verified or rejected.",
                       verification_status=row["verification_status"])
    if actor.person_id == row["recorder_person_id"]:
        raise ApiError(403, "VERIFIER_MUST_DIFFER",
                       "The recorder cannot verify their own recorded "
                       "withdrawal; an independent officer must verify it.",
                       next_actions=["ASK_INDEPENDENT_VERIFIER"])
    if row["issuer_person_id"] and actor.person_id == row["issuer_person_id"]:
        raise ApiError(403, "VERIFIER_IS_ISSUER",
                       "The issuer of a withdrawal cannot verify it.",
                       next_actions=["ASK_INDEPENDENT_VERIFIER"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE decision_withdrawals SET verification_status=?, "
            "verified_by_person=?, verified_at=? WHERE id=?",
            (status, actor.person_id, now_iso(), withdrawal_id))
        conn.execute(
            "UPDATE decisions SET reliance_status=? WHERE id=?",
            ("withdrawn" if status == "verified" else "recorded_only",
             row["decision_id"]))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=batch["project_id"], actor_person_id=actor.person_id,
            action="DECISION_WITHDRAWAL_VERIFIED" if status == "verified"
            else "DECISION_WITHDRAWAL_REJECTED",
            entity_type="decision_withdrawal", entity_id=withdrawal_id,
            payload={"decision_id": row["decision_id"], "outcome": status})
    return get_withdrawal(store, actor, withdrawal_id)


def list_withdrawals(store: Store, actor: Actor, decision_id) -> list:
    dec = _decision_or_404(store, decision_id)
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                   (dec["revision_id"],))
    cases.require_batch_access(store, actor, rev["batch_id"])
    return [dict(row) for row in store.q(
        "SELECT * FROM decision_withdrawals WHERE decision_id=? "
        "ORDER BY created_at, rowid", (decision_id,))]
