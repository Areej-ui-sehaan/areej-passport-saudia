"""PR-49: layer 3, the reviewed aggregate advisory inbox (PRD §28, R3-01…R3-03).

The PRD is emphatic about what this layer is *not*:

    Receive only a reviewed aggregate advisory with an accountable source.  The
    platform does not interpret raw biological measurements, perform source
    attribution or automate plant action.  (§28)

    An unrelated project at the same site is never labeled responsible.  Never
    infer source from temporal overlap.  (§28)

    If the feed is missing or stale, show "Monitoring information unavailable."
    Continue the utility's established process.  The absence of a warning can never
    satisfy a passport check or remove a hold.  (§28)

So the layer moves *information* and measures its own usefulness.  It has three
capabilities and one acceptance test, and every one of them is a refusal somewhere:

**R3-01, ingest.**  A notice is admitted only from a registered, authorised source,
for a site that source is approved for, in a class it is approved for, carrying all
eleven fields — source organisation, authorised issuer, advisory ID, version, site
scope, class, issued time, availability time, review status, limitations and the
approved reference.  A duplicate is replayed exactly once: the second ingest returns
the first record with ``duplicate=True`` and adds no route.  A correction supersedes
its predecessor and reaches every earlier recipient; a withdrawal is *preserved*
with its linkage, because "preserve withdrawn or corrected advisories with linkage"
is a property of storage, not of manners.

**R3-02, route.**  A route names the utility's roster contact, and each notification
kind is tracked separately: dispatch, delivery, acknowledgement, resolution and the
correction and withdrawal notifications.  A link to a case is a reviewer's documented
basis plus a separate contractor-sharing determination; temporal overlap is a
*different* word in a *different* answer, and nothing in this module says a project
caused an advisory.

**R3-03, evaluate.**  For a matched episode, lead time is the existing channel's
first actionable timestamp minus the new channel's, using the timestamp available to
the **recipient** — including the delay between observation, approval and publication.
An episode whose observation was earlier but whose notice became available later
therefore has a **negative** lead time, and negative lead times are counted, listed
and never clamped.  An alert that was dispatched but never acknowledged is not a
handled alert, and actionability is computed over completed reviews only.

A13 is the acceptance test: *"Replay a late, duplicated, then withdrawn aggregate
advisory and one unlinked event.  One active version, preserved correction, updated
recipients, no false source claim and no hidden negative lead time."*  ``pr49_replay``
does exactly that and checks each clause by name.
"""
from __future__ import annotations

import json

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from . import auth, holds, operations
from .db import Store
from .errors import ApiError, missing_basis, validation
from .util import iso_z, new_id, now_dt, parse_instant

#: The only states a notice may be in.  There is no "deleted".
NOTICE_STATES = ("ACTIVE", "SUPERSEDED", "WITHDRAWN")
REVIEW_STATES = ("REVIEWED", "UNREVIEWED")
ROUTE_KINDS = ("ADVISORY", "CORRECTION", "WITHDRAWAL")
ROUTE_STATES = ("DISPATCHED", "DELIVERED", "ACKNOWLEDGED", "RESOLVED",
                "UNATTENDED")
EPISODE_REVIEW_STATES = ("COMPLETED", "OPEN")
LAYERS = ("LAYER2", "LAYER3")
LAYER_STATES = ("DISABLED", "SHADOW", "LIMITED_DISPLAY")

#: R3-01's fields, in the PRD's order.  Named so a refusal can list what is missing.
NOTICE_FIELDS = ("source_organisation", "issuer_person", "advisory_ref", "version",
                 "site_scope", "advisory_class", "issued_at", "available_at",
                 "review_status", "limitations", "approved_reference")

#: §28's promotion packet.  Operational ownership is not a flag on a feature.
INBOX_PACKET_FIELDS = ("site_ref", "operational_owner_person", "backups",
                       "duplicate_policy", "duty_hours", "direct_fallback",
                       "comparison_window_days", "max_review_burden_minutes",
                       "reviewer_person", "withdrawal_procedure",
                       "withdrawal_within_hours")

#: A summary is deliberately small: §28 says "store only the minimum summary and
#: source reference allowed under the agreement", so the column cannot become the
#: place where an unlicensed report is pasted.
MAX_SUMMARY_CHARS = 280

#: Phrases that are a place, a time or a hunch rather than a documented basis.
#: "Never infer source from temporal overlap" — so a basis of overlap is refused.
NON_BASES = ("same site", "same time", "temporal overlap", "overlap", "nearby",
             "similar", "seems", "probably", "assumed", "inferred", "correlated",
             "coincided")


# --------------------------------------------------------------------- helpers --
def _check(name, ok, detail="", *, extra=None) -> dict:
    entry = {"name": name, "ok": bool(ok), "skipped": False, "detail": detail}
    if extra:
        entry.update(extra)
    return entry


def _text(value) -> str:
    return str(value or "").strip()


def _list(value, field) -> list:
    if not isinstance(value, (list, tuple)) or not value:
        raise missing_basis(field)
    return [item for item in value]


def _number(value, field, *, positive=False):
    if value is None or value == "":
        raise missing_basis(field)
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise validation(f"{field} must be a number.", code="INVALID_NUMBER",
                         field=field, value=value)
    if positive and out < 0:
        raise validation(f"{field} cannot be negative.",
                         code="INVALID_NUMBER", field=field, value=str(out))
    return out


def _instant(value, field) -> datetime:
    if not _text(value):
        raise missing_basis(field)
    return parse_instant(value, field)


def _person(store: Store, person_id) -> dict:
    row = store.q1("SELECT * FROM persons WHERE id=?", (_text(person_id),))
    if not row:
        raise ApiError(422, "PERSON_UNRESOLVED",
                       "The named person is not registered on this platform.",
                       next_actions=["CHECK_STAFF_ROSTER"],
                       person_id=_text(person_id))
    return dict(row)


def _source_or_404(store: Store, source_id) -> dict:
    row = store.q1("SELECT * FROM advisory_sources WHERE id=?", (_text(source_id),))
    if not row:
        raise ApiError(404, "SOURCE_NOT_FOUND", "That source is not registered.",
                       next_actions=["REGISTER_SOURCE"])
    return dict(row)


def _notice_or_404(store: Store, notice_id) -> dict:
    row = store.q1("SELECT * FROM advisory_notices WHERE id=?", (_text(notice_id),))
    if not row:
        raise ApiError(404, "ADVISORY_NOT_FOUND",
                       "That advisory is not recorded here.",
                       next_actions=["LIST_ADVISORIES"])
    return dict(row)


def _route_or_404(store: Store, route_id) -> dict:
    row = store.q1("SELECT * FROM advisory_routes WHERE id=?", (_text(route_id),))
    if not row:
        raise ApiError(404, "ROUTE_NOT_FOUND", "That notification is not recorded.",
                       next_actions=["LIST_ROUTES"])
    return dict(row)


# ------------------------------------------------------------------- the layer --
def _layer_row(store: Store, layer: str) -> dict:
    row = store.q1("SELECT * FROM research_layers WHERE layer=?", (layer,))
    if row:
        return dict(row)
    return {"layer": layer, "state": "DISABLED",
            "reason": ("Layer 2 and Layer 3 remain disabled independently "
                       "(PRD §31)."),
            "packet_id": None, "updated_by": None, "updated_at": None}


def inbox_state(store: Store, actor=None) -> dict:
    """Layer 3's own state, and layer 2's beside it so neither can be assumed."""
    layer3 = _layer_row(store, "LAYER3")
    layer2 = _layer_row(store, "LAYER2")
    promotions = [dict(row) for row in store.q(
        "SELECT * FROM inbox_promotions ORDER BY approved_at DESC, rowid DESC")]
    current = next((row for row in promotions if not row["superseded_by"]), None)
    return {
        "layer3": layer3, "layer2": layer2,
        "enabled": layer3["state"] != "DISABLED",
        "current_promotion": _promotion_view(current) if current else None,
        "summary": (f"Layer 3 is {layer3['state']}; layer 2 is {layer2['state']}. "
                    "The two are enabled independently (PRD §31)."),
    }


def _promotion_view(row) -> dict:
    if row is None:
        return None
    row = dict(row)
    return {
        "promotion_id": row["id"], "state": row["state"], "site_ref": row["site_ref"],
        "operational_owner_person": row["operational_owner_person"],
        "backups": json.loads(row["backups_json"] or "[]"),
        "duplicate_policy": row["duplicate_policy"],
        "duty_hours": row["duty_hours"],
        "direct_fallback": row["direct_fallback"],
        "comparison_window_days": row["comparison_window_days"],
        "max_review_burden_minutes": row["max_review_burden_minutes"],
        "reviewer_person": row["reviewer_person"],
        "withdrawal_procedure": row["withdrawal_procedure"],
        "withdrawal_within_hours": row["withdrawal_within_hours"],
        "approved_by": row["approved_by"], "approved_at": row["approved_at"],
        "superseded_by": row["superseded_by"],
    }


def _require_layer(store: Store, what: str) -> dict:
    layer = _layer_row(store, "LAYER3")
    if layer["state"] == "DISABLED":
        raise ApiError(
            409, "LAYER_DISABLED",
            "Layer 3 is disabled; there is no advisory inbox.  A disabled research "
            "layer produces nothing at all, including a 'monitoring unavailable' "
            "message for a feed it never had.", next_actions=["ENABLE_LAYER_AFTER_REVIEW"],
            layer="LAYER3", attempted=what)
    return layer


