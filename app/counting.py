"""PR-63: the case is the unit, and it is counted once (Delivery Plan §03).

§03 sizes demand, and the first thing it does is refuse to size it in the wrong unit:

> Use a **case** for one physically defined batch and its linked reviews through
> accountable closeout. One commissioning package may generate several cases. A
> correction, split sample, additional tanker trip or rejection is part of the same case
> unless physical lineage establishes a genuinely new batch. **Charge once for the agreed
> unit, regardless of outcome.** Keep a different ID for each route decision.

Every sentence there is a rule about counting, and every one of them can be got wrong in a
way that is invisible until somebody disputes an invoice. So the unit is a record, not a
convention:

* **The unit is a case.** A batch, its revisions, its reviews and its closeout — the thing
  the product already holds. ``UNIQUE(batch_id)`` makes a second count unwritable, not
  merely unwelcome.
* **A package is not a unit.** One commissioning package may generate several cases, so
  ``package_ref`` groups counts and a package can never be counted instead of its cases:
  ``PACKAGE_IS_NOT_A_UNIT``.
* **Lineage decides whether two batches are one case.** A split sample, a replacement, a
  continuation (an additional tanker trip) and a merge are the *same* case — the connected
  component of the lineage graph, ignoring ``material_change`` edges. A
  ``material_change`` link is the one relation that establishes a genuinely new physical
  batch, and only that begins a second case. A second count anywhere in a component is
  ``LINEAGE_IS_NOT_A_NEW_CASE``, naming the batch that already carries it.
* **The count does not follow the outcome.** A rejected handover, a released hold or a
  closed case does not create a second count and does not remove the first: the count
  stores the outcome it was recorded at and the report shows the outcome now, so a reader
  sees *one* count beside a changed outcome. Charging again because the case failed is the
  error this rule exists to make impossible.
* **Every route decision keeps its own identifier.** A case counted once still carries the
  route assessments it relied on, by id, and two decisions on one case remain two ids.
* **Physical definition before counting.** A case with no recorded opening volume is not a
  physically defined batch yet: ``CASE_HAS_NO_PHYSICAL_DEFINITION``.

Withdrawal is its own act with its own basis — never a delete — so a count that was wrong
stays visible as wrong rather than vanishing from the total.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import auth, cases, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis
from .util import new_id, now_iso

#: §03's unit, in the delivery plan's own words.  Stored on every count so the record says
#: what was agreed rather than pointing at a document that may change.
UNIT = ("one physically defined batch and its linked reviews through accountable closeout")

#: Lineage relations that keep a batch inside the same case.  ``material_change`` is
#: deliberately absent: it is the one relation §03 allows to start a genuinely new batch.
SAME_CASE_RELATIONS = ("split", "merge", "continuation", "replacement")

#: The one relation that begins a new physical batch.
NEW_BATCH_RELATIONS = ("material_change",)

RULE = ("A case is one physically defined batch and its linked reviews through accountable "
        "closeout. A correction, split sample, additional tanker trip, merge or rejection "
        "stays inside that case; only a material change begins another. A case is counted "
        "once, whatever its outcome, and every route decision keeps its own identifier.")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _project(store: Store, actor: Actor, project_id) -> dict:
    return projects.get_project(store, actor, _text(project_id))


def _batch_in_project(store: Store, actor: Actor, project_id, batch_id) -> dict:
    row = store.q1("SELECT * FROM batches WHERE id=?", (_text(batch_id),))
    if not row or row["project_id"] != project_id:
        raise concealed_not_found()
    projects.accessible_project_or_404(store, actor, project_id)
    return dict(row)


def _component(store: Store, actor: Actor, batch_id) -> list:
    """Every batch that is the *same case* as this one, by lineage.

    The walk ignores ``material_change`` links, because §03's one exception is a genuinely
    new physical batch; everything else — split, merge, continuation, replacement — stays
    inside the case.  Visited set, so a malformed graph cannot loop.
    """
    seen = {batch_id}
    frontier = [batch_id]
    while frontier:
        current = frontier.pop()
        lineage = cases.batch_lineage(store, actor, current)
        for edge in lineage["prior_batches"] + lineage["child_batches"]:
            if edge["relation"] not in SAME_CASE_RELATIONS:
                continue
            other = (edge["prior_batch_id"] if edge["child_batch_id"] == current
                     else edge["child_batch_id"])
            if other and other not in seen:
                seen.add(other)
                frontier.append(other)
    return sorted(seen)


def _outcome(store: Store, batch_id) -> tuple:
    """What the case's outcome is now, and where that answer came from.

    A closeout run is the case's own verdict — ``COMPLETE``, ``BLOCKED`` or
    ``EXCEPTION_CLOSED``.  Before any closeout exists the case is simply open (or closed,
    if it was merged away).  §03's rule is that none of this moves the count, so the count
    stores the state it was recorded at and the report shows the state now.
    """
    row = store.q1("SELECT outcome FROM closeout_runs WHERE batch_id=? "
                   "ORDER BY created_at DESC, rowid DESC LIMIT 1", (batch_id,))
    if row is not None:
        return row["outcome"], "closeout"
    batch = store.q1("SELECT status FROM batches WHERE id=?", (batch_id,))
    if batch is not None and batch["status"] == "closed":
        return "CLOSED", "batch"
    return "OPEN", "batch"


def _row(store: Store, count_id) -> dict | None:
    row = store.q1("SELECT * FROM case_counts WHERE id=?", (_text(count_id),))
    return dict(row) if row else None


def _active_count_for(store: Store, batch_id) -> dict | None:
    row = store.q1("SELECT * FROM case_counts WHERE batch_id=? AND withdrawn_at IS NULL",
                   (batch_id,))
    return dict(row) if row else None


def _route_decisions(store: Store, project_id, ids) -> list:
    """Validate the route assessments a count relies on; each keeps its own id."""
    out = []
    for raw in ids or []:
        decision_id = _text(raw)
        if not decision_id:
            continue
        if decision_id in out:
            raise ApiError(422, "ROUTE_DECISION_REPEATED",
                           "A route decision is named once on a count; the same "
                           "assessment listed twice is a duplicated reference, not two "
                           "decisions.",
                           route_decision_id=decision_id)
        row = store.q1(
            "SELECT a.id FROM route_assessments a "
            "JOIN authority_profile_versions v ON v.id=a.profile_version_id "
            "JOIN authority_profiles p ON p.id=v.profile_id "
            "WHERE a.id=? AND p.project_id=?", (decision_id, project_id))
        if row is None:
            raise ApiError(422, "ROUTE_DECISION_UNKNOWN",
                           "That route decision is not in this project, so it cannot be "
                           "the decision this count rests on.",
                           route_decision_id=decision_id,
                           next_actions=["RECORD_THE_ROUTE_DECISION_FIRST"])
        out.append(decision_id)
    return out


def _public(store: Store, row: dict) -> dict:
    outcome_now, outcome_source = _outcome(store, row["batch_id"])
    route_decisions = json.loads(row["route_decisions_json"] or "[]")
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "case_id": row["batch_id"],
        "package_ref": row["package_ref"],
        "basis_ref": row["basis_ref"],
        "unit": row["unit"],
        "outcome_at_count": row["outcome_at_count"],
        "outcome_now": outcome_now,
        "outcome_source": outcome_source,
        "outcome_changed": outcome_now != row["outcome_at_count"],
        "route_decisions": route_decisions,
        "route_decision_count": len(route_decisions),
        "separate_physical_batch": bool(row["separate_physical_batch"]),
        "lineage_note": row["lineage_note"],
        "counted_by": row["counted_by"],
        "counted_at": row["counted_at"],
        "withdrawn": bool(row["withdrawn_at"]),
        "withdrawn_at": row["withdrawn_at"],
        "withdrawal_basis_ref": row["withdrawal_basis_ref"],
        "counted_once": True,
    }


# ------------------------------------------------------------------ counting --
def count_case(store: Store, actor: Actor, project_id, *, batch_id, basis_ref,
               package_ref="", route_decision_ids=None) -> dict:
    """Record that this case is the agreed unit — once, whatever happens to it."""
    project = _project(store, actor, project_id)
    auth.check_action(store, actor, "case_count", project_id=project["id"])
    if not _text(batch_id):
        raise ApiError(422, "PACKAGE_IS_NOT_A_UNIT",
                       "A commissioning package may generate several cases, so it cannot "
                       "be counted as one. Count the cases it contains.",
                       package_ref=_text(package_ref),
                       next_actions=["COUNT_THE_CASES_IN_THE_PACKAGE"])
    batch = _batch_in_project(store, actor, project["id"], batch_id)
    basis = _text(basis_ref)
    if not basis:
        raise missing_basis("basis_ref (the agreed unit the count rests on)",
                            owner="The parties who agreed the unit")
    if not batch.get("opening_litres"):
        raise ApiError(422, "CASE_HAS_NO_PHYSICAL_DEFINITION",
                       "The unit is a physically defined batch. This one has no recorded "
                       "opening volume, so there is nothing yet to count as a case.",
                       case_id=batch["id"],
                       next_actions=["RECORD_THE_OPENING_QUANTITY"])
    decisions = _route_decisions(store, project["id"], route_decision_ids)

    component = _component(store, actor, batch["id"])
    for member in component:
        existing = _active_count_for(store, member)
        if existing is None:
            continue
        if member == batch["id"]:
            raise ApiError(409, "CASE_ALREADY_COUNTED",
                           "This case is already counted. A case is counted once, "
                           "whatever its outcome; the count does not follow the case's "
                           "later rejection, release or closure.",
                           count_id=existing["id"],
                           counted_at=existing["counted_at"],
                           basis_ref=existing["basis_ref"],
                           outcome_at_count=existing["outcome_at_count"],
                           outcome_now=_outcome(store, batch["id"])[0],
                           next_actions=["REFERENCE_THE_EXISTING_COUNT"])
        relation = next((e["relation"] for e
                         in cases.batch_lineage(store, actor, batch["id"])["prior_batches"]
                         + cases.batch_lineage(store, actor, batch["id"])["child_batches"]
                         if e["prior_batch_id"] == member
                         or e["child_batch_id"] == member), "lineage")
        raise ApiError(409, "LINEAGE_IS_NOT_A_NEW_CASE",
                       "This batch is the same case as one already counted: a correction, "
                       "split sample, additional tanker trip or merge stays inside the "
                       "case, and only a material change begins a new physical batch.",
                       related_case_id=member,
                       relation=relation,
                       counted_case_id=existing["id"],
                       next_actions=["REFERENCE_THE_EXISTING_COUNT",
                                     "RECORD_A_MATERIAL_CHANGE_IF_IT_IS_ONE"])

    prior_relations = [e["relation"] for e in
                       cases.batch_lineage(store, actor, batch["id"])["prior_batches"]]
    separate = any(r in NEW_BATCH_RELATIONS for r in prior_relations)
    outcome_at_count, _source = _outcome(store, batch["id"])
    count_id = new_id("CNT")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO case_counts(id,project_id,batch_id,package_ref,basis_ref,unit,"
            "outcome_at_count,route_decisions_json,separate_physical_batch,lineage_note,"
            "counted_by,counted_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (count_id, project["id"], batch["id"], _text(package_ref), basis, UNIT,
             outcome_at_count, json.dumps(decisions), 1 if separate else 0,
             ("A material change precedes this batch, which is the one relation §03 "
              "allows to begin a new physical batch." if separate else
              "No material change precedes this batch; it is not a second case on "
              "lineage grounds."),
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project["id"], actor_person_id=actor.person_id,
                           action="CASE_COUNTED", entity_type="case_count",
                           entity_id=count_id,
                           payload={"case_id": batch["id"],
                                    "package_ref": _text(package_ref),
                                    "basis_ref": basis,
                                    "outcome_at_count": outcome_at_count,
                                    "route_decisions": decisions,
                                    "separate_physical_batch": separate})
    return _public(store, _row(store, count_id))


def withdraw_count(store: Store, actor: Actor, count_id, *, basis_ref,
                   reason="") -> dict:
    """A count that was wrong is withdrawn with a basis, never deleted."""
    row = _row(store, count_id)
    if row is None:
        raise concealed_not_found()
    project = _project(store, actor, row["project_id"])
    auth.check_action(store, actor, "case_count", project_id=project["id"])
    basis = _text(basis_ref)
    if not basis:
        raise missing_basis("basis_ref (why the count is withdrawn)",
                            owner="The parties who agreed the unit")
    if row["withdrawn_at"]:
        raise ApiError(409, "COUNT_ALREADY_WITHDRAWN",
                       "This count was already withdrawn; the register keeps the act "
                       "rather than repeating it.",
                       count_id=row["id"], withdrawn_at=row["withdrawn_at"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE case_counts SET withdrawn_at=?, withdrawn_by=?,"
            " withdrawal_basis_ref=?, withdrawal_reason=? WHERE id=?",
            (now_iso(), actor.person_id, basis, _text(reason), row["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=row["project_id"],
                           actor_person_id=actor.person_id,
                           action="CASE_COUNT_WITHDRAWN", entity_type="case_count",
                           entity_id=row["id"],
                           payload={"case_id": row["batch_id"], "basis_ref": basis,
                                    "reason": _text(reason)})
    return _public(store, _row(store, row["id"]))


def get_count(store: Store, actor: Actor, count_id) -> dict:
    row = _row(store, count_id)
    if row is None:
        raise concealed_not_found()
    _project(store, actor, row["project_id"])
    return _public(store, row)


# ------------------------------------------------------------------ report --
def case_count_report(store: Store, actor: Actor, project_id) -> dict:
    """How many units this project has, grouped by package, with the rules stated."""
    project = _project(store, actor, project_id)
    rows = [dict(r) for r in store.q(
        "SELECT * FROM case_counts WHERE project_id=? ORDER BY counted_at, id",
        (project["id"],))]
    items = [_public(store, row) for row in rows]
    active = [i for i in items if not i["withdrawn"]]
    withdrawn = [i for i in items if i["withdrawn"]]
    by_package: dict[str, int] = {}
    for item in active:
        key = item["package_ref"] or ""
        by_package[key] = by_package.get(key, 0) + 1
    return {
        "project_id": project["id"],
        "unit": UNIT,
        "counted": len(active),
        "withdrawn": len(withdrawn),
        "packages": len({i["package_ref"] for i in active}),
        "by_package": dict(sorted(by_package.items())),
        "cases": items,
        "separate_physical_batches": sum(1 for i in active
                                         if i["separate_physical_batch"]),
        "outcome_changed_since_count": [i["case_id"] for i in active
                                        if i["outcome_changed"]],
        "case_units": project_cases(store, actor, project["id"])["cases"],
        "charge_once_regardless_of_outcome": True,
        "package_is_not_a_unit": True,
        "route_decisions_keep_their_ids": True,
        "rule": RULE,
    }


def project_cases(store: Store, actor: Actor, project_id) -> dict:
    """Which batches exist and whether each is counted — the counting decision, visible.

    A package may generate several cases, so this is the list an operator works from: every
    case, its lineage group, and whether that group already carries a count.
    """
    project = _project(store, actor, project_id)
    batches = [dict(r) for r in store.q(
        "SELECT id, status, opening_litres, created_at FROM batches "
        "WHERE project_id=? ORDER BY created_at, id", (project["id"],))]
    out = []
    for batch in batches:
        existing = _active_count_for(store, batch["id"])
        out.append({
            "case_id": batch["id"],
            "status": batch["status"],
            "outcome": _outcome(store, batch["id"])[0],
            "physically_defined": bool(batch["opening_litres"]),
            "counted": existing is not None,
            "count_id": existing["id"] if existing else None,
            "same_case_as": [b for b in _component(store, actor, batch["id"])
                             if b != batch["id"]],
        })
    return {"project_id": project["id"], "unit": UNIT, "cases": out,
            "counted": sum(1 for c in out if c["counted"]),
            "uncounted": sum(1 for c in out if not c["counted"]),
            "rule": RULE}


# --------------------------------------------------------------------- CLI --
def _default_project(store: Store) -> str:
    row = store.q1("SELECT id FROM projects ORDER BY created_at, id LIMIT 1")
    if row is None:
        raise ApiError(404, "NOT_FOUND", "No project exists in this database.")
    return row["id"]


def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.counting",
        description="PR-63: the case as the counted unit (Delivery Plan §03).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    counting = sub.add_parser("count", parents=[common])
    counting.add_argument("--project", default=None)
    counting.add_argument("--case", dest="batch_id", required=True)
    counting.add_argument("--package", dest="package_ref", default="")
    counting.add_argument("--basis", dest="basis_ref", required=True)
    counting.add_argument("--route-decision", dest="route_decision", action="append",
                          default=[])

    withdrawing = sub.add_parser("withdraw", parents=[common])
    withdrawing.add_argument("--count", dest="count_id", required=True)
    withdrawing.add_argument("--basis", dest="basis_ref", required=True)
    withdrawing.add_argument("--reason", default="")

    reporting = sub.add_parser("report", parents=[common])
    reporting.add_argument("--project", default=None)

    cases_listing = sub.add_parser("cases", parents=[common])
    cases_listing.add_argument("--project", default=None)

    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db or ":memory:")
    seed_demo(store)
    membership = store.q1(
        "SELECT organisation_id FROM memberships WHERE person_id=? AND status='active'",
        (args.person,))
    if membership is None:
        print("That person has no active membership in this database.", file=sys.stderr)
        return 2
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=membership["organisation_id"],
                                     mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    try:
        if args.command == "count":
            out = count_case(store, actor, args.project or _default_project(store),
                             batch_id=args.batch_id, basis_ref=args.basis_ref,
                             package_ref=args.package_ref,
                             route_decision_ids=args.route_decision)
        elif args.command == "withdraw":
            out = withdraw_count(store, actor, args.count_id, basis_ref=args.basis_ref,
                                 reason=args.reason)
        elif args.command == "cases":
            out = project_cases(store, actor, args.project or _default_project(store))
        else:
            out = case_count_report(store, actor, args.project or _default_project(store))
    except ApiError as exc:
        print(json.dumps(exc.to_dict(), indent=2, sort_keys=True))
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
    else:
        if args.command == "count":
            print(f"{out['id']}  {out['case_id']}  package={out['package_ref'] or '-'}  "
                  f"outcome={out['outcome_at_count']}")
        elif args.command == "withdraw":
            print(f"{out['id']}  withdrawn  basis={out['withdrawal_basis_ref']}")
        elif args.command == "cases":
            for case in out["cases"]:
                print(f"{case['case_id']}  {case['status']:<10} "
                      f"counted={case['counted']}  same_case_as={case['same_case_as']}")
        else:
            print(f"counted={out['counted']}  withdrawn={out['withdrawn']}  "
                  f"packages={out['packages']}")
            for package, n in out["by_package"].items():
                print(f"  {package or '(no package)'}: {n}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())
