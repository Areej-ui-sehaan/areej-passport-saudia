"""PR-17 Current status (and status snapshots).

A decision is a historical fact; reliance on it *now* is recomputed on every
read from verified instruments/decisions, the exact revision, the time
window, scope, policy, conditions, conflicts, allocation and freshness.
Precedence follows PRD §08 top-down and every applicable reason is returned.
A snapshot endpoint freezes the computed answer at creation time — a saved
snapshot describes its creation-time view and is marked superseded once the
audit head or scope epochs move past it.  Evaluation is read-only: it never
mints new check runs or assessments.
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

from . import cases, holds as holdsvc, projects
from .auth import Actor
from .db import Store
from .errors import concealed_not_found, validation
from .quantities import parse_volume, litres_to_str
from .util import new_id, now_iso, now_dt, parse_instant, iso_z, canonical_json, sha256_hex

FRESHNESS_SECONDS = 30
INTERNAL_ROUTES = {"INTERNAL_ETP", "PERMITTED_REUSE", "RETAINED"}


def _reason(code, message, **extra):
    out = {"code": code, "message": message}
    out.update(extra)
    return out


def _parse_cap(raw):
    if raw is None or str(raw).strip() == "":
        return None
    text = str(raw).strip()
    try:
        vol = parse_volume(text if any(c.isalpha() for c in text) else f"{text} L")
    except Exception:
        return None
    if vol.is_rate or vol.litres is None:
        return None
    return vol.litres


def _bound(raw, *, is_end=False):
    """Window bound -> instant (ADR 22; mirrors ADR 21 semantics):
    instants pass through parse_instant, date bounds are whole days —
    `from` at 00:00 UTC, `to` exclusive at next midnight.  Decisions
    recorded with date bounds (PR-16) must compute, not crash, here."""
    if not raw:
        return None
    text = str(raw)
    if "T" in text:
        return parse_instant(text, "window_bound")
    d = date.fromisoformat(text)
    if is_end:
        d = d + timedelta(days=1)
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


def _latest_assessment(store: Store, project_id):
    row = store.q1(
        "SELECT a.* FROM route_assessments a "
        "JOIN authority_profile_versions v ON v.id=a.profile_version_id "
        "JOIN authority_profiles p ON p.id=v.profile_id "
        "WHERE p.project_id=? ORDER BY a.created_at DESC, a.rowid DESC LIMIT 1",
        (project_id,))
    if not row:
        return None
    out = dict(row)
    out["dimensions"] = json.loads(out.pop("dimensions_json") or "{}")
    out["reasons"] = json.loads(out.pop("reasons_json") or "[]")
    return out


def _direct_contact(ctx: dict) -> dict:
    prof = ctx.get("profile") or {}
    route = prof.get("official_channel") or ""
    return {
        "action": "Use the site-approved direct contact procedure now.",
        "route": route or "Site-approved direct contact (see official channel on the authority profile).",
        "suspension_scope": prof.get("suspension_scope") or "",
        "note": "The application cannot close a valve or confirm physical cessation.",
    }


def compute_status(store: Store, actor: Actor, batch_id, *, revision_id=None,
                   as_of=None, event_class="", source_available=True,
                   clock_uncertain=False, history_gap=False) -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    as_of_dt = parse_instant(as_of, "as_of") if isinstance(as_of, str) else (as_of or now_dt())
    rev_row = None
    if revision_id:
        rev_row = store.q1("SELECT * FROM batch_revisions WHERE id=? AND batch_id=?",
                           (revision_id, batch_id))
        if not rev_row:
            raise concealed_not_found()
    else:
        rev_row = store.q1("SELECT * FROM batch_revisions WHERE batch_id=? "
                           "ORDER BY revision_no DESC LIMIT 1", (batch_id,))
    selected_revision_id = rev_row["id"] if rev_row else None
    current_revision_no = batch.get("current_revision_no") or 0
    superseded_revision = bool(rev_row and rev_row["revision_no"] != current_revision_no)
    ctx = holdsvc.batch_context(store, batch, selected_revision_id)
    profile = ctx.get("profile") or {}
    route = profile.get("route") or ""

    held: list[dict] = []
    unverified: list[dict] = []
    refused: list[dict] = []
    review: list[dict] = []
    conditions: list[dict] = []
    future: list[dict] = []
    expired: list[dict] = []

    covering = holdsvc.covering_holds(store, batch, revision_id=selected_revision_id,
                                      at=as_of_dt, ctx=ctx)
    for h in covering:
        stype, sid = holdsvc.effective_scope(h)
        held.append(_reason(
            "PROTECTIVE_HOLD_ACTIVE",
            "An unresolved protective hold covers this scope; do not rely on a positive status.",
            hold_id=h["id"], scope_type=stype, scope_id=sid, kind=h["kind"],
            source=h["source"], occurred_at=h.get("occurred_at"),
            effective_from=h.get("effective_from"),
            confirmation_status=h["confirmation_status"],
            scope_uncertain=bool(h["scope_uncertain"])))
    if h_uncertain := [h for h in covering if h.get("programme_flagged")]:
        held.append(_reason("PARENT_PROGRAMME_FLAGGED_FOR_SCOPE_REVIEW",
                            "Hold scope is uncertain; the parent programme is flagged for urgent review.",
                            hold_ids=[h["id"] for h in h_uncertain]))

    assessment = _latest_assessment(store, batch["project_id"])
    assessment_status = assessment["status"] if assessment else None
    if assessment_status == "HELD":
        held.append(_reason("VERIFIED_PROHIBITION",
                            "The current authority assessment is HELD by a verified prohibition.",
                            assessment_id=assessment["id"]))
    if assessment:
        codes = {r.get("code") for r in assessment.get("reasons", [])}
        if "CONFLICTING_FINDINGS" in codes:
            review.append(_reason("CONFLICTING_EVIDENCE",
                                  "Conflicting scope findings exist for an applicable instrument.",
                                  assessment_id=assessment["id"]))

    # ---- freshness / source availability (priority 2)
    if not source_available:
        unverified.append(_reason("SOURCE_UNAVAILABLE",
                                  "An authoritative source cannot be checked; last-known restrictions are preserved."))
    if clock_uncertain:
        unverified.append(_reason("CLOCK_UNCERTAIN",
                                  "The local clock cannot be trusted for window evaluation."))
    if history_gap:
        unverified.append(_reason("HISTORY_GAP",
                                  "An unresolved gap exists in the referenced history."))
    sess = None
    if getattr(actor, "session_id", None):
        sess = store.q1("SELECT * FROM sessions WHERE id=?", (actor.session_id,))
    if sess and (sess["revoked_at"] or parse_instant(sess["expires_at"], "expires_at") <= as_of_dt):
        unverified.append(_reason("SESSION_STALE",
                                  "The session is stale or revoked; reauthenticate and refresh."))
    if not store.verify_chain():
        unverified.append(_reason("AUDIT_CHAIN_BROKEN",
                                  "The signed history does not verify; reconcile before reliance."))

    # ---- decisions for the exact revision (and other revisions, as history)
    decisions = [dict(r) for r in store.q(
        "SELECT * FROM decisions WHERE revision_id=? "
        "ORDER BY created_at, rowid",
        (selected_revision_id,))] if selected_revision_id else []
    for d in decisions:
        d["conditions"] = json.loads(d.pop("conditions_json") or "[]")
        d["is_authorisation"] = bool(d["is_authorisation"])
    other_decisions = [dict(r) for r in store.q(
        "SELECT * FROM decisions WHERE revision_id IN (SELECT id FROM batch_revisions "
        "WHERE batch_id=?) AND revision_id<>? ORDER BY created_at, rowid",
        (batch_id, selected_revision_id or ""))]
    # PRD §14: "a later decision references the previous one and carries its
    # own authority".  A decision that a later one names as superseded stops
    # carrying the case; the chain (previous → successor) stays in the record.
    superseded_ids = {d.get("supersedes_decision_id")
                      for d in decisions + other_decisions
                      if d.get("supersedes_decision_id")}
    successor_of = {d["supersedes_decision_id"]: d["id"]
                    for d in decisions + other_decisions
                    if d.get("supersedes_decision_id")}
    # The successor may sit on a newer revision of the same batch, so the chain
    # is read across the batch's revisions, not just the selected one.
    superseded_decisions = [d for d in decisions + other_decisions
                            if d["id"] in superseded_ids]
    for d in superseded_decisions:
        d["_superseded_by"] = successor_of.get(d["id"])
    verified = [d for d in decisions if d["verification_status"] == "verified"
                and d["id"] not in superseded_ids]
    # §01/§14: a withdrawal is its own signed record and the only thing that
    # un-seats an authorisation.  Only a *verified* withdrawal counts, so an
    # unverified claim about an issuer's act changes nothing.
    withdrawals = [dict(r) for r in store.q(
        "SELECT * FROM decision_withdrawals WHERE revision_id=? AND "
        "verification_status='verified' ORDER BY created_at, rowid",
        (selected_revision_id,))] if selected_revision_id else []
    withdrawn_ids = {w["decision_id"]: w for w in withdrawals}
    auth_decisions = [d for d in verified if d.get("is_authorisation")]
    withdrawn_auth = [d for d in auth_decisions if d["id"] in withdrawn_ids]
    auth_decisions = [d for d in auth_decisions if d["id"] not in withdrawn_ids]
    for d in withdrawn_auth:
        w = withdrawn_ids[d["id"]]
        review.append(_reason(
            "EXTERNAL_AUTHORISATION_WITHDRAWN",
            "The issuing authority has withdrawn this authorisation; a fresh "
            "basis must be recorded before the case can be relied upon.",
            decision_id=d["id"], withdrawal_id=w["id"],
            withdrawal_ref=w["withdrawal_ref"],
            effective_from=w["effective_from"]))
    refusal_decisions = [d for d in verified
                         if d["intent"] in {"REFUSAL", "DIVERSION"}]
    # A later verified authorisation supersedes an earlier refusal/diversion.
    latest_auth_at = max((d.get("verified_at") or "" for d in auth_decisions), default="")
    live_refusals = [d for d in refusal_decisions
                     if (d.get("verified_at") or "") >= latest_auth_at] if auth_decisions else refusal_decisions
    for d in live_refusals:
        refused.append(_reason("EXTERNAL_REFUSAL_OR_DIVERSION",
                               f"A verified {d['intent'].lower()} decision covers the exact proposal.",
                               decision_id=d["id"], intent=d["intent"],
                               external_ref=d.get("external_ref") or ""))
    if other_decisions and auth_decisions == [] and not live_refusals:
        review.append(_reason("DECISION_FOR_SUPERSEDED_REVISION",
                              "Verified decisions exist only for another revision; they do not carry to this exact revision."))
    if superseded_revision:
        review.append(_reason("SUPERSEDED_SCOPE",
                              "The requested revision was superseded; its scope no longer supports current reliance.",
                              revision_no=rev_row["revision_no"] if rev_row else None,
                              current_revision_no=current_revision_no))

    # ---- scope / route / policy applicability (priority 4)
    if not route or route == "UNRESOLVED":
        review.append(_reason("ROUTE_NOT_CONFIRMED",
                              "No confirmed route is recorded; a positive status cannot be reached."))
    applicable_auth = []
    for d in auth_decisions:
        point_ok = True
        if d.get("point_ref") and profile.get("point") and d["point_ref"] != profile["point"]:
            point_ok = False
            review.append(_reason("POINT_MISMATCH",
                                  "The verified authorisation identifies a different receiving point.",
                                  decision_id=d["id"], decision_point=d["point_ref"],
                                  proposal_point=profile["point"]))
        if point_ok:
            applicable_auth.append(d)
    if not auth_decisions and not live_refusals:
        # No event decision: a fully satisfied assessment can still supply a
        # standing basis (or an internal disposition for internal routes).
        if not (assessment_status == "REQUIREMENTS_RECORDED"):
            review.append(_reason("NO_VERIFIED_BASIS",
                                  "No verified basis for a required decision is on record for this exact scope."))
    elif auth_decisions and not applicable_auth and not live_refusals:
        review.append(_reason("NO_APPLICABLE_VERIFIED_DECISION",
                              "No verified authorisation applies to this exact scope."))

    # Standing/instrument basis: the assessment must satisfy the site
    # dimension (§20: without the O-2-style scope finding, blocked regardless
    # of an A-6-style letter).  With an applicable event decision the
    # remaining dimensions may be supplied by that decision, but a missing
    # site dimension still blocks positive reliance.
    dims = (assessment or {}).get("dimensions") or {}
    site_satisfied = assessment_status == "REQUIREMENTS_RECORDED" or \
        (dims.get("site") or {}).get("outcome") == "SATISFIED"
    if applicable_auth and not site_satisfied:
        review.append(_reason("STREAM_SCOPE_UNRESOLVED",
                              "The site/stream scope basis is unresolved; an authorisation letter alone does not cure it.",
                              assessment_id=assessment["id"] if assessment else None))
    if assessment_status == "REVIEW_REQUIRED" and not applicable_auth:
        review.append(_reason("ASSESSMENT_REVIEW_REQUIRED",
                              "The latest route assessment requires review for this scope.",
                              assessment_id=assessment["id"]))

    ev_class = event_class or (ctx["event_classes"][0] if ctx["event_classes"] else "") or \
        batch.get("event_purpose") or ""
    pol = None
    try:
        from . import policies as policysvc
        # Bound-respecting resolution only (ADR 22): a future-effective
        # version must never become current through a fallback scan.
        pol = policysvc.active_policy(store, event_class=ev_class,
                                      as_of=as_of_dt)
    except Exception:
        pol = None
    if pol is None:
        review.append(_reason("NO_ACTIVE_POLICY",
                              "No active policy version covers this event class at the evaluation time."))
    # Latest COVERAGE/SUBMISSION run for the exact revision, if any.
    latest_run = None
    if selected_revision_id:
        run_row = store.q1(
            "SELECT * FROM check_runs WHERE revision_id=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (selected_revision_id,))
        if run_row:
            latest_run = dict(run_row)
            latest_run["results"] = json.loads(latest_run.pop("results_json") or "[]")
            if pol and latest_run.get("policy_version_id") and \
                    latest_run["policy_version_id"] != pol["id"]:
                prow = store.q1("SELECT status FROM policy_versions WHERE id=?",
                                (latest_run["policy_version_id"],))
                if prow and prow["status"] != "active":
                    review.append(_reason("POLICY_SUPERSEDED",
                                          "The check run relied on a superseded policy version.",
                                          check_run_id=latest_run["id"]))
            if latest_run.get("policy_version_id") is None:
                review.append(_reason("CHECKS_BLOCKED_NO_POLICY",
                                      "The latest check run had no policy basis.",
                                      check_run_id=latest_run["id"]))
            elif latest_run["status"] == "blocked" and applicable_auth:
                # A blocked run alongside an applicable decision surfaces as
                # open prerequisites (priority 5), not a silent pass.
                conditions.append(_reason("MANDATORY_CHECKS_BLOCKED",
                                          "Mandatory checks remain blocked for this exact revision.",
                                          check_run_id=latest_run["id"]))

    # ---- conditions, future, expiry/exhaustion for applicable authorisations
    selected_decision = None
    unmet_conditions: list[dict] = []
    cap_litres = None
    covered_litres = Decimal(0)
    for d in applicable_auth:
        unmet = [c for c in d.get("conditions", []) if not c.get("met")]
        for c in unmet:
            conditions.append(_reason("CONDITION_OPEN",
                                      f"Mandatory condition {c.get('code')} remains open.",
                                      decision_id=d["id"], condition=c.get("code"),
                                      description=c.get("description")))
        start = _bound(d.get("effective_from"))
        end = _bound(d.get("effective_to"), is_end=True)
        if start and as_of_dt < start:
            future.append(_reason("AUTHORISATION_STARTS_IN_FUTURE",
                                  "The confirmed authorisation window has not yet begun.",
                                  decision_id=d["id"],
                                  effective_from=d.get("effective_from"),
                                  effective_to=d.get("effective_to")))
        if end and as_of_dt >= end:  # exclusive end (§08/PR-17)
            expired.append(_reason("AUTHORISATION_WINDOW_EXPIRED",
                                   "The confirmed authorisation window ended (exclusive end).",
                                   decision_id=d["id"],
                                   effective_from=d.get("effective_from"),
                                   effective_to=d.get("effective_to")))
        cap = _parse_cap(d.get("quantity_basis"))
        if cap is None and selected_revision_id:
            qrow = store.q1("SELECT requested_litres FROM batch_quantities WHERE revision_id=?",
                            (selected_revision_id,))
            cap = _parse_cap(qrow["requested_litres"]) if qrow else None
        if cap is not None:
            cap_litres = cap if cap_litres is None else max(cap_litres, cap)
            selected_decision = d
        elif selected_decision is None:
            selected_decision = d
    if applicable_auth and cap_litres is not None:
        # Covered quantity: effective external executions begun by as_of.
        superseded = {r["correction_of_id"] for r in store.q(
            "SELECT correction_of_id FROM execution_reports WHERE batch_id=? "
            "AND correction_of_id IS NOT NULL", (batch_id,))}
        total = Decimal(0)
        for er in store.q("SELECT * FROM execution_reports WHERE batch_id=?", (batch_id,)):
            if er["id"] in superseded:
                continue
            if er["bucket"] in {"NETWORK_MOVEMENT", "OFF_SITE_ACCEPTED", "OFF_SITE_DISPATCHED"}:
                try:
                    if parse_instant(er["started_at"], "started_at") <= as_of_dt:
                        total += Decimal(er["quantity_litres"])
                except Exception:
                    total += Decimal(er["quantity_litres"])
        covered_litres = total
        if covered_litres >= cap_litres and cap_litres > 0:
            expired.append(_reason("AUTHORISED_QUANTITY_EXHAUSTED",
                                   "The covered quantity is exhausted by recorded actuals.",
                                   authorised_litres=litres_to_str(cap_litres),
                                   covered_litres=litres_to_str(covered_litres)))

    # ---- choose the leading status (PRD §08, top-down)
    all_reasons = held + unverified + refused + review + conditions + future + expired
    basis_label = None
    if held:
        leading = "HELD"
    elif unverified:
        leading = "UNVERIFIED"
    elif refused:
        leading = "REFUSED_OR_DIVERTED"
    elif review:
        leading = "REVIEW_REQUIRED"
    elif conditions:
        leading = "CONDITIONS_OPEN"
    elif future:
        leading = "FUTURE"
    elif expired:
        leading = "EXPIRED_OR_EXHAUSTED"
    elif applicable_auth:
        leading = "EXTERNAL_AUTHORIZATION_ON_FILE"
        basis_label = "Event-specific decision verified"
    elif assessment_status == "REQUIREMENTS_RECORDED" and route in INTERNAL_ROUTES:
        leading = "INTERNAL_DISPOSITION_RECORDED"
        basis_label = "Internal disposition recorded"
    elif assessment_status == "REQUIREMENTS_RECORDED" and route and route != "UNRESOLVED":
        dest_mode = (dims.get("destination") or {}).get("mode")
        leading = "EXTERNAL_AUTHORIZATION_ON_FILE"
        basis_label = "Event-specific decision verified" \
            if dest_mode == "EVENT_SPECIFIC_DECISION" else "Standing basis verified"
    else:
        leading = "REVIEW_REQUIRED"
        if not any(r["code"] == "NO_VERIFIED_BASIS" for r in review):
            all_reasons.append(_reason("NO_VERIFIED_BASIS",
                                       "No verified basis for a required decision is on record for this exact scope."))
            review.append(all_reasons[-1])

    # ---- confirmation provenance
    confirmations = []
    for d in applicable_auth + live_refusals:
        if d.get("verified_at"):
            confirmations.append((d["verified_at"], d.get("external_ref") or d["id"],
                                  f"decision {d['id']}"))
    if assessment and assessment.get("created_at"):
        confirmations.append((assessment["created_at"], assessment["id"],
                              f"route assessment {assessment['id']}"))
    for h in covering:
        if h.get("confirmed_at"):
            confirmations.append((h["confirmed_at"], h.get("confirmation_ref") or h["id"],
                                  f"hold confirmation {h['id']}"))
    confirmations.sort()
    last_confirmation_at, last_confirmation_source = (confirmations[-1][0], confirmations[-1][1]) \
        if confirmations else (None, None)

    histories = _histories(store, batch, selected_revision_id, leading, applicable_auth,
                           live_refusals, assessment_status, route)
    epochs = holdsvc.current_epochs(store, holdsvc.candidate_tuples(ctx))
    audit_head = store.q1("SELECT COALESCE(MAX(seq),0) AS n FROM audit_events")["n"]
    remaining = None
    if cap_litres is not None:
        remaining = litres_to_str(max(cap_litres - covered_litres, Decimal(0)))
    # PR-54 / §31: whether a *current* decision may be displayed at all.  The EHS
    # owner's default is "historical replay only, no current decision display", so
    # the status surface asks the register rather than assuming it may present a
    # current decision.  Imported here, not at module scope, because the register
    # reads the rendered pages (and the pages read this module's labels).
    from . import pilot_signoff as _signoff
    display = _signoff.display_gate(store, actor, batch["project_id"])
    out = {
        "batch_id": batch_id,
        "revision_id": selected_revision_id,
        "revision_no": rev_row["revision_no"] if rev_row else None,
        "current_revision_no": current_revision_no,
        "project_id": batch["project_id"],
        "receiving_point": profile.get("point") or "",
        "route": route,
        "status": leading,
        "basis_label": basis_label,
        "reasons": all_reasons,
        "reason_codes": [r["code"] for r in all_reasons],
        "histories": histories,
        "last_confirmation_at": last_confirmation_at,
        "last_confirmation_source": last_confirmation_source,
        "direct_contact": _direct_contact(ctx),
        "next_responsible_person_id": batch.get("responsible_person_id"),
        "covering_holds": [h["id"] for h in covering],
        "decisions": {"applicable_authorisations": [d["id"] for d in applicable_auth],
                      "refusals_or_diversions": [d["id"] for d in live_refusals],
                      "superseded": [{"decision_id": d["id"],
                                      "superseded_by": d.get("_superseded_by")}
                                     for d in superseded_decisions],
                      "selected_decision_id": selected_decision["id"] if selected_decision else None},
        "authorised_litres": litres_to_str(cap_litres) if cap_litres is not None else None,
        "covered_litres": litres_to_str(covered_litres),
        "remaining_allocation_litres": remaining,
        "policy_version_id": pol["id"] if pol else None,
        "event_class": ev_class,
        "assessment_status": assessment_status,
        "scope_epochs": epochs,
        "audit_head_seq": audit_head,
        "as_of": iso_z(as_of_dt),
        "is_snapshot": False,
        "expires_at": iso_z(as_of_dt + timedelta(seconds=FRESHNESS_SECONDS)),
        "meaning": ("Current reliance is derived now; underlying decisions remain "
                    "historical facts. This status does not direct equipment operation."),
        "display_mode": display["mode"],
        "current_decision_display": display,
        "presented_as": display["present_as"],
    }
    return out


def _histories(store: Store, batch, revision_id, leading, applicable_auth,
               live_refusals, assessment_status, route) -> dict:
    # Passport history
    sub = store.q1("SELECT status FROM submissions WHERE revision_id=?",
                   (revision_id,)) if revision_id else None
    passport = "draft"
    if sub:
        passport = "submitted" if sub["status"] in {"sealed", "dispatched"} else sub["status"]
    cur_no = batch.get("current_revision_no") or 0
    rev = store.q1("SELECT revision_no FROM batch_revisions WHERE id=?", (revision_id,)) if revision_id else None
    if rev and rev["revision_no"] != cur_no:
        passport = "superseded"
    if batch.get("status") == "closed":
        passport = "closed"
    # Decision history
    if live_refusals:
        decision_hist = "refused"
    elif applicable_auth:
        unmet = any(not c.get("met") for d in applicable_auth for c in d.get("conditions", []))
        decision_hist = "conditional" if unmet else "authorised externally"
    else:
        decision_hist = "pending"
    # Reliance history
    reliance = {"HELD": "held", "UNVERIFIED": "unverified",
                "EXPIRED_OR_EXHAUSTED": "expired"}.get(leading)
    if reliance is None:
        reliance = "current record on file" if leading in {
            "EXTERNAL_AUTHORIZATION_ON_FILE", "INTERNAL_DISPOSITION_RECORDED"} else "unverified"
    # Disposition history
    n_exec = store.q1("SELECT COUNT(*) AS n FROM execution_reports WHERE batch_id=?",
                      (batch["id"],))["n"]
    closeout = store.q1("SELECT outcome FROM closeout_runs WHERE batch_id=? "
                        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (batch["id"],))
    open_disputes = store.q1("SELECT COUNT(*) AS n FROM disputes WHERE batch_id=? AND "
                             "status IN ('open','under_review')", (batch["id"],))["n"]
    if open_disputes:
        disposition = "disputed"
    elif closeout and closeout["outcome"] == "COMPLETE":
        disposition = "reconciled"
    elif closeout and closeout["outcome"] == "EXCEPTION_CLOSED":
        disposition = "exception_closed"
    elif live_refusals and n_exec == 0:
        disposition = "diverted"
    elif n_exec:
        disposition = "partial"
    else:
        disposition = "unreported"
    return {"passport": passport, "decision": decision_hist,
            "reliance": reliance, "disposition": disposition}


def list_statuses(store: Store, actor: Actor, *, project_id=None, as_of=None,
                  event_class="") -> list:
    rows = store.q("SELECT * FROM batches ORDER BY created_at, rowid")
    out = []
    for b in rows:
        if project_id and b["project_id"] != project_id:
            continue
        try:
            st = compute_status(store, actor, b["id"], as_of=as_of, event_class=event_class)
        except concealed_not_found:
            continue
        out.append({"batch_id": st["batch_id"], "revision_id": st["revision_id"],
                    "status": st["status"], "reason_codes": st["reason_codes"],
                    "as_of": st["as_of"], "expires_at": st["expires_at"],
                    "display_mode": st["display_mode"]})
    return out


# ------------------------------------------------------------------ snapshots
def create_snapshot(store: Store, actor: Actor, batch_id, *, revision_id=None,
                    as_of=None, event_class="", source_available=True,
                    clock_uncertain=False, history_gap=False) -> dict:
    status = compute_status(store, actor, batch_id, revision_id=revision_id, as_of=as_of,
                            event_class=event_class, source_available=source_available,
                            clock_uncertain=clock_uncertain, history_gap=history_gap)
    snap_id = new_id("SNP")
    digest = sha256_hex(canonical_json(status))
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO status_snapshots(id,batch_id,revision_id,project_id,status,"
            "as_of,audit_head_seq,status_json,digest,created_by_person,created_by_org,"
            "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (snap_id, batch_id, status["revision_id"], status["project_id"],
             status["status"], status["as_of"], status["audit_head_seq"],
             json.dumps(status, sort_keys=True), digest, actor.person_id,
             actor.acting_org_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=status["project_id"], actor_person_id=actor.person_id,
                           action="STATUS_SNAPSHOT_CREATED", entity_type="status_snapshot",
                           entity_id=snap_id,
                           payload={"status": status["status"], "digest": digest})
        # The snapshot is current as of its own creation event, not superseded by it.
        head = conn.execute("SELECT COALESCE(MAX(seq),0) AS n FROM audit_events").fetchone()["n"]
        conn.execute("UPDATE status_snapshots SET audit_head_seq=? WHERE id=?",
                     (head, snap_id))
    return get_snapshot(store, actor, snap_id)


def _public_snapshot(store: Store, row) -> dict:
    out = dict(row)
    snap = json.loads(out.pop("status_json") or "{}")
    head = store.q1("SELECT COALESCE(MAX(seq),0) AS n FROM audit_events")["n"]
    out["snapshot_status"] = snap
    out["snapshot_status_code"] = snap.get("status")
    out["is_snapshot"] = True
    out["snapshot_only_describes_creation_time"] = True
    out["superseded"] = head > out["audit_head_seq"]
    out["current_audit_head_seq"] = head
    return out


def get_snapshot(store: Store, actor: Actor, snapshot_id) -> dict:
    row = store.q1("SELECT * FROM status_snapshots WHERE id=?", (snapshot_id,))
    if not row:
        raise concealed_not_found()
    cases.require_batch_access(store, actor, row["batch_id"])
    return _public_snapshot(store, dict(row))


def list_snapshots(store: Store, actor: Actor, batch_id) -> list:
    cases.require_batch_access(store, actor, batch_id)
    return [_public_snapshot(store, dict(r)) for r in store.q(
        "SELECT * FROM status_snapshots WHERE batch_id=? "
        "ORDER BY created_at, rowid",
        (batch_id,))]