def promote_inbox(store: Store, actor: auth.Actor, *, site_ref, operational_owner_person,
                  backups, duplicate_policy, duty_hours, direct_fallback,
                  comparison_window_days, max_review_burden_minutes,
                  reviewer_person, withdrawal_procedure, withdrawal_within_hours,
                  state="SHADOW", at=None) -> dict:
    """§28's promotion: ownership, backups, a duplicate policy and a burden cap.

    "Require operational ownership, named backups, a duplicate policy, agreed duty
    hours, a direct fallback, a prospective comparison window and a maximum review
    burden."  Each is a column, and each is refused when it is a promise rather than
    a fact: a backup has to be a person, the burden has to be a number of minutes,
    and the withdrawal has to be dated.
    """
    auth.check_action(store, actor, "assessment_run")
    state = _text(state).upper()
    if state not in LAYER_STATES:
        raise validation("A layer state is DISABLED, SHADOW or LIMITED_DISPLAY.",
                         code="LAYER_STATE_UNKNOWN", state=state,
                         allowed=list(LAYER_STATES))
    if state == "DISABLED":
        raise validation(
            "A promotion enables the layer; disabling it is its own, reasoned act.",
            code="PROMOTION_CANNOT_DISABLE", state=state)
    supplied = {
        "site_ref": _text(site_ref),
        "operational_owner_person": _text(operational_owner_person),
        "backups": backups if isinstance(backups, (list, tuple)) else None,
        "duplicate_policy": _text(duplicate_policy),
        "duty_hours": _text(duty_hours),
        "direct_fallback": _text(direct_fallback),
        "comparison_window_days": comparison_window_days,
        "max_review_burden_minutes": max_review_burden_minutes,
        "reviewer_person": _text(reviewer_person),
        "withdrawal_procedure": _text(withdrawal_procedure),
        "withdrawal_within_hours": withdrawal_within_hours,
    }
    missing = [field for field in INBOX_PACKET_FIELDS
               if supplied[field] in (None, "", [], {})]
    if missing:
        raise validation(
            "The inbox is promoted on its own packet: ownership, backups, a "
            "duplicate policy, duty hours, a direct fallback, a comparison window "
            "and a maximum review burden.", code="INBOX_PACKET_INCOMPLETE",
            missing=missing, required=list(INBOX_PACKET_FIELDS))
    owner = _person(store, supplied["operational_owner_person"])
    backup_people = [_person(store, person) for person in supplied["backups"]]
    if not backup_people:
        raise validation("The inbox names at least one backup operator.",
                         code="BACKUP_NOT_NAMED", backups=[])
    if any(person["id"] == owner["id"] for person in backup_people):
        raise validation(
            "A backup is a second person; the owner cannot back themselves up.",
            code="BACKUP_IS_THE_OWNER", operational_owner_person=owner["id"])
    reviewer = _person(store, supplied["reviewer_person"])
    if reviewer["id"] == actor.person_id:
        raise ApiError(
            422, "REVIEWER_NOT_INDEPENDENT",
            "An independent reviewer signs the promotion; the person approving it "
            "cannot be the person who reviewed it.",
            next_actions=["ASK_INDEPENDENT_REVIEWER"], reviewer_person=reviewer["id"])
    window = int(_number(comparison_window_days, "comparison_window_days",
                         positive=True))
    if window <= 0:
        raise validation("A prospective comparison needs a window longer than zero "
                         "days.", code="COMPARISON_WINDOW_MISSING",
                         comparison_window_days=window)
    burden = int(_number(max_review_burden_minutes, "max_review_burden_minutes",
                         positive=True))
    if burden <= 0:
        raise validation(
            "An unbounded review burden is not a promotion condition; name the "
            "minutes the inbox may cost per staffed period.",
            code="BURDEN_UNBOUNDED", max_review_burden_minutes=burden)
    within = int(_number(withdrawal_within_hours, "withdrawal_within_hours",
                         positive=True))
    if within <= 0:
        raise validation("A withdrawal is dated in hours, and the hours are above "
                         "zero.", code="WITHDRAWAL_NOT_DATED",
                         withdrawal_within_hours=within)
    promotion_id = new_id("IPR")
    moment = iso_z(at or now_dt())
    checks = [
        _check("the_inbox_packet_is_complete", not missing,
               f"{len(INBOX_PACKET_FIELDS)} packet fields supplied"),
        _check("operational_ownership_is_named", bool(owner["id"]),
               f"{owner['display_name']} owns the inbox for {supplied['site_ref']}"),
        _check("a_backup_operator_is_named", bool(backup_people),
               ", ".join(person["display_name"] for person in backup_people)),
        _check("the_review_burden_is_capped", burden > 0,
               f"{burden} staff minutes per staffed period"),
        _check("a_direct_fallback_exists", bool(supplied["direct_fallback"]),
               supplied["direct_fallback"]),
        _check("a_prospective_window_is_agreed", window > 0,
               f"{window} days, compared against the existing channel"),
        _check("the_withdrawal_is_dated", within > 0,
               f"withdrawal within {within} hours: {supplied['withdrawal_procedure']}"),
    ]
    with store.tx() as conn:
        prior = store.q1("SELECT * FROM inbox_promotions WHERE superseded_by IS NULL "
                         "ORDER BY approved_at DESC, rowid DESC")
        if prior:
            conn.execute("UPDATE inbox_promotions SET superseded_by=? WHERE id=?",
                         (promotion_id, prior["id"]))
        conn.execute(
            "INSERT INTO inbox_promotions(id,state,site_ref,operational_owner_person,"
            "backups_json,duplicate_policy,duty_hours,direct_fallback,"
            "comparison_window_days,max_review_burden_minutes,reviewer_person,"
            "reviewer_role,withdrawal_procedure,withdrawal_within_hours,approved_by,"
            "approved_at,superseded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (promotion_id, state, supplied["site_ref"], owner["id"],
             json.dumps([person["id"] for person in backup_people]),
             supplied["duplicate_policy"], supplied["duty_hours"],
             supplied["direct_fallback"], window, burden, reviewer["id"],
             _role_of(store, reviewer["id"]), supplied["withdrawal_procedure"],
             within, actor.person_id, moment, None, moment))
        conn.execute(
            "INSERT INTO research_layers(layer,state,reason,packet_id,updated_by,"
            "updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(layer) DO UPDATE SET "
            "state=excluded.state, reason=excluded.reason, "
            "packet_id=excluded.packet_id, updated_by=excluded.updated_by, "
            "updated_at=excluded.updated_at",
            ("LAYER3", state,
             f"promoted {state} by inbox packet {promotion_id}", promotion_id,
             actor.person_id, moment))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="INBOX_PROMOTED",
            entity_type="inbox_promotion", entity_id=promotion_id,
            payload={"layer": "LAYER3", "state": state, "site_ref":
                     supplied["site_ref"], "owner": owner["id"],
                     "backups": [person["id"] for person in backup_people],
                     "max_review_burden_minutes": burden, "checks": checks})
    view = _promotion_view(store.q1("SELECT * FROM inbox_promotions WHERE id=?",
                                    (promotion_id,)))
    view["checks"] = checks
    view["layers"] = inbox_state(store, actor)
    return view


def _role_of(store: Store, person_id) -> str:
    rows = [row["role"] for row in store.q(
        "SELECT role FROM memberships WHERE person_id=? AND status='active' "
        "ORDER BY role", (person_id,))]
    return rows[0] if rows else ""


def disable_inbox(store: Store, actor, *, reason, at=None) -> dict:
    """Withdrawal, dated and reasoned.  A disabled layer produces nothing at all."""
    auth.check_action(store, actor, "assessment_run")
    if not _text(reason):
        raise missing_basis("reason")
    moment = iso_z(at or now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO research_layers(layer,state,reason,packet_id,updated_by,"
            "updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(layer) DO UPDATE SET "
            "state=excluded.state, reason=excluded.reason, packet_id=NULL, "
            "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
            ("LAYER3", "DISABLED", _text(reason), None, actor.person_id, moment))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="RESEARCH_LAYER_DISABLED",
            entity_type="research_layer", entity_id="LAYER3",
            payload={"layer": "LAYER3", "reason": _text(reason)})
    return inbox_state(store, actor)


# ------------------------------------------------------------------ R3-01 sources --
def register_source(store: Store, actor, *, source_org, source_name, issuer_person,
                    site_ref, advisory_classes, agreement_ref, approved_reference,
                    at=None) -> dict:
    """Who may send, about what, under which agreement.  Everything else is refused."""
    auth.check_action(store, actor, "assessment_run")
    source_org = _text(source_org)
    site_ref = _text(site_ref)
    if not source_org:
        raise missing_basis("source_org")
    if not site_ref:
        raise missing_basis("site_ref")
    issuer = _person(store, issuer_person)
    role = _role_of(store, issuer["id"])
    if not role:
        raise validation("The issuer holds no active membership, so they cannot be "
                         "an authorised issuer.", code="ISSUER_WITHOUT_ROLE",
                         issuer_person=issuer["id"])
    classes = [str(item).strip().upper() for item in _list(advisory_classes,
                                                           "advisory_classes")]
    agreement = _text(agreement_ref)
    if not agreement:
        raise missing_basis("agreement_ref")
    reference = _text(approved_reference)
    if not reference:
        raise missing_basis("approved_reference")
    source_id = new_id("ASR")
    moment = iso_z(at or now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO advisory_sources(id,source_org,source_name,issuer_person,"
            "issuer_role,site_ref,advisory_classes_json,agreement_ref,"
            "approved_reference,status,revoked_reason,recorded_by,recorded_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (source_id, source_org, _text(source_name) or source_org, issuer["id"],
             role, site_ref, json.dumps(classes), agreement, reference, "ACTIVE",
             None, actor.person_id, moment))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_SOURCE_REGISTERED",
            entity_type="advisory_source", entity_id=source_id,
            payload={"source_org": source_org, "site_ref": site_ref,
                     "advisory_classes": classes, "issuer_person": issuer["id"],
                     "agreement_ref": agreement})
    return source_view(store.q1("SELECT * FROM advisory_sources WHERE id=?",
                                (source_id,)))


def source_view(row) -> dict:
    row = dict(row)
    return {
        "source_id": row["id"], "source_org": row["source_org"],
        "source_name": row["source_name"],
        "issuer_person": row["issuer_person"], "issuer_role": row["issuer_role"],
        "site_ref": row["site_ref"],
        "advisory_classes": json.loads(row["advisory_classes_json"] or "[]"),
        "agreement_ref": row["agreement_ref"],
        "approved_reference": row["approved_reference"],
        "status": row["status"], "revoked_reason": row["revoked_reason"],
        "recorded_by": row["recorded_by"], "recorded_at": row["recorded_at"],
    }


def sources(store: Store, actor=None, *, site_ref=None) -> list:
    if site_ref:
        rows = store.q("SELECT * FROM advisory_sources WHERE site_ref=? "
                       "ORDER BY recorded_at, rowid", (_text(site_ref),))
    else:
        rows = store.q("SELECT * FROM advisory_sources ORDER BY recorded_at, rowid")
    return [source_view(row) for row in rows]


def revoke_source(store: Store, actor, *, source_id, reason, at=None) -> dict:
    auth.check_action(store, actor, "assessment_run")
    source = _source_or_404(store, source_id)
    if not _text(reason):
        raise missing_basis("reason")
    moment = iso_z(at or now_dt())
    with store.tx() as conn:
        conn.execute("UPDATE advisory_sources SET status='REVOKED', "
                     "revoked_reason=? WHERE id=?", (_text(reason), source["id"]))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_SOURCE_REVOKED",
            entity_type="advisory_source", entity_id=source["id"],
            payload={"reason": _text(reason)})
    return source_view(store.q1("SELECT * FROM advisory_sources WHERE id=?",
                                (source["id"],)))


