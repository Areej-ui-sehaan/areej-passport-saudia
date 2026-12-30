"""PR-61: the four parties a notice needs, never collapsed (Delivery Plan §02).

Delivery Plan §02 carries one paragraph over from the Cheyenne case:

> The Cheyenne utility's public notice and the company's appeal illustrate why an
> **account holder**, **contractor**, **site operator** and **notice recipient** should be
> stored as different parties. The case supplies a useful dispute exercise.

The product already had three of the four — ``account_holder``, ``epc_contractor`` and
``mep_contractor``, and ``occupier`` — and a notice's addressee existed only as fields on
a notice (``recipient_org_id``/``recipient_person_id``). So the fourth party had nowhere
to stand: a project could not say **who notices are served on** before somebody opened a
notice, and the natural shortcut — serve it on the account holder, they are the customer —
had nothing to stop it. That shortcut is the case: the account holder, the contractor, the
site operator and the party served are four different legal persons, and a notice served
on the wrong one is a notice that did not happen.

This module makes the four parties explicit and refuses to derive one from another.

**Four parties, recorded separately.** ``account_holder``, the contractor roles,
``occupier`` (the site operator) and ``notice_recipient`` are separate rows in the party
map with their own organisation, person, legal name and source. ``notice_recipient`` is
new, and it is not in the required set: a project that serves no notices has no addressee
to designate — but a project that serves one must have designated it.

**An addressee is never copied from another role.** ``designate_notice_recipient(...,
same_as="account_holder")`` is refused ``NOTICE_RECIPIENT_INFERRED``: the addressee comes
from the document that makes them the addressee, not from an assumption that the customer
is the party on whom service is good. That is the exact inference the Cheyenne appeal
turned on.

**A designation carries the basis on which it is made.** Naming an addressee without
saying what makes them servable — the contract clause, the statutory provision, the
standing arrangement — is refused ``MISSING_SERVICE_BASIS``. The basis is stored beside
the party, so a reader can see *why* this organisation is the one notices go to, and a
later dispute can attack the basis rather than discover there wasn't one.

**Serving somebody else needs a basis of its own.** ``assert_serviceable`` answers three
ways, and the notice path uses it for ``formal_notice``:

* ``DESIGNATED`` — the addressee is the standing notice recipient: serve;
* ``DIFFERENT_PARTY`` — a recipient is designated and this is somebody else: refused
  ``NOTICE_RECIPIENT_DIFFERS`` unless the caller supplies the basis for serving this
  party, which is then recorded on the notice;
* ``UNDESIGNATED`` — nobody is designated: a formal notice is refused
  ``NOTICE_RECIPIENT_UNDESIGNATED`` with ``DESIGNATE_THE_NOTICE_RECIPIENT`` as the next
  action, rather than falling back to whoever is convenient.

**Collapsing is reported, not forbidden.** One organisation can genuinely be the account
holder and the site operator. What must not happen is one role being *inferred* from
another, so when the same identity appears in more than one of the four,
:func:`separation` says so — ``collapsed`` with the roles named and ``explicit: true``,
because each row was recorded in its own right. A report that hid the overlap would hide
the question a dispute asks first: were these the same party, or was that assumed?
"""
from __future__ import annotations

import argparse
import json
import sys

from . import projects
from .auth import Actor, check_action
from .db import Store
from .errors import ApiError, missing_basis
from .util import now_iso

#: §02's four parties, in the order the delivery plan names them.
CHEYENNE_PARTIES = ("account_holder", "contractor", "site_operator",
                    "notice_recipient")

#: Which party-map role (or roles) each of the four is recorded under.  The contractor is
#: two roles in this product because an EPC and an MEP contractor are different parties;
#: either being recorded is enough for the contractor party to be resolved.
ROLE_MAP = {
    "account_holder": ("account_holder",),
    "contractor": ("epc_contractor", "mep_contractor"),
    "site_operator": ("occupier",),
    "notice_recipient": ("notice_recipient",),
}

#: The role a notice recipient is stored under.  One name, one row.
NOTICE_RECIPIENT_ROLE = "notice_recipient"

