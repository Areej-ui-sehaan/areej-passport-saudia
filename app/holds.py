"""PR-18 Protective holds and PR-19 escalation notices.

A concern recorded by a scoped user imposes a protective hold *immediately*;
confirmation, issuer, scope correction, acknowledgement, field cessation,
formal-notice reconciliation and release are separate later facts (§12).
Holding is additive (invariant 3): releasing one hold never releases another,
and the original scope is preserved beside any corrected scope.  Scope
epochs advance on every hold transition so a screen holding an older status
response can tell that it is stale (§18).  Escalation tracks dispatch,
delivery, acknowledgement, backup and formal-notice reconciliation as
independent transitions — e-mail delivery is never acknowledgement, and a
support ticket is never official notice.
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta, timezone

from . import auth, cases, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_iso, parse_instant, iso_z

SCOPE_ALIASES = {
    "batch": "BATCH", "case": "BATCH", "BATCH": "BATCH",
    "project": "PROJECT", "PROJECT": "PROJECT",
    "point": "POINT", "connection": "POINT", "POINT": "POINT",
    "event_class": "EVENT_CLASS", "event": "EVENT_CLASS", "EVENT_CLASS": "EVENT_CLASS",
    "programme": "PROGRAMME", "program": "PROGRAMME", "PROGRAMME": "PROGRAMME",
    "authority": "AUTHORITY", "AUTHORITY": "AUTHORITY",
}
HOLD_KINDS = {"concern", "reported_direction", "written_notice", "prohibition",
              "revocation"}
HOLD_SOURCES = {"call", "verbal", "written", "email", "in_person", "portal",
                "other"}
DIRECT_CHANNELS = {"phone", "call", "in_person", "portal", "formal_notice",
                   "direct"}
ACK_METHODS = DIRECT_CHANNELS
TERMINAL_HOLD_STATUSES = {"released", "cleared_mistaken"}
PROGRAMME_FLAG_NAMES = {"PARENT_PROGRAMME_FLAGGED",
                        "PROGRAMME_SCOPE_NOT_PERMITTED_SCOPED_DOWN"}


def _bound_instant(raw, field, *, is_end=False):
    """Hold time bound -> instant (ADR 23; ADR 21 whole-day semantics):
    instants pass through parse_instant; date bounds are whole days —
    `from`/`occurred_at` at 00:00 UTC, `to` exclusive at next midnight."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    text = str(raw)
    if "T" in text:
        return parse_instant(text, field)
    try:
        d = date.fromisoformat(text)
    except ValueError:
        raise validation(f"{field} must be an ISO-8601 instant or date.",
                         missing_field=field)
    if is_end:
        d = d + timedelta(days=1)
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


def _resolve_party_refs(store: Store, person_id=None, org_id=None, *,
                        person_field="issuer_person_id",
                        org_field="issuer_org_id"):
    """Named parties must resolve (ADR 23, mirroring ADR 21): an existing
    organisation, an active person, and active membership when both are
    supplied.  Free-text refs (issuer_ref) remain the unstructured path."""
    if org_id and store.q1("SELECT id FROM organisations WHERE id=?",
                           (org_id,)) is None:
        raise validation(f"{org_field} does not resolve to an organisation.",
                         code="ORG_UNKNOWN", **{org_field: org_id})
    if person_id:
        person = store.q1("SELECT status FROM persons WHERE id=?", (person_id,))
        if not person or person["status"] != "active":
            raise validation(f"{person_field} does not resolve to an "
                             "active person.", code="PERSON_UNRESOLVED",
                             **{person_field: person_id})
        if org_id and store.q1(
                "SELECT id FROM memberships WHERE person_id=? "
                "AND organisation_id=? AND status='active'",
                (person_id, org_id)) is None:
            raise validation(f"{person_field} is not an active member of "
                             f"{org_field}.", code="PERSON_ORG_MISMATCH",
                             **{person_field: person_id, org_field: org_id})


def _require_not_terminal(hold: dict):
    """Released holds are history: lifecycle transitions refuse (ADR 23)."""
    if hold["status"] in TERMINAL_HOLD_STATUSES:
        raise validation("This hold was already released; its history is "
                         "preserved and lifecycle transitions are closed.",
                         code="HOLD_ALREADY_RELEASED", hold_id=hold["id"])


def _programme_flagged_value(flags) -> int:
    return 1 if (PROGRAMME_FLAG_NAMES & set(flags)) else 0


# ------------------------------------------------------------------- epochs
def _bump_epochs(conn, tuples, when=None):
    when = when or now_iso()
    seen = set()
    for scope_type, scope_id in tuples:
        if not scope_id:
            continue
        key = (scope_type, str(scope_id))
        if key in seen:
            continue
        seen.add(key)
        conn.execute(
            "INSERT INTO scope_epochs(scope_type, scope_id, epoch, updated_at) "
            "VALUES(?,?,1,?) ON CONFLICT(scope_type, scope_id) "
            "DO UPDATE SET epoch=epoch+1, updated_at=excluded.updated_at",
            (key[0], key[1], when))


def current_epochs(store: Store, tuples) -> dict:
    out = {}
    for scope_type, scope_id in tuples:
        if not scope_id:
            continue
        key = f"{scope_type}:{scope_id}"
        if key in out:
            continue
        row = store.q1("SELECT epoch FROM scope_epochs WHERE scope_type=? AND scope_id=?",
                       (scope_type, str(scope_id)))
        out[key] = row["epoch"] if row else 0
    return out


