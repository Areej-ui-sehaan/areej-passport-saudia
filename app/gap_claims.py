"""PR-72: the gap claim, as a record that has to point at a replay (Delivery Plan §04).

§04 asks for a replay **before** a capability gap is claimed, and PR-71 built the replay. That
leaves the claim itself, and the whole design is about how little it may say:

* **A claim is a pointer, not a paragraph.** It names an alternative and a *replay*, and the replay
  must already have found an observed demonstration that failed. There is no free-text assertion
  of absence: ``GAP_CLAIM_NEEDS_A_REPLAY`` when none exists, ``REPLAY_DOES_NOT_SUPPORT_A_GAP``
  when the one named did not fail, and ``FEATURE_ABSENCE_IS_READ_FROM_THE_REPLAY`` when a caller
  tries to supply the finding themselves.
* **The demonstrations are the replay's.** A claim names no tasks; the failures it stands on are
  read from the replay's task rows on every read, so a claim cannot be narrowed to the one
  demonstration that failed hardest.
* **One case, one item.** ``scope`` is ``ONE_CASE`` and ``asserts`` is ``feature_absence`` — by
  ``CHECK``, not by convention. Category uniqueness, exclusive datasets and willingness to pay are
  not assertable here and the refusal says why, by name:
  ``CATEGORY_UNIQUENESS_IS_A_MARKET_CLAIM``, ``EXCLUSIVE_DATASET_IS_NOT_OBSERVED_HERE``,
  ``WILLINGNESS_TO_PAY_NEEDS_A_PRICE_PAID``.
* **A claim states what it does not establish.** ``acknowledges`` must name all three of those
  items or the claim is refused ``CLAIM_MUST_STATE_WHAT_IT_DOES_NOT_ESTABLISH``: the record has to
  carry its own limits, not have them appended by the reader.
* **A withdrawal is a later row.** ``WITHDRAWAL_NEEDS_A_REASON``, never an edit; the assertion
  stays legible beside the reason it was taken back.

What comes out is the one sentence §04 does support — *on this case, the incumbent did not
reproduce these demonstrations* — printed next to the three things it does not settle and the fact
that the product still does not decide anything for the buyer (``decides: False``).
"""
from __future__ import annotations

import argparse
import json
import sys

from . import auth
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso, parse_date

#: §04's four open items, in the order they are printed.
ITEMS = ("feature_absence", "category_uniqueness", "exclusive_dataset", "willingness_to_pay")

#: The only item a claim can assert, and only by pointing at a replay that failed.
ASSERTS = "feature_absence"

#: The three items a claim must acknowledge it leaves open, and why each one stays open.
NOT_CLAIMABLE = {
    "category_uniqueness": (
        "CATEGORY_UNIQUENESS_IS_A_MARKET_CLAIM",
        "Category uniqueness is a claim about a market: that this combination of work is not "
        "offered by anyone else. One replay on one case cannot observe a market, and nothing in "
        "this record does. It stays UNRESOLVED."),
    "exclusive_dataset": (
        "EXCLUSIVE_DATASET_IS_NOT_OBSERVED_HERE",
        "An exclusive dataset is a claim that the buyer holds records no other supplier can get. "
        "A replay observes a workflow on a redacted case, not who holds what data. It stays "
        "UNRESOLVED."),
    "willingness_to_pay": (
        "WILLINGNESS_TO_PAY_NEEDS_A_PRICE_PAID",
        "Willingness to pay is demonstrated by a price paid, not by an intention, a survey answer "
        "or a funding round. No order at a price is recorded against this alternative. It stays "
        "UNRESOLVED."),
}

#: What would move each item — printed so a reader knows what the record is waiting for.
WHAT_WOULD_SETTLE = {
    "feature_absence": ("A completed replay in which an observed demonstration was not "
                        "reproduced."),
    "category_uniqueness": ("An observed survey of the alternatives actually offered, which this "
                            "product does not hold."),
    "exclusive_dataset": ("A record of which datasets the buyer holds, and who else can obtain "
                          "them."),
    "willingness_to_pay": ("An order at a price, signed by the buyer."),
}