#: What "can a notice be served on this party" can answer.
SERVICE_STATES = ("DESIGNATED", "DIFFERENT_PARTY", "UNDESIGNATED")

RULE = ("An account holder, a contractor, a site operator and a notice recipient are "
        "four parties. None is inferred from another: the addressee is recorded from the "
        "document that makes them the addressee, with the basis on which notices may be "
        "served on them.")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _project(store: Store, actor: Actor, project_id) -> dict:
    return projects.get_project(store, actor, _text(project_id))


def _row(store: Store, project_id, role) -> dict | None:
    row = store.q1("SELECT * FROM project_parties WHERE project_id=? AND party_role=?",
                   (project_id, role))
    return dict(row) if row else None


def _recorded(row: dict | None) -> bool:
    if not row:
        return False
    return bool(row.get("organisation_id") or row.get("person_id")
                or row.get("legal_name_snapshot"))


def _party(store: Store, project_id, name: str) -> dict:
    """The party as recorded under whichever role of the four resolves it."""
    rows = [_row(store, project_id, role) for role in ROLE_MAP[name]]
    chosen = next((row for row in rows if _recorded(row)), None)
    out = {
        "party": name,
        "roles": list(ROLE_MAP[name]),
        "recorded": chosen is not None,
        "party_role": chosen["party_role"] if chosen else None,
        "organisation_id": (chosen or {}).get("organisation_id"),
        "person_id": (chosen or {}).get("person_id"),
        "legal_name": (chosen or {}).get("legal_name_snapshot") or "",
        "source_ref": (chosen or {}).get("source_ref") or "",
    }
    if name == "notice_recipient":
        out["service_basis_ref"] = out["source_ref"]
    return out


def _identity(party: dict) -> str:
    return (f"org:{party['organisation_id']}" if party["organisation_id"]
            else f"person:{party['person_id']}" if party["person_id"]
            else f"name:{party['legal_name'].lower()}" if party["legal_name"] else "")


# ------------------------------------------------------------------ report --
def separation(store: Store, actor: Actor, project_id) -> dict:
    """The four parties, what is recorded, and where one identity holds two of them."""
    project = _project(store, actor, project_id)
    parties = {name: _party(store, project["id"], name) for name in CHEYENNE_PARTIES}
    by_identity: dict[str, list] = {}
    for name, party in parties.items():
        ident = _identity(party)
        if ident:
            by_identity.setdefault(ident, []).append(name)
    collapsed = [
        {"identity": ident,
         "parties": names,
         "organisation_id": parties[names[0]]["organisation_id"],
         "person_id": parties[names[0]]["person_id"],
         "explicit": True,
         "means": ("One identity holds these parties. That is allowed, and each was "
                   "recorded in its own right; what is not allowed is one role being "
                   "inferred from another.")}
        for ident, names in sorted(by_identity.items()) if len(names) > 1]
    undesignated = [name for name, party in parties.items() if not party["recorded"]]
    distinct = len({_identity(p) for p in parties.values() if _identity(p)})
    return {
        "project_id": project["id"],
        "parties": parties,
        "recorded": [name for name, party in parties.items() if party["recorded"]],
        "undesignated": undesignated,
        "distinct_parties": distinct,
        "collapsed": collapsed,
        "notice_recipient_designated": parties["notice_recipient"]["recorded"],
        "next_action": (None if parties["notice_recipient"]["recorded"]
                        else "DESIGNATE_THE_NOTICE_RECIPIENT"),
        "decides": False,
        "rule": RULE,
    }


