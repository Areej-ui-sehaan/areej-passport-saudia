"""PR-11 Policy versioning and PR-12 deterministic checks.

A policy version bundles versioned rules (owner, jurisdiction, instrument +
clause, event class, required evidence, severity, effective interval, units /
time basis, reason text, test cases).  Activation requires approval by a
*different* person than the creator.  Check runs are immutable snapshots
bound to the policy version and an input digest: activating a new policy
never rewrites an earlier run, it merely makes it non-current, so reliance
needs a fresh evaluation.  See docs/what-and-why/05-policy-and-checks.md.
"""
from __future__ import annotations

import json
from datetime import datetime, time, timezone

from . import auth, cases, custody, evidence, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_iso, now_dt, parse_instant, parse_date, \
    canonical_json, sha256_hex, iso_z

EVALUATOR_VERSION = "checks-v2"
EVALUATOR_KINDS = {"QUANTITY_PRESENT", "PARTIES_READY", "DECLARATIONS_COMPLETE",
                   "CUSTODY_COMPLETE", "EVIDENCE_MANDATORY", "ROUTE_ASSESSMENT",
                   "MANUAL_ATTESTATION"}
STAGES = {"SUBMISSION", "COVERAGE", "CLOSEOUT"}
CHECKLISTS = {"contractor", "utility", "shared"}
SEVERITIES = {"mandatory", "prohibition", "advisory"}
OUTCOMES = {"satisfied", "failed", "unknown", "inapplicable"}
MISSING_POLICY_MESSAGE = ("Review blocked. Confirm the applicable requirements "
                          "with the authority.")