#: The scope a claim is allowed to have.  There is one.
SCOPE = "ONE_CASE"

RULE = ("A capability gap is claimed by pointing at a completed replay in which an observed "
        "demonstration was not reproduced. The claim is about that case and those demonstrations; "
        "it is not a claim about a category, a dataset or a price, and it does not decide "
        "anything for the buyer.")

#: Bodies that would let a caller write the finding, the market or the price instead of the pointer.
VERDICT_KEYS = ("gap", "gap_established", "verdict", "score", "ranking", "better_than",
                "worse_than", "recommendation", "market_share", "share", "forecast", "percent",
                "percentage", "probability", "unique", "only_supplier")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _org(store: Store, actor: Actor) -> str:
    return actor.acting_org_id


def _alternative_or_404(store: Store, actor: Actor, alternative_id) -> dict:
    row = store.q1("SELECT * FROM alternatives WHERE id=? AND organisation_id=?",
                   (_text(alternative_id), _org(store, actor)))
    if row is None:
        raise concealed_not_found()
    return dict(row)


def _claim_or_404(store: Store, actor: Actor, claim_id) -> dict:
    row = store.q1("SELECT * FROM gap_claims WHERE id=? AND organisation_id=?",
                   (_text(claim_id), _org(store, actor)))
    if row is None:
        raise concealed_not_found()
    return dict(row)


def _refuse_keys(body: dict) -> None:
    """A claim carries a pointer and a limit, never a finding, a share or a price."""
    present = sorted(key for key in VERDICT_KEYS if key in (body or {}))
    if present:
        raise ApiError(
            422, "GAP_CLAIM_CANNOT_CARRY_A_VERDICT",
            "A gap claim points at a replay. It does not carry a score, a ranking, a share, a "
            "forecast or a finding of its own: the finding is read from the replay's task rows on "
            "every read.",
            next_actions=["POINT_AT_THE_REPLAY"], fields=present)


def _refuse_items(body: dict) -> None:
    """Nothing but feature absence can be asserted, and feature absence is read, not written."""
    body = body or {}
    named = {item for item in ITEMS if item in body}
    declared = body.get("asserts")
    if isinstance(declared, str):
        if declared.strip():
            named.add(declared.strip())
    elif isinstance(declared, (list, tuple, set)):
        named |= {_text(item) for item in declared if _text(item)}
    for item in sorted(named):
        if item == ASSERTS:
            raise ApiError(
                422, "FEATURE_ABSENCE_IS_READ_FROM_THE_REPLAY",
                "Which demonstrations were absent is read from the replay's task rows, not "
                "supplied by the claimant. Name the replay; the finding follows from it.",
                next_actions=["POINT_AT_THE_REPLAY"], field=ASSERTS)
        if item in NOT_CLAIMABLE:
            code, message = NOT_CLAIMABLE[item]
            raise ApiError(422, code, message, next_actions=["POINT_AT_THE_REPLAY"], field=item)
        raise validation(f"No such item of a gap claim: {item}.",
                         allowed=list(ITEMS), field=item)


def _acknowledged(acknowledges) -> list:
    if acknowledges is None:
        return []
    if isinstance(acknowledges, str):
        acknowledges = [part for part in acknowledges.replace(";", ",").split(",")]
    return sorted({_text(item) for item in acknowledges if _text(item)})