# ------------------------------------------------------------------ context
def batch_context(store: Store, batch: dict, revision_id=None) -> dict:
    """Candidate scope tuples a status/hold resolution must consider."""
    project = store.q1("SELECT * FROM projects WHERE id=?", (batch["project_id"],))
    profiles = [dict(r) for r in store.q(
        "SELECT p.id AS profile_id, p.programme AS programme, v.receiving_point AS point, "
        "v.route AS route, v.official_channel AS official_channel, "
        "v.suspension_scope AS suspension_scope, v.id AS version_id "
        "FROM authority_profiles p JOIN authority_profile_versions v ON v.profile_id=p.id "
        "WHERE p.project_id=? ORDER BY v.version_no DESC", (batch["project_id"],))]
    points = {p["point"] for p in profiles if p.get("point")}
    if revision_id:
        for a in store.q("SELECT external_id FROM batch_assets WHERE revision_id=? "
                         "AND asset_type='POINT'", (revision_id,)):
            points.add(a["external_id"])
    event_classes = set()
    if batch.get("event_purpose"):
        event_classes.add(batch["event_purpose"])
    for r in store.q("SELECT DISTINCT event_class FROM check_runs WHERE revision_id IN "
                     "(SELECT id FROM batch_revisions WHERE batch_id=?) AND event_class<>''",
                     (batch["id"],)):
        event_classes.add(r["event_class"])
    authorities = {p["profile_id"] for p in profiles if p.get("profile_id")}
    if project:
        authorities.add(project["created_by_org"])
    for d in store.q("SELECT DISTINCT issuer_org_id FROM decisions WHERE revision_id IN "
                     "(SELECT id FROM batch_revisions WHERE batch_id=?)", (batch["id"],)):
        authorities.add(d["issuer_org_id"])
    return {
        "batch_id": batch["id"], "project_id": batch["project_id"],
        "programme": (project["programme"] if project else "") or "",
        "points": sorted(points), "event_classes": sorted(event_classes),
        "authority_ids": sorted(authorities),
        "profile": profiles[0] if profiles else None,
        "profiles": profiles,
    }


def candidate_tuples(ctx: dict) -> list:
    out = [("BATCH", ctx["batch_id"]), ("PROJECT", ctx["project_id"])]
    out += [("POINT", p) for p in ctx["points"]]
    out += [("EVENT_CLASS", e) for e in ctx["event_classes"]]
    if ctx.get("programme"):
        out.append(("PROGRAMME", ctx["programme"]))
    out += [("AUTHORITY", a) for a in ctx["authority_ids"]]
    return out


def effective_scope(row: dict) -> tuple[str, str]:
    if row.get("corrected_scope_id"):
        return row.get("corrected_scope_type") or row["scope_type"], row["corrected_scope_id"]
    return row["scope_type"], row["scope_id"]


def _norm_scope(scope_type, scope_id, ctx: dict) -> tuple[str, str]:
    stype = SCOPE_ALIASES.get(str(scope_type or "").strip())
    if stype is None and (scope_type or "").strip().upper() in SCOPE_ALIASES.values():
        stype = (scope_type or "").strip().upper()
    if stype is None:
        raise validation("scope_type is not recognised.",
                         allowed=sorted(set(SCOPE_ALIASES.values())))
    sid = str(scope_id).strip() if scope_id is not None and str(scope_id).strip() else ""
    if not sid:
        # Defaults only when unambiguous (ADR 23): BATCH/PROJECT/
        # PROGRAMME are singletons in context; POINT/EVENT_CLASS/
        # AUTHORITY default only with exactly one candidate — a
        # protective order must never land on a guessed scope.
        candidates = {"BATCH": [ctx["batch_id"]],
                      "PROJECT": [ctx["project_id"]],
                      "POINT": list(ctx["points"]),
                      "EVENT_CLASS": list(ctx["event_classes"]),
                      "PROGRAMME": [ctx.get("programme") or ""],
                      "AUTHORITY": list(ctx["authority_ids"])}[stype]
        candidates = [c for c in candidates if c]
        if len(candidates) != 1:
            raise missing_basis(f"scope_id for {stype}")
        sid = candidates[0]
    return stype, sid


def _profile_for_project(store: Store, project_id):
    return store.q1(
        "SELECT p.id AS profile_id FROM authority_profiles p WHERE p.project_id=? "
        "ORDER BY p.created_at LIMIT 1", (project_id,))


def _public_hold(store: Store, row) -> dict:
    out = dict(row)
    out["effective_scope_type"], out["effective_scope_id"] = effective_scope(out)
    out["flags"] = json.loads(out.pop("flags_json") or "[]")
    out["field_confirmations"] = [dict(r) for r in store.q(
        "SELECT * FROM hold_field_confirmations WHERE hold_id=? "
        "ORDER BY created_at, rowid",
        (out["id"],))]
    out["escalation_notices"] = [_public_notice(store, r) for r in store.q(
        "SELECT * FROM escalation_notices WHERE hold_id=? "
        "ORDER BY created_at, rowid",
        (out["id"],))]
    return out


