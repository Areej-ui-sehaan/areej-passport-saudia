"""PR-42: the G1 discovery record, and gate evidence that resolves to an artefact.

The PRD's G1 row reads:

> **G1, discovery** — *Site EHS lead and authorised legal reviewer* — current
> holding entity, phase, operative instruments **or** exemption basis, receiver
> mode and accepted reporting route.

Those six records are not six strings a reviewer may type into a gate.  Somebody
has to be able to ask, later and by someone else:

* which organisation holds the site **now**, not which one held it when the form
  was filled;
* which instruments are operative, and whether they are the same ones the
  authority assessment relies on;
* if the basis is an **exemption**, which exemption and on what basis, because an
  exemption is not an instrument and cannot stand in for one;
* how the receiver's acceptance arrives;
* and which reporting route was accepted, through which official channel.

So G1 has a record of its own (``discovery_records``), versioned per project, and
the gate cites it: ``record_gate_evidence(..., evidence_items=[{"item": ...,
"ref": ...}])`` resolves every required item against that record.  A gate whose
items are only names is a gate that can be passed by somebody who is good at
naming things; a gate whose items resolve to a record is one that can be checked.

The "or" in the row is enforced in both directions:

* an ``EXEMPTION`` basis with instruments attached is ``BASIS_AMBIGUOUS`` — an
  exemption is not a decoration on a consent;
* an ``INSTRUMENTS`` basis with exemption fields is ``BASIS_AMBIGUOUS`` for the
  same reason;
* neither is ``BASIS_MISSING``, which is the gap the gate exists to catch.

Nothing here creates a permission.  A discovery record describes the site as it
is; the instruments themselves remain the authority's, and the route is accepted
only in the sense that it was recorded and is current.
"""
from __future__ import annotations

import json

from . import auth, decision_record, field, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import iso_z, new_id, now_dt, now_iso, parse_instant

#: The six things G1 asks for, mapped to where the record keeps them.  The gate
#: item name is the PRD's wording; the field is where an answer lives.
G1_ITEM_FIELDS = {
    "current_holding_entity": "holding_entity",
    "phase": "phase",
    "operative_instruments": "instruments",
    "exemption_basis": "exemption",
    "receiver_mode": "receiver_mode",
    "accepted_reporting_route": "reporting_route",
}

BASIS_KINDS = ("INSTRUMENTS", "EXEMPTION")

#: Which official-channel purposes can carry an accepted reporting route.  A
#: grievance mailbox is not a filing route; a records or decision channel is.
ROUTE_CHANNEL_PURPOSES = ("records", "decision", "notification")

#: The route an accepted reporting basis may use, from PR-34's vocabulary.
ROUTE_KINDS = ("INDUSTRIAL_NETWORK", "MUNICIPAL_SEWER", "INTERNAL_ETP",
               "PERMITTED_REUSE", "OFF_SITE", "RETAINED", "UNRESOLVED")


def _project(store: Store, actor: Actor, project_id) -> dict:
    project = store.q1("SELECT * FROM projects WHERE id=?", (project_id,))
    if project is None:
        raise concealed_not_found()
    projects.accessible_project_or_404(store, actor, project_id)
    return dict(project)


def _channel(store: Store, channel_id) -> dict:
    row = store.q1("SELECT * FROM field_channels WHERE id=?", (channel_id,))
    if row is None:
        raise validation(
            "reporting_route_channel_id does not resolve to an official channel.",
            code="REPORTING_ROUTE_CHANNEL_UNKNOWN",
            reporting_route_channel_id=channel_id)
    return dict(row)


def _instrument_state(store: Store, instrument_id) -> dict:
    row = store.q1("SELECT * FROM instruments WHERE id=?", (instrument_id,))
    if row is None:
        raise validation(
            "An operative instrument does not resolve.", code="INSTRUMENT_UNKNOWN",
            instrument_id=instrument_id)
    state = {"instrument_id": instrument_id,
             "instrument_type": row["instrument_type"],
             "issuer_ref": row["issuer_ref"],
             "status": row["instrument_status"]}
    if row["instrument_status"] == "cancelled":
        raise validation(
            "A cancelled instrument cannot be an operative basis.",
            code="INSTRUMENT_NOT_CURRENT", instrument_id=instrument_id,
            detail="cancelled")
    if row["superseded_by_instrument_id"]:
        raise validation(
            "A superseded instrument cannot be an operative basis.",
            code="INSTRUMENT_NOT_CURRENT", instrument_id=instrument_id,
            detail="superseded")
    return state