def _require_acknowledgement(acknowledges) -> list:
    given = _acknowledged(acknowledges)
    missing = [item for item in NOT_CLAIMABLE if item not in given]
    if missing:
        raise ApiError(
            422, "CLAIM_MUST_STATE_WHAT_IT_DOES_NOT_ESTABLISH",
            "A gap claim has to say what it leaves open. Acknowledge category uniqueness, "
            "exclusive datasets and willingness to pay as unresolved, or the record would carry "
            "their absence by silence.",
            next_actions=["STATE_WHAT_THE_CLAIM_DOES_NOT_ESTABLISH"], missing=missing)
    unknown = [item for item in given if item not in NOT_CLAIMABLE and item != ASSERTS]
    if unknown:
        raise validation(f"No such item of a gap claim: {unknown[0]}.",
                         allowed=list(ITEMS), field=unknown[0])
    return [item for item in NOT_CLAIMABLE]


# ------------------------------------------------------------------- record --
def record_claim(store: Store, actor: Actor, alternative_id, *, claim_ref, replay,
                 acknowledges=None, asserted_on=None, note="", extra=None) -> dict:
    """Record a claim that points at a completed replay which found a failure."""
    alternative = _alternative_or_404(store, actor, alternative_id)
    auth.check_action(store, actor, "gap_claim")
    body = extra or {}
    _refuse_keys(body)
    _refuse_items(body)
    if not _text(claim_ref):
        raise missing_basis("claim_ref (the reference this claim is recorded under)")
    if not _text(replay):
        standing = store.q("SELECT id FROM replays WHERE alternative_id=? "
                           "ORDER BY created_at, rowid", (alternative["id"],))
        if not standing:
            raise ApiError(
                409, "GAP_CLAIM_NEEDS_A_REPLAY",
                "Nothing has been replayed against this alternative, so there is nothing for a "
                "claim to point at. §04 asks the incumbent to play the same disputed case first.",
                next_actions=["RECORD_THE_REPLAY_AGAINST_THE_CASE"])
        raise missing_basis("replay (the completed replay this claim stands on)")
    from .replays import disposition_of, _tasks as replay_tasks
    row = store.q1("SELECT * FROM replays WHERE id=? AND organisation_id=?",
                   (_text(replay), _org(store, actor)))
    if row is None:
        raise concealed_not_found()
    if row["alternative_id"] != alternative["id"]:
        raise ApiError(
            422, "CLAIM_IS_ABOUT_ANOTHER_ALTERNATIVES_REPLAY",
            "That replay was run against a different alternative. A claim points at the replay of "
            "the alternative it is about.",
            next_actions=["POINT_AT_THIS_ALTERNATIVES_REPLAY"],
            replay_alternative_id=row["alternative_id"])
    disposition, reasons = disposition_of(dict(row), replay_tasks(store, row["id"]))
    if disposition != "GAP_SUPPORTS_THE_PLATFORM":
        raise ApiError(
            422, "REPLAY_DOES_NOT_SUPPORT_A_GAP",
            "That replay does not show an observed demonstration failing to reproduce the "
            "workflow, so it cannot carry a claim. A claim is a pointer at a replay that found "
            "something, not a way to conclude one.",
            next_actions=["READ_THE_REPLAY"], disposition=disposition,
            reasons=[reason["code"] for reason in reasons])
    acknowledged = _require_acknowledgement(acknowledges)
    if store.q1("SELECT id FROM gap_claims WHERE organisation_id=? AND claim_ref=?",
                (_org(store, actor), _text(claim_ref))):
        raise ApiError(
            409, "CLAIM_REF_ALREADY_RECORDED",
            "This organisation already holds a gap claim under that reference. A withdrawal is a "
            "new row against the old claim; do not record the claim twice.",
            next_actions=["READ_THE_EXISTING_CLAIM"])
    asserted = parse_date(_text(asserted_on) if asserted_on else now_iso()[:10], "asserted_on")
    if str(asserted) < str(row["replayed_on"]):
        raise validation("A claim cannot be asserted before the replay it stands on was run.",
                         code="CLAIM_PREDATES_THE_REPLAY",
                         replayed_on=row["replayed_on"], asserted_on=str(asserted))
    claim_id = new_id("GAP")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO gap_claims(id,organisation_id,alternative_id,replay_id,claim_ref,scope,"
            "case_ref,asserts,acknowledges,asserted_on,asserted_by,note,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (claim_id, alternative["organisation_id"], alternative["id"], row["id"],
             _text(claim_ref), SCOPE, row["case_ref"], ASSERTS, ",".join(acknowledged),
             str(asserted), actor.person_id, _text(note), now_iso()))
        store.append_event(conn, organisation_id=alternative["organisation_id"],
                           project_id=None, actor_person_id=actor.person_id,
                           action="GAP_CLAIM_RECORDED", entity_type="gap_claim",
                           entity_id=claim_id,
                           payload={"alternative_id": alternative["id"],
                                    "replay_id": row["id"], "claim_ref": _text(claim_ref),
                                    "scope": SCOPE, "asserts": ASSERTS})
    return get_claim(store, actor, claim_id)