def _hold_or_404(store: Store, hold_id) -> dict:
    row = store.q1("SELECT * FROM holds WHERE id=?", (hold_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _require_hold_access(store: Store, actor: Actor, hold: dict) -> dict:
    if hold.get("batch_id"):
        cases.require_batch_access(store, actor, hold["batch_id"])
    elif hold.get("project_id"):
        projects.accessible_project_or_404(store, actor, hold["project_id"])
    return hold


# --------------------------------------------------------------------- holds
def record_hold(store: Store, actor: Actor, *, batch_id=None, project_id=None,
                revision_id=None, scope_type="BATCH", scope_id=None, kind="concern",
                source="written", concern_text="", source_event_ref="",
                issuer_ref="", issuer_person_id=None, issuer_org_id=None,
                contact_ref="", contact_route="", occurred_at=None,
                effective_from=None, effective_to=None, scope_uncertain=False,
                backup_ref="", backup_person_id=None, backup_org_id=None) -> dict:
    """Record a concern: the protective hold applies in the same transaction."""
    if batch_id:
        batch = cases.require_batch_access(store, actor, batch_id)
    elif project_id:
        projects.accessible_project_or_404(store, actor, project_id)
        batch = None
    else:
        raise missing_basis("batch_id or project_id")
    proj_id = batch["project_id"] if batch else project_id
    auth.check_action(store, actor, "hold_report", project_id=proj_id)
    ctx = batch_context(store, batch or {"id": "", "project_id": proj_id,
                                          "event_purpose": ""}, revision_id)
    if batch_id and not ctx["batch_id"]:
        ctx["batch_id"] = batch_id
    stype, sid = _norm_scope(scope_type, scope_id, ctx)
    kind = (kind or "concern").strip().lower()
    if kind not in HOLD_KINDS:
        raise validation("kind is not recognised.", allowed=sorted(HOLD_KINDS))
    source = (source or "written").strip().lower()
    if source not in HOLD_SOURCES:
        raise validation("source is not recognised.", allowed=sorted(HOLD_SOURCES))
    _resolve_party_refs(store, issuer_person_id, issuer_org_id)
    occurred = _bound_instant(occurred_at, "occurred_at")
    eff_from = _bound_instant(effective_from, "effective_from") or occurred
    eff_to = _bound_instant(effective_to, "effective_to", is_end=True)
    if eff_from and eff_to and eff_to <= eff_from:
        raise validation("effective_to must follow effective_from.")

    flags: list[str] = []
    programme_wide = stype in {"PROGRAMME", "AUTHORITY"}
    if programme_wide:
        try:
            auth.check_action(store, actor, "hold_programme", project_id=proj_id)
        except ApiError:
            # A user without programme-wide permission may report a concern
            # but cannot issue a programme-wide legal order (§08): scope the
            # protective hold to the smallest known scope and flag the
            # parent programme for urgent duty-owner review.
            flags.append("PROGRAMME_SCOPE_NOT_PERMITTED_SCOPED_DOWN")
            flags.append("PARENT_PROGRAMME_FLAGGED")
            stype, sid = ("BATCH", batch_id) if batch_id else ("PROJECT", proj_id)
    if scope_uncertain:
        flags.append("SCOPE_UNCERTAIN")
        flags.append("PARENT_PROGRAMME_FLAGGED")
    programme_flagged = _programme_flagged_value(flags)

    prof = _profile_for_project(store, proj_id)
    contact = contact_ref or (ctx["profile"]["official_channel"] if ctx.get("profile") else "")
    route = contact_route or contact
    hold_id = new_id("HLD")
    now = now_iso()
    with store.tx() as conn:
        if source_event_ref:
            dup = conn.execute(
                "SELECT * FROM holds WHERE batch_id=? AND source_event_ref=?",
                (batch_id, str(source_event_ref).strip())).fetchone()
            if dup:
                same = (dup["scope_type"] == stype and dup["scope_id"] == sid
                        and dup["kind"] == kind and dup["source"] == source)
                if not same:
                    raise validation(
                        "This source event was already recorded with a different hold.",
                        code="HOLD_SOURCE_CONFLICT", existing_hold_id=dup["id"])
                out = _public_hold(store, dict(dup))
                out["duplicate"] = True
                return out
        conn.execute(
            "INSERT INTO holds(id,batch_id,project_id,revision_id,scope_type,scope_id,"
            "original_scope_type,original_scope_id,programme_scope_id,authority_scope_id,"
            "kind,source,concern_text,source_event_ref,issuer_ref,issuer_person_id,"
            "issuer_org_id,contact_ref,contact_route,occurred_at,effective_from,effective_to,"
            "confirmation_status,acknowledgement_status,status,scope_uncertain,"
            "programme_flagged,flags_json,reported_by_person,reported_by_org,created_at,"
            "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (hold_id, batch_id, proj_id, revision_id or None, stype, sid, stype, sid,
             ctx.get("programme") or "", prof["profile_id"] if prof else "",
             kind, source, concern_text or "", str(source_event_ref or "").strip(),
             issuer_ref or "", issuer_person_id or None, issuer_org_id or None,
             contact or "", route or "",
             iso_z(occurred) if occurred else None,
             iso_z(eff_from) if eff_from else None,
             iso_z(eff_to) if eff_to else None,
             "unconfirmed", "pending", "protective",
             1 if scope_uncertain else 0, programme_flagged,
             json.dumps(sorted(set(flags))), actor.person_id, actor.acting_org_id,
             now, now))
        tuples = [(stype, sid)]
        if programme_flagged and ctx.get("programme"):
            tuples.append(("PROGRAMME", ctx["programme"]))
        _bump_epochs(conn, tuples, now)
        # Queue the direct-channel follow-up in the same commit (PR-19).
        if batch_id:
            _insert_notice(conn, store, actor, hold_id=hold_id, batch_id=batch_id,
                           project_id=proj_id, recipient_ref=contact,
                           channel="phone", backup_ref=backup_ref,
                           backup_person_id=backup_person_id,
                           backup_org_id=backup_org_id, now=now)
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=proj_id,
                           actor_person_id=actor.person_id, action="CONCERN_RECORDED",
                           entity_type="hold", entity_id=hold_id,
                           payload={"scope_type": stype, "scope_id": sid, "kind": kind,
                                    "source": source, "status": "protective",
                                    "scope_uncertain": bool(scope_uncertain),
                                    "flags": sorted(set(flags))})
    out = get_hold(store, actor, hold_id)
    out["duplicate"] = False
    return out