# ------------------------------------------------------------------ R3-01 ingest --
def ingest_notice(store: Store, actor, *, source_id, advisory_ref, version,
                  advisory_class, issued_at, available_at, review_status,
                  limitations, summary, approved_reference, site_scope=None,
                  issuer_person=None, review_ref=None, received_at=None,
                  correction_of_id=None, at=None) -> dict:
    """Admit one reviewed aggregate advisory — or refuse it, and say why.

    The refusals are the four ways an inbox becomes a rumour: an unauthorised
    sender, an incomplete record, an unreviewed notice, and an availability time
    that claims to precede the observation it describes.
    """
    layer = _require_layer(store, "ingest")
    auth.check_action(store, actor, "assessment_run")
    source = _source_or_404(store, source_id)
    site_scope = _text(site_scope) or source["site_ref"]
    missing = [field for field, value in (
        ("source_organisation", source["source_org"]),
        ("issuer_person", _text(issuer_person) or source["issuer_person"]),
        ("advisory_ref", _text(advisory_ref)),
        ("version", version),
        ("site_scope", site_scope),
        ("advisory_class", _text(advisory_class)),
        ("issued_at", _text(issued_at)),
        ("available_at", _text(available_at)),
        ("review_status", _text(review_status)),
        ("limitations", limitations if isinstance(limitations, (list, tuple)) else None),
        ("approved_reference", _text(approved_reference))) if not value]
    if missing:
        raise validation(
            "An advisory is admitted only with all eleven R3-01 fields; a record "
            "that cannot say who sent it, when it applied and what it does not "
            "cover is not an advisory.", code="ADVISORY_INCOMPLETE",
            missing=missing, required=list(NOTICE_FIELDS))
    if source["status"] != "ACTIVE":
        raise ApiError(
            422, "SENDER_NOT_AUTHORISED",
            "That source is revoked; a revoked sender is not a source, whatever "
            "the message says.", next_actions=["REGISTER_SOURCE"],
            source_id=source["id"], source_status=source["status"],
            revoked_reason=source["revoked_reason"])
    if site_scope != source["site_ref"]:
        raise ApiError(
            422, "SENDER_NOT_AUTHORISED",
            "That source is not authorised for this site scope.  A sender approved "
            "for one site cannot speak for another.",
            next_actions=["REGISTER_SOURCE"], source_id=source["id"],
            source_site=source["site_ref"], requested_site=site_scope)
    classes = json.loads(source["advisory_classes_json"] or "[]")
    advisory_class = _text(advisory_class).upper()
    if advisory_class not in classes:
        raise validation(
            "That source is not approved for this advisory class.",
            code="ADVISORY_CLASS_UNAUTHORISED", advisory_class=advisory_class,
            approved_classes=classes)
    status = _text(review_status).upper()
    if status not in REVIEW_STATES:
        raise validation("An advisory's review status is REVIEWED or UNREVIEWED.",
                         code="REVIEW_STATUS_UNKNOWN", review_status=status,
                         allowed=list(REVIEW_STATES))
    if status != "REVIEWED":
        raise ApiError(
            422, "ADVISORY_NOT_REVIEWED",
            "The platform receives reviewed aggregate advisories only; an unreviewed "
            "observation is the provider's work, not a notice here.",
            next_actions=["ASK_PROVIDER_FOR_REVIEWED_ADVISORY"],
            advisory_ref=_text(advisory_ref))
    try:
        version_no = int(version)
    except (TypeError, ValueError):
        raise validation("The advisory version is an integer.",
                         code="INVALID_NUMBER", field="version", value=version)
    if version_no < 1:
        raise validation("Advisory versions start at one.", code="INVALID_NUMBER",
                         field="version", value=str(version_no))
    issued = _instant(issued_at, "issued_at")
    available = _instant(available_at, "available_at")
    received = _instant(received_at, "received_at") if _text(received_at) else now_dt()
    if available < issued:
        raise ApiError(
            422, "AVAILABILITY_BEFORE_ISSUANCE",
            "An advisory cannot be available to a recipient before it was issued; "
            "the two timestamps are what a lead time is measured from.",
            next_actions=["CORRECT_INPUT"], issued_at=iso_z(issued),
            available_at=iso_z(available))
    if received < available:
        raise validation(
            "The platform cannot have received a notice before the provider made it "
            "available.", code="RECEIPT_BEFORE_AVAILABILITY",
            available_at=iso_z(available), received_at=iso_z(received))
    summary = _text(summary)
    if not summary:
        raise missing_basis("summary")
    if len(summary) > MAX_SUMMARY_CHARS:
        raise validation(
            "Only the minimum summary and the source reference are stored.  A long "
            "body is an unlicensed copy of the provider's report.",
            code="SUMMARY_NOT_MINIMAL", max_chars=MAX_SUMMARY_CHARS,
            supplied_chars=len(summary))
    reference = _text(approved_reference)
    if reference != source["approved_reference"]:
        raise validation(
            "The advisory cites the approved reference the agreement names; a "
            "different reference is a different document.",
            code="REFERENCE_NOT_APPROVED", approved_reference=reference,
            registered_reference=source["approved_reference"])
    limitations = [str(item) for item in _list(limitations, "limitations")]

    # A correction is checked before the duplicate rule: a payload that presents
    # itself as a correction gets the correction answer ("this is not a later
    # version"), which is what the sender meant, rather than "duplicate".
    corrected = _notice_or_404(store, correction_of_id) if _text(correction_of_id) else None
    if corrected and corrected["advisory_ref"] != _text(advisory_ref):
        raise validation(
            "A correction corrects the same advisory; a different reference is a "
            "different advisory.", code="CORRECTION_REF_MISMATCH",
            correction_of_id=corrected["id"],
            advisory_ref=_text(advisory_ref), corrected_ref=corrected["advisory_ref"])
    if corrected and corrected["status"] == "ACTIVE" and version_no <= corrected["version"]:
        raise validation(
            "A correction carries a later version than the notice it corrects.",
            code="CORRECTION_VERSION_NOT_LATER", correction_of_id=corrected["id"],
            corrected_version=corrected["version"], version=version_no)

    # A duplicate is replayed exactly once: the second ingest answers with the
    # first record and adds nothing — no second route, no second alert.
    prior_same = store.q1(
        "SELECT * FROM advisory_notices WHERE source_id=? AND advisory_ref=? "
        "AND version=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (source["id"], _text(advisory_ref), version_no))
    if prior_same:
        with store.tx() as conn:
            conn.execute("UPDATE advisory_notices SET duplicate_replays="
                         "duplicate_replays+1 WHERE id=?", (prior_same["id"],))
            store.append_event(
                conn, organisation_id=actor.acting_org_id, project_id=None,
                actor_person_id=actor.person_id, action="ADVISORY_DUPLICATE_REPLAYED",
                entity_type="advisory_notice", entity_id=prior_same["id"],
                payload={"advisory_ref": _text(advisory_ref),
                         "version": version_no})
        view = notice_view(store, prior_same["id"])
        view.update({"duplicate": True, "duplicate_of": prior_same["id"],
                     "routed": False, "duplicate_replays": prior_same["duplicate_replays"] + 1,
                     "layer": layer["state"]})
        return view

    notice_id = new_id("NTC")
    moment = iso_z(at or now_dt())
    correction_recipients = []
    with store.tx() as conn:
        if corrected:
            conn.execute(
                "UPDATE advisory_notices SET status='SUPERSEDED', corrected_by_id=? "
                "WHERE id=?", (notice_id, corrected["id"]))
        conn.execute(
            "INSERT INTO advisory_notices(id,source_id,advisory_ref,version,"
            "advisory_class,site_ref,issued_at,available_at,received_at,"
            "review_status,reviewed_by,reviewed_at,limitations_json,summary,"
            "approved_reference,status,correction_of_id,corrected_by_id,"
            "duplicate_of_id,duplicate_replays,withdrawal_reason,withdrawn_at,"
            "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (notice_id, source["id"], _text(advisory_ref), version_no,
             advisory_class, site_scope, iso_z(issued), iso_z(available),
             iso_z(received), status,
             _person(store, issuer_person)["id"] if _text(issuer_person)
             else source["issuer_person"],
             moment, json.dumps(limitations), summary, reference, "ACTIVE",
             corrected["id"] if corrected else None, None, None, 0, None, None,
             moment))
        # A correction reaches every earlier recipient, with current authority.
        if corrected:
            for route in store.q(
                    "SELECT DISTINCT duty_contact_id FROM advisory_routes "
                    "WHERE notice_id=?", (corrected["id"],)):
                route_id = new_id("RTE")
                conn.execute(
                    "INSERT INTO advisory_routes(id,notice_id,kind,duty_contact_id,"
                    "duty_group,dispatched_at,delivered_at,acknowledged_at,"
                    "acknowledged_by,resolved_at,resolution,repeat_count,"
                    "repeat_of_id,status,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (route_id, notice_id, "CORRECTION", route["duty_contact_id"],
                     _duty_group(store, route["duty_contact_id"]), moment, None,
                     None, None, None, None, 0, None, "DISPATCHED", moment))
                correction_recipients.append(route_id)
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_INGESTED",
            entity_type="advisory_notice", entity_id=notice_id,
            payload={"advisory_ref": _text(advisory_ref), "version": version_no,
                     "source_id": source["id"], "issued_at": iso_z(issued),
                     "available_at": iso_z(available),
                     "correction_of": corrected["id"] if corrected else None,
                     "correction_recipients": correction_recipients})
    view = notice_view(store, notice_id)
    view.update({"duplicate": False, "duplicate_of": None, "routed": False,
                 "correction_recipients": correction_recipients,
                 "layer": layer["state"]})
    return view


def notice_view(store: Store, notice_id) -> dict:
    row = _notice_or_404(store, notice_id)
    source = _source_or_404(store, row["source_id"])
    routes = [dict(item) for item in store.q(
        "SELECT * FROM advisory_routes WHERE notice_id=? ORDER BY dispatched_at, rowid",
        (row["id"],))]
    return {
        "notice_id": row["id"],
        "source": {"source_id": source["id"], "source_org": source["source_org"],
                   "source_name": source["source_name"],
                   "issuer_person": row["reviewed_by"] or source["issuer_person"],
                   "agreement_ref": source["agreement_ref"],
                   "approved_reference": row["approved_reference"]},
        "advisory_ref": row["advisory_ref"], "version": row["version"],
        "advisory_class": row["advisory_class"], "site_ref": row["site_ref"],
        "issued_at": row["issued_at"], "available_at": row["available_at"],
        "received_at": row["received_at"],
        "review_status": row["review_status"],
        "limitations": json.loads(row["limitations_json"] or "[]"),
        "summary": row["summary"],
        "approved_reference": row["approved_reference"],
        "status": row["status"],
        "correction_of": row["correction_of_id"],
        "corrected_by": row["corrected_by_id"],
        "duplicate_of": row["duplicate_of_id"],
        "duplicate_replays": row["duplicate_replays"],
        "withdrawal_reason": row["withdrawal_reason"],
        "withdrawn_at": row["withdrawn_at"],
        "active": row["status"] == "ACTIVE",
        "routes": len(routes),
        "route_ids": [route["id"] for route in routes],
        # §28: an advisory is information.  These three are not settings.
        "can_remove_holds": False,
        "can_satisfy_passport_check": False,
        "affects_current_status": False,
    }


def notices(store: Store, actor=None, *, site_ref=None, status=None) -> list:
    clauses, params = [], []
    if site_ref:
        clauses.append("site_ref=?")
        params.append(_text(site_ref))
    if status:
        clauses.append("status=?")
        params.append(_text(status).upper())
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = store.q("SELECT id FROM advisory_notices" + where +
                   " ORDER BY available_at, rowid", tuple(params))
    return [notice_view(store, row["id"]) for row in rows]


def active_version(store: Store, source_id, advisory_ref) -> dict:
    """The one live version of an advisory — or an honest count of what is not."""
    rows = [dict(row) for row in store.q(
        "SELECT * FROM advisory_notices WHERE source_id=? AND advisory_ref=? "
        "AND status='ACTIVE' ORDER BY version DESC", (_text(source_id),
                                                      _text(advisory_ref)))]
    if not rows:
        return {"active": None, "active_count": 0, "versions": 0,
                "statuses": _version_statuses(store, source_id, advisory_ref)}
    return {"active": notice_view(store, rows[0]["id"]),
            "active_count": len(rows), "versions": len(store.q(
                "SELECT id FROM advisory_notices WHERE source_id=? AND "
                "advisory_ref=?", (_text(source_id), _text(advisory_ref)))),
            "statuses": _version_statuses(store, source_id, advisory_ref)}