def record_discovery(store: Store, actor: Actor, *, project_id, phase,
                     holding_entity_org_id, basis_kind, receiver_mode,
                     reporting_route, reporting_route_channel_id,
                     instrument_ids=(), exemption_ref="", exemption_basis="",
                     effective_from=None, ) -> dict:
    """Record the G1 discovery facts, superseding the project's previous record."""
    _project(store, actor, project_id)
    auth.check_action(store, actor, "assessment_run", project_id=project_id)

    entity = store.q1("SELECT id, legal_name, display_name FROM organisations "
                      "WHERE id=?", (holding_entity_org_id,))
    if entity is None:
        raise validation(
            "holding_entity_org_id does not resolve to an organisation.",
            code="HOLDING_ENTITY_UNKNOWN",
            holding_entity_org_id=holding_entity_org_id)
    if not str(phase or "").strip():
        raise missing_basis("phase")
    basis_kind = str(basis_kind or "").upper()
    if basis_kind not in BASIS_KINDS:
        raise validation("basis_kind is not recognised.",
                         code="BASIS_KIND_UNKNOWN", allowed=list(BASIS_KINDS),
                         detail="the basis is operative instruments or an "
                                "exemption basis, and the record says which")
    instrument_ids = [str(item).strip() for item in (instrument_ids or [])
                      if str(item).strip()]
    exemption_ref = str(exemption_ref or "").strip()
    exemption_basis = str(exemption_basis or "").strip()
    if basis_kind == "INSTRUMENTS":
        if not instrument_ids:
            raise validation(
                "An INSTRUMENTS basis must name at least one operative "
                "instrument.", code="BASIS_MISSING", basis_kind=basis_kind)
        if exemption_ref or exemption_basis:
            raise validation(
                "An INSTRUMENTS basis cannot also carry an exemption basis; the "
                "row asks for instruments *or* an exemption, and a record that "
                "offers both cannot be checked against either.",
                code="BASIS_AMBIGUOUS", basis_kind=basis_kind)
    else:
        if not exemption_ref:
            raise validation(
                "An EXEMPTION basis must name the exemption.", code="BASIS_MISSING",
                missing_field="exemption_ref")
        if not exemption_basis:
            raise validation(
                "An EXEMPTION basis must state the basis it rests on.",
                code="BASIS_MISSING", missing_field="exemption_basis")
        if instrument_ids:
            raise validation(
                "An EXEMPTION basis cannot also list instruments.",
                code="BASIS_AMBIGUOUS", basis_kind=basis_kind,
                instrument_ids=instrument_ids)

    instruments = [_instrument_state(store, instrument_id)
                   for instrument_id in instrument_ids]

    if receiver_mode not in decision_record.RECEIVER_MODES:
        raise validation("receiver_mode is not recognised.",
                         code="RECEIVER_MODE_UNKNOWN",
                         allowed=list(decision_record.RECEIVER_MODES))
    route = str(reporting_route or "").upper()
    if route not in ROUTE_KINDS:
        raise validation("reporting_route is not recognised.",
                         code="REPORTING_ROUTE_UNKNOWN",
                         allowed=list(ROUTE_KINDS))
    channel = _channel(store, reporting_route_channel_id)
    if channel["purpose"] not in ROUTE_CHANNEL_PURPOSES:
        raise validation(
            "That official channel cannot carry an accepted reporting route.",
            code="REPORTING_ROUTE_CHANNEL_UNSUITABLE",
            purpose=channel["purpose"],
            allowed=list(ROUTE_CHANNEL_PURPOSES))
    view = field._channel_view(channel)
    if view["stale"]:
        raise validation(
            "The official channel carrying this route was last checked "
            f"{view['age_days']} days ago; a route through a stale reference is "
            "not an accepted route.", code="REPORTING_ROUTE_STALE",
            channel_id=channel["id"], age_days=view["age_days"])

    moment = now_dt()
    effective = iso_z(parse_instant(effective_from, "effective_from")) \
        if effective_from else iso_z(moment)
    record_id = new_id("DSC")
    with store.tx() as conn:
        previous = store.q1(
            "SELECT id, version FROM discovery_records WHERE project_id=? AND "
            "superseded_by IS NULL ORDER BY version DESC LIMIT 1", (project_id,))
        version = int(previous["version"]) + 1 if previous else 1
        if previous:
            conn.execute("UPDATE discovery_records SET superseded_by=? WHERE id=?",
                         (record_id, previous["id"]))
        conn.execute(
            "INSERT INTO discovery_records(id,project_id,version,supersedes_id,"
            "holding_entity_org_id,holding_entity_name,phase,basis_kind,"
            "instrument_ids_json,exemption_ref,exemption_basis,receiver_mode,"
            "reporting_route,reporting_route_channel_id,reporting_route_ref,"
            "effective_from,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, project_id, version, previous["id"] if previous else None,
             holding_entity_org_id, entity["legal_name"], str(phase).strip(),
             basis_kind, json.dumps(instrument_ids), exemption_ref,
             exemption_basis, receiver_mode, route, channel["id"],
             channel["reference"], effective, actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="DISCOVERY_RECORDED",
            entity_type="discovery_record", entity_id=record_id,
            payload={"version": version, "basis_kind": basis_kind,
                     "holding_entity_org_id": holding_entity_org_id,
                     "phase": str(phase).strip(),
                     "receiver_mode": receiver_mode,
                     "reporting_route": route,
                     "reporting_route_channel_id": channel["id"],
                     "supersedes": previous["id"] if previous else None})
    return _record_view(store.q1("SELECT * FROM discovery_records WHERE id=?",
                                 (record_id,)))