def withdraw_claim(store: Store, actor: Actor, claim_id, *, reason, extra=None) -> dict:
    """Take a claim back, naming why.  The assertion stays legible beside the reason."""
    row = _claim_or_404(store, actor, claim_id)
    auth.check_action(store, actor, "gap_claim")
    _refuse_keys(extra or {})
    if not _text(reason):
        raise missing_basis("reason (why the claim is being taken back)")
    if row["withdrawn_at"]:
        raise ApiError(
            409, "GAP_CLAIM_ALREADY_WITHDRAWN",
            "This claim has already been withdrawn. A withdrawal is recorded once, and the "
            "assertion it took back stays where it is.",
            next_actions=["READ_THE_CLAIM"], withdrawn_at=row["withdrawn_at"],
            withdrawal_reason=row["withdrawal_reason"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE gap_claims SET withdrawn_at=?, withdrawn_by=?, withdrawal_reason=? "
            "WHERE id=?", (now_iso(), actor.person_id, _text(reason), row["id"]))
        store.append_event(conn, organisation_id=row["organisation_id"], project_id=None,
                           actor_person_id=actor.person_id, action="GAP_CLAIM_WITHDRAWN",
                           entity_type="gap_claim", entity_id=row["id"],
                           payload={"claim_ref": row["claim_ref"], "reason": _text(reason)})
    return get_claim(store, actor, row["id"])


# --------------------------------------------------------------------- read --
def _failures(store: Store, replay_id) -> list:
    from .replays import _tasks as replay_tasks
    out = []
    for task in replay_tasks(store, replay_id):
        if task["result"] == "NOT_REPRODUCED":
            out.append({"task": task["task"], "observed": task["observed"],
                        "basis_ref": task["basis_ref"],
                        "observed_failure": task["observed"] == "OBSERVED"})
    return out


def _public(store: Store, row: dict) -> dict:
    from .replays import disposition_of, _tasks as replay_tasks
    replay = store.q1("SELECT * FROM replays WHERE id=?", (row["replay_id"],))
    replay = dict(replay) if replay else {}
    disposition, reasons = (disposition_of(replay, replay_tasks(store, row["replay_id"]))
                            if replay else ("NOT_RUN", []))
    failures = _failures(store, row["replay_id"])
    supported = (disposition == "GAP_SUPPORTS_THE_PLATFORM"
                 and not row["withdrawn_at"]
                 and any(item["observed_failure"] for item in failures))
    acknowledged = [item for item in row["acknowledges"].split(",") if item]
    items = {
        "feature_absence": {
            "state": "CLAIMED" if supported else "UNRESOLVED",
            "scope": SCOPE,
            "case_ref": row["case_ref"],
            "replay_id": row["replay_id"],
            "demonstrations": [item["task"] for item in failures],
            "what_would_settle": WHAT_WOULD_SETTLE["feature_absence"],
            "basis": ("Read from the replay's task rows: an observed demonstration did not "
                      "reproduce the workflow on this case." if supported else
                      "The replay no longer shows an observed failure, so the claim supports "
                      "nothing."),
        },
    }
    for item in NOT_CLAIMABLE:
        items[item] = {
            "state": "UNRESOLVED",
            "scope": "NOT_IN_THIS_RECORD",
            "what_would_settle": WHAT_WOULD_SETTLE[item],
            "basis": NOT_CLAIMABLE[item][1],
        }
    state = "WITHDRAWN" if row["withdrawn_at"] else (
        "SUPPORTED_BY_THIS_REPLAY" if supported else "UNSUPPORTED")
    return {
        "id": row["id"], "organisation_id": row["organisation_id"],
        "alternative_id": row["alternative_id"], "claim_ref": row["claim_ref"],
        "replay_id": row["replay_id"], "replay_disposition": disposition,
        "replay_reasons": [reason["code"] for reason in reasons],
        "scope": row["scope"], "case_ref": row["case_ref"],
        "asserts": row["asserts"],
        "state": state,
        "gap_established": bool(supported),
        "workflow_gap": ("SUPPORTED_BY_THIS_REPLAY" if supported else "UNPROVEN"),
        "demonstrations": [item["task"] for item in failures],
        "items": items,
        "unresolved": {item: "UNRESOLVED" for item in NOT_CLAIMABLE},
        "acknowledges": acknowledged,
        "does_not_establish": [
            "feature absence beyond the demonstrations this replay played",
            "that no other tool or team could do this",
            NOT_CLAIMABLE["category_uniqueness"][1],
            "what datasets the buyer holds, or who else can obtain them",
            "a buyer's budget or willingness to pay: an intention is not a price",
            "anything about another case, another alternative or a market",
        ],
        "shows": ("That on this redacted case, the demonstrations listed above did not reproduce "
                  "the incumbent's workflow, as observed during the replay."),
        "rule": RULE,
        "next_action": ("READ_THE_CLAIM" if state == "WITHDRAWN"
                        else "TAKE_THE_CASE_AS_THE_EVIDENCE"),
        "asserted_on": row["asserted_on"], "asserted_by": row["asserted_by"],
        "note": row["note"], "created_at": row["created_at"],
        "withdrawn_at": row["withdrawn_at"], "withdrawn_by": row["withdrawn_by"],
        "withdrawal_reason": row["withdrawal_reason"],
        "decides": False, "not_a_purchase_recommendation": True,
    }


def get_claim(store: Store, actor: Actor, claim_id) -> dict:
    return _public(store, _claim_or_404(store, actor, claim_id))


def list_claims(store: Store, actor: Actor, alternative_id=None) -> dict:
    params, where = [_org(store, actor)], "organisation_id=?"
    if alternative_id:
        where += " AND alternative_id=?"
        params.append(_alternative_or_404(store, actor, alternative_id)["id"])
    rows = [dict(row) for row in store.q(
        f"SELECT * FROM gap_claims WHERE {where} ORDER BY created_at, rowid", tuple(params))]
    items = [_public(store, row) for row in rows]
    return {"gap_claims": items, "count": len(items),
            "by_state": {name: sum(1 for item in items if item["state"] == name)
                         for name in ("SUPPORTED_BY_THIS_REPLAY", "UNSUPPORTED", "WITHDRAWN")},
            "rule": RULE, "decides": False, "not_a_purchase_recommendation": True}


def report(store: Store, actor: Actor, claim_id) -> dict:
    """The claim as a reader gets it: what it points at, what it supports, what it leaves open."""
    return get_claim(store, actor, claim_id)


def for_alternative(store: Store, alternative_id) -> list:
    """Claim summaries for a register row — used by `alternatives` without an actor."""
    rows = store.q("SELECT * FROM gap_claims WHERE alternative_id=? ORDER BY created_at, rowid",
                   (alternative_id,))
    out = []
    for row in rows:
        claim = _public(store, dict(row))
        out.append({"id": claim["id"], "claim_ref": claim["claim_ref"],
                    "replay_id": claim["replay_id"], "scope": claim["scope"],
                    "case_ref": claim["case_ref"], "state": claim["state"],
                    "gap_established": claim["gap_established"],
                    "asserted_on": claim["asserted_on"],
                    "withdrawn_at": claim["withdrawn_at"]})
    return out


def summary_for_org(store: Store, organisation_id) -> dict:
    rows = [dict(row) for row in store.q(
        "SELECT * FROM gap_claims WHERE organisation_id=? ORDER BY created_at, rowid",
        (organisation_id,))]
    items = [_public(store, row) for row in rows]
    return {
        "gap_claims_recorded": len(items),
        "supported": sum(1 for item in items if item["state"] == "SUPPORTED_BY_THIS_REPLAY"),
        "withdrawn": sum(1 for item in items if item["state"] == "WITHDRAWN"),
        "unsupported": sum(1 for item in items if item["state"] == "UNSUPPORTED"),
        "by_item": {"feature_absence": sum(1 for item in items
                                           if item["gap_established"]),
                    "category_uniqueness": 0, "exclusive_dataset": 0,
                    "willingness_to_pay": 0},
    }


# --------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.gap_claims",
        description="PR-72: a gap claim that points at a replay (Delivery Plan §04).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    recording = sub.add_parser("record", parents=[common])
    recording.add_argument("--alternative", required=True)
    recording.add_argument("--replay", required=True)
    recording.add_argument("--claim-ref", required=True)
    recording.add_argument("--acknowledge", required=True,
                           help="comma-separated: category_uniqueness,exclusive_dataset,"
                                "willingness_to_pay — the items this claim leaves open")
    recording.add_argument("--asserted-on", default=None)
    recording.add_argument("--note", default="")

    showing = sub.add_parser("show", parents=[common])
    showing.add_argument("--claim", required=True)

    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--alternative", default=None)

    withdrawing = sub.add_parser("withdraw", parents=[common])
    withdrawing.add_argument("--claim", required=True)
    withdrawing.add_argument("--reason", required=True)

    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db or ":memory:")
    seed_demo(store)
    membership = store.q1(
        "SELECT organisation_id FROM memberships WHERE person_id=? AND "
        "status='active' ORDER BY role LIMIT 1", (args.person,))
    if not membership:
        print(f"REFUSED PERSON_UNRESOLVED: {args.person} holds no active membership.")
        return 2
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=membership["organisation_id"],
                                     mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    try:
        if args.command == "record":
            out = record_claim(store, actor, args.alternative, claim_ref=args.claim_ref,
                               replay=args.replay, acknowledges=args.acknowledge,
                               asserted_on=args.asserted_on, note=args.note)
        elif args.command == "withdraw":
            out = withdraw_claim(store, actor, args.claim, reason=args.reason)
        elif args.command == "show":
            out = get_claim(store, actor, args.claim)
        else:
            out = list_claims(store, actor, args.alternative)
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command == "list":
        for item in out["gap_claims"]:
            print(f"{item['id']:<16} {item['claim_ref']:<12} {item['state']:<24} "
                  f"{item['case_ref']}")
        return 0
    print(f"{out['id']}  {out['claim_ref']}  {out['state']}")
    print(f"  scope: {out['scope']} — case {out['case_ref']} (replay {out['replay_id']})")
    print(f"  asserts: {out['asserts']}  demonstrations: {', '.join(out['demonstrations'])}")
    for item in ITEMS:
        print(f"  {item:<22} {out['items'][item]['state']:<10} "
              f"{out['items'][item]['what_would_settle']}")
    if out["withdrawn_at"]:
        print(f"  withdrawn: {out['withdrawal_reason']}")
    print(f"  gap established: {out['gap_established']}   next: {out['next_action']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