def _version_statuses(store: Store, source_id, advisory_ref) -> list:
    return [{"notice_id": row["id"], "version": row["version"],
             "status": row["status"],
             "correction_of": row["correction_of_id"],
             "corrected_by": row["corrected_by_id"]}
            for row in store.q("SELECT * FROM advisory_notices WHERE source_id=? "
                               "AND advisory_ref=? ORDER BY version",
                               (_text(source_id), _text(advisory_ref)))]


def withdraw_notice(store: Store, actor, *, notice_id, reason, at=None) -> dict:
    """Withdraw, preserve, and tell every recipient — in that order."""
    _require_layer(store, "withdrawal")
    auth.check_action(store, actor, "assessment_run")
    notice = _notice_or_404(store, notice_id)
    if notice["status"] == "WITHDRAWN":
        raise validation("That advisory is already withdrawn, and it stays on "
                         "record.", code="ALREADY_WITHDRAWN",
                         notice_id=notice["id"], withdrawn_at=notice["withdrawn_at"])
    if not _text(reason):
        raise missing_basis("reason")
    moment = iso_z(at or now_dt())
    notified = []
    with store.tx() as conn:
        conn.execute(
            "UPDATE advisory_notices SET status='WITHDRAWN', withdrawal_reason=?, "
            "withdrawn_at=? WHERE id=?", (_text(reason), moment, notice["id"]))
        for route in store.q(
                "SELECT DISTINCT duty_contact_id FROM advisory_routes WHERE "
                "notice_id=?", (notice["id"],)):
            route_id = new_id("RTE")
            conn.execute(
                "INSERT INTO advisory_routes(id,notice_id,kind,duty_contact_id,"
                "duty_group,dispatched_at,delivered_at,acknowledged_at,"
                "acknowledged_by,resolved_at,resolution,repeat_count,repeat_of_id,"
                "status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (route_id, notice["id"], "WITHDRAWAL", route["duty_contact_id"],
                 _duty_group(store, route["duty_contact_id"]), moment, None, None,
                 None, None, None, 0, None, "DISPATCHED", moment))
            notified.append(route_id)
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_WITHDRAWN",
            entity_type="advisory_notice", entity_id=notice["id"],
            payload={"reason": _text(reason), "notified": notified,
                     "corrected_by": notice["corrected_by_id"]})
    view = notice_view(store, notice["id"])
    view["notified_route_ids"] = notified
    return view


def _duty_group(store: Store, contact_id) -> str:
    row = store.q1("SELECT group_key FROM operations_contacts WHERE id=?",
                   (_text(contact_id),))
    return row["group_key"] if row else ""


# ------------------------------------------------------------------- R3-02 route --
def _duty_contact(store: Store, contact_id, at) -> dict:
    row = store.q1("SELECT * FROM operations_contacts WHERE id=?",
                   (_text(contact_id),))
    if not row:
        raise ApiError(404, "DUTY_GROUP_UNKNOWN",
                       "That duty contact is not on the utility's roster.",
                       next_actions=["LIST_ROSTER"], duty_contact_id=_text(contact_id))
    contact = dict(row)
    if contact["status"] != "active":
        raise validation("That roster contact is not active, so it cannot be the "
                         "named duty group.", code="DUTY_GROUP_INACTIVE",
                         duty_contact_id=contact["id"],
                         contact_status=contact["status"])
    if not operations.staffed_at(contact, at):
        raise validation(
            "The named duty group is not staffed at this hour; §28 requires agreed "
            "duty hours and a direct fallback rather than an alert into an empty "
            "room.", code="DUTY_GROUP_UNSTAFFED",
            duty_contact_id=contact["id"], staffed_window=(
                f'{contact["staffed_from"]}–{contact["staffed_to"]}'),
            direct_fallback=_fallback_text(store))
    return contact


def _fallback_text(store: Store) -> str:
    row = store.q1("SELECT * FROM inbox_promotions WHERE superseded_by IS NULL "
                   "ORDER BY approved_at DESC, rowid DESC")
    return row["direct_fallback"] if row else ""


def route_notice(store: Store, actor, *, notice_id, duty_contact_id, at=None) -> dict:
    """Dispatch one advisory to the utility's named duty group."""
    _require_layer(store, "routing")
    auth.check_action(store, actor, "assessment_run")
    notice = _notice_or_404(store, notice_id)
    if notice["status"] != "ACTIVE":
        raise validation(
            "A withdrawn or superseded advisory is not dispatched.  It is preserved "
            "and shown, not re-sent as if it were current.",
            code="ADVISORY_NOT_ACTIVE", notice_id=notice["id"],
            notice_status=notice["status"])
    moment = at or now_dt()
    contact = _duty_contact(store, duty_contact_id, moment)
    route_id = new_id("RTE")
    stamp = iso_z(moment)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO advisory_routes(id,notice_id,kind,duty_contact_id,"
            "duty_group,dispatched_at,delivered_at,acknowledged_at,acknowledged_by,"
            "resolved_at,resolution,repeat_count,repeat_of_id,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (route_id, notice["id"], "ADVISORY", contact["id"],
             contact["group_key"], stamp, None, None, None, None, None, 0, None,
             "DISPATCHED", stamp))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_DISPATCHED",
            entity_type="advisory_route", entity_id=route_id,
            payload={"notice_id": notice["id"], "duty_contact_id": contact["id"],
                     "duty_group": contact["group_key"]})
    return route_view(store, route_id)


def repeat_alert(store: Store, actor, *, route_id, reason="", at=None) -> dict:
    """A repeat alert is its own row, pointing at the alert it repeats."""
    _require_layer(store, "repeat alert")
    auth.check_action(store, actor, "assessment_run")
    prior = _route_or_404(store, route_id)
    notice = _notice_or_404(store, prior["notice_id"])
    if notice["status"] != "ACTIVE":
        raise validation("A withdrawn advisory is not repeated as a current alert.",
                         code="ADVISORY_NOT_ACTIVE", notice_id=notice["id"],
                         notice_status=notice["status"])
    moment = at or now_dt()
    new_route = new_id("RTE")
    with store.tx() as conn:
        conn.execute("UPDATE advisory_routes SET repeat_count=repeat_count+1 "
                     "WHERE id=?", (prior["id"],))
        conn.execute(
            "INSERT INTO advisory_routes(id,notice_id,kind,duty_contact_id,"
            "duty_group,dispatched_at,delivered_at,acknowledged_at,acknowledged_by,"
            "resolved_at,resolution,repeat_count,repeat_of_id,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_route, notice["id"], "ADVISORY", prior["duty_contact_id"],
             prior["duty_group"], iso_z(moment), None, None, None, None, None, 0,
             prior["id"], "DISPATCHED", iso_z(moment)))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_REPEAT_ALERT",
            entity_type="advisory_route", entity_id=new_route,
            payload={"repeat_of": prior["id"], "reason": _text(reason)})
    return route_view(store, new_route)


def deliver_route(store: Store, actor, *, route_id, at=None) -> dict:
    _require_layer(store, "delivery")
    auth.check_action(store, actor, "assessment_run")
    route = _route_or_404(store, route_id)
    if route["delivered_at"]:
        return route_view(store, route["id"])
    moment = iso_z(at or now_dt())
    with store.tx() as conn:
        conn.execute("UPDATE advisory_routes SET delivered_at=?, status='DELIVERED' "
                     "WHERE id=?", (moment, route["id"]))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_DELIVERED",
            entity_type="advisory_route", entity_id=route["id"],
            payload={"notice_id": route["notice_id"]})
    return route_view(store, route["id"])


def acknowledge_route(store: Store, actor, *, route_id, at=None) -> dict:
    """A human acknowledgement, by a named person.  Delivery is not an answer."""
    _require_layer(store, "acknowledgement")
    auth.check_action(store, actor, "assessment_run")
    route = _route_or_404(store, route_id)
    if not route["delivered_at"]:
        raise validation(
            "An alert cannot be acknowledged before it was delivered; a technical "
            "delivery and an operational acknowledgement are separate timestamps.",
            code="DELIVERY_MISSING", route_id=route["id"])
    if route["acknowledged_at"]:
        return route_view(store, route["id"])
    moment = iso_z(at or now_dt())
    with store.tx() as conn:
        conn.execute("UPDATE advisory_routes SET acknowledged_at=?, "
                     "acknowledged_by=?, status='ACKNOWLEDGED' WHERE id=?",
                     (moment, actor.person_id, route["id"]))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_ACKNOWLEDGED",
            entity_type="advisory_route", entity_id=route["id"],
            payload={"notice_id": route["notice_id"], "acknowledged_by":
                     actor.person_id})
    return route_view(store, route["id"])


def resolve_route(store: Store, actor, *, route_id, resolution, at=None) -> dict:
    """Resolution needs an acknowledgement and a documented action.

    "No unattended alert is counted as handled" — so a route that was never
    acknowledged cannot be resolved, and silence is never recorded as an outcome.
    """
    _require_layer(store, "resolution")
    auth.check_action(store, actor, "assessment_run")
    route = _route_or_404(store, route_id)
    if not route["acknowledged_at"]:
        raise ApiError(
            422, "ACKNOWLEDGEMENT_MISSING",
            "Nobody acknowledged this alert, so there is no handling to record.  An "
            "unattended alert stays unattended rather than being resolved on behalf "
            "of a person who never answered.",
            next_actions=["ACKNOWLEDGE_ROUTE"], route_id=route["id"],
            route_status=route["status"])
    if not _text(resolution):
        raise missing_basis("resolution")
    moment = iso_z(at or now_dt())
    with store.tx() as conn:
        conn.execute("UPDATE advisory_routes SET resolved_at=?, resolution=?, "
                     "status='RESOLVED' WHERE id=?",
                     (moment, _text(resolution), route["id"]))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_RESOLVED",
            entity_type="advisory_route", entity_id=route["id"],
            payload={"notice_id": route["notice_id"],
                     "resolution": _text(resolution)})
    return route_view(store, route["id"])


def route_view(store: Store, route_id) -> dict:
    row = _route_or_404(store, route_id)
    return {
        "route_id": row["id"], "notice_id": row["notice_id"],
        "kind": row["kind"], "duty_contact_id": row["duty_contact_id"],
        "duty_group": row["duty_group"],
        "dispatched_at": row["dispatched_at"], "delivered_at": row["delivered_at"],
        "acknowledged_at": row["acknowledged_at"],
        "acknowledged_by": row["acknowledged_by"],
        "resolved_at": row["resolved_at"], "resolution": row["resolution"],
        "repeat_count": row["repeat_count"], "repeat_of": row["repeat_of_id"],
        "status": row["status"],
        "unattended": not row["acknowledged_at"],
        "is_a_handled_alert": bool(row["acknowledged_at"]),
        "can_remove_holds": False,
    }


def routes(store: Store, actor=None, *, notice_id=None) -> list:
    if notice_id:
        rows = store.q("SELECT id FROM advisory_routes WHERE notice_id=? "
                       "ORDER BY dispatched_at, rowid", (_text(notice_id),))
    else:
        rows = store.q("SELECT id FROM advisory_routes ORDER BY dispatched_at, rowid")
    return [route_view(store, row["id"]) for row in rows]