def get_hold(store: Store, actor: Actor, hold_id) -> dict:
    hold = _require_hold_access(store, actor, _hold_or_404(store, hold_id))
    return _public_hold(store, hold)


def list_holds(store: Store, actor: Actor, batch_id) -> list:
    cases.require_batch_access(store, actor, batch_id)
    return [_public_hold(store, dict(r)) for r in store.q(
        "SELECT * FROM holds WHERE batch_id=? ORDER BY created_at, rowid",
        (batch_id,))]


def covering_holds(store: Store, batch: dict, *, revision_id=None, at=None,
                   ctx=None) -> list:
    """Every active hold covering this batch at `at`, resolved per read."""
    at_dt = at or __import__("app.util", fromlist=["now_dt"]).now_dt()
    if isinstance(at_dt, str):
        at_dt = parse_instant(at_dt, "at")
    ctx = ctx or batch_context(store, batch, revision_id)
    candidates = set(candidate_tuples(ctx))
    covered = []
    for row in store.q("SELECT * FROM holds WHERE status IN ('protective','confirmed') "
                       "ORDER BY created_at, rowid"):
        h = dict(row)
        stype, sid = effective_scope(h)
        matches = (stype, sid) in candidates
        if not matches and h.get("programme_flagged") and ctx.get("programme"):
            # Uncertain scope flags the parent programme: potentially covered
            # cases stay blocked until the duty owner resolves ambiguity.
            matches = (stype == "PROGRAMME" and sid == ctx["programme"])
        if not matches and h.get("scope_uncertain") and ctx.get("programme") \
                and h.get("programme_scope_id") == ctx["programme"]:
            matches = True
        if not matches:
            continue
        start = h.get("effective_from") or h["occurred_at"] or h["created_at"]
        if start and parse_instant(start, "effective_from") > at_dt:
            continue
        if h.get("effective_to") and parse_instant(h["effective_to"], "effective_to") <= at_dt:
            continue
        covered.append(h)
    return covered


def confirm_hold(store: Store, actor: Actor, hold_id, *, issuer_ref="",
                 issuer_person_id=None, issuer_org_id=None, effective_from=None,
                 contact_ref="", contact_route="", confirmation_ref="",
                 acknowledged_by_person=None, acknowledged_by_org=None,
                 acknowledgement_ref="") -> dict:
    """Confirmation is its own fact, recorded after the protective hold."""
    hold = _hold_or_404(store, hold_id)
    _require_not_terminal(hold)
    _require_hold_access(store, actor, hold)
    auth.check_action(store, actor, "hold_confirm", project_id=hold["project_id"])
    _resolve_party_refs(store, issuer_person_id, issuer_org_id)
    _resolve_party_refs(store, acknowledged_by_person, acknowledged_by_org,
                        person_field="acknowledged_by_person",
                        org_field="acknowledged_by_org")
    eff = _bound_instant(effective_from, "effective_from")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE holds SET status='confirmed', confirmation_status='confirmed', "
            "confirmation_ref=?, confirmed_by_person=?, confirmed_by_org=?, confirmed_at=?, "
            "issuer_ref=COALESCE(NULLIF(?,''), issuer_ref), "
            "issuer_person_id=COALESCE(?, issuer_person_id), "
            "issuer_org_id=COALESCE(?, issuer_org_id), "
            "effective_from=COALESCE(?, effective_from), "
            "contact_ref=COALESCE(NULLIF(?,''), contact_ref), "
            "contact_route=COALESCE(NULLIF(?,''), contact_route), "
            "acknowledgement_status=CASE WHEN ?<>'' OR ? IS NOT NULL THEN 'acknowledged' "
            "ELSE acknowledgement_status END, "
            "acknowledged_by_person=COALESCE(?, acknowledged_by_person), "
            "acknowledged_by_org=COALESCE(?, acknowledged_by_org), "
            "acknowledged_at=CASE WHEN ?<>'' OR ? IS NOT NULL THEN ? ELSE acknowledged_at END, "
            "acknowledgement_ref=COALESCE(NULLIF(?,''), acknowledgement_ref), "
            "updated_at=? WHERE id=?",
            (confirmation_ref or "", actor.person_id, actor.acting_org_id, now,
             issuer_ref or "", issuer_person_id, issuer_org_id,
             iso_z(eff) if eff else None, contact_ref or "", contact_route or "",
             acknowledgement_ref or "", acknowledged_by_person,
             acknowledged_by_person, acknowledged_by_org,
             acknowledgement_ref or "", acknowledged_by_person, now,
             acknowledgement_ref or "", now, hold_id))
        stype, sid = effective_scope(hold)
        _bump_epochs(conn, [(stype, sid)], now)
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=hold["project_id"], actor_person_id=actor.person_id,
                           action="HOLD_CONFIRMED", entity_type="hold", entity_id=hold_id,
                           payload={"issuer_ref": issuer_ref or hold["issuer_ref"],
                                    "confirmation_ref": confirmation_ref or ""})
    return get_hold(store, actor, hold_id)


