"""PR-67: the offer cannot outrun the record it stands on (Delivery Plan §03).

PR-65 put two boundaries in the interview register:

* **four named exclusions** — direct discharge, unknown or forbidden connection, no-discharge
  workaround, no auditable records — each a statement *about the record*, with what would change
  it;
* **the closed-arrangement fallback** — one side known, one side not, recorded with
  ``is_two_party_clearance`` as a constant ``0``, and an attestation that always refuses.

An offer is where those boundaries usually dissolve. The interview happened, the proposal was
written, and then the prospect was excluded — or the "connection" turned out to be an arrangement
one side of which nobody has reached. The offer goes out anyway, because it already exists.

So an offer here is **built from the register and re-checked against it on every read**:

* ``OFFER_ON_AN_EXCLUDED_RECORD`` — the person the offer names is out of the first cohort, for
  one of the four reasons. The refusal carries the reason, what it means and what would change
  it; the next actions are to find another buyer or withdraw the offer, never to proceed.
* ``CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE`` — the same refusal PR-65 makes on the
  arrangement, made again at the point where it matters commercially, naming the party nobody
  has reached. An offer *may* stand on a single-party position — but only if it says so:
  ``basis: CLOSED_ARRANGEMENT_SINGLE_PARTY``, with ``supports: ["an offer on a single-party
  position"]`` and the unknown party named on every read.
* **A late change blocks the offer rather than grandfathering it.** Because the gates are
  re-evaluated on read, an exclusion recorded after the offer was written turns it into
  ``BLOCKED_EXCLUDED_RECORD``; a closed arrangement recorded afterwards turns a two-party offer
  into ``BLOCKED_SINGLE_PARTY_POSITION``. The only ways out are to withdraw it
  (``WITHDRAWAL_NEEDS_A_BASIS``) or to amend its basis to single-party, with a reason, audited —
  and an amendment can only ever *narrow* what the offer claims, never widen it back
  (``BASIS_AMENDMENT_CANNOT_RESTORE_TWO_PARTY``).
* **An offer is built on a buyer with a motive.** ``OFFER_NEEDS_A_PURCHASE_MOTIVE`` refuses a
  buyer whose motive was never recorded — §03's whole point — while an advisor may appear as a
  supporting party and can never be the buyer.

Nothing here decides to sell. ``decides: False``, ``not_a_purchase_recommendation: True``,
``no_one_has_agreed_to_buy: True``, and the report ends at what the record supports.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import auth
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso

#: What an offer may stand on.  The second is narrower, and it must be declared.
BASES = ("TWO_PARTY_RECORD", "CLOSED_ARRANGEMENT_SINGLE_PARTY")

#: An offer may not be built on a person in these positions.
EXCLUSION_MEANS = {
    "DIRECT_DISCHARGE": ("discharges directly, with no connection, so the disposal case this "
                         "product serves does not exist at that site yet"),
    "UNKNOWN_OR_FORBIDDEN_CONNECTION": ("has an unknown or forbidden connection, so nothing can "
                                        "be assumed about where the water goes"),
    "NO_DISCHARGE_WORKAROUND": ("avoids the discharge altogether, so there is nothing to "
                                "measure"),
    "NO_AUDITABLE_RECORDS": ("cannot produce records that could be audited, so a sale could not "
                             "be evidenced afterwards"),
}

EXCLUSION_CHANGES = {
    "DIRECT_DISCHARGE": "OBTAIN_A_CONNECTION",
    "UNKNOWN_OR_FORBIDDEN_CONNECTION": "OBTAIN_THE_CONNECTION_DETAILS",
    "NO_DISCHARGE_WORKAROUND": "WAIT_FOR_THE_WORKAROUND_TO_CHANGE",
    "NO_AUDITABLE_RECORDS": "OBTAIN_AUDITABLE_RECORDS",
}

#: The role a person plays *in the offer*, not their job title.
OFFER_ROLES = ("BUYER", "RECEIVER", "ADVISOR")

RULE = ("An offer is built from the interview register and re-checked against it on every read. "
        "It cannot name a person excluded from the first cohort, and it cannot call a "
        "single-party position two-party clearance — if it stands on one, it says so, and the "
        "party nobody has reached is named on every read.")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _org(store: Store, actor: Actor):
    auth.check_action(store, actor, "offer_record")


def _offer_or_404(store: Store, actor: Actor, offer_id) -> dict:
    row = store.q1("SELECT * FROM sale_offers WHERE id=?", (_text(offer_id),))
    if row is None or row["organisation_id"] != actor.acting_org_id:
        raise concealed_not_found()
    return dict(row)


def _register_or_404(store: Store, actor: Actor, register_id) -> dict:
    row = store.q1("SELECT * FROM interview_registers WHERE id=?", (_text(register_id),))
    if row is None or row["organisation_id"] != actor.acting_org_id:
        raise concealed_not_found()
    return dict(row)


def _person(store: Store, register_id, ref):
    row = store.q1("SELECT * FROM interviewees WHERE register_id=? AND interviewee_ref=?",
                   (register_id, _text(ref)))
    return dict(row) if row else None


def _arrangement(store: Store, register_id, ref):
    row = store.q1("SELECT * FROM closed_arrangements WHERE register_id=? AND interviewee_ref=?",
                   (register_id, _text(ref)))
    return dict(row) if row else None


def _parties(store: Store, offer: dict) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM offer_parties WHERE offer_id=? ORDER BY CASE role_in_offer "
        "WHEN 'BUYER' THEN 0 WHEN 'RECEIVER' THEN 1 ELSE 2 END, interviewee_ref",
        (offer["id"],))]


# -------------------------------------------------------------------- offer --
def open_offer(store: Store, actor: Actor, *, register_id, offer_ref, label, scope, basis,
               basis_ref) -> dict:
    """An offer, with the register it is built from and the basis it claims."""
    _org(store, actor)
    register = _register_or_404(store, actor, register_id)
    ref = _text(offer_ref)
    if not ref:
        raise missing_basis("offer_ref")
    for field, value, hint in (("label", label, "what the offer is called"),
                               ("scope", scope, "what it offers"),
                               ("basis_ref", basis_ref, "where the offer is recorded")):
        if not _text(value):
            raise missing_basis(f"{field} ({hint})")
    wanted = _text(basis).upper()
    if wanted not in BASES:
        raise validation("basis is not recognised.", code="OFFER_BASIS_NOT_RECOGNISED",
                         allowed=list(BASES))
    if store.q1("SELECT id FROM sale_offers WHERE organisation_id=? AND offer_ref=?",
                (actor.acting_org_id, ref)) is not None:
        raise ApiError(409, "OFFER_ALREADY_RECORDED",
                       "That offer reference is already on file for this organisation.",
                       offer_ref=ref, next_actions=["AMEND_THE_EXISTING_OFFER"])
    offer_id = new_id("OFR")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO sale_offers(id,organisation_id,register_id,offer_ref,label,scope,basis,"
            "basis_ref,status,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,'OPEN',?,?)",
            (offer_id, actor.acting_org_id, register["id"], ref, _text(label), _text(scope),
             wanted, _text(basis_ref), actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id, action="OFFER_OPENED",
                           entity_type="sale_offer", entity_id=offer_id,
                           payload={"offer_ref": ref, "register_id": register["id"],
                                    "basis": wanted, "basis_ref": _text(basis_ref)})
    return offer_report(store, actor, offer_id)


def add_party(store: Store, actor: Actor, offer_id, *, interviewee_ref, role_in_offer,
              evidence_ref) -> dict:
    """Put a person on the offer — if the register still supports them."""
    _org(store, actor)
    offer = _offer_or_404(store, actor, offer_id)
    if offer["status"] == "WITHDRAWN":
        raise ApiError(409, "OFFER_ALREADY_WITHDRAWN",
                       "This offer has been withdrawn. A withdrawn offer is a record, not a "
                       "draft to add to.", offer_ref=offer["offer_ref"],
                       next_actions=["OPEN_A_NEW_OFFER"])
    person = _person(store, offer["register_id"], interviewee_ref)
    if person is None:
        raise concealed_not_found()
    role = _text(role_in_offer).upper()
    if role not in OFFER_ROLES:
        raise validation("role_in_offer is not recognised.", code="PARTY_ROLE_NOT_RECOGNISED",
                         allowed=list(OFFER_ROLES))
    if not _text(evidence_ref):
        raise ApiError(422, "PARTY_NEEDS_THE_RECORD_BEHIND_IT",
                       "A party on an offer names the record that put them there — the "
                       "interview, the request, the signatory.",
                       interviewee_ref=person["interviewee_ref"],
                       next_actions=["RECORD_WHAT_PUT_THEM_ON_THE_OFFER"])
    _refuse_if_excluded(person)
    _refuse_if_closed(store, offer, person)
    if role == "BUYER" and not person["motive_kind"]:
        raise ApiError(
            422, "OFFER_NEEDS_A_PURCHASE_MOTIVE",
            "An offer built on a buyer whose motive was never recorded is an offer built on a "
            "conversation. Record what it costs them first — a spend, a budget line, a request "
            "for a proposal, or an obligation.",
            interviewee_ref=person["interviewee_ref"],
            next_actions=["RECORD_THE_PURCHASE_MOTIVE", "PUT_THEM_ON_THE_OFFER_AS_AN_ADVISOR"])
    if store.q1("SELECT id FROM offer_parties WHERE offer_id=? AND interviewee_ref=?",
                (offer["id"], person["interviewee_ref"])) is not None:
        raise ApiError(409, "PARTY_ALREADY_ON_THE_OFFER",
                       "That person is already on this offer.",
                       interviewee_ref=person["interviewee_ref"],
                       next_actions=["AMEND_THEIR_ROLE"])
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO offer_parties(id,offer_id,interviewee_ref,role_in_offer,evidence_ref,"
            "recorded_by,recorded_at) VALUES(?,?,?,?,?,?,?)",
            (new_id("OPP"), offer["id"], person["interviewee_ref"], role, _text(evidence_ref),
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id, action="OFFER_PARTY_ADDED",
                           entity_type="offer_party",
                           entity_id=f"{offer['id']}:{person['interviewee_ref']}",
                           payload={"offer_ref": offer["offer_ref"],
                                    "interviewee_ref": person["interviewee_ref"],
                                    "role_in_offer": role,
                                    "evidence_ref": _text(evidence_ref)})
    return offer_report(store, actor, offer_id)


def _refuse_if_excluded(person: dict):
    reason = person["exclusion_reason"]
    if not reason:
        return
    raise ApiError(
        422, "OFFER_ON_AN_EXCLUDED_RECORD",
        "This person is out of the first cohort for one of §03's four reasons, so an offer "
        "cannot be built on their record. The exclusion is a statement about the record, not "
        "about the prospect — and an offer written over it would hide the gap.",
        interviewee_ref=person["interviewee_ref"],
        exclusion_reason=reason,
        exclusion_means=EXCLUSION_MEANS.get(reason, ""),
        what_would_change_it=EXCLUSION_CHANGES.get(reason, ""),
        next_actions=["FIND_ANOTHER_BUYER", "WITHDRAW_THE_OFFER",
                      EXCLUSION_CHANGES.get(reason, "REVIEW_THE_RECORD")])


def _refuse_if_closed(store: Store, offer: dict, person: dict):
    arrangement = _arrangement(store, offer["register_id"], person["interviewee_ref"])
    if arrangement is None or offer["basis"] == "CLOSED_ARRANGEMENT_SINGLE_PARTY":
        return
    raise ApiError(
        422, "CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE",
        "This offer declares two-party records, but this person's arrangement is closed: one "
        f"side's position is on the record and the other's is not. It supports a single-party "
        f"position and cannot be called clearance — {arrangement['unknown_party']} has not been "
        "reached.",
        interviewee_ref=person["interviewee_ref"],
        arrangement_ref=arrangement["arrangement_ref"],
        known_party=arrangement["known_party"],
        unknown_party=arrangement["unknown_party"],
        is_two_party_clearance=False,
        next_actions=["RECORD_THE_OFFER_AS_A_SINGLE_PARTY_POSITION",
                      "OBTAIN_THE_OTHER_PARTYS_RECORD"])


def withdraw_party(store: Store, actor: Actor, offer_id, interviewee_ref, *, basis_ref) -> dict:
    """Take someone off the offer, naming why."""
    _org(store, actor)
    offer = _offer_or_404(store, actor, offer_id)
    row = store.q1("SELECT * FROM offer_parties WHERE offer_id=? AND interviewee_ref=?",
                   (offer["id"], _text(interviewee_ref)))
    if row is None:
        raise concealed_not_found()
    if not _text(basis_ref):
        raise ApiError(422, "WITHDRAWAL_NEEDS_A_BASIS",
                       "Taking a party off an offer names what changed — the exclusion, the "
                       "closed arrangement, their own withdrawal.",
                       interviewee_ref=row["interviewee_ref"],
                       next_actions=["RECORD_WHAT_CHANGED"])
    with store.tx() as conn:
        conn.execute("DELETE FROM offer_parties WHERE id=?", (row["id"],))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id, action="OFFER_PARTY_WITHDRAWN",
                           entity_type="offer_party",
                           entity_id=f"{offer['id']}:{row['interviewee_ref']}",
                           payload={"offer_ref": offer["offer_ref"],
                                    "interviewee_ref": row["interviewee_ref"],
                                    "was_role": row["role_in_offer"],
                                    "basis_ref": _text(basis_ref)})
    return offer_report(store, actor, offer_id)


def amend_basis(store: Store, actor: Actor, offer_id, *, basis, basis_ref) -> dict:
    """Declare a narrower basis — the only direction an amendment may move."""
    _org(store, actor)
    offer = _offer_or_404(store, actor, offer_id)
    wanted = _text(basis).upper()
    if wanted not in BASES:
        raise validation("basis is not recognised.", code="OFFER_BASIS_NOT_RECOGNISED",
                         allowed=list(BASES))
    if not _text(basis_ref):
        raise ApiError(422, "BASIS_AMENDMENT_NEEDS_A_BASIS",
                       "Changing what an offer claims to stand on names the reason.",
                       offer_ref=offer["offer_ref"],
                       next_actions=["RECORD_WHY_THE_BASIS_CHANGED"])
    if wanted == "TWO_PARTY_RECORD" and offer["basis"] == "CLOSED_ARRANGEMENT_SINGLE_PARTY":
        raise ApiError(
            422, "BASIS_AMENDMENT_CANNOT_RESTORE_TWO_PARTY",
            "An offer on a single-party position cannot be amended back to two-party records "
            "by editing its own header. Only the missing party's record can do that.",
            offer_ref=offer["offer_ref"], current_basis=offer["basis"],
            next_actions=["OBTAIN_THE_OTHER_PARTYS_RECORD"])
    if wanted == offer["basis"]:
        raise ApiError(409, "BASIS_UNCHANGED",
                       "The offer already stands on that basis.",
                       offer_ref=offer["offer_ref"], basis=offer["basis"])
    with store.tx() as conn:
        conn.execute("UPDATE sale_offers SET basis=?, basis_ref=? WHERE id=?",
                     (wanted, _text(basis_ref), offer["id"]))
        conn.execute(
            "INSERT INTO offer_basis_changes(id,offer_id,from_basis,to_basis,basis_ref,"
            "changed_by,changed_at) VALUES(?,?,?,?,?,?,?)",
            (new_id("OBC"), offer["id"], offer["basis"], wanted, _text(basis_ref),
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id, action="OFFER_BASIS_AMENDED",
                           entity_type="sale_offer", entity_id=offer["id"],
                           payload={"offer_ref": offer["offer_ref"],
                                    "from_basis": offer["basis"], "to_basis": wanted,
                                    "basis_ref": _text(basis_ref)})
    return offer_report(store, actor, offer_id)


def withdraw_offer(store: Store, actor: Actor, offer_id, *, basis_ref) -> dict:
    """Withdraw the offer, keeping the row and the reason."""
    _org(store, actor)
    offer = _offer_or_404(store, actor, offer_id)
    if offer["status"] == "WITHDRAWN":
        raise ApiError(409, "OFFER_ALREADY_WITHDRAWN",
                       "That offer is already withdrawn.", offer_ref=offer["offer_ref"])
    if not _text(basis_ref):
        raise ApiError(422, "WITHDRAWAL_NEEDS_A_BASIS",
                       "Withdrawing an offer names what changed; a withdrawal with no reason is "
                       "indistinguishable from a deletion.",
                       offer_ref=offer["offer_ref"],
                       next_actions=["RECORD_WHY_THE_OFFER_WAS_WITHDRAWN"])
    with store.tx() as conn:
        conn.execute("UPDATE sale_offers SET status='WITHDRAWN', withdrawal_basis_ref=?, "
                     "withdrawn_at=? WHERE id=?",
                     (_text(basis_ref), now_iso(), offer["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id, action="OFFER_WITHDRAWN",
                           entity_type="sale_offer", entity_id=offer["id"],
                           payload={"offer_ref": offer["offer_ref"],
                                    "basis_ref": _text(basis_ref)})
    return offer_report(store, actor, offer_id)


# ------------------------------------------------------------------- report --
def offer_report(store: Store, actor: Actor, offer_id) -> dict:
    """The offer as the register stands *now* — not as it stood when it was written."""
    _org(store, actor)
    offer = _offer_or_404(store, actor, offer_id)
    register = store.q1("SELECT * FROM interview_registers WHERE id=?",
                        (offer["register_id"],))
    parties = []
    blocked_by_exclusion, single_party = [], []
    for row in _parties(store, offer):
        person = _person(store, offer["register_id"], row["interviewee_ref"]) or {}
        arrangement = _arrangement(store, offer["register_id"], row["interviewee_ref"])
        item = {
            "interviewee_ref": row["interviewee_ref"],
            "display_name": person.get("display_name", ""),
            "role_in_offer": row["role_in_offer"],
            "role_in_the_decision": person.get("role_in_decision", ""),
            "motive": person.get("motive_kind", ""),
            "evidence_ref": row["evidence_ref"],
            "exclusion_reason": person.get("exclusion_reason", ""),
            "exclusion_means": EXCLUSION_MEANS.get(person.get("exclusion_reason", ""), ""),
            "what_would_change_it": EXCLUSION_CHANGES.get(person.get("exclusion_reason", ""), ""),
            "on_a_single_party_position": arrangement is not None,
            "unknown_party": arrangement["unknown_party"] if arrangement else "",
            "arrangement_ref": arrangement["arrangement_ref"] if arrangement else "",
            "is_two_party_clearance": False if arrangement else None,
        }
        if item["exclusion_reason"]:
            blocked_by_exclusion.append(item["interviewee_ref"])
        if arrangement is not None:
            single_party.append({"interviewee_ref": item["interviewee_ref"],
                                 "arrangement_ref": arrangement["arrangement_ref"],
                                 "known_party": arrangement["known_party"],
                                 "unknown_party": arrangement["unknown_party"]})
        parties.append(item)

    declared = offer["basis"]
    # What the record actually supports, derived on every read.
    if single_party:
        supported = "CLOSED_ARRANGEMENT_SINGLE_PARTY"
    elif parties:
        supported = "TWO_PARTY_RECORD"
    else:
        supported = None
    buyers = [item for item in parties if item["role_in_offer"] == "BUYER"]

    if offer["status"] == "WITHDRAWN":
        state = "WITHDRAWN"
    elif blocked_by_exclusion:
        state = "BLOCKED_EXCLUDED_RECORD"
    elif single_party and declared == "TWO_PARTY_RECORD":
        state = "BLOCKED_SINGLE_PARTY_POSITION"
    elif not parties:
        state = "NO_PARTIES_YET"
    elif declared == "CLOSED_ARRANGEMENT_SINGLE_PARTY":
        state = "STANDS_ON_A_SINGLE_PARTY_POSITION"
    else:
        state = "STANDS_ON_TWO_PARTY_RECORDS"

    changes = [dict(r) for r in store.q(
        "SELECT from_basis, to_basis, basis_ref, changed_at FROM offer_basis_changes "
        "WHERE offer_id=? ORDER BY changed_at", (offer["id"],))]
    return {
        "id": offer["id"],
        "offer_ref": offer["offer_ref"],
        "label": offer["label"],
        "scope": offer["scope"],
        "register_id": offer["register_id"],
        "register_label": register["label"] if register else "",
        "basis_declared": declared,
        "basis_supported_by_the_record": supported,
        "basis_ref": offer["basis_ref"],
        "basis_changes": changes,
        "status": offer["status"],
        "withdrawal_basis_ref": offer["withdrawal_basis_ref"],
        "state": state,
        "parties": parties,
        "party_count": len(parties),
        "buyers": [item["interviewee_ref"] for item in buyers],
        "no_buyer_on_the_offer": not buyers,
        "on_an_excluded_record": blocked_by_exclusion,
        "on_a_single_party_position": bool(single_party),
        "single_party_positions": single_party,
        "is_two_party_clearance": not single_party and bool(parties),
        "supports": (["an offer on a single-party position"] if single_party
                     else ["an offer on two-party records"] if parties else []),
        "does_not_support": ([{"what": "two-party clearance",
                               "because": f"{item['unknown_party']} has not been reached"}
                              for item in single_party]),
        "decides": False,
        "not_a_purchase_recommendation": True,
        "no_one_has_agreed_to_buy": True,
        "rule": RULE,
    }


def list_offers(store: Store, actor: Actor) -> dict:
    _org(store, actor)
    rows = [dict(r) for r in store.q(
        "SELECT id FROM sale_offers WHERE organisation_id=? ORDER BY created_at, id",
        (actor.acting_org_id,))]
    return {"count": len(rows),
            "offers": [offer_report(store, actor, row["id"]) for row in rows],
            "rule": RULE}


def get_offer(store: Store, actor: Actor, offer_id) -> dict:
    return offer_report(store, actor, offer_id)


# --------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.offers",
        description="PR-67: the offer cannot outrun the record it stands on (§03).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    opening = sub.add_parser("open", parents=[common])
    opening.add_argument("--register", dest="register_id", required=True)
    opening.add_argument("--ref", dest="offer_ref", required=True)
    opening.add_argument("--label", required=True)
    opening.add_argument("--scope", required=True)
    opening.add_argument("--basis", default="TWO_PARTY_RECORD")
    opening.add_argument("--basis-ref", required=True)

    party = sub.add_parser("party", parents=[common])
    party.add_argument("--offer", dest="offer_id", required=True)
    party.add_argument("--ref", dest="interviewee_ref", required=True)
    party.add_argument("--role", dest="role_in_offer", default="BUYER")
    party.add_argument("--evidence", dest="evidence_ref", required=True)

    amending = sub.add_parser("amend-basis", parents=[common])
    amending.add_argument("--offer", dest="offer_id", required=True)
    amending.add_argument("--basis", required=True)
    amending.add_argument("--basis-ref", required=True)

    withdrawing = sub.add_parser("withdraw", parents=[common])
    withdrawing.add_argument("--offer", dest="offer_id", required=True)
    withdrawing.add_argument("--basis-ref", required=True)

    report = sub.add_parser("offer", parents=[common])
    report.add_argument("--offer", dest="offer_id", required=True)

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
        if args.command == "open":
            out = open_offer(store, actor, register_id=args.register_id,
                             offer_ref=args.offer_ref, label=args.label, scope=args.scope,
                             basis=args.basis, basis_ref=args.basis_ref)
        elif args.command == "party":
            out = add_party(store, actor, args.offer_id,
                            interviewee_ref=args.interviewee_ref,
                            role_in_offer=args.role_in_offer,
                            evidence_ref=args.evidence_ref)
        elif args.command == "amend-basis":
            out = amend_basis(store, actor, args.offer_id, basis=args.basis,
                              basis_ref=args.basis_ref)
        elif args.command == "withdraw":
            out = withdraw_offer(store, actor, args.offer_id, basis_ref=args.basis_ref)
        else:
            out = offer_report(store, actor, args.offer_id)
    except ApiError as exc:
        print(json.dumps(exc.body("CLI"), indent=2, sort_keys=True))
        return 2
    if args.command == "offer" and not args.json:
        print(f"{out['offer_ref']}  {out['state']}  basis={out['basis_declared']}  "
              f"parties={out['party_count']}")
        for item in out["parties"]:
            flag = item["exclusion_reason"] or (
                "single-party" if item["on_a_single_party_position"] else "ok")
            print(f"  {item['role_in_offer']:<8} {item['interviewee_ref']}  {flag}")
    else:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())