def link_advisory(store: Store, actor, *, notice_id, batch_id, basis,
                  contractor_visible=False, sharing_ref=None, at=None) -> dict:
    """Link an advisory to a case — on a documented basis, never on a coincidence.

    §28: "Allow a role-limited utility reviewer to link an advisory to a case with a
    documented basis.  Contractor visibility requires a separate sharing
    determination."  The row records a link, not a cause: there is no field in this
    schema that says a project is responsible for an advisory.
    """
    _require_layer(store, "linking")
    auth.check_action(store, actor, "assessment_run")
    notice = _notice_or_404(store, notice_id)
    basis = _text(basis)
    if not basis:
        raise missing_basis("basis")
    lowered = basis.lower()
    if any(phrase in lowered for phrase in NON_BASES):
        raise ApiError(
            422, "BASIS_IS_NOT_EVIDENCE",
            "Temporal overlap, proximity and similarity are not a documented basis.  "
            "Never infer source from temporal overlap, and never label an unrelated "
            "project responsible.",
            next_actions=["RECORD_THE_DOCUMENTED_BASIS"], basis=basis,
            advisory_ref=notice["advisory_ref"])
    batch = store.q1("SELECT * FROM batches WHERE id=?", (_text(batch_id),))
    if not batch:
        raise ApiError(404, "NOT_FOUND", "Resource not found.",
                       next_actions=["CHECK_IDENTIFIER_OR_ACCESS"])
    satisfy, _ = _readable_project(store, actor, batch["project_id"])
    if not satisfy:
        raise ApiError(403, "OUT_OF_SCOPE",
                       "That case is not one this reviewer may link.",
                       next_actions=["REQUEST_SCOPED_GRANT"])
    sharing = _text(sharing_ref)
    if contractor_visible and not sharing:
        raise validation(
            "Contractor visibility needs its own sharing determination; a link here "
            "is not a disclosure decision.", code="SHARING_DETERMINATION_MISSING",
            notice_id=notice["id"], batch_id=batch["id"])
    existing = store.q1("SELECT * FROM advisory_links WHERE notice_id=? AND "
                        "batch_id=?", (notice["id"], batch["id"]))
    if existing:
        return link_view(store, existing["id"])
    link_id = new_id("LNK")
    moment = iso_z(at or now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO advisory_links(id,notice_id,batch_id,project_id,basis,role,"
            "linked_by,linked_at,contractor_visible,sharing_ref) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (link_id, notice["id"], batch["id"], batch["project_id"], basis,
             "LINKED_BY_REVIEWER", actor.person_id, moment,
             1 if contractor_visible else 0, sharing or None))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=batch["project_id"], actor_person_id=actor.person_id,
            action="ADVISORY_LINKED", entity_type="advisory_link",
            entity_id=link_id,
            payload={"notice_id": notice["id"], "batch_id": batch["id"],
                     "basis": basis, "contractor_visible": bool(contractor_visible)})
    return link_view(store, link_id)


def _readable_project(store: Store, actor, project_id):
    from . import cases as _cases
    try:
        batch = store.q1("SELECT * FROM batches WHERE project_id=? LIMIT 1",
                         (project_id,))
        if not batch:
            return True, None
        _cases.require_batch_access(store, actor, batch["id"])
        return True, None
    except ApiError:
        return False, None


def link_view(store: Store, link_id) -> dict:
    row = store.q1("SELECT * FROM advisory_links WHERE id=?", (link_id,))
    if not row:
        raise ApiError(404, "LINK_NOT_FOUND", "That link is not recorded.",
                       next_actions=["LIST_LINKS"])
    row = dict(row)
    return {
        "link_id": row["id"], "notice_id": row["notice_id"],
        "batch_id": row["batch_id"], "project_id": row["project_id"],
        "basis": row["basis"], "role": row["role"],
        "linked_by": row["linked_by"], "linked_at": row["linked_at"],
        "contractor_visible": bool(row["contractor_visible"]),
        "sharing_ref": row["sharing_ref"],
        # The vocabulary has no word for responsibility, on purpose.
        "responsible_project": None,
        "labels_a_project_responsible": False,
    }


def related_cases(store: Store, actor, *, notice_id, window_hours=48) -> dict:
    """Possible temporal overlaps — and nothing stronger than that."""
    notice = _notice_or_404(store, notice_id)
    moment = parse_instant(notice["available_at"], "available_at")
    low = iso_z(moment - timedelta(hours=int(window_hours)))
    high = iso_z(moment + timedelta(hours=int(window_hours)))
    candidates = []
    for row in store.q(
            "SELECT b.id, b.project_id, b.created_at FROM batches b "
            "WHERE b.created_at BETWEEN ? AND ? ORDER BY b.created_at LIMIT 50",
            (low, high)):
        readable, _ = _readable_project(store, actor, row["project_id"])
        if not readable:
            continue
        linked = store.q1("SELECT id FROM advisory_links WHERE notice_id=? AND "
                          "batch_id=?", (notice["id"], row["id"]))
        candidates.append({
            "batch_id": row["id"], "project_id": row["project_id"],
            "batch_created_at": row["created_at"],
            "role": "POSSIBLE_TEMPORAL_OVERLAP",
            "responsible": False,
            "linked": bool(linked),
            "note": ("A shared hour is not a shared cause: this is a possible "
                     "temporal overlap and nothing about it assigns responsibility."),
        })
    return {"notice_id": notice["id"], "window_hours": int(window_hours),
            "candidates": candidates,
            "overlap_count": len(candidates),
            "responsibility_assigned": False,
            "unlinked_is_valid": True}


# ---------------------------------------------------------------- R3-03 evaluate --
def lead_time_hours(existing_channel_at, new_channel_at) -> float:
    """§28's definition, with the sign kept.

    "Define lead time as the existing channel's first actionable timestamp minus the
    new channel's first actionable timestamp…  Positive values indicate earlier
    availability through the new route."  A negative result is a true result: the
    familiar channel was faster, and hiding that is the failure A13 names.
    """
    existing = _instant(existing_channel_at, "existing_channel_at")
    new = _instant(new_channel_at, "new_channel_at")
    return round((existing - new).total_seconds() / 3600.0, 3)


def record_episode(store: Store, actor, *, staffed_period, existing_channel_at=None,
                   new_channel_at=None, notice_id=None, batch_id=None,
                   review_state="COMPLETED", action_required=None,
                   acknowledged_at=None, first_response_at=None,
                   review_minutes=0, duplicate_minutes=0, correction_minutes=0,
                   on_call_minutes=0, reassignment_minutes=0, at=None) -> dict:
    """One episode of the prospective comparison, with its cost in staff minutes."""
    _require_layer(store, "episode measurement")
    auth.check_action(store, actor, "assessment_run")
    period = _text(staffed_period)
    if not period:
        raise missing_basis("staffed_period")
    if not _text(existing_channel_at) and not _text(new_channel_at) \
            and not _text(notice_id):
        raise missing_basis("existing_channel_at or new_channel_at")
    state = _text(review_state).upper()
    if state not in EPISODE_REVIEW_STATES:
        raise validation("An episode's review is COMPLETED or OPEN.",
                         code="REVIEW_STATE_UNKNOWN", review_state=state,
                         allowed=list(EPISODE_REVIEW_STATES))
    notice = _notice_or_404(store, notice_id) if _text(notice_id) else None
    if notice and not _text(new_channel_at):
        # An episode about a notice *has* a new-channel timestamp: the moment the
        # recipient could see it.
        new_channel_at = notice["available_at"]
    if notice and _text(new_channel_at):
        # The only legitimate new-channel timestamp is the one the recipient could
        # see.  Passing the issued time would credit the route with the provider's
        # own latency — "an earlier observation issued later receives no artificial
        # lead-time credit".
        supplied = _instant(new_channel_at, "new_channel_at")
        available = parse_instant(notice["available_at"], "available_at")
        if supplied < available:
            raise ApiError(
                422, "LEAD_TIME_FROM_ISSUANCE",
                "The new-channel timestamp is the one available to the recipient, "
                "including any delay between observation, approval and publication.  "
                "Using the issued time would invent lead time the route did not "
                "deliver.", next_actions=["USE_AVAILABLE_AT"],
                notice_id=notice["id"], issued_at=notice["issued_at"],
                available_at=notice["available_at"],
                supplied_at=iso_z(supplied))
        new_channel_at = iso_z(available)
    goods = {
        "review_minutes": _number(review_minutes, "review_minutes"),
        "duplicate_minutes": _number(duplicate_minutes, "duplicate_minutes"),
        "correction_minutes": _number(correction_minutes, "correction_minutes"),
        "on_call_minutes": _number(on_call_minutes, "on_call_minutes"),
        "reassignment_minutes": _number(reassignment_minutes, "reassignment_minutes"),
    }
    for field, value in goods.items():
        if value < 0:
            raise validation("Staff minutes cannot be negative.", code="INVALID_NUMBER",
                             field=field, value=str(value))
    lead = (lead_time_hours(existing_channel_at, new_channel_at)
            if _text(existing_channel_at) and _text(new_channel_at) else None)
    action = None if action_required is None else (1 if action_required else 0)
    episode_id = new_id("EPS")
    moment = iso_z(at or now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO advisory_episodes(id,notice_id,batch_id,existing_channel_at,"
            "new_channel_at,lead_time_hours,review_state,action_required,"
            "acknowledged_at,first_response_at,review_minutes,duplicate_minutes,"
            "correction_minutes,on_call_minutes,reassignment_minutes,staffed_period,"
            "reviewed_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (episode_id, notice["id"] if notice else None, _text(batch_id) or None,
             iso_z(_instant(existing_channel_at, "existing_channel_at"))
             if _text(existing_channel_at) else None,
             iso_z(_instant(new_channel_at, "new_channel_at"))
             if _text(new_channel_at) else None, lead, state, action,
             _text(acknowledged_at) or None, _text(first_response_at) or None,
             float(goods["review_minutes"]), float(goods["duplicate_minutes"]),
             float(goods["correction_minutes"]), float(goods["on_call_minutes"]),
             float(goods["reassignment_minutes"]), period, actor.person_id, moment))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=None, actor_person_id=actor.person_id,
            action="ADVISORY_EPISODE_RECORDED",
            entity_type="advisory_episode", entity_id=episode_id,
            payload={"notice_id": notice["id"] if notice else None,
                     "lead_time_hours": lead, "review_state": state,
                     "matched": lead is not None})
    return episode_view(store, episode_id)


def episode_view(store: Store, episode_id) -> dict:
    row = store.q1("SELECT * FROM advisory_episodes WHERE id=?", (episode_id,))
    if not row:
        raise ApiError(404, "EPISODE_NOT_FOUND", "That episode is not recorded.",
                       next_actions=["LIST_EPISODES"])
    row = dict(row)
    minutes = (row["review_minutes"] + row["duplicate_minutes"]
               + row["correction_minutes"] + row["on_call_minutes"]
               + row["reassignment_minutes"])
    return {
        "episode_id": row["id"], "notice_id": row["notice_id"],
        "batch_id": row["batch_id"],
        "existing_channel_at": row["existing_channel_at"],
        "new_channel_at": row["new_channel_at"],
        "lead_time_hours": row["lead_time_hours"],
        "matched": row["lead_time_hours"] is not None,
        "negative_lead_time": (row["lead_time_hours"] is not None
                               and row["lead_time_hours"] < 0),
        "review_state": row["review_state"],
        "action_required": (None if row["action_required"] is None
                            else bool(row["action_required"])),
        "acknowledged_at": row["acknowledged_at"],
        "first_response_at": row["first_response_at"],
        "minutes": {"review": row["review_minutes"],
                    "duplicates": row["duplicate_minutes"],
                    "corrections": row["correction_minutes"],
                    "on_call": row["on_call_minutes"],
                    "reassignment": row["reassignment_minutes"],
                    "total": round(minutes, 3)},
        "staffed_period": row["staffed_period"],
        "reviewed_by": row["reviewed_by"],
    }