def _record_view(row, *, instruments=None) -> dict:
    instrument_ids = json.loads(row["instrument_ids_json"] or "[]")
    items = {
        "current_holding_entity": {
            "organisation_id": row["holding_entity_org_id"],
            "name": row["holding_entity_name"]},
        "phase": row["phase"],
        "operative_instruments": {
            "instrument_ids": instrument_ids,
            "instruments": instruments or []},
        "exemption_basis": ({"exemption_ref": row["exemption_ref"],
                             "basis": row["exemption_basis"]}
                            if row["basis_kind"] == "EXEMPTION" else None),
        "receiver_mode": row["receiver_mode"],
        "accepted_reporting_route": {
            "route": row["reporting_route"],
            "channel_id": row["reporting_route_channel_id"],
            "reference": row["reporting_route_ref"]},
    }
    # "Operative instruments **or** exemption basis": exactly one branch applies,
    # and the branch that does not apply is not a gap.  Recording it as one would
    # make every compliant record look incomplete.
    if row["basis_kind"] == "INSTRUMENTS":
        items["exemption_basis"] = None
        applicable = [item for item in G1_ITEM_FIELDS
                      if item != "exemption_basis"]
    else:
        items["operative_instruments"] = None
        applicable = [item for item in G1_ITEM_FIELDS
                      if item != "operative_instruments"]
    missing = [item for item in applicable
               if items[item] in (None, "", [], {})
               or (item == "operative_instruments"
                   and not items[item].get("instrument_ids"))]
    # An instrument can be cancelled or superseded after the record was made; a
    # record whose only basis has lapsed no longer states an operative basis.
    lapsed = bool(instruments is not None
                  and row["basis_kind"] == "INSTRUMENTS"
                  and items["operative_instruments"].get("instrument_ids")
                  and not [item for item in instruments
                           if item["instrument_status"] != "cancelled"
                           and not item.get("superseded_by_instrument_id")])
    if lapsed and "operative_instruments" not in missing:
        missing.append("operative_instruments")
    return {
        "record_id": row["id"],
        "project_id": row["project_id"],
        "version": row["version"],
        "supersedes": row["supersedes_id"],
        "superseded_by": row["superseded_by"],
        "basis_kind": row["basis_kind"],
        "holding_entity": items["current_holding_entity"],
        "phase": items["phase"],
        "instruments": items["operative_instruments"],
        "exemption": items["exemption_basis"],
        "receiver_mode": items["receiver_mode"],
        "reporting_route": items["accepted_reporting_route"],
        "effective_from": row["effective_from"],
        "recorded_by": row["recorded_by"],
        "recorded_at": row["created_at"],
        "current": row["superseded_by"] is None,
        "items": items,
        "applicable_items": applicable,
        "missing_items": missing,
        "complete": not missing,
        "basis_lapsed": lapsed,
        # The row asks for instruments *or* an exemption; exactly one of the two
        # is a basis, and the other is not a gap.
        "basis": ({"kind": row["basis_kind"],
                   "instrument_ids": instrument_ids,
                   "exemption_ref": row["exemption_ref"],
                   "exemption_basis": row["exemption_basis"]}),
        "never_grants_permission": (
            "A discovery record states what the site is and which basis applies. "
            "It is not a consent and creates no permission."),
    }