# ------------------------------------------------------------------ helpers
def _policy_or_404(store: Store, policy_id) -> dict:
    row = store.q1("SELECT * FROM policy_versions WHERE id=?", (policy_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _bound(value, *, is_end=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = str(value).strip()
    if "T" not in text:
        d = parse_date(text, "effective_bound")
        return datetime.combine(d, time.max if is_end else time.min,
                                tzinfo=timezone.utc)
    return parse_instant(text, "effective_bound")


def _norm_bound(value, field, *, is_end=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = str(value).strip()
    if "T" not in text:
        return parse_date(text, field).isoformat()
    return iso_z(parse_instant(text, field))


def _public_policy(store: Store, row: dict) -> dict:
    out = dict(row)
    rules = []
    for r in store.q("SELECT * FROM policy_rules WHERE policy_version_id=? "
                     "ORDER BY rule_code", (row["id"],)):
        d = dict(r)
        d["params"] = json.loads(d.pop("params_json") or "{}")
        d["test_cases"] = json.loads(d.pop("test_cases_json") or "[]")
        rules.append(d)
    out["rules"] = rules
    return out


# ------------------------------------------------------------------ lifecycle
def _validate_params(kind: str, params: dict, code: str) -> None:
    """Typed evaluator params, checked at draft creation (ADR 16): a stored
    policy must never be able to crash evaluation mid-review."""
    def bad(message):
        raise validation(message, code="POLICY_PARAMS_INVALID",
                         field=f"{code}.params")
    if kind == "QUANTITY_PRESENT" and "min_litres" in params:
        v = params["min_litres"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            bad("min_litres must be a non-negative number.")
    if kind == "EVIDENCE_MANDATORY" and "required_matrix" in params:
        v = params["required_matrix"]
        if not isinstance(v, str) or not v.strip():
            bad("required_matrix must be a non-empty string.")
    if "min_evidence_level" in params:
        # PR-58: a rule may require a rung on the evidence-level scale. It is a
        # vocabulary member, not free text, and it only means anything on the
        # evidence evaluator.
        from . import evidence_levels
        if kind != "EVIDENCE_MANDATORY":
            bad("min_evidence_level belongs to an EVIDENCE_MANDATORY rule; "
                "no other evaluator reads evidence levels.")
        try:
            evidence_levels.normalise_level(params["min_evidence_level"])
        except ApiError as error:
            bad(error.message)
    if kind == "MANUAL_ATTESTATION" and "attestation_field" in params:
        v = params["attestation_field"]
        if not isinstance(v, str) or not v.strip():
            bad("attestation_field must be a non-empty string.")
    for key in ("applies_event_class", "applies_route"):
        if key in params and (not isinstance(params[key], str)
                              or not params[key].strip()):
            bad(f"{key} must be a non-empty string.")


def _validate_rule(rule) -> dict:
    if not isinstance(rule, dict):
        raise validation("Each rule must be an object.",
                         code="POLICY_RULE_INVALID")

    def _text(key):
        v = rule.get(key)
        return v.strip() if isinstance(v, str) else ""

    code = _text("rule_code").upper()
    if not code:
        raise missing_basis("rules[].rule_code")
    kind = _text("evaluator_kind").upper()
    if kind not in EVALUATOR_KINDS:
        raise validation("evaluator_kind is not recognised.",
                         allowed=sorted(EVALUATOR_KINDS))
    stage = _text("stage").upper() or "SUBMISSION"
    if stage not in STAGES:
        raise validation("stage is not recognised.", allowed=sorted(STAGES))
    checklist = _text("checklist").lower() or "shared"
    if checklist not in CHECKLISTS:
        raise validation("checklist is not recognised.",
                         allowed=sorted(CHECKLISTS))
    severity = _text("severity").lower() or "mandatory"
    if severity not in SEVERITIES:
        raise validation("severity is not recognised.",
                         allowed=sorted(SEVERITIES))
    # PRD §06 versioning fields (ADR 16): a version that cannot say which
    # clause it implements, what evidence proves it, or who resolves it is
    # not auditable, so it cannot be drafted.
    clause_ref = _text("clause_ref")
    if not clause_ref:
        raise missing_basis(f"rules[{code}].clause_ref")
    required_evidence = _text("required_evidence")
    if not required_evidence:
        raise missing_basis(f"rules[{code}].required_evidence")
    resolver = _text("resolver")
    if not resolver:
        raise missing_basis(f"rules[{code}].resolver")
    reason_text = _text("reason_text")
    if not reason_text:
        raise missing_basis(f"rules[{code}].reason_text")
    test_cases = rule.get("test_cases") or []
    if not isinstance(test_cases, list):
        raise validation("test_cases must be a list.",
                         code="POLICY_RULE_INVALID")
    if not test_cases:
        raise missing_basis(f"rules[{code}].test_cases")
    for tc in test_cases:
        if not isinstance(tc, dict):
            raise validation("Each test case must be an object.",
                             code="POLICY_RULE_INVALID")
        if not tc.get("name") or tc.get("expected_outcome") not in OUTCOMES:
            raise validation("Each test case needs name and a recognised "
                             "expected_outcome.", field=f"{code}.test_cases")
    params = rule.get("params") or {}
    if not isinstance(params, dict):
        raise validation("params must be an object.",
                         code="POLICY_RULE_INVALID")
    try:
        json.dumps(params)
    except (TypeError, ValueError):
        raise validation("params must be JSON-serialisable.",
                         code="POLICY_PARAMS_INVALID")
    _validate_params(kind, params, code)
    if params.get("applies_event_class") or params.get("applies_route"):
        if not (_text("applicability_basis") or params.get("applicability_basis")):
            raise missing_basis(f"rules[{code}].applicability_basis (required "
                                "for a conditionally inapplicable rule)")
    return {"rule_code": code, "clause_ref": clause_ref,
            "stage": stage, "checklist": checklist, "severity": severity,
            "evaluator_kind": kind,
            "required_evidence": required_evidence,
            "reason_text": reason_text,
            "resolver": resolver,
            "params": params, "test_cases": test_cases}


def create_policy_version(store: Store, actor: Actor, *, policy_key,
                          owner_org_id=None, jurisdiction="", instrument_ref="",
                          event_class="", units_basis="", time_basis="Asia/Kolkata",
                          effective_from=None, effective_to=None,
                          delegation_ref="", change_reason="", rules) -> dict:
    if not policy_key or not str(policy_key).strip():
        raise missing_basis("policy_key")
    if not jurisdiction or not str(jurisdiction).strip():
        raise missing_basis("jurisdiction")
    if not instrument_ref or not str(instrument_ref).strip():
        raise missing_basis("instrument_ref")
    if rules is not None and not isinstance(rules, list):
        raise validation("rules must be a list.", code="POLICY_RULE_INVALID")
    owner_org_id = owner_org_id or actor.acting_org_id
    auth.check_action(store, actor, "policy_administer",
                      organisation_id=owner_org_id)
    norm_rules = [_validate_rule(r) for r in (rules or [])]
    if not norm_rules:
        raise missing_basis("rules")
    codes = [r["rule_code"] for r in norm_rules]
    if len(set(codes)) != len(codes):
        raise validation("Duplicate rule_code in one policy version.",
                         field="rules[].rule_code")
    e_from = _norm_bound(effective_from, "effective_from")
    e_to = _norm_bound(effective_to, "effective_to", is_end=True)
    if e_from and e_to and _bound(e_to, is_end=True) <= _bound(e_from):
        raise validation("effective_to must follow effective_from.")
    policy_id = new_id("POL")
    with store.tx() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(version_no),0) AS mx FROM policy_versions "
            "WHERE policy_key=?", (str(policy_key).strip(),)).fetchone()
        version_no = int(row["mx"]) + 1
        conn.execute(
            "INSERT INTO policy_versions(id,policy_key,version_no,owner_org_id,"
            "owner_person_id,jurisdiction,instrument_ref,event_class,units_basis,"
            "time_basis,effective_from,effective_to,status,delegation_ref,"
            "change_reason,created_by_person,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (policy_id, str(policy_key).strip(), version_no, owner_org_id,
             actor.person_id, str(jurisdiction).strip(),
             str(instrument_ref).strip(),
             event_class or "", units_basis or "", time_basis or "Asia/Kolkata",
             e_from, e_to, "draft", delegation_ref or "", change_reason or "",
             actor.person_id, now_iso()))
        for r in norm_rules:
            conn.execute(
                "INSERT INTO policy_rules(id,policy_version_id,rule_code,clause_ref,"
                "stage,checklist,severity,evaluator_kind,required_evidence,"
                "reason_text,resolver,params_json,test_cases_json) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (new_id("RULE"), policy_id, r["rule_code"], r["clause_ref"],
                 r["stage"], r["checklist"], r["severity"], r["evaluator_kind"],
                 r["required_evidence"], r["reason_text"], r["resolver"],
                 json.dumps(r["params"], sort_keys=True),
                 json.dumps(r["test_cases"], sort_keys=True)))
        store.append_event(conn, organisation_id=owner_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="POLICY_VERSION_CREATED", entity_type="policy_version",
                           entity_id=policy_id,
                           payload={"policy_key": str(policy_key).strip(),
                                    "version_no": version_no,
                                    "rules": codes})
    return get_policy(store, actor, policy_id)


def submit_for_approval(store: Store, actor: Actor, policy_id) -> dict:
    pol = _policy_or_404(store, policy_id)
    auth.check_action(store, actor, "policy_administer",
                      organisation_id=pol["owner_org_id"])
    if pol["status"] != "draft":
        raise validation("Only a draft policy can be submitted for approval.",
                         code="POLICY_NOT_DRAFT")
    with store.tx() as conn:
        conn.execute("UPDATE policy_versions SET status='pending_approval' WHERE id=?",
                     (policy_id,))
        store.append_event(conn, organisation_id=pol["owner_org_id"], project_id=None,
                           actor_person_id=actor.person_id,
                           action="POLICY_SUBMITTED_FOR_APPROVAL",
                           entity_type="policy_version", entity_id=policy_id, payload={})
    return get_policy(store, actor, policy_id)


def approve_policy(store: Store, actor: Actor, policy_id) -> dict:
    """PR-11: activation needs independent approval (approver != creator)."""
    pol = _policy_or_404(store, policy_id)
    auth.check_action(store, actor, "policy_approve",
                      organisation_id=pol["owner_org_id"])
    if pol["status"] != "pending_approval":
        raise validation("Only a pending policy can be approved.",
                         code="POLICY_NOT_PENDING")
    if actor.person_id == pol["created_by_person"]:
        raise ApiError(403, "INDEPENDENT_APPROVAL_REQUIRED",
                       "The policy creator cannot approve their own policy; "
                       "a second authorised reviewer must approve activation.",
                       next_actions=["ASK_INDEPENDENT_APPROVER"])
    # ADR 16: approval is the activation gate, so it requires MFA even for
    # roles outside auth.SENSITIVE_ROLES (whose _require_mfa does not fire).
    if not actor.mfa_verified:
        raise ApiError(403, "MFA_REQUIRED",
                       "Policy approval requires multifactor authentication.",
                       next_actions=["REAUTHENTICATE_WITH_MFA"])
    new_from = _bound(pol["effective_from"])
    already_effective = new_from is None or new_from <= now_dt()
    with store.tx() as conn:
        if already_effective:
            conn.execute(
                "UPDATE policy_versions SET status='superseded', effective_to=COALESCE("
                "effective_to,?) WHERE policy_key=? AND status='active'",
                (pol["effective_from"] or now_iso(), pol["policy_key"]))
        elif pol["effective_from"]:
            # Future-dated activation (ADR 16): the incumbent stays active,
            # bounded to the new start, so the key is never policy-less;
            # active_policy resolves by effective bounds at any instant.
            conn.execute(
                "UPDATE policy_versions SET effective_to=COALESCE("
                "effective_to,?) WHERE policy_key=? AND status='active' AND id<>?",
                (pol["effective_from"], pol["policy_key"], policy_id))
        conn.execute(
            "UPDATE policy_versions SET status='active', approved_by_person=?, "
            "approved_at=? WHERE id=?",
            (actor.person_id, now_iso(), policy_id))
        store.append_event(conn, organisation_id=pol["owner_org_id"], project_id=None,
                           actor_person_id=actor.person_id,
                           action="POLICY_ACTIVATED", entity_type="policy_version",
                           entity_id=policy_id,
                           payload={"policy_key": pol["policy_key"],
                                    "version_no": pol["version_no"],
                                    "approved_by": actor.person_id})
    return get_policy(store, actor, policy_id)


def get_policy(store: Store, actor: Actor, policy_id) -> dict:
    return _public_policy(store, _policy_or_404(store, policy_id))


def list_policies(store: Store, actor: Actor, *, policy_key=None, status=None) -> list:
    sql, params = "SELECT * FROM policy_versions WHERE 1=1", []
    if policy_key:
        sql += " AND policy_key=?"; params.append(policy_key)
    if status:
        sql += " AND status=?"; params.append(status)
    sql += " ORDER BY policy_key, version_no"
    return [_public_policy(store, dict(r)) for r in store.q(sql, params)]


def active_policy(store: Store, *, policy_key=None, event_class="", as_of=None) -> dict | None:
    as_of_dt = as_of or now_dt()
    if isinstance(as_of_dt, str):
        as_of_dt = parse_instant(as_of_dt, "as_of")
    sql = "SELECT * FROM policy_versions WHERE status='active'"
    params: list = []
    if policy_key:
        sql += " AND policy_key=?"; params.append(policy_key)
    sql += " ORDER BY created_at DESC, version_no DESC"
    for r in store.q(sql, params):
        if event_class and r["event_class"] and r["event_class"] != event_class:
            continue
        lo, hi = _bound(r["effective_from"]), _bound(r["effective_to"], is_end=True)
        if lo and as_of_dt < lo:
            continue
        if hi and as_of_dt > hi:
            continue
        return dict(r)
    return None


def policy_digest(store: Store, policy_version_id) -> str:
    pol = _public_policy(store, _policy_or_404(store, policy_version_id))
    payload = {k: pol[k] for k in ("policy_key", "version_no", "owner_org_id",
                 "jurisdiction", "instrument_ref", "event_class", "units_basis",
                 "time_basis", "effective_from", "effective_to")}
    payload["rules"] = [
        {k: r[k] for k in ("rule_code", "clause_ref", "stage", "checklist",
         "severity", "evaluator_kind", "required_evidence", "reason_text",
         "resolver", "params", "test_cases")} for r in pol["rules"]]
    return sha256_hex(canonical_json(payload))


# ------------------------------------------------------------------ exceptions
def record_exception(store: Store, actor: Actor, *, revision_id, rule_code,
                     reason, basis_ref="", expires_at=None) -> dict:
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "exception_record",
                      project_id=batch["project_id"])
    if not reason or not str(reason).strip():
        raise missing_basis("reason")
    # ADR 17: an authorised exception must say on what authority it rests;
    # a basis-less row would satisfy checks on nothing.
    if not basis_ref or not str(basis_ref).strip():
        raise missing_basis("basis_ref")
    code = str(rule_code or "").strip().upper()
    if not store.q1("SELECT id FROM policy_rules WHERE rule_code=? LIMIT 1",
                    (code,)):
        raise validation("rule_code does not exist in any policy version.",
                         code="EXCEPTION_RULE_UNKNOWN", field="rule_code")
    exc_id = new_id("EXC")
    exp = _norm_bound(expires_at, "expires_at", is_end=True) if expires_at else None
    if expires_at and _bound(expires_at, is_end=True) <= now_dt():
        # An already-expired exception is silently inert; refuse it at
        # record time instead of letting it look live in the audit trail.
        raise validation("expires_at is already in the past.",
                         code="EXCEPTION_ALREADY_EXPIRED")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO check_exceptions(id,revision_id,rule_code,"
            "authorised_by_person,authorised_by_org,reason,basis_ref,expires_at,"
            "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (exc_id, revision_id, rule_code, actor.person_id, actor.acting_org_id,
             str(reason).strip(), str(basis_ref).strip(), exp, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="CHECK_EXCEPTION_RECORDED", entity_type="check_exception",
                           entity_id=exc_id, payload={"rule_code": rule_code})
    return {"exception_id": exc_id, "revision_id": revision_id,
            "rule_code": rule_code, "expires_at": exp}