def _median(values):
    ordered = sorted(values)
    count = len(ordered)
    if not count:
        return None
    middle = count // 2
    if count % 2:
        return round(ordered[middle], 3)
    return round((ordered[middle - 1] + ordered[middle]) / 2.0, 3)


def _hours_between(start, end):
    if not _text(start) or not _text(end):
        return None
    a = parse_instant(start, "start")
    b = parse_instant(end, "end")
    return round((b - a).total_seconds() / 3600.0, 3)


def evaluate_inbox(store: Store, actor=None, *, site_ref=None) -> dict:
    """R3-03's report: matches, misses, negative lead times, response, workload.

    Nothing here is estimated.  An episode with both timestamps is matched; an
    episode with one is counted in its own column; an unacknowledged alert is
    counted as unattended and never as handled; actionability is computed over
    completed reviews, and open reviews are reported beside it rather than folding
    into the denominator.
    """
    rows = [episode_view(store, row["id"]) for row in store.q(
        "SELECT id FROM advisory_episodes ORDER BY created_at, rowid")]
    if site_ref:
        keep = set()
        for row in store.q("SELECT id FROM advisory_notices WHERE site_ref=?",
                           (_text(site_ref),)):
            keep.add(row["id"])
        rows = [row for row in rows
                if row["notice_id"] in keep or row["notice_id"] is None]
    matched = [row for row in rows if row["matched"]]
    new_only = [row for row in rows
                if not row["matched"] and row["new_channel_at"]]
    existing_only = [row for row in rows
                     if not row["matched"] and row["existing_channel_at"]]
    negative = [row for row in matched if row["negative_lead_time"]]
    completed = [row for row in rows if row["review_state"] == "COMPLETED"]
    open_reviews = [row for row in rows if row["review_state"] == "OPEN"]
    actionable = [row for row in completed if row["action_required"]]
    ack_hours = [value for value in
                 (_hours_between(row["new_channel_at"], row["acknowledged_at"])
                  for row in rows if row["new_channel_at"]) if value is not None]
    response_hours = [value for value in
                      (_hours_between(row["acknowledged_at"], row["first_response_at"])
                       for row in rows if row["acknowledged_at"]) if value is not None]
    by_period = {}
    for row in rows:
        bucket = by_period.setdefault(row["staffed_period"],
                                      {"period": row["staffed_period"],
                                       "episodes": 0, "minutes": 0.0})
        bucket["episodes"] += 1
        bucket["minutes"] = round(bucket["minutes"] + row["minutes"]["total"], 3)
    route_rows = [route_view(store, row["id"]) for row in store.q(
        "SELECT id FROM advisory_routes ORDER BY dispatched_at, rowid")]
    handled = [route for route in route_rows if route["acknowledged_at"]]
    unattended = [route for route in route_rows if route["unattended"]]
    return {
        "episodes": len(rows),
        "matched_episodes": len(matched),
        "new_channel_only": len(new_only),
        "existing_channel_only": len(existing_only),
        "missing_matches": len(new_only) + len(existing_only),
        "lead_time_hours": {
            "median": _median([row["lead_time_hours"] for row in matched]),
            "values": [row["lead_time_hours"] for row in matched],
            "negative_count": len(negative),
            "negative_episodes": [row["episode_id"] for row in negative],
            "hidden": False,
            "note": ("Negative lead times are reported as measured: the existing "
                     "channel was faster for those episodes."),
        },
        "time_to_acknowledgement_hours": {
            "median": _median(ack_hours), "values": ack_hours,
            "measured": len(ack_hours)},
        "time_to_first_response_hours": {
            "median": _median(response_hours), "values": response_hours,
            "measured": len(response_hours)},
        "actionability": {
            "completed_reviews": len(completed),
            "requiring_action": len(actionable),
            "ratio": (round(len(actionable) / len(completed), 3) if completed else None),
            "open_reviews": len(open_reviews),
            "denominator": "completed reviews only",
        },
        "workload": {
            "by_period": sorted(by_period.values(), key=lambda item: item["period"]),
            "total_minutes": round(sum(item["minutes"] for item in by_period.values()),
                                   3),
            "includes_on_call_and_reassignment": True,
        },
        "alerts": {
            "dispatched": len(route_rows),
            "handled": len(handled),
            "unattended": len(unattended),
            "unattended_route_ids": [route["route_id"] for route in unattended],
            "unattended_counted_as_handled": False,
        },
    }


# --------------------------------------------------------------- the feed's honesty --
UNAVAILABLE_TEXT = "Monitoring information unavailable."


def feed_state(store: Store, *, site_ref=None, at=None, max_age_hours=24) -> dict:
    """What the screen says when there is no current advisory — and what it cannot do.

    §28: *"If the feed is missing or stale, show 'Monitoring information unavailable.'
    Continue the utility's established process.  The absence of a warning can never
    satisfy a passport check or remove a hold."*  So the answer carries the sentence
    and three false flags, and there is no argument that turns them true.
    """
    moment = at or now_dt()
    if isinstance(moment, str):
        moment = parse_instant(moment, "at")
    row = store.q1(
        "SELECT * FROM advisory_notices WHERE status='ACTIVE' "
        + ("AND site_ref=? " if site_ref else "")
        + "ORDER BY available_at DESC, rowid DESC LIMIT 1",
        (_text(site_ref),) if site_ref else ())
    layer = _layer_row(store, "LAYER3")
    if not row:
        return {"available": False, "text": UNAVAILABLE_TEXT,
                "reason": "NO_ADVISORY_ON_RECORD", "as_of": None,
                "site_ref": _text(site_ref) or None,
                "layer_state": layer["state"], "age_hours": None,
                "max_age_hours": int(max_age_hours),
                "affects_current_status": False, "satisfies_passport_check": False,
                "can_remove_holds": False,
                "guidance": ("Continue the utility's established process; the "
                             "absence of a warning is not evidence of safety.")}
    available = parse_instant(row["available_at"], "available_at")
    age = (moment - available).total_seconds() / 3600.0
    stale = age > float(max_age_hours)
    return {"available": not stale,
            "text": UNAVAILABLE_TEXT if stale else
                    ("Monitoring information available as of "
                     f"{row['available_at']}."),
            "reason": "STALE_FEED" if stale else None,
            "notice_id": row["id"], "advisory_ref": row["advisory_ref"],
            "as_of": row["available_at"], "age_hours": round(age, 2),
            "max_age_hours": int(max_age_hours),
            "site_ref": row["site_ref"], "layer_state": layer["state"],
            "affects_current_status": False, "satisfies_passport_check": False,
            "can_remove_holds": False,
            "guidance": ("Continue the utility's established process; the absence "
                         "of a warning is not evidence of safety.")}


def holds_unchanged(store: Store) -> dict:
    """The holds that exist now — so a caller can prove a feed did not lift one.

    "The absence of a warning can never satisfy a passport check or remove a hold":
    the only rows that stop a hold are a hold's own release, so this snapshot is
    taken before and after a feed state and must be identical.
    """
    rows = [dict(row) for row in store.q(
        "SELECT id, status, release_reason, released_at FROM holds ORDER BY id")]
    holding = [row["id"] for row in rows
               if row["status"] in ("protective", "confirmed")]
    return {"holding": holding, "total": len(rows),
            "released": len([row for row in rows if row["status"] in
                             ("released", "cleared_mistaken")]),
            "by_status": {status: len([row for row in rows
                                       if row["status"] == status])
                          for status in sorted({row["status"] for row in rows})}}


# ---------------------------------------------------------------------- replay --
def provider_fixture(store: Store, *, at=None) -> dict:
    """Fixture only: a fictional monitoring provider and its authorised issuer.

    The provider is a separate organisation with its own named person, because "no
    false source claim" is only testable when the source is somebody other than the
    utility.  Nothing here is domain behaviour.
    """
    moment = iso_z(at or now_dt())
    org_id, person_id = "ORG-AQUAWATCH-DEMO", "PER-AQUAWATCH-ISSUER"
    with store.tx() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO organisations(id,legal_name,display_name,org_type,"
            "status,verified_by,verified_at,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (org_id, "AquaWatch Monitoring Services Private Limited (fictional)",
             "AquaWatch (fictional)", "monitoring_provider", "verified",
             "PER-FARAH-DEMO", moment, moment))
        conn.execute(
            "INSERT OR IGNORE INTO persons(id,email,display_name,mfa_enrolled,status,"
            "created_at) VALUES(?,?,?,?,?,?)",
            (person_id, "issuer@aquawatch.example",
             "Ishaan, AquaWatch duty issuer (fictional)", 0, "active", moment))
        conn.execute(
            "INSERT OR IGNORE INTO memberships(id,person_id,organisation_id,role,"
            "status,created_at) VALUES(?,?,?,?,?,?)",
            ("MEM-AQUAWATCH-ISSUER", person_id, org_id, "org_admin", "active",
             moment))
    return {"organisation_id": org_id, "issuer_person": person_id}


def _refusal(call) -> dict | None:
    try:
        call()
    except ApiError as error:
        return {"code": error.code, "message": error.message, **error.extra}
    return None