# ------------------------------------------------------------------ designation --
def validate_designation(spec: dict) -> dict:
    """The rules a ``notice_recipient`` row must satisfy, wherever it is written."""
    spec = dict(spec or {})
    if _text(spec.get("same_as")):
        raise ApiError(
            422, "NOTICE_RECIPIENT_INFERRED",
            "The notice recipient is not copied from another role. An account holder, a "
            "contractor and a site operator are not thereby the party on whom notices "
            "may be served; record the addressee from the document that makes them the "
            "addressee.",
            same_as=_text(spec.get("same_as")),
            next_actions=["RECORD_THE_ADDRESSEE_FROM_THE_DOCUMENT"])
    if not (_text(spec.get("organisation_id")) or _text(spec.get("person_id"))
            or _text(spec.get("legal_name_snapshot"))):
        raise missing_basis("organisation_id, person_id or legal_name_snapshot (who the "
                            "notices are served on)")
    basis = _text(spec.get("service_basis_ref")) or _text(spec.get("source_ref"))
    if not basis:
        raise ApiError(
            422, "MISSING_SERVICE_BASIS",
            "A notice recipient is named with the basis on which notices may be served "
            "on them — the contract clause, the statutory provision or the standing "
            "arrangement. Without it the designation is a guess about who is answerable.",
            next_actions=["RECORD_THE_SERVICE_BASIS"])
    return {"service_basis_ref": basis}


def designate(store: Store, actor: Actor, project_id, *, organisation_id=None,
              person_id=None, legal_name_snapshot="", service_basis_ref="",
              source_ref="", same_as=None) -> dict:
    """Name the party notices are served on, with the basis for serving them."""
    project = _project(store, actor, project_id)
    basis = validate_designation({
        "organisation_id": organisation_id, "person_id": person_id,
        "legal_name_snapshot": legal_name_snapshot,
        "service_basis_ref": service_basis_ref, "source_ref": source_ref,
        "same_as": same_as})
    # A designation is a write on the party map: the same action the generic party
    # path requires, so holding the read on the parties does not confer the designation.
    check_action(store, actor, "party_update", project_id=project["id"])
    existing = _row(store, project["id"], NOTICE_RECIPIENT_ROLE)
    if existing is None:
        # A project created before this role existed has no row to update.
        projects.create_party_row(store, project["id"], NOTICE_RECIPIENT_ROLE)
        existing = _row(store, project["id"], NOTICE_RECIPIENT_ROLE)
    with store.tx() as conn:
        conn.execute(
            "UPDATE project_parties SET organisation_id=?, person_id=?, "
            "legal_name_snapshot=?, delegation_ref='', source_ref=?, updated_at=? "
            "WHERE project_id=? AND party_role=?",
            (_text(organisation_id) or None, _text(person_id) or None,
             _text(legal_name_snapshot), basis["service_basis_ref"], now_iso(),
             project["id"], NOTICE_RECIPIENT_ROLE))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project["id"],
                           actor_person_id=actor.person_id,
                           action="NOTICE_RECIPIENT_DESIGNATED",
                           entity_type="project", entity_id=project["id"],
                           payload={"organisation_id": _text(organisation_id) or None,
                                    "person_id": _text(person_id) or None,
                                    "service_basis_ref": basis["service_basis_ref"]})
    return separation(store, actor, project["id"])


# ------------------------------------------------------------------ service --
def service_check(store: Store, actor: Actor, project_id, *,
                  recipient_org_id=None, recipient_person_id=None) -> dict:
    """Can a notice be served on this party? Three answers, and the reasons."""
    project = _project(store, actor, project_id)
    designated = _party(store, project["id"], "notice_recipient")
    given = {"organisation_id": _text(recipient_org_id) or None,
             "person_id": _text(recipient_person_id) or None}
    if not designated["recorded"]:
        return {"project_id": project["id"], "state": "UNDESIGNATED",
                "given": given, "designated": designated,
                "means": ("No notice recipient is recorded for this project, so there "
                          "is no party the record says notices may be served on."),
                "next_action": "DESIGNATE_THE_NOTICE_RECIPIENT"}
    matches = (
        (given["organisation_id"] and given["organisation_id"] ==
         designated["organisation_id"])
        or (given["person_id"] and given["person_id"] == designated["person_id"]))
    return {
        "project_id": project["id"],
        "state": "DESIGNATED" if matches else "DIFFERENT_PARTY",
        "given": given, "designated": designated,
        "means": ("The addressee is the party this project names as its notice "
                  "recipient." if matches else
                  "A different party is the recorded notice recipient; serving this one "
                  "needs a basis of its own."),
        "next_action": None if matches else "SERVE_THE_DESIGNATED_RECIPIENT",
    }