def _active_exception(store: Store, revision_id, rule_code) -> dict | None:
    now = now_dt()
    for r in store.q("SELECT * FROM check_exceptions WHERE revision_id=? AND "
                     "rule_code=? ORDER BY created_at DESC", (revision_id, rule_code)):
        exp = _bound(r["expires_at"], is_end=True)
        if exp is None or exp >= now:
            return dict(r)
    return None


# ------------------------------------------------------------------ evaluators
def _input_snapshot(store: Store, revision_id) -> dict:
    row = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    q = store.q1("SELECT * FROM batch_quantities WHERE revision_id=?", (revision_id,))
    decls = store.q("SELECT additive_name,status,restricted_ref FROM "
                    "batch_declarations WHERE revision_id=?", (revision_id,))
    evs = store.q("SELECT id,issuer,report_id,immutable_version,raw_digest,"
                  "scan_status,review_status FROM evidence_files "
                  "WHERE batch_revision_id=? ORDER BY id", (revision_id,))
    return {"revision": dict(row) if row else None,
            "quantity": dict(q) if q else None,
            "declarations": [dict(d) for d in decls],
            # PR-07 (ADR 12): the assertion is part of the evaluated input,
            # so a changed assertion changes the digest.
            "declaration_assertion": cases.get_declaration_assertion(
                store, revision_id),
            "evidence": [dict(e) for e in evs],
            "custody": custody.custody_completeness(store, revision_id)}