def pr49_replay(store: Store, actor, project_id=None) -> dict:  # pragma: no cover
    """A13: a late, duplicated, then withdrawn advisory, and one unlinked event.

    "One active version, preserved correction, updated recipients, no false source
    claim and no hidden negative lead time" — each clause is a named check, and the
    holds snapshot before and after proves the feed cannot lift one.
    """
    now = now_dt()
    provider = provider_fixture(store, at=now)
    batch_rows = [dict(row) for row in store.q(
        "SELECT id, project_id FROM batches ORDER BY id")]
    if project_id:
        batch_rows = [row for row in batch_rows if row["project_id"] == project_id]
    linked_batch = batch_rows[0]["id"] if batch_rows else None
    other_batch = batch_rows[1]["id"] if len(batch_rows) > 1 else None
    if linked_batch and not other_batch:
        # A second project at the same site, so "an unrelated project at the same
        # site is never labeled responsible" has something to be tested against.
        from . import cases as _cases, projects as _projects
        sibling = _projects.create_project(
            store, actor, name="Second commissioning package (fictional)",
            programme="Compliance pilot")
        other_batch = _cases.create_batch(
            store, actor, project_id=sibling["id"], opening_litres_raw="4 kL",
            opening_state="measured")["id"]
    duty = store.q1("SELECT * FROM operations_contacts WHERE group_key="
                    "'delivery_operator' AND status='active' ORDER BY id")
    duty_id = duty["id"] if duty else None
    holds_before = holds_unchanged(store)

    # -- the layer starts off, and off means nothing at all ------------------
    layers_initial = inbox_state(store, actor)
    disabled_ingest = _refusal(lambda: ingest_notice(
        store, actor, source_id="ASR-NONE", advisory_ref="AW-1", version=1,
        advisory_class="WATER_QUALITY_ADVISORY", issued_at=iso_z(now),
        available_at=iso_z(now), review_status="REVIEWED",
        limitations=["not a health assessment"], summary="x",
        approved_reference="y"))

    # -- promotion: §28's packet, and layer 2 stays exactly where it was -----
    promoted = promote_inbox(
        store, actor, site_ref="SITE-2", operational_owner_person="PER-MEERA-DEMO",
        backups=["PER-ROHAN-DEMO", "PER-KABIR-DEMO"],
        duplicate_policy=("Replay the duplicate once, return the original notice "
                          "and add no route."),
        duty_hours="duty desk 00:00–23:59 IST, on-call rota behind it",
        direct_fallback=("Call the duty desk direct line and follow the utility's "
                         "existing process; the inbox is not in that path."),
        comparison_window_days=21, max_review_burden_minutes=90,
        reviewer_person="PER-KABIR-DEMO",
        withdrawal_procedure="Disable layer 3 and return to the established "
                             "monitoring process.",
        withdrawal_within_hours=2, state="SHADOW")
    incomplete_packet = _refusal(lambda: promote_inbox(
        store, actor, site_ref="", operational_owner_person="PER-MEERA-DEMO",
        backups=[], duplicate_policy="", duty_hours="", direct_fallback="",
        comparison_window_days=0, max_review_burden_minutes=0, reviewer_person="",
        withdrawal_procedure="", withdrawal_within_hours=0))

    # -- R3-01: who is allowed to send ---------------------------------------
    source = register_source(
        store, actor, source_org=provider["organisation_id"],
        source_name="AquaWatch aggregate advisory service (fictional)",
        issuer_person=provider["issuer_person"], site_ref="SITE-2",
        advisory_classes=["WATER_QUALITY_ADVISORY", "PROCESS_UPSET_ADVISORY"],
        agreement_ref="AGR-AQUAWATCH-2026 (fictional)",
        approved_reference="AquaWatch method note AW-MN-3 (fictional)")
    wrong_site = _refusal(lambda: ingest_notice(
        store, actor, source_id=source["source_id"], advisory_ref="AW-SITE-9",
        version=1, advisory_class="WATER_QUALITY_ADVISORY", site_scope="SITE-9",
        issued_at=iso_z(now), available_at=iso_z(now), review_status="REVIEWED",
        limitations=["not a health assessment"], summary="Advisory for another site.",
        approved_reference="AquaWatch method note AW-MN-3 (fictional)"))
    incomplete_notice = _refusal(lambda: ingest_notice(
        store, actor, source_id=source["source_id"], advisory_ref="AW-INCOMPLETE",
        version=1, advisory_class="WATER_QUALITY_ADVISORY",
        issued_at=iso_z(now), available_at=iso_z(now), review_status="REVIEWED",
        limitations=[], summary="",
        approved_reference="AquaWatch method note AW-MN-3 (fictional)"))
    unreviewed = _refusal(lambda: ingest_notice(
        store, actor, source_id=source["source_id"], advisory_ref="AW-DRAFT",
        version=1, advisory_class="WATER_QUALITY_ADVISORY",
        issued_at=iso_z(now), available_at=iso_z(now), review_status="UNREVIEWED",
        limitations=["not a health assessment"], summary="Draft observation.",
        approved_reference="AquaWatch method note AW-MN-3 (fictional)"))

    # -- the late advisory: observed early, published hours later ------------
    issued = now - timedelta(hours=20)
    available = now - timedelta(hours=2)
    late = ingest_notice(
        store, actor, source_id=source["source_id"], advisory_ref="AW-2026-118",
        version=1, advisory_class="WATER_QUALITY_ADVISORY",
        issued_at=iso_z(issued), available_at=iso_z(available),
        received_at=iso_z(available + timedelta(minutes=4)),
        review_status="REVIEWED",
        limitations=["aggregate only; no site attribution",
                     "not a health assessment"],
        summary=("Aggregate influent pattern consistent with an upstream process "
                 "upset; utility to review its own monitoring."),
        approved_reference="AquaWatch method note AW-MN-3 (fictional)")
    duplicate = ingest_notice(
        store, actor, source_id=source["source_id"], advisory_ref="AW-2026-118",
        version=1, advisory_class="WATER_QUALITY_ADVISORY",
        issued_at=iso_z(issued), available_at=iso_z(available),
        received_at=iso_z(available + timedelta(minutes=4)),
        review_status="REVIEWED",
        limitations=["aggregate only; no site attribution",
                     "not a health assessment"],
        summary=("Aggregate influent pattern consistent with an upstream process "
                 "upset; utility to review its own monitoring."),
        approved_reference="AquaWatch method note AW-MN-3 (fictional)")

    # -- R3-02: route it, and answer it --------------------------------------
    routed = route_notice(store, actor, notice_id=late["notice_id"],
                          duty_contact_id=duty_id)
    delivered = deliver_route(store, actor, route_id=routed["route_id"])
    acknowledged = acknowledge_route(store, actor, route_id=routed["route_id"],
                                     at=now - timedelta(minutes=40))
    resolved = resolve_route(store, actor, route_id=routed["route_id"],
                             resolution="Reviewed against the utility's own "
                                        "monitoring log; no action required.",
                             at=now - timedelta(minutes=20))
    repeated = repeat_alert(store, actor, route_id=routed["route_id"],
                            reason="Duty desk asked for the advisory again.")

    # -- the unlinked event: a second advisory nobody links ------------------
    unlinked = ingest_notice(
        store, actor, source_id=source["source_id"], advisory_ref="AW-2026-121",
        version=1, advisory_class="PROCESS_UPSET_ADVISORY",
        issued_at=iso_z(now - timedelta(hours=6)),
        available_at=iso_z(now - timedelta(hours=5)),
        received_at=iso_z(now - timedelta(hours=5) + timedelta(minutes=3)),
        review_status="REVIEWED",
        limitations=["aggregate only; no site attribution"],
        summary="Second aggregate advisory, issued for the same site window.",
        approved_reference="AquaWatch method note AW-MN-3 (fictional)")
    unlinked_route = route_notice(store, actor, notice_id=unlinked["notice_id"],
                                  duty_contact_id=duty_id)
    deliver_route(store, actor, route_id=unlinked_route["route_id"])
    unattended_resolve = _refusal(lambda: resolve_route(
        store, actor, route_id=unlinked_route["route_id"],
        resolution="Assumed handled."))

    overlaps = related_cases(store, actor, notice_id=late["notice_id"])
    linked = link_advisory(
        store, actor, notice_id=late["notice_id"], batch_id=linked_batch,
        basis=("Utility monitoring log entry ML-77 records the same influent "
               "pattern in the batch's window."),
        contractor_visible=False)
    overlap_basis = _refusal(lambda: link_advisory(
        store, actor, notice_id=late["notice_id"], batch_id=other_batch or linked_batch,
        basis="The batch was created in the same hour, so it is probably related."))
    sharing_refused = _refusal(lambda: link_advisory(
        store, actor, notice_id=late["notice_id"], batch_id=linked_batch,
        basis="Utility monitoring log entry ML-78 records a second affected batch.",
        contractor_visible=True))

    # -- R3-03: the comparison, including a negative lead time ---------------
    issuance_credit = _refusal(lambda: record_episode(
        store, actor, staffed_period="2026-W52-days", notice_id=late["notice_id"],
        existing_channel_at=iso_z(now - timedelta(hours=10)),
        new_channel_at=late["issued_at"],
        review_state="COMPLETED", action_required=True,
        review_minutes=18, on_call_minutes=5))
    negative = record_episode(
        store, actor, staffed_period="2026-W52-days", notice_id=late["notice_id"],
        existing_channel_at=iso_z(now - timedelta(hours=10)),
        new_channel_at=late["available_at"], review_state="COMPLETED",
        action_required=True, acknowledged_at=iso_z(now - timedelta(minutes=40)),
        first_response_at=iso_z(now - timedelta(minutes=20)),
        review_minutes=18, duplicate_minutes=6, correction_minutes=4,
        on_call_minutes=5, reassignment_minutes=3)
    positive = record_episode(
        store, actor, staffed_period="2026-W52-nights",
        notice_id=unlinked["notice_id"],
        existing_channel_at=iso_z(now - timedelta(hours=1)),
        new_channel_at=unlinked["available_at"], review_state="OPEN",
        action_required=None, review_minutes=12)
    new_only = record_episode(
        store, actor, staffed_period="2026-W52-days", notice_id=unlinked["notice_id"],
        review_state="COMPLETED", action_required=False, review_minutes=7)
    existing_only = record_episode(
        store, actor, staffed_period="2026-W52-days",
        existing_channel_at=iso_z(now - timedelta(hours=30)),
        review_state="OPEN", review_minutes=9)

    # -- the correction, then the withdrawal ---------------------------------
    correction_refused = _refusal(lambda: ingest_notice(
        store, actor, source_id=source["source_id"], advisory_ref="AW-2026-118",
        version=1, advisory_class="WATER_QUALITY_ADVISORY",
        issued_at=iso_z(issued), available_at=iso_z(available),
        review_status="REVIEWED", limitations=["aggregate only"],
        summary="A correction that is not a later version.",
        approved_reference="AquaWatch method note AW-MN-3 (fictional)",
        correction_of_id=late["notice_id"]))
    correction = ingest_notice(
        store, actor, source_id=source["source_id"], advisory_ref="AW-2026-118",
        version=2, advisory_class="WATER_QUALITY_ADVISORY",
        issued_at=iso_z(now - timedelta(hours=1)),
        available_at=iso_z(now - timedelta(minutes=50)),
        received_at=iso_z(now - timedelta(minutes=45)),
        review_status="REVIEWED",
        limitations=["aggregate only; no site attribution"],
        summary=("Correction: the advisory applies to the receiving works, not "
                 "the transfer point."),
        approved_reference="AquaWatch method note AW-MN-3 (fictional)",
        correction_of_id=late["notice_id"])
    one_active = active_version(store, source["source_id"], "AW-2026-118")
    withdrawn = withdraw_notice(
        store, actor, notice_id=correction["notice_id"],
        reason="Provider withdrew the advisory after reprocessing (AW-NOTE-14).")
    after_withdrawal = active_version(store, source["source_id"], "AW-2026-118")
    re_route_refused = _refusal(lambda: route_notice(
        store, actor, notice_id=correction["notice_id"], duty_contact_id=duty_id))
    preserved = notice_view(store, late["notice_id"])

    # -- the feed, and what it cannot do -------------------------------------
    stale_feed = feed_state(store, site_ref="SITE-2", at=now + timedelta(days=2),
                            max_age_hours=24)
    current_feed = feed_state(store, site_ref="SITE-2",
                              at=parse_instant(unlinked["available_at"],
                                               "available_at")
                              + timedelta(minutes=10))
    holds_after = holds_unchanged(store)
    report = evaluate_inbox(store, actor)
    layers_after = inbox_state(store, actor)

    checks = {
        "both_layers_start_disabled": (
            layers_initial["layer3"]["state"] == "DISABLED"
            and layers_initial["layer2"]["state"] == "DISABLED"),
        "a_disabled_layer_ingests_nothing": (
            disabled_ingest is not None
            and disabled_ingest["code"] == "LAYER_DISABLED"),
        "the_promotion_needs_its_own_packet": (
            incomplete_packet is not None
            and incomplete_packet["code"] == "INBOX_PACKET_INCOMPLETE"
            and "duty_hours" in incomplete_packet["missing"]),
        "promoting_layer3_leaves_layer2_alone": (
            promoted["state"] == "SHADOW"
            and promoted["layers"]["layer2"]["state"] == "DISABLED"
            and layers_after["layer2"]["state"] == "DISABLED"),
        "an_unauthorised_sender_cannot_speak_for_a_site": (
            wrong_site is not None and wrong_site["code"] == "SENDER_NOT_AUTHORISED"),
        "an_incomplete_record_is_refused_with_what_is_missing": (
            incomplete_notice is not None
            and incomplete_notice["code"] == "ADVISORY_INCOMPLETE"
            and "limitations" in incomplete_notice["missing"]),
        "an_unreviewed_observation_is_not_a_notice": (
            unreviewed is not None and unreviewed["code"] == "ADVISORY_NOT_REVIEWED"),
        "a_late_advisory_keeps_both_timestamps": (
            late["issued_at"] == iso_z(issued)
            and late["available_at"] == iso_z(available)),
        "a_duplicate_is_replayed_once_and_routes_nothing": (
            duplicate["duplicate"] is True
            and duplicate["notice_id"] == late["notice_id"]
            and duplicate["routed"] is False
            and duplicate["duplicate_replays"] == 1),
        "an_advisory_is_routed_tracked_and_resolved": (
            routed["status"] == "DISPATCHED" and delivered["delivered_at"]
            and acknowledged["acknowledged_at"] and resolved["resolved_at"]
            and repeated["repeat_of"] == routed["route_id"]),
        "the_correction_reaches_every_earlier_recipient": (
            correction["correction_recipients"]
            and len(correction["correction_recipients"]) >= 1
            and correction["correction_of"] == late["notice_id"]),
        "there_is_one_active_version": (
            one_active["active_count"] == 1
            and one_active["active"]["notice_id"] == correction["notice_id"]
            and one_active["versions"] == 2),
        "the_correction_is_preserved_not_overwritten": (
            preserved["status"] == "SUPERSEDED"
            and preserved["corrected_by"] == correction["notice_id"]),
        "a_correction_is_a_later_version": (
            correction_refused is not None
            and correction_refused["code"] == "CORRECTION_VERSION_NOT_LATER"),
        "the_withdrawal_is_preserved_with_its_linkage": (
            withdrawn["status"] == "WITHDRAWN"
            and withdrawn["correction_of"] == late["notice_id"]
            and withdrawn["withdrawal_reason"]
            and withdrawn["notified_route_ids"]),
        "a_withdrawn_advisory_is_not_routed_again": (
            re_route_refused is not None
            and re_route_refused["code"] == "ADVISORY_NOT_ACTIVE"),
        "an_unlinked_advisory_is_valid": (
            unlinked["active"] is True
            and len(routes(store, actor, notice_id=unlinked["notice_id"])) >= 1
            and not store.q1("SELECT id FROM advisory_links WHERE notice_id=?",
                             (unlinked["notice_id"],))
            and link_view(store, linked["link_id"])["notice_id"] == late["notice_id"]),
        "temporal_overlap_is_not_responsibility": (
            overlaps["responsibility_assigned"] is False
            and all(not item["responsible"] for item in overlaps["candidates"])
            and linked["labels_a_project_responsible"] is False
            and linked["responsible_project"] is None),
        "overlap_is_not_a_documented_basis": (
            overlap_basis is not None
            and overlap_basis["code"] == "BASIS_IS_NOT_EVIDENCE"),
        "contractor_visibility_needs_its_own_decision": (
            sharing_refused is not None
            and sharing_refused["code"] == "SHARING_DETERMINATION_MISSING"),
        "the_issued_time_earns_no_lead_time": (
            issuance_credit is not None
            and issuance_credit["code"] == "LEAD_TIME_FROM_ISSUANCE"),
        "a_negative_lead_time_is_measured_and_shown": (
            negative["lead_time_hours"] == -8.0
            and negative["negative_lead_time"] is True
            and report["lead_time_hours"]["negative_count"] == 1
            and report["lead_time_hours"]["hidden"] is False
            and -8.0 in report["lead_time_hours"]["values"]),
        "a_positive_lead_time_is_measured": (
            positive["lead_time_hours"] == 4.0),
        "unmatched_episodes_are_counted_separately": (
            report["new_channel_only"] == 1 and report["existing_channel_only"] == 1
            and report["matched_episodes"] == 2
            and report["missing_matches"] == 2),
        "an_unattended_alert_is_not_handled": (
            unattended_resolve is not None
            and unattended_resolve["code"] == "ACKNOWLEDGEMENT_MISSING"
            and report["alerts"]["unattended"] >= 1
            and report["alerts"]["handled"] == 1
            and report["alerts"]["unattended_counted_as_handled"] is False),
        "the_review_burden_is_counted_in_minutes": (
            report["workload"]["total_minutes"] > 0
            and report["workload"]["includes_on_call_and_reassignment"] is True
            and len(report["workload"]["by_period"]) == 2),
        "actionability_counts_only_completed_reviews": (
            report["actionability"]["completed_reviews"] == 2
            and report["actionability"]["open_reviews"] == 2
            and report["actionability"]["ratio"] == 0.5),
        "a_missing_feed_says_monitoring_is_unavailable": (
            stale_feed["available"] is False
            and stale_feed["text"] == UNAVAILABLE_TEXT
            and current_feed["available"] is True
            and current_feed["text"].startswith("Monitoring information available")),
        "an_absent_warning_cannot_remove_a_hold": (
            holds_before == holds_after
            and stale_feed["can_remove_holds"] is False
            and stale_feed["satisfies_passport_check"] is False
            and stale_feed["affects_current_status"] is False
            and late["can_remove_holds"] is False
            and late["affects_current_status"] is False),
        "no_advisory_names_a_source_that_did_not_send_it": (
            late["source"]["source_org"] == provider["organisation_id"]
            and late["source"]["source_id"] == source["source_id"]
            and all(notice_view(store, item["notice_id"])["source"]["source_id"]
                    == source["source_id"] for item in (unlinked, correction))),
    }
    return {
        "checks": checks, "passed": all(checks.values()),
        "failed": sorted(key for key, ok in checks.items() if not ok),
        "layers_initial": layers_initial, "promotion": promoted,
        "layers_after": layers_after, "source": source, "late": late,
        "duplicate": duplicate, "unlinked": unlinked, "routes": {
            "routed": routed, "delivered": delivered,
            "acknowledged": acknowledged, "resolved": resolved,
            "repeated": repeated},
        "linked": linked, "overlaps": overlaps,
        "correction": correction, "withdrawn": withdrawn,
        "preserved": preserved, "one_active_version": one_active,
        "episodes": {"negative": negative, "positive": positive,
                     "new_only": new_only, "existing_only": existing_only},
        "report": report, "feed": {"stale": stale_feed, "current": current_feed},
        "holds": {"before": holds_before, "after": holds_after},
        "refusals": {"disabled_ingest": disabled_ingest,
                     "incomplete_packet": incomplete_packet,
                     "wrong_site": wrong_site, "incomplete_notice": incomplete_notice,
                     "unreviewed": unreviewed, "overlap_basis": overlap_basis,
                     "sharing": sharing_refused,
                     "issuance_credit": issuance_credit,
                     "unattended_resolve": unattended_resolve,
                     "correction_version": correction_refused,
                     "re_route": re_route_refused},
        "report_line": ("A13 holds: the advisory arrived late and kept both "
                        "timestamps, the duplicate was replayed once, the correction "
                        "superseded its predecessor and reached every earlier "
                        "recipient, the withdrawal preserved both, no source was "
                        "claimed that did not send it, and the lead times are "
                        "measured rather than assumed — including the negative one."
                        if all(checks.values()) else
                        "Layer 3 does not hold; see the failed checks."),
    }