def _current_record_row(store: Store, project_id):
    """The project's current discovery record, without an access check.

    Used by the gate resolver, which has already established that the signer may
    act on this project; routing that read through a synthetic actor would either
    grant a role it does not have or refuse a legitimate signature.
    """
    if not project_id:
        return None
    return store.q1("SELECT * FROM discovery_records WHERE project_id=? AND "
                    "superseded_by IS NULL ORDER BY version DESC, created_at DESC "
                    "LIMIT 1", (project_id,))


def _record_with_instruments(store: Store, row) -> dict:
    ids = json.loads(row["instrument_ids_json"] or "[]") or [""]
    instruments = [dict(item) for item in store.q(
        "SELECT id, instrument_type, issuer_ref, instrument_status, "
        "superseded_by_instrument_id FROM instruments WHERE id IN (%s)"
        % ",".join("?" * len(ids)), tuple(ids))]
    return _record_view(row, instruments=instruments)


def current_discovery(store: Store, actor: Actor, project_id) -> dict | None:
    _project(store, actor, project_id)
    auth.check_action(store, actor, "search", project_id=project_id)
    row = _current_record_row(store, project_id)
    return _record_with_instruments(store, row) if row is not None else None


def discovery_history(store: Store, actor: Actor, project_id) -> list:
    _project(store, actor, project_id)
    auth.check_action(store, actor, "search", project_id=project_id)
    return [_record_view(row) for row in store.q(
        "SELECT * FROM discovery_records WHERE project_id=? "
        "ORDER BY version DESC", (project_id,))]


def discovery_snapshot(store: Store, actor: Actor, project_id) -> dict:
    """What G1 asks for, and whether the project can answer it right now."""
    current = current_discovery(store, actor, project_id)
    history = discovery_history(store, actor, project_id)
    if current is None:
        return {
            "project_id": project_id,
            "record": None,
            "history": [],
            "g1_items": {item: {"resolved": False, "ref": None}
                         for item in G1_ITEM_FIELDS},
            "missing_items": list(G1_ITEM_FIELDS),
            "complete": False,
            "next_reviewer": "ehs_lead",
            "next_task": {
                "action": "RECORD_THE_DISCOVERY",
                "satisfied_by": ("a discovery record naming the holding entity, "
                                 "the phase, the operative instruments or the "
                                 "exemption basis, the receiver mode and the "
                                 "accepted reporting route"),
                "owner_roles": ["ehs_lead", "consent_holder"]},
            "rule": ("G1 is signed by the site EHS lead and the authorised legal "
                     "reviewer; the record, not the signature, carries the six "
                     "facts."),
        }
    return {
        "project_id": project_id,
        "record": current,
        "history": [{"record_id": item["record_id"], "version": item["version"],
                     "superseded_by": item["superseded_by"],
                     "recorded_at": item["recorded_at"]} for item in history],
        "g1_items": g1_items(current),
        "missing_items": current["missing_items"],
        "complete": current["complete"],
        "next_reviewer": "ehs_lead" if current["missing_items"] else None,
        "next_task": None if current["complete"] else {
            "action": "COMPLETE_THE_DISCOVERY_RECORD",
            "missing_items": current["missing_items"],
            "owner_roles": ["ehs_lead", "consent_holder"]},
        "rule": ("G1 is signed by the site EHS lead and the authorised legal "
                 "reviewer; the record, not the signature, carries the six "
                 "facts."),
    }