def _evaluate(store, actor, revision_id, batch, rule, params, *,
              reviewer_can_access_restricted=False, checklist="contractor") -> dict:
    kind = rule["evaluator_kind"]
    base = {"rule_code": rule["rule_code"], "clause_ref": rule["clause_ref"],
            "stage": rule["stage"], "checklist": rule["checklist"],
            "severity": rule["severity"], "evaluator_kind": kind,
            "required_evidence": rule["required_evidence"],
            "resolver": rule["resolver"] or "Policy owner"}
    q = store.q1("SELECT * FROM batch_quantities WHERE revision_id=?", (revision_id,))
    if kind == "QUANTITY_PRESENT":
        if q is None or q["state"] == "missing" or q["requested_litres"] is None:
            return {**base, "outcome": "unknown", "source": "batch_quantities",
                    "actual": None,
                    "rationale": "No measured/estimated quantity is recorded."}
        min_l = params.get("min_litres")
        actual = q["requested_litres"]
        if min_l is not None:
            try:
                too_small = float(actual) < float(min_l)
            except (TypeError, ValueError):
                # Legacy/corrupt stored params (written before ADR 16 typed
                # validation): an incompatible basis blocks the stage as
                # unknown rather than crashing the evaluation (ADR 17).
                return {**base, "outcome": "unknown", "source": "batch_quantities",
                        "actual": actual,
                        "rationale": "Policy minimum uses an incompatible basis "
                                     "(min_litres is not numeric)."}
            if too_small:
                return {**base, "outcome": "failed", "source": "batch_quantities",
                        "actual": actual,
                        "rationale": f"Recorded quantity {actual} L is below the "
                                     f"policy minimum {min_l} L."}
        if q["state"] == "zero":
            return {**base, "outcome": "failed", "source": "batch_quantities",
                    "actual": actual, "rationale": "Recorded quantity is zero."}
        return {**base, "outcome": "satisfied", "source": "batch_quantities",
                "actual": {"litres": actual, "raw": q["requested_raw"],
                           "state": q["state"]},
                "rationale": "Quantity recorded with basis and state."}
    if kind == "PARTIES_READY":
        readiness = projects.readiness(store, batch["project_id"])
        return {**base,
                "outcome": "satisfied" if readiness["ready"] else "unknown",
                "source": "project_parties", "actual": readiness["blockers"],
                "rationale": ("All required parties resolved with delegation "
                              "evidence." if readiness["ready"] else
                              "Required party role or delegation is unresolved.")}
    if kind == "DECLARATIONS_COMPLETE":
        comp = cases.declaration_completeness(
            store, revision_id,
            reviewer_can_access_restricted=reviewer_can_access_restricted)
        codes = [b["code"] for b in comp["blockers"]]
        # ADR 12: the contractor (seal) view records a properly referenced
        # restricted disclosure as declared; the reviewer view (utility /
        # both) still requires server-derived access. Unknown components
        # and missing assertions block at every checklist.
        restricted_only = bool(codes) and all(
            c == "RESTRICTED_DISCLOSURE_INACCESSIBLE" for c in codes)
        if comp["complete"]:
            outcome, rationale = "satisfied", "Declarations complete."
        elif restricted_only and checklist == "contractor":
            outcome = "satisfied"
            rationale = ("Restricted disclosure recorded with reference; "
                         "authorised-reviewer access is still required to "
                         "satisfy this check at review.")
        else:
            outcome = "unknown"
            rationale = "Declaration completeness blocked (see actual)."
        return {**base, "outcome": outcome,
                "source": "batch_declarations",
                "actual": codes, "rationale": rationale}
    if kind == "CUSTODY_COMPLETE":
        comp = custody.custody_completeness(store, revision_id)
        return {**base, "outcome": "satisfied" if comp["complete"] else "unknown",
                "source": "custody_handoffs",
                "actual": comp["unresolved_sample_ids"],
                "rationale": ("Every sample has an acknowledged handoff."
                              if comp["complete"] else
                              "A sample rests on sender assertion only or has "
                              "no acknowledged receipt.")}
    if kind == "EVIDENCE_MANDATORY":
        matrix = params.get("required_matrix") or ""
        if not isinstance(matrix, str):
            matrix = str(matrix)  # legacy corrupt params: unmatched, not a crash
        # PR-58: a rule that names a rung requires every artefact it relies on to
        # have reached it; the level it saw comes back in `actual`.
        minimum_level = params.get("min_evidence_level") or None
        best = None
        below_level = None
        for ev in store.q("SELECT id FROM evidence_files WHERE "
                          "batch_revision_id=? ORDER BY created_at, id", (revision_id,)):
            mt = evidence.mandatory_evidence_test(store, actor, ev["id"],
                                                  required_matrix=matrix,
                                                  minimum_level=minimum_level)
            if mt["satisfied"]:
                return {**base, "outcome": "satisfied", "source": "evidence_files",
                        "actual": {"evidence_id": ev["id"], "matrix": matrix,
                                   "evidence_level": (mt.get("evidence_level") or {}).get("level"),
                                   "required_level": (mt.get("evidence_level") or {}).get("required_level")},
                        "rationale": "Cleared evidence with an in-scope official "
                                     "reference was verified."}
            codes = [b["code"] for b in mt["blockers"]]
            if "EVIDENCE_BELOW_REQUIRED_LEVEL" in codes:
                blocker = [b for b in mt["blockers"]
                           if b["code"] == "EVIDENCE_BELOW_REQUIRED_LEVEL"][0]
                below_level = below_level or blocker
                codes = [code for code in codes
                         if code != "EVIDENCE_BELOW_REQUIRED_LEVEL"]
            if "LAB_SCOPE_NOT_ESTABLISHED" in codes:
                best = "failed"
            elif best is None:
                best = "unknown"
        if best is None and below_level is None:
            return {**base, "outcome": "unknown", "source": "evidence_files",
                    "actual": None, "rationale": "No evidence file is linked "
                                                  "to this revision."}
        if best != "failed" and below_level is not None:
            return {**base, "outcome": "failed", "source": "evidence_files",
                    "actual": {"required_matrix": matrix,
                               "required_level": below_level["required_level"],
                               "evidence_level": below_level["evidence_level"],
                               "missing_rungs": below_level["missing_rungs"]},
                    "rationale": ("The evidence on this case has not reached the "
                                  f"level this rule requires "
                                  f"({below_level['required_level']}); it is at "
                                  f"{below_level['evidence_level']}. "
                                  f"{below_level['next_action']} would establish "
                                  "the next rung.")}
        return {**base, "outcome": best, "source": "evidence_files",
                "actual": {"required_matrix": matrix},
                "rationale": ("A verified certificate is out of scope for the "
                              "required matrix; the report is preserved but "
                              "cannot satisfy the mandatory test." if best == "failed"
                              else "No cleared, in-scope official reference is "
                                   "on record.")}
    if kind == "ROUTE_ASSESSMENT":
        row = store.q1(
            "SELECT a.* FROM route_assessments a "
            "JOIN authority_profile_versions v ON v.id=a.profile_version_id "
            "JOIN authority_profiles p ON p.id=v.profile_id "
            "WHERE p.project_id=? ORDER BY a.created_at DESC LIMIT 1",
            (batch["project_id"],))
        if not row:
            return {**base, "outcome": "unknown", "source": "route_assessments",
                    "actual": None, "rationale": "No route assessment exists."}
        status = row["status"]
        outcome = {"REQUIREMENTS_RECORDED": "satisfied", "HELD": "failed",
                   "REVIEW_REQUIRED": "unknown"}.get(status, "unknown")
        return {**base, "outcome": outcome, "source": "route_assessments",
                "actual": {"assessment_id": row["id"], "status": status},
                "rationale": f"Latest route assessment is {status}."}
    if kind == "MANUAL_ATTESTATION":
        field = params.get("attestation_field") or "measurement_source"
        val = q[field] if q and field in q.keys() else None
        return {**base, "outcome": "satisfied" if val else "unknown",
                "source": "batch_quantities", "actual": val,
                "rationale": (f"{field} is recorded." if val else
                              f"{field} is not recorded.")}
    raise AssertionError(f"unhandled evaluator {kind}")