def acknowledge_hold(store: Store, actor: Actor, hold_id, *, acknowledgement_ref="",
                     acknowledged_by_person=None, acknowledged_by_org=None) -> dict:
    hold = _hold_or_404(store, hold_id)
    _require_not_terminal(hold)
    _require_hold_access(store, actor, hold)
    auth.check_action(store, actor, "hold_report", project_id=hold["project_id"])
    _resolve_party_refs(store, acknowledged_by_person, acknowledged_by_org,
                        person_field="acknowledged_by_person",
                        org_field="acknowledged_by_org")
    if acknowledged_by_person and acknowledged_by_person != actor.person_id:
        # Asserting receipt for a different person is a duty-officer act
        # (PRD persona table; ADR 23), not a reporter act.
        auth.check_action(store, actor, "hold_confirm", project_id=hold["project_id"])
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE holds SET acknowledgement_status='acknowledged', "
            "acknowledged_by_person=?, acknowledged_by_org=?, acknowledged_at=?, "
            "acknowledgement_ref=?, updated_at=? WHERE id=?",
            (acknowledged_by_person or actor.person_id,
             acknowledged_by_org or actor.acting_org_id, now,
             acknowledgement_ref or "", now, hold_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=hold["project_id"], actor_person_id=actor.person_id,
                           action="HOLD_ACKNOWLEDGED", entity_type="hold",
                           entity_id=hold_id,
                           payload={"acknowledgement_ref": acknowledgement_ref or ""})
    return get_hold(store, actor, hold_id)


def correct_hold_scope(store: Store, actor: Actor, hold_id, *, scope_type, scope_id=None,
                       scope_uncertain=None, reason="") -> dict:
    """Tri-state uncertainty (ADR 23): None keeps the current value,
    True sets it (flagging the parent programme), False clears it so the
    duty owner can resolve the ambiguity §08 requires resolved."""
    hold = _hold_or_404(store, hold_id)
    _require_not_terminal(hold)
    _require_hold_access(store, actor, hold)
    batch = (cases.require_batch_access(store, actor, hold["batch_id"])
             if hold.get("batch_id") else {"id": "", "project_id": hold["project_id"],
                                            "event_purpose": ""})
    ctx = batch_context(store, batch, hold.get("revision_id"))
    stype, sid = _norm_scope(scope_type, scope_id, ctx)
    old_type, old_id = effective_scope(hold)
    widening = stype in {"PROGRAMME", "AUTHORITY"} and \
        (old_type, old_id) != (stype, sid)
    action = "hold_broaden" if widening else "hold_confirm"
    auth.check_action(store, actor, action, project_id=hold["project_id"])
    flags = set(json.loads(hold["flags_json"] or "[]"))
    if scope_uncertain is None:
        uncertain_after = bool(hold["scope_uncertain"])
    elif scope_uncertain:
        uncertain_after = True
        flags.update({"SCOPE_UNCERTAIN", "PARENT_PROGRAMME_FLAGGED"})
    else:
        uncertain_after = False
        flags.discard("SCOPE_UNCERTAIN")
        flags.discard("PARENT_PROGRAMME_FLAGGED")
    uncertainty_changed = uncertain_after != bool(hold["scope_uncertain"])
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE holds SET corrected_scope_type=?, corrected_scope_id=?, "
            "scope_uncertain=?, programme_flagged=?, flags_json=?, updated_at=? WHERE id=?",
            (stype, sid, 1 if uncertain_after else 0,
             _programme_flagged_value(flags),
             json.dumps(sorted(flags)), now, hold_id))
        tuples = [(old_type, old_id), (stype, sid)]
        if uncertainty_changed and ctx.get("programme"):
            tuples.append(("PROGRAMME", ctx["programme"]))
        _bump_epochs(conn, tuples, now)
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=hold["project_id"], actor_person_id=actor.person_id,
                           action="HOLD_SCOPE_CORRECTED", entity_type="hold",
                           entity_id=hold_id,
                           payload={"original_scope": [hold["original_scope_type"],
                                                       hold["original_scope_id"]],
                                    "previous_scope": [old_type, old_id],
                                    "corrected_scope": [stype, sid],
                                    "reason": reason or ""})
    return get_hold(store, actor, hold_id)


def record_field_confirmation(store: Store, actor: Actor, hold_id, *,
                              cessation_status, observed_at=None, recipient_ref="",
                              method="", source_ref="", note="") -> dict:
    """Field cessation is a separate attributed fact; it never lifts a hold."""
    hold = _hold_or_404(store, hold_id)
    _require_hold_access(store, actor, hold)
    auth.check_action(store, actor, "hold_report", project_id=hold["project_id"])
    cessation = (cessation_status or "").strip().lower()
    if cessation not in {"ceased", "not_ceased", "unknown"}:
        raise validation("cessation_status must be ceased, not_ceased or unknown.")
    observed = parse_instant(observed_at, "observed_at") if observed_at else \
        __import__("app.util", fromlist=["now_dt"]).now_dt()
    conf_id = new_id("FCN")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO hold_field_confirmations(id,hold_id,confirmed_by_person,"
            "confirmed_by_org,recipient_ref,observed_at,cessation_status,method,"
            "source_ref,note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (conf_id, hold_id, actor.person_id, actor.acting_org_id,
             recipient_ref or "", iso_z(observed), cessation, method or "",
             source_ref or "", note or "", now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=hold["project_id"], actor_person_id=actor.person_id,
                           action="FIELD_CONFIRMATION_RECORDED", entity_type="hold",
                           entity_id=hold_id,
                           payload={"confirmation_id": conf_id,
                                    "cessation_status": cessation,
                                    "hold_status_unchanged": hold["status"]})
    return get_hold(store, actor, hold_id)