def g1_items(record: dict) -> dict:
    """The six G1 items, each resolved against the record or explicitly absent."""
    resolved = {}
    for item in G1_ITEM_FIELDS:
        value = record["items"].get(item)
        applicable = item in record.get("applicable_items", list(G1_ITEM_FIELDS))
        present = applicable and value not in (None, "", [], {}) and not (
            item == "operative_instruments" and value
            and not value.get("instrument_ids"))
        resolved[item] = {"resolved": bool(present or not applicable),
                          "applicable": applicable,
                          "ref": record["record_id"] if present else None,
                          "value": value}
    return resolved


def g1_evidence(store: Store, actor: Actor, project_id) -> dict:
    """What a G1 signature cites: the current record and the items it resolves.

    Refuses rather than returning a partial list, because a gate signature that
    cites five of six facts is the failure this row exists to prevent.
    """
    snapshot = discovery_snapshot(store, actor, project_id)
    if snapshot["record"] is None:
        raise validation(
            "G1 has no discovery record to cite, so there is no evidence to "
            "sign.", code="G1_RECORD_MISSING", project_id=project_id,
            required_items=list(G1_ITEM_FIELDS))
    if snapshot["missing_items"]:
        raise validation(
            "The discovery record does not carry every fact G1 requires.",
            code="G1_EVIDENCE_INCOMPLETE_FIELDS",
            project_id=project_id, record_id=snapshot["record"]["record_id"],
            missing=snapshot["missing_items"])
    return {
        "project_id": project_id,
        "record_id": snapshot["record"]["record_id"],
        "items": [{"item": item, "ref": snapshot["record"]["record_id"]}
                  for item in G1_ITEM_FIELDS],
        "g1_items": snapshot["g1_items"],
        "signers": ["ehs_lead", "consent_holder"],
        "accountable": "Site EHS lead and authorised legal reviewer",
        "rule": ("Every G1 item resolves to this record. The signature attests "
                 "the record, and the record states the basis — instruments or "
                 "an exemption, never both."),
    }