def _route_for_project(store: Store, project_id) -> str:
    row = store.q1(
        "SELECT v.route FROM authority_profile_versions v "
        "JOIN authority_profiles p ON p.id=v.profile_id WHERE p.project_id=? "
        "ORDER BY v.version_no DESC LIMIT 1", (project_id,))
    return row["route"] if row else ""


_SEVERITY_RANK = {"prohibition": 0, "mandatory": 1, "advisory": 2}
_OUTCOME_RANK = {
    "prohibition": {"failed": 0, "unknown": 1, "inapplicable": 2, "satisfied": 3},
    "mandatory": {"unknown": 0, "failed": 1, "inapplicable": 2, "satisfied": 3},
    "advisory": {"failed": 0, "unknown": 1, "inapplicable": 2, "satisfied": 3},
}


def _precedence_key(result: dict):
    """PRD §06 evaluation precedence (ADR 17): prohibition first, then
    mandatory information (unknown) and deterministic requirements
    (failed), advisory last.  Presentation order only — every matched
    rule is always evaluated and kept."""
    sev = result.get("severity", "mandatory")
    return (_SEVERITY_RANK.get(sev, 1),
            _OUTCOME_RANK.get(sev, _OUTCOME_RANK["mandatory"]).get(
                result.get("outcome"), 4),
            result.get("rule_code", ""))