def release_hold(store: Store, actor: Actor, hold_id, *, release_kind, reason="",
                 basis_ref="", linked_decision_id=None) -> dict:
    """Release requires its own target and authorising source (§12.3).

    * ``mistaken_concern``: documented utility review (basis ref required).
    * ``revocation`` / ``new_authorisation``: a new verified authority
      decision must be linked before renewed reliance is possible.
    """
    hold = _hold_or_404(store, hold_id)
    _require_hold_access(store, actor, hold)
    auth.check_action(store, actor, "hold_release", project_id=hold["project_id"])
    kind = (release_kind or "").strip().lower()
    if kind not in {"mistaken_concern", "revocation", "new_authorisation"}:
        raise validation("release_kind must be mistaken_concern, revocation or "
                         "new_authorisation.", allowed=["mistaken_concern",
                                                         "revocation",
                                                         "new_authorisation"])
    if not reason or not str(reason).strip():
        raise missing_basis("reason")
    if kind == "mistaken_concern":
        if not basis_ref or not str(basis_ref).strip():
            raise missing_basis("basis_ref (documented utility review)")
        if not (actor.roles & {"utility_decision_officer", "records_officer",
                               "org_admin"}):
            raise ApiError(403, "OUT_OF_SCOPE",
                           "Clearing a mistaken concern requires documented "
                           "utility review by an authorised utility role.")
    else:
        if not linked_decision_id:
            raise missing_basis("linked_decision_id (new verified authority decision)")
        dec = store.q1("SELECT * FROM decisions WHERE id=?", (linked_decision_id,))
        if dec and dec["verification_status"] == "verified":
            # The discharging decision must belong to the held scope
            # (ADR 23): a verified decision for another batch cannot
            # lift this hold.
            owner = store.q1(
                "SELECT b.id AS batch_id, b.project_id AS project_id "
                "FROM decisions d JOIN batch_revisions r ON r.id=d.revision_id "
                "JOIN batches b ON b.id=r.batch_id WHERE d.id=?",
                (linked_decision_id,))
            in_scope = bool(owner) and (
                owner["batch_id"] == hold["batch_id"] if hold.get("batch_id")
                else owner["project_id"] == hold["project_id"])
            if not in_scope:
                raise validation(
                    "The linked decision does not belong to the held scope; "
                    "a revocation must be discharged by a decision for "
                    "that scope.", code="LINKED_DECISION_SCOPE_MISMATCH",
                    decision_id=linked_decision_id, hold_id=hold_id)
        if not dec or dec["verification_status"] != "verified":
            raise validation("The linked authority decision is not verified; a "
                             "confirmed revocation requires a new verified "
                             "decision before renewed reliance.",
                             code="LINKED_DECISION_NOT_VERIFIED",
                             decision_id=linked_decision_id)
    if hold["status"] in {"released", "cleared_mistaken"}:
        raise validation("This hold was already released; its history is preserved.",
                         code="HOLD_ALREADY_RELEASED")
    now = now_iso()
    new_status = "cleared_mistaken" if kind == "mistaken_concern" else "released"
    with store.tx() as conn:
        conn.execute(
            "UPDATE holds SET status=?, released_by_person=?, released_by_org=?, "
            "released_at=?, release_kind=?, release_reason=?, release_basis_ref=?, "
            "linked_decision_id=?, updated_at=? WHERE id=?",
            (new_status, actor.person_id, actor.acting_org_id, now, kind,
             str(reason).strip(), basis_ref or "", linked_decision_id or None,
             now, hold_id))
        stype, sid = effective_scope(hold)
        _bump_epochs(conn, [(stype, sid)], now)
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=hold["project_id"], actor_person_id=actor.person_id,
                           action="HOLD_RELEASED", entity_type="hold", entity_id=hold_id,
                           payload={"release_kind": kind, "basis_ref": basis_ref or "",
                                    "linked_decision_id": linked_decision_id or None})
    return get_hold(store, actor, hold_id)


# ----------------------------------------------------------------- escalation
def _insert_notice(conn, store, actor, *, hold_id, batch_id, project_id,
                   notice_type="direct_contact", recipient_ref="", recipient_person_id=None,
                   recipient_org_id=None, channel="phone", required=True,
                   backup_ref="", backup_person_id=None, backup_org_id=None, now=None):
    now = now or now_iso()
    notice_id = new_id("ESC")
    conn.execute(
        "INSERT INTO escalation_notices(id,hold_id,batch_id,project_id,notice_type,"
        "recipient_ref,recipient_person_id,recipient_org_id,channel,required_recipient,"
        "status,dispatch_status,delivery_status,acknowledgement_status,"
        "reconciliation_status,backup_ref,backup_person_id,backup_org_id,"
        "created_by_person,created_by_org,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,'queued','queued','pending','pending','pending',"
        "?,?,?,?,?,?,?)",
        (notice_id, hold_id, batch_id, project_id, notice_type, recipient_ref or "",
         recipient_person_id, recipient_org_id, channel or "phone",
         1 if required else 0, backup_ref or "", backup_person_id, backup_org_id,
         actor.person_id, actor.acting_org_id, now, now))
    return notice_id