# ------------------------------------------------------------------- replay --
def pr42_replay(store: Store, actor: Actor, project_id=None) -> dict:  # pragma: no cover
    """Replay G1: the record, the six facts, and the gate that cites it."""
    from .seed import EPC_ORG, FARAH, KABIR, UTIL_ORG
    from .decision_record import GATES, record_gate_evidence
    project_id = project_id or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    projects.set_party(store, actor, project_id, "ehs_lead", {
        "organisation_id": EPC_ORG,
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    projects.set_party(store, actor, project_id, "consent_holder", {
        "organisation_id": UTIL_ORG,
        "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    instruments = [row["id"] for row in store.q(
        "SELECT id FROM instruments WHERE instrument_status='recorded' "
        "ORDER BY created_at, rowid LIMIT 2")]
    channel = store.q1("SELECT id FROM field_channels WHERE purpose='records' "
                       "ORDER BY created_at, rowid")["id"]

    # 1. a record that offers both an instrument basis and an exemption is refused
    both = None
    try:
        record_discovery(store, actor, project_id=project_id, phase="PHASE-1",
                         holding_entity_org_id=UTIL_ORG, basis_kind="INSTRUMENTS",
                         instrument_ids=instruments,
                         exemption_ref="Exemption order E-1 (fictional)",
                         exemption_basis="Captive use (fictional)",
                         receiver_mode="RECEIVER_LETTER",
                         reporting_route="INDUSTRIAL_NETWORK",
                         reporting_route_channel_id=channel)
    except ApiError as exc:
        both = exc.code

    # 2. a basis of nothing is refused as well
    nothing = None
    try:
        record_discovery(store, actor, project_id=project_id, phase="PHASE-1",
                         holding_entity_org_id=UTIL_ORG, basis_kind="EXEMPTION",
                         receiver_mode="RECEIVER_LETTER",
                         reporting_route="INDUSTRIAL_NETWORK",
                         reporting_route_channel_id=channel)
    except ApiError as exc:
        nothing = exc.code

    # 3. the real record
    record = record_discovery(
        store, actor, project_id=project_id, phase="PHASE-1",
        holding_entity_org_id=UTIL_ORG, basis_kind="INSTRUMENTS",
        instrument_ids=instruments, receiver_mode="RECEIVER_LETTER",
        reporting_route="INDUSTRIAL_NETWORK",
        reporting_route_channel_id=channel)
    snapshot = discovery_snapshot(store, actor, project_id)
    evidence = g1_evidence(store, actor, project_id)

    # 4. G1 signed twice, by the two accountable roles, citing the record
    signatures = []
    for person, role in ((FARAH, "ehs_lead"), (KABIR, "consent_holder")):
        signatures.append(record_gate_evidence(
            store, _actor_for(store, person), release_ref="REL-G1", gate="G1",
            items=list(G1_ITEM_FIELDS),
            evidence_items=evidence["items"], evidence_ref=record["record_id"],
            signer_role=role, project_id=project_id))

    # 5. a gate item with no record behind it is refused
    unresolved = None
    try:
        record_gate_evidence(
            store, _actor_for(store, FARAH), release_ref="REL-G1-2", gate="G1",
            items=list(G1_ITEM_FIELDS),
            evidence_items=[{"item": item, "ref": None}
                            for item in G1_ITEM_FIELDS],
            evidence_ref="nothing", signer_role="ehs_lead",
            project_id=project_id)
    except ApiError as exc:
        unresolved = exc.code

    # 6. a newer record supersedes the old one and the gate cites the current one
    newer = record_discovery(
        store, actor, project_id=project_id, phase="PHASE-2",
        holding_entity_org_id=UTIL_ORG, basis_kind="EXEMPTION",
        exemption_ref="Exemption order E-2 (fictional)",
        exemption_basis="Captive use, phase 2 (fictional)",
        receiver_mode="JOINT_SIGNATURE",
        reporting_route="INDUSTRIAL_NETWORK",
        reporting_route_channel_id=channel)
    history = discovery_history(store, actor, project_id)
    stale = None
    try:
        record_gate_evidence(
            store, _actor_for(store, FARAH), release_ref="REL-G1-3", gate="G1",
            items=list(G1_ITEM_FIELDS),
            evidence_items=[{"item": item, "ref": record["record_id"]}
                            for item in G1_ITEM_FIELDS],
            evidence_ref=record["record_id"], signer_role="ehs_lead",
            project_id=project_id)
    except ApiError as exc:
        stale = exc.code

    checks = {
        "instruments_or_an_exemption_never_both": both == "BASIS_AMBIGUOUS",
        "a_basis_of_nothing_is_refused": nothing == "BASIS_MISSING",
        "the_record_carries_all_six_facts": snapshot["complete"]
            and not snapshot["missing_items"],
        # Every *applicable* item resolves to the record; the branch the row's
        # "or" excludes is not a gap and carries no reference.
        "every_g1_item_resolves_to_the_record": all(
            (entry["resolved"] and entry["ref"] == record["record_id"])
            if entry["applicable"] else entry["ref"] is None
            for entry in evidence["g1_items"].values())
            and sum(1 for entry in evidence["g1_items"].values()
                    if entry["applicable"]) == 5,
        "g1_is_signed_by_both_accountable_roles":
            sorted(signature["signer_role"] for signature in signatures)
            == ["consent_holder", "ehs_lead"],
        "g1_cites_the_evidence_it_was_given":
            signatures[0]["evidence_items"][0]["ref"] == record["record_id"],
        "an_unresolved_item_cannot_be_signed": unresolved in {
            "GATE_EVIDENCE_UNRESOLVED", "G1_EVIDENCE_INCOMPLETE_FIELDS"},
        "a_newer_record_supersedes_the_older": len(history) == 2
            and history[-1]["superseded_by"] == newer["record_id"],
        "a_gate_may_not_cite_a_superseded_record": stale == "GATE_EVIDENCE_STALE",
        "the_new_record_changes_the_basis": newer["basis_kind"] == "EXEMPTION"
            and newer["exemption"] is not None
            and newer["instruments"] is None,
        "a_discovery_record_is_not_a_permission":
            "creates no permission" in record["never_grants_permission"],
    }
    return {
        "checks": checks,
        "passed": all(checks.values()),
        "failed": sorted(key for key, value in checks.items() if not value),
        "record_id": record["record_id"],
        "record_items": {item: bool(entry["resolved"])
                         for item, entry in evidence["g1_items"].items()},
        "signers": [signature["signer_role"] for signature in signatures],
        "history_versions": [item["version"] for item in history],
        "current_phase": newer["phase"],
        "report": ("G1 holds: the six discovery facts live in a record, the gate "
                   "cites it, both accountable roles signed, and a newer record "
                   "supersedes the one the gate may no longer cite."
                   if all(checks.values()) else
                   "G1 does not hold; see the failed checks."),
    }


def _actor_for(store: Store, person_id: str) -> Actor:  # pragma: no cover
    from . import auth as authsvc
    return authsvc.Actor(
        person_id=person_id,
        display_name=store.q1("SELECT display_name FROM persons WHERE id=?",
                              (person_id,))["display_name"],
        email="", acting_org_id=store.q1(
            "SELECT organisation_id FROM memberships WHERE person_id=? AND "
            "status='active' ORDER BY organisation_id", (person_id,))["organisation_id"],
        roles={row["role"] for row in store.q(
            "SELECT role FROM memberships WHERE person_id=? AND status='active'",
            (person_id,))},
        mfa_verified=True, session_id="replay")


def _print_replay(result: dict) -> None:  # pragma: no cover
    for key, value in result["checks"].items():
        print(f"{'PASS' if value else 'FAIL'}  {key}")
    print("\nthe six G1 facts:")
    for item, resolved in result["record_items"].items():
        print(f"  {'✓' if resolved else '✗'} {item}")
    print("signed by:", ", ".join(result["signers"]))
    print("record history versions:", result["history_versions"])
    print("current phase:", result["current_phase"])
    print("result:", result["report"])


def _cli(argv=None) -> int:  # pragma: no cover
    import argparse

    parser = argparse.ArgumentParser(prog="python3 -m app.discovery")
    parser.add_argument("command", nargs="?", default="pr42",
                        choices=["pr42", "snapshot", "g1"])
    parser.add_argument("--db", default="data/pilot.db")
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    parser.add_argument("--project", default=None)
    parser.add_argument("--json", action="store_true")
    parser.epilog = ("`pr42` replays the G1 record and the gate that cites it; "
                     "pass --db :memory: for a throwaway run.")
    args = parser.parse_args(argv)
    if args.db == "data/pilot.db":
        args.db = ":memory:"
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db)
    seed_demo(store)
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=args.org, mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    project_id = args.project or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    if args.command == "snapshot":
        out = discovery_snapshot(store, actor, project_id)
    elif args.command == "g1":
        out = g1_evidence(store, actor, project_id)
    else:
        out = pr42_replay(store, actor, args.project)
    if args.json:
        import json as _json
        print(_json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0 if out.get("passed", True) else 3
    if args.command == "pr42":
        _print_replay(out)
    elif args.command == "snapshot":
        print("record:", (out["record"] or {}).get("record_id"),
              "| complete:", out["complete"])
        for item, entry in out["g1_items"].items():
            print(f"  {'✓' if entry['resolved'] else '✗'} {item}")
    else:
        for item in out["items"]:
            print(f"  {item['item']:<26} → {item['ref']}")
    return 0 if out.get("passed", True) else 3


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