def run_checks(store: Store, actor: Actor, *, revision_id, stage="SUBMISSION",
               checklist="contractor", event_class=None, route=None,
               policy_key=None, as_of=None,
               reviewer_can_access_restricted=None) -> dict:
    # ``None`` (the HTTP/default path) derives restricted access from the
    # actor's grants server-side (PR-07, ADR 12); an explicit bool remains
    # available to trusted in-process callers only.
    stage = (stage or "SUBMISSION").upper()
    if stage not in STAGES:
        raise validation("stage is not recognised.", allowed=sorted(STAGES))
    checklist = (checklist or "shared").lower()
    if checklist not in CHECKLISTS | {"both"}:
        raise validation("checklist is not recognised.",
                         allowed=sorted(CHECKLISTS | {"both"}))
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    batch = cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "checks_run", project_id=batch["project_id"])
    if reviewer_can_access_restricted is None:
        reviewer_can_access_restricted = cases.actor_can_access_restricted(
            store, actor, revision_id)
    ev_class = event_class or rev["source"] or batch.get("event_purpose") or ""
    route_val = route if route is not None else _route_for_project(store, batch["project_id"])
    pol = active_policy(store, policy_key=policy_key, event_class=ev_class,
                        as_of=as_of)
    snapshot = _input_snapshot(store, revision_id)
    input_digest = sha256_hex(canonical_json({
        "revision_id": revision_id, "stage": stage, "checklist": checklist,
        "event_class": ev_class, "route": route_val,
        "quantity": snapshot["quantity"],
        "declarations": snapshot["declarations"],
        "declaration_assertion": snapshot["declaration_assertion"],
        "evidence": snapshot["evidence"],
        "custody_complete": snapshot["custody"]["complete"],
        "custody_unresolved": snapshot["custody"]["unresolved_sample_ids"]}))
    results: list[dict] = []
    blockers: list[dict] = []
    if pol is None:
        results.append({"rule_code": "MISSING_POLICY", "stage": stage,
                        "checklist": checklist, "severity": "mandatory",
                        "evaluator_kind": "POLICY_RESOLUTION",
                        "outcome": "unknown", "source": "policy_versions",
                        "actual": None, "rationale": MISSING_POLICY_MESSAGE,
                        "resolver": "Policy owner",
                        "clause_ref": "", "required_evidence": ""})
        blockers.append({"code": "MISSING_POLICY", "rule_code": "MISSING_POLICY",
                         "message": MISSING_POLICY_MESSAGE,
                         "responsible_owner": "Policy owner"})
        status = "blocked"
        pol_id = None
    else:
        rule_rows = [dict(r) for r in store.q(
            "SELECT * FROM policy_rules WHERE policy_version_id=? ORDER BY rule_code",
            (pol["id"],))]
        for rule in rule_rows:
            if rule["stage"] != stage:
                continue
            if checklist != "both" and rule["checklist"] not in (checklist, "shared"):
                continue
            params = json.loads(rule["params_json"] or "{}")
            result = _evaluate(store, actor, revision_id, batch, rule, params,
                               reviewer_can_access_restricted=
                               reviewer_can_access_restricted,
                               checklist=checklist)
            applies_ec = params.get("applies_event_class")
            applies_route = params.get("applies_route")
            if ((applies_ec and ev_class and applies_ec != ev_class)
                    or (applies_route and route_val and applies_route != route_val)):
                basis = params.get("applicability_basis", "")
                result.update({"outcome": "inapplicable",
                               "rationale": (f"Not applicable: {basis}" if basis
                                             else "Not applicable."),
                               "applicability_basis": basis})
            exc = _active_exception(store, revision_id, rule["rule_code"])
            if exc and rule["severity"] != "prohibition" and \
                    result["outcome"] in ("unknown", "failed"):
                result.update({"outcome": "satisfied", "excepted": True,
                               "exception_id": exc["id"],
                               "resolver": exc["authorised_by_person"],
                               "rationale": result["rationale"] +
                                            f" Authorised exception {exc['id']}: "
                                            f"{exc['reason']}"})
            results.append(result)
        if not results:
            # ADR 17: a resolved policy covering neither this stage nor
            # this checklist fails closed (missing-policy wording), never
            # a vacuous pass.
            results.append({"rule_code": "NO_APPLICABLE_RULES", "stage": stage,
                            "checklist": checklist, "severity": "mandatory",
                            "evaluator_kind": "POLICY_RESOLUTION",
                            "outcome": "unknown", "source": "policy_versions",
                            "actual": None, "rationale": MISSING_POLICY_MESSAGE,
                            "resolver": "Policy owner",
                            "clause_ref": "", "required_evidence": ""})
        results.sort(key=_precedence_key)
        blocking = [r for r in results
                    if r["severity"] in ("mandatory", "prohibition")
                    and r["outcome"] in ("unknown", "failed")]
        blockers = [{"code": "CHECK_BLOCKED", "rule_code": r["rule_code"],
                     "outcome": r["outcome"], "clause_ref": r.get("clause_ref", ""),
                     "message": r["rationale"],
                     "responsible_owner": r.get("resolver", "")}
                    for r in blocking]
        status = "blocked" if blocking else "pass"
        pol_id = pol["id"]
    unresolved_advisory = [r for r in results if r["severity"] == "advisory"
                           and r["outcome"] in ("unknown", "failed")]
    run_id = new_id("CHK")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO check_runs(id,revision_id,policy_version_id,policy_key,"
            "stage,checklist,event_class,route,input_digest,evaluator_version,"
            "status,results_json,blockers_json,input_snapshot_json,run_by_person,"
            "run_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, revision_id, pol_id, pol["policy_key"] if pol else (policy_key or ""),
             stage, checklist, ev_class, route_val, input_digest, EVALUATOR_VERSION,
             status, json.dumps(results, sort_keys=True),
             json.dumps(blockers, sort_keys=True),
             # ADR 16: retain the exact inputs evaluated, not just their digest.
             json.dumps(snapshot, sort_keys=True),
             actor.person_id, actor.acting_org_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="CHECKS_RUN", entity_type="check_run",
                           entity_id=run_id,
                           payload={"stage": stage, "checklist": checklist,
                                    "status": status,
                                    "policy_version_id": pol_id,
                                    "input_digest": input_digest})
    current = active_policy(store, policy_key=pol["policy_key"] if pol else policy_key,
                            event_class=ev_class, as_of=as_of) if pol else None
    return {"check_run_id": run_id, "revision_id": revision_id,
            "policy_version_id": pol_id,
            "policy_key": pol["policy_key"] if pol else (policy_key or ""),
            "stage": stage, "checklist": checklist, "event_class": ev_class,
            "route": route_val, "input_digest": input_digest,
            "evaluator_version": EVALUATOR_VERSION, "status": status,
            "blocked": status == "blocked", "results": results,
            "blockers": blockers, "unresolved_advisory": unresolved_advisory,
            "policy_current": bool(pol and current and current["id"] == pol["id"]),
            "created_at": now_iso()}