def _notice_or_404(store: Store, notice_id) -> dict:
    row = store.q1("SELECT * FROM escalation_notices WHERE id=?", (notice_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _require_notice_access(store: Store, actor: Actor, notice: dict) -> dict:
    if notice.get("batch_id"):
        cases.require_batch_access(store, actor, notice["batch_id"])
    elif notice.get("project_id"):
        projects.accessible_project_or_404(store, actor, notice["project_id"])
    return notice


def _public_notice(store: Store, row) -> dict:
    out = dict(row)
    out["required_recipient"] = bool(out["required_recipient"])
    out["attempts"] = [dict(r) for r in store.q(
        "SELECT * FROM escalation_attempts WHERE notice_id=? ORDER BY attempt_no",
        (out["id"],))]
    return out


def create_escalation_notice(store: Store, actor: Actor, hold_id, *,
                             recipient_ref="", recipient_person_id=None,
                             recipient_org_id=None, channel="phone", required=True,
                             backup_ref="", backup_person_id=None,
                             backup_org_id=None, notice_type="direct_contact") -> dict:
    hold = _hold_or_404(store, hold_id)
    _require_hold_access(store, actor, hold)
    auth.check_action(store, actor, "escalation_record", project_id=hold["project_id"])
    with store.tx() as conn:
        notice_id = _insert_notice(
            conn, store, actor, hold_id=hold_id, batch_id=hold.get("batch_id"),
            project_id=hold["project_id"], notice_type=notice_type,
            recipient_ref=recipient_ref or hold.get("contact_ref") or "",
            recipient_person_id=recipient_person_id,
            recipient_org_id=recipient_org_id, channel=channel, required=required,
            backup_ref=backup_ref, backup_person_id=backup_person_id,
            backup_org_id=backup_org_id)
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=hold["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_NOTICE_CREATED", entity_type="escalation_notice",
                           entity_id=notice_id, payload={"hold_id": hold_id})
    return get_escalation_notice(store, actor, notice_id)


def get_escalation_notice(store: Store, actor: Actor, notice_id) -> dict:
    notice = _require_notice_access(store, actor, _notice_or_404(store, notice_id))
    return _public_notice(store, notice)


def list_escalation_notices(store: Store, actor: Actor, hold_id) -> list:
    hold = _require_hold_access(store, actor, _hold_or_404(store, hold_id))
    return [_public_notice(store, dict(r)) for r in store.q(
        "SELECT * FROM escalation_notices WHERE hold_id=? "
        "ORDER BY created_at, rowid",
        (hold_id,))]


def record_escalation_attempt(store: Store, actor: Actor, notice_id, *, channel=None,
                              outcome, attempted_at=None, response_ref="",
                              failure_reason="", note="",
                              backup_ref="", backup_person_id=None, backup_org_id=None) -> dict:
    """One attempt.  ``delivered`` never implies acknowledged; a failed
    primary delivery assigns the staffed backup and the hold stays in force."""
    notice = _notice_or_404(store, notice_id)
    _require_notice_access(store, actor, notice)
    auth.check_action(store, actor, "escalation_record", project_id=notice["project_id"])
    outcome = (outcome or "").strip().lower()
    allowed = {"dispatched", "delivered", "acknowledged", "failed", "no_answer",
               "queued"}
    if outcome not in allowed:
        raise validation("outcome is not recognised.", allowed=sorted(allowed))
    if outcome == "failed" and not failure_reason and not response_ref:
        raise missing_basis("failure_reason or response_ref for a failed delivery")
    if outcome == "acknowledged" and not response_ref:
        raise missing_basis("response_ref for an acknowledgement")
    if outcome == "acknowledged" and (channel or notice["channel"] or "").strip().lower() \
            not in ACK_METHODS:
        raise validation("Acknowledgement requires a direct channel; e-mail "
                         "delivery and support tickets never count.",
                         code="ACK_CHANNEL_NOT_DIRECT")
    when = parse_instant(attempted_at, "attempted_at") if attempted_at else \
        __import__("app.util", fromlist=["now_dt"]).now_dt()
    chan = (channel or notice["channel"] or "phone").strip().lower()
    now = now_iso()
    attempt_id = new_id("ATT")
    with store.tx() as conn:
        last = conn.execute("SELECT COALESCE(MAX(attempt_no),0) AS n FROM "
                            "escalation_attempts WHERE notice_id=?",
                            (notice_id,)).fetchone()
        attempt_no = last["n"] + 1
        conn.execute(
            "INSERT INTO escalation_attempts(id,notice_id,attempt_no,channel,outcome,"
            "attempted_at,initiated_by_person,initiated_by_org,response_ref,"
            "failure_reason,note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (attempt_id, notice_id, attempt_no, chan, outcome, iso_z(when),
             actor.person_id, actor.acting_org_id, response_ref or "",
             failure_reason or "", note or "", now))
        dispatch = notice["dispatch_status"]
        delivery = notice["delivery_status"]
        ack = notice["acknowledgement_status"]
        status = notice["status"]
        backup_updates = ""
        params: list = []
        if outcome in {"dispatched", "delivered", "acknowledged"}:
            dispatch = "dispatched"
        if outcome == "delivered":
            delivery = "delivered"
            status = "delivered"
        if outcome == "acknowledged":
            delivery = "delivered"
            ack = "acknowledged"
            status = "acknowledged"
            params = [actor.person_id, actor.acting_org_id, now, response_ref]
            backup_updates = ("acknowledged_by_person=?, acknowledged_by_org=?, "
                              "acknowledged_at=?, acknowledgement_ref=?, ")
        if outcome in {"failed", "no_answer"}:
            dispatch = "failed"
            delivery = "failed"
            status = "failed"
            chosen_ref = backup_ref or notice["backup_ref"] or \
                "Staffed duty backup (assign via assign-backup)"
            chosen_person = backup_person_id or notice["backup_person_id"]
            chosen_org = backup_org_id or notice["backup_org_id"]
            backup_updates = ("backup_ref=?, backup_person_id=?, backup_org_id=?, "
                              "backup_assigned_by=?, backup_assigned_at=?, ")
            params = [chosen_ref, chosen_person, chosen_org, actor.person_id, now]
        conn.execute(
            f"UPDATE escalation_notices SET status=?, dispatch_status=?, "
            f"delivery_status=?, acknowledgement_status=?, {backup_updates}"
            f"updated_at=? WHERE id=?",
            (status, dispatch, delivery, ack, *params, now, notice_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=notice["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_ATTEMPT_RECORDED",
                           entity_type="escalation_notice", entity_id=notice_id,
                           payload={"attempt_id": attempt_id, "attempt_no": attempt_no,
                                    "channel": chan, "outcome": outcome,
                                    "backup_assigned": outcome in {"failed", "no_answer"}})
    return get_escalation_notice(store, actor, notice_id)


def acknowledge_escalation(store: Store, actor: Actor, notice_id, *, method,
                           response_ref, acknowledged_by_person=None,
                           acknowledged_by_org=None) -> dict:
    """Acknowledgement requires a direct-channel response.  E-mail delivery
    and support tickets never count (PR-19)."""
    notice = _notice_or_404(store, notice_id)
    _require_notice_access(store, actor, notice)
    auth.check_action(store, actor, "escalation_record", project_id=notice["project_id"])
    method = (method or "").strip().lower()
    if method == "support_ticket":
        raise validation("A support ticket is insufficient proof of official "
                         "notice or acknowledgement.", code="SUPPORT_TICKET_NOT_ACK")
    if method not in ACK_METHODS:
        raise validation("method must be a direct channel.", allowed=sorted(ACK_METHODS))
    if not response_ref or not str(response_ref).strip():
        raise missing_basis("response_ref")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE escalation_notices SET status='acknowledged', "
            "dispatch_status='dispatched', delivery_status='delivered', "
            "acknowledgement_status='acknowledged', acknowledged_by_person=?, "
            "acknowledged_by_org=?, acknowledged_at=?, acknowledgement_ref=?, "
            "updated_at=? WHERE id=?",
            (acknowledged_by_person or actor.person_id,
             acknowledged_by_org or actor.acting_org_id, now,
             str(response_ref).strip(), now, notice_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=notice["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_ACKNOWLEDGED", entity_type="escalation_notice",
                           entity_id=notice_id,
                           payload={"method": method,
                                    "acknowledgement_ref": str(response_ref).strip()})
    return get_escalation_notice(store, actor, notice_id)


def assign_backup(store: Store, actor: Actor, notice_id, *, backup_ref="",
                  backup_person_id=None, backup_org_id=None) -> dict:
    notice = _notice_or_404(store, notice_id)
    _require_notice_access(store, actor, notice)
    auth.check_action(store, actor, "escalation_record", project_id=notice["project_id"])
    if not (backup_ref or backup_person_id):
        raise missing_basis("backup_ref or backup_person_id")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE escalation_notices SET backup_ref=?, backup_person_id=?, "
            "backup_org_id=?, backup_assigned_by=?, backup_assigned_at=?, "
            "status=CASE WHEN status='failed' THEN 'backup_assigned' ELSE status END, "
            "updated_at=? WHERE id=?",
            (backup_ref or notice["backup_ref"], backup_person_id, backup_org_id,
             actor.person_id, now, now, notice_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=notice["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_BACKUP_ASSIGNED",
                           entity_type="escalation_notice", entity_id=notice_id,
                           payload={"backup_ref": backup_ref or ""})
    return get_escalation_notice(store, actor, notice_id)


def reconcile_escalation(store: Store, actor: Actor, notice_id, *, formal_notice_ref) -> dict:
    notice = _notice_or_404(store, notice_id)
    _require_notice_access(store, actor, notice)
    auth.check_action(store, actor, "escalation_record", project_id=notice["project_id"])
    if not formal_notice_ref or not str(formal_notice_ref).strip():
        raise missing_basis("formal_notice_ref")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE escalation_notices SET reconciliation_status='reconciled', "
            "formal_notice_ref=?, status=CASE WHEN acknowledgement_status='acknowledged' "
            "THEN 'reconciled' ELSE status END, updated_at=? WHERE id=?",
            (str(formal_notice_ref).strip(), now, notice_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=notice["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_RECONCILED_WITH_FORMAL_NOTICE",
                           entity_type="escalation_notice", entity_id=notice_id,
                           payload={"formal_notice_ref": str(formal_notice_ref).strip()})
    return get_escalation_notice(store, actor, notice_id)