def assert_serviceable(store: Store, actor: Actor, project_id, *,
                       recipient_org_id=None, recipient_person_id=None,
                       service_basis_ref="", formal=True) -> dict:
    """The commit-point check a formal notice runs before it is queued."""
    check = service_check(store, actor, project_id,
                          recipient_org_id=recipient_org_id,
                          recipient_person_id=recipient_person_id)
    basis = _text(service_basis_ref)
    if check["state"] == "DESIGNATED" or not formal:
        return {**check, "service_basis_ref": basis or
                check["designated"].get("service_basis_ref")}
    if check["state"] == "UNDESIGNATED":
        raise ApiError(
            422, "NOTICE_RECIPIENT_UNDESIGNATED",
            "A formal notice needs a party the record says notices may be served on, "
            "and this project has not named one. Serving the account holder because "
            "they are the customer is the assumption this check exists to stop.",
            next_actions=["DESIGNATE_THE_NOTICE_RECIPIENT"])
    if basis:
        return {**check, "service_basis_ref": basis,
                "means": ("A different party is the recorded notice recipient; serving "
                          "this one is allowed on the basis supplied, which the notice "
                          "records.")}
    raise ApiError(
        422, "NOTICE_RECIPIENT_DIFFERS",
        "This party is not the notice recipient this project records. Serving them is "
        "possible, but only on a stated basis — an account holder, a contractor and a "
        "site operator are not interchangeable with the addressee.",
        designated={"organisation_id": check["designated"]["organisation_id"],
                    "person_id": check["designated"]["person_id"],
                    "legal_name": check["designated"]["legal_name"],
                    "service_basis_ref": check["designated"]["service_basis_ref"]},
        given=check["given"],
        next_actions=["SERVE_THE_DESIGNATED_RECIPIENT", "RECORD_THE_SERVICE_BASIS"])


# --------------------------------------------------------------------- CLI --
def _default_project(store: Store) -> str:
    row = store.q1("SELECT id FROM projects ORDER BY created_at, id LIMIT 1")
    if row is None:
        raise ApiError(404, "NOT_FOUND", "No project exists in this database.")
    return row["id"]


def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.parties",
        description="PR-61: the four parties a notice needs (§02, Cheyenne).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    showing = sub.add_parser("separation", parents=[common])
    showing.add_argument("--project", default=None)

    designating = sub.add_parser("designate", parents=[common])
    designating.add_argument("--project", default=None)
    designating.add_argument("--org", default=None)
    designating.add_argument("--person-id", dest="person_ref", default=None)
    designating.add_argument("--legal-name", default="")
    designating.add_argument("--service-basis", required=True)
    designating.add_argument("--same-as", default=None)

    checking = sub.add_parser("check", parents=[common])
    checking.add_argument("--project", default=None)
    checking.add_argument("--org", default=None)
    checking.add_argument("--person-id", dest="person_ref", default=None)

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
        if args.command == "designate":
            out = designate(store, actor,
                            args.project or _default_project(store),
                            organisation_id=args.org, person_id=args.person_ref,
                            legal_name_snapshot=args.legal_name,
                            service_basis_ref=args.service_basis,
                            same_as=args.same_as)
        elif args.command == "check":
            out = service_check(store, actor,
                                args.project or _default_project(store),
                                recipient_org_id=args.org,
                                recipient_person_id=args.person_ref)
        else:
            out = separation(store, actor, args.project or _default_project(store))
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command == "check":
        print(f"{out['state']}  {out['means']}")
        return 0
    print(f"{out['project_id']}  distinct_parties={out['distinct_parties']}  "
          f"notice_recipient={'designated' if out['notice_recipient_designated'] else 'undesignated'}")
    for name, party in out["parties"].items():
        state = "recorded" if party["recorded"] else "undesignated"
        print(f"  {name}: {state}"
              + (f" ({party['legal_name'] or party['organisation_id'] or party['person_id']})"
                 if party["recorded"] else ""))
    for item in out["collapsed"]:
        print(f"  collapsed: {' + '.join(item['parties'])} share one identity")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