def _actor_for(store: Store, person_id: str):  # pragma: no cover
    from . import auth as authsvc
    row = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
    memberships = store.q(("SELECT * FROM memberships WHERE person_id=? AND "
                           "status='active'"), (person_id,))
    return authsvc.Actor(
        person_id=person_id, display_name=row["display_name"], email=row["email"],
        acting_org_id=memberships[0]["organisation_id"],
        roles={m["role"] for m in memberships}, mfa_verified=True,
        session_id="replay")


def _print_replay(result: dict) -> None:  # pragma: no cover
    for name, ok in result["checks"].items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    late = result["late"]
    print(f"\nadvisory: {late['advisory_ref']} v{late['version']} — "
          f"{late['advisory_class']} — issued {late['issued_at']}, available "
          f"{late['available_at']} ({late['source']['source_org']})")
    print(f"duplicate: replayed once, {result['duplicate']['duplicate_replays']} "
          "replay(s), no second route")
    print(f"correction: v2 supersedes v1 and reaches "
          f"{len(result['correction']['correction_recipients'])} earlier recipient(s); "
          f"active versions of AW-2026-118: "
          f"{result['one_active_version']['active_count']}")
    print(f"withdrawal: preserved with correction_of={late['notice_id']} and "
          f"{len(result['withdrawn']['notified_route_ids'])} notified recipient(s)")
    report = result["report"]
    print(f"episodes: {report['matched_episodes']} matched, "
          f"{report['new_channel_only']} new-channel-only, "
          f"{report['existing_channel_only']} existing-channel-only")
    print(f"lead times: {report['lead_time_hours']['values']} "
          f"(median {report['lead_time_hours']['median']} h, "
          f"{report['lead_time_hours']['negative_count']} negative, none hidden)")
    print(f"alerts: {report['alerts']['handled']} handled, "
          f"{report['alerts']['unattended']} unattended (neither counted as the other)")
    print(f"workload: {report['workload']['total_minutes']} staff minutes over "
          f"{len(report['workload']['by_period'])} staffed period(s); "
          f"actionability {report['actionability']['ratio']} over "
          f"{report['actionability']['completed_reviews']} completed review(s), "
          f"{report['actionability']['open_reviews']} open")
    print(f"feed: {result['feed']['stale']['text']}")
    print("result: " + result["report_line"])


def _cli(argv=None) -> int:  # pragma: no cover
    import argparse
    parser = argparse.ArgumentParser(prog="python3 -m app.advisory_inbox")
    parser.add_argument("command", nargs="?", default="pr49",
                        choices=["pr49", "layers", "notices", "episodes", "feed"])
    parser.add_argument("--site", default=None)
    parser.add_argument("--max-age-hours", type=int, default=24)
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    args = parser.parse_args(argv)
    from .seed import seed_demo
    store = Store(":memory:")
    seed_demo(store)
    session = auth.create_session(store, person_id=args.person,
                                  acting_org_id=args.org, mfa_verified=True)
    actor = auth.actor_from_token(store, session["token"])
    if args.command == "pr49":
        out = pr49_replay(store, actor)
        _print_replay(out)
        return 0 if out["passed"] else 3
    if args.command == "layers":
        out = inbox_state(store, actor)
    elif args.command == "notices":
        out = {"notices": notices(store, actor, site_ref=args.site)}
    elif args.command == "episodes":
        out = evaluate_inbox(store, actor, site_ref=args.site)
    else:
        out = feed_state(store, site_ref=args.site,
                         max_age_hours=args.max_age_hours)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