def _public_run(row: dict) -> dict:
    out = dict(row)
    out["results"] = json.loads(out.pop("results_json") or "[]")
    out["inputs"] = json.loads(out.pop("input_snapshot_json", "{}") or "{}")
    out["blockers"] = json.loads(out.pop("blockers_json") or "[]")
    out["unresolved_advisory"] = [r for r in out["results"]
                                  if r.get("severity") == "advisory"
                                  and r.get("outcome") in ("unknown", "failed")]
    return out


def get_run(store: Store, actor: Actor, run_id) -> dict:
    row = store.q1("SELECT * FROM check_runs WHERE id=?", (run_id,))
    if not row:
        raise concealed_not_found()
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (row["revision_id"],))
    cases.require_batch_access(store, actor, rev["batch_id"])
    out = _public_run(dict(row))
    out["policy_current"] = run_is_current(store, out)
    return out


def list_runs(store: Store, actor: Actor, revision_id, *, stage=None) -> list:
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    cases.require_batch_access(store, actor, rev["batch_id"])
    sql = "SELECT * FROM check_runs WHERE revision_id=?"
    params: list = [revision_id]
    if stage:
        sql += " AND stage=?"; params.append(stage.upper())
    sql += " ORDER BY created_at DESC, id DESC"
    runs = []
    for r in store.q(sql, params):
        out = _public_run(dict(r))
        out["policy_current"] = run_is_current(store, out)
        runs.append(out)
    return runs


def run_is_current(store: Store, run: dict) -> bool:
    """PR-11 reliance: an earlier run stays stored but stops being current
    once its policy version is superseded."""
    if not run.get("policy_version_id"):
        return False
    row = store.q1("SELECT status, effective_from, effective_to FROM "
                   "policy_versions WHERE id=?", (run["policy_version_id"],))
    if not row or row["status"] != "active":
        return False
    # ADR 16: "active" is necessary but not sufficient — a future-dated
    # version is not yet current, and a bounded incumbent stops being
    # current when its successor's interval begins.
    now = now_dt()
    lo = _bound(row["effective_from"])
    hi = _bound(row["effective_to"], is_end=True)
    return (lo is None or lo <= now) and (hi is None or hi >= now)
