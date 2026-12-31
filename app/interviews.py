"""PR-65: who gets the first call, and who not yet (Delivery Plan §03).

§03 does not ask for a pipeline. It asks for a short, honest list of people to telephone, and
it is more interested in the people left off it:

> Five interviews, each with evidence that the person has a real purchase motive — a cost they
> already pay, a budget line they control, a proposal they have asked for, or an obligation
> that forces the issue. Leave out of the first cohort: direct dischargers, unknown or
> forbidden connections, workarounds that remove the discharge, and prospects who cannot
> produce auditable records. Where an arrangement is closed and only one side can be reached,
> record the fallback — but never present it as two-party clearance.

So the register has three answers, not one:

* **FIRST CALL** — the person is in the buying decision, the interview happened, and something
  *costs them*: an existing spend, a budget line, a request for a proposal, a named
  obligation. That artefact is recorded beside the motive
  (``MOTIVE_NEEDS_EVIDENCE`` if it is missing). *Interest is not a motive*
  (``INTEREST_IS_NOT_A_MOTIVE``): a polite "this is interesting" is a compliment, and a
  compliment does not get a first call.
* **NOT YET** — with the reason stated: the interview has not happened, the motive is not
  recorded, or the person advises rather than buys. *Not yet* is a position in an order of
  work, never a judgement about whether they need anything.
* **EXCLUDED** — one of §03's four named reasons, each with what it means and what would
  change it. Exclusion is a statement about the record, not about the prospect: the product
  never says a site does not need the service, only that this record cannot establish the case.

And the boundary the plan is emphatic about: **a closed arrangement is never two-party
clearance.** When only one side of a connection can be reached, the fallback records which
party is known and which is not, says ``is_two_party_clearance: False`` in the table itself,
and refuses any attempt to attest the missing half
(``CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE``). A single-party position is a real thing
to have; calling it clearance is how a gap gets spent.

The register may cite the survey claim that prompted it. The claim contributes no number —
``cited_claim`` carries the claim's own ``is_a_count: False`` — it contributes a reason to
make five calls, which is exactly what §03 says it supports.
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

#: A role that sits inside the buying decision.
BUYING_ROLES = ("BUDGET_HOLDER", "TECHNICAL_SPONSOR", "OPERATIONS_OWNER", "PROCUREMENT")

#: A role that can open a door but cannot buy through it.
ADVISORY_ROLES = ("ADVISOR", "UNKNOWN")

ROLES = BUYING_ROLES + ADVISORY_ROLES

METHODS = ("CALL", "VISIT", "VIDEO", "WRITTEN")

#: A motive is something that already costs the person money, time or risk.
MOTIVES = {
    "EXISTING_SPEND": {
        "why_first": "already pays for this disposal today",
        "evidence": "the bill, invoice or receipt they already pay",
    },
    "BUDGET_LINE": {
        "why_first": "holds a budget line for it",
        "evidence": "the budget line, and who controls it",
    },
    "REQUESTED_PROPOSAL": {
        "why_first": "has asked for a proposal",
        "evidence": "the request itself, with its date",
    },
    "NAMED_OBLIGATION": {
        "why_first": "names the obligation that forces the issue",
        "evidence": "the order, consent or deadline they cite",
    },
}

#: Things that are said in interviews and are not motives.
INTEREST_WORDS = ("INTEREST", "INTERESTED", "CURIOUS", "MAYBE", "FOLLOW_UP", "WARM",
                  "POSITIVE")

#: §03's first-cohort exclusions, each with what it means and what would change it.
EXCLUSIONS = {
    "DIRECT_DISCHARGE": {
        "means": ("discharges directly, with no connection, so the disposal case this product "
                  "serves does not exist at that site yet"),
        "what_would_change_it": "OBTAIN_A_CONNECTION",
        "next_action": "RECORD_THE_CONNECTION_WHEN_IT_EXISTS",
    },
    "UNKNOWN_OR_FORBIDDEN_CONNECTION": {
        "means": ("has an unknown or forbidden connection, so nothing can be assumed about "
                  "where the water goes"),
        "what_would_change_it": "OBTAIN_THE_CONNECTION_DETAILS",
        "next_action": "OBTAIN_THE_OPERATIVE_CONNECTION_RECORD",
    },
    "NO_DISCHARGE_WORKAROUND": {
        "means": ("avoids the discharge altogether — tanker, septic, evaporation — so there is "
                  "nothing to measure"),
        "what_would_change_it": "WAIT_FOR_THE_WORKAROUND_TO_CHANGE",
        "next_action": "REVISIT_IF_THE_WORKAROUND_ENDS",
    },
    "NO_AUDITABLE_RECORDS": {
        "means": ("cannot produce records that could be audited, so a sale could not be "
                  "evidenced afterwards"),
        "what_would_change_it": "OBTAIN_AUDITABLE_RECORDS",
        "next_action": "ASK_WHAT_RECORDS_THEY_KEEP",
    },
}

RULE = ("A first call follows evidence of a real purchase motive — something that already "
        "costs the person money, time or risk. Interest is not a motive, an exclusion is not "
        "a verdict about the prospect, and a closed arrangement is a single-party position "
        "that is never two-party clearance.")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _org(store: Store, actor: Actor):
    auth.check_action(store, actor, "interview_record")


def _register_or_404(store: Store, actor: Actor, register_id) -> dict:
    row = store.q1("SELECT * FROM interview_registers WHERE id=?", (_text(register_id),))
    if row is None or row["organisation_id"] != actor.acting_org_id:
        raise concealed_not_found()
    return dict(row)


def _person_or_404(store: Store, actor: Actor, register_id, ref) -> dict:
    row = store.q1("SELECT * FROM interviewees WHERE register_id=? AND interviewee_ref=?",
                   (_text(register_id), _text(ref)))
    if row is None:
        raise concealed_not_found()
    return dict(row)


# ------------------------------------------------------------------ register --
def open_register(store: Store, actor: Actor, *, label, purpose, as_of, target=5,
                  claim_id="") -> dict:
    """Open the interview register: five calls, for a stated purpose, as of a date."""
    _org(store, actor)
    if not _text(label):
        raise missing_basis("label")
    if not _text(purpose):
        raise ApiError(422, "REGISTER_NEEDS_A_PURPOSE",
                       "A register says what the calls are for — deciding who to telephone is "
                       "a decision, and a list without a purpose is a contact book.",
                       next_actions=["STATE_WHAT_THE_CALLS_ARE_FOR"])
    as_of_date = parse_date(as_of, "as_of")
    try:
        wanted = int(target)
    except (TypeError, ValueError):
        raise validation("target must be a whole number of interviews.",
                         code="TARGET_NOT_A_NUMBER")
    if wanted < 1:
        raise validation("A register targets at least one interview.",
                         code="TARGET_NOT_POSITIVE")
    cited = ""
    if _text(claim_id):
        claim = store.q1("SELECT id, organisation_id FROM demand_claims WHERE id=?",
                         (_text(claim_id),))
        if claim is None or claim["organisation_id"] != actor.acting_org_id:
            raise concealed_not_found()
        cited = claim["id"]
    register_id = new_id("IVR")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO interview_registers(id,organisation_id,label,purpose,as_of,target,"
            "claim_id,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (register_id, actor.acting_org_id, _text(label), _text(purpose), str(as_of_date),
             wanted, cited, actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="INTERVIEW_REGISTER_OPENED", entity_type="interview_register",
                           entity_id=register_id,
                           payload={"label": _text(label), "purpose": _text(purpose),
                                    "target": wanted, "claim_id": cited})
    return get_register(store, actor, register_id)


def _public_person(row: dict) -> dict:
    out = {key: row[key] for key in (
        "id", "interviewee_ref", "display_name", "organisation_label", "role_in_decision",
        "interview_date", "interview_method", "asked_text", "answer_text", "motive_kind",
        "motive_evidence_ref", "motive_evidence_on", "motive_note", "source_ref",
        "exclusion_reason", "exclusion_note", "exclusion_basis_ref", "recorded_at")}
    out["position"] = position(row)
    if row["motive_kind"]:
        out["why_first"] = MOTIVES[row["motive_kind"]]["why_first"]
    if row["exclusion_reason"]:
        entry = EXCLUSIONS[row["exclusion_reason"]]
        out["exclusion_means"] = entry["means"]
        out["what_would_change_it"] = entry["what_would_change_it"]
    if row["exclusion_reason"]:
        out["understood_as"] = "a statement about this record, not about the prospect"
    return out


def position(row: dict) -> str:
    """FIRST_CALL, NOT_YET or EXCLUDED — derived, never typed in."""
    if row["exclusion_reason"]:
        return "EXCLUDED"
    if (row["interview_date"] and row["motive_kind"] and row["motive_evidence_ref"]
            and row["role_in_decision"] in BUYING_ROLES):
        return "FIRST_CALL"
    return "NOT_YET"


def not_yet_reason(row: dict) -> str:
    if not row["interview_date"]:
        return "INTERVIEW_NOT_YET_HELD"
    if row["role_in_decision"] in ADVISORY_ROLES:
        return "ROLE_IS_NOT_A_BUYING_ROLE"
    if not row["motive_kind"]:
        return "NO_PURCHASE_MOTIVE_RECORDED"
    if not row["motive_evidence_ref"]:
        return "MOTIVE_EVIDENCE_IS_NOT_RECORDED"
    return ""


def _closed_arrangements(store: Store, register_id) -> dict:
    rows = store.q("SELECT * FROM closed_arrangements WHERE register_id=? "
                   "ORDER BY interviewee_ref", (register_id,))
    return {row["interviewee_ref"]: dict(row) for row in rows}


def _public_arrangement(row: dict) -> dict:
    return {
        "id": row["id"],
        "interviewee_ref": row["interviewee_ref"],
        "arrangement_ref": row["arrangement_ref"],
        "known_party": row["known_party"],
        "unknown_party": row["unknown_party"],
        "basis_ref": row["basis_ref"],
        "is_two_party_clearance": False,
        "supports": ["a single-party position"],
        "does_not_support": ["two-party clearance",
                             f"clearance of {row['unknown_party']}",
                             "a complete record"],
        "means": ("One side of this arrangement is on the record; the other is not, and this "
                  "record says so rather than implying it."),
    }


def get_register(store: Store, actor: Actor, register_id) -> dict:
    _org(store, actor)
    row = _register_or_404(store, actor, register_id)
    people = [dict(r) for r in store.q(
        "SELECT * FROM interviewees WHERE register_id=? ORDER BY interviewee_ref",
        (row["id"],))]
    arrangements = _closed_arrangements(store, row["id"])
    cited = None
    if row["claim_id"]:
        from . import demand
        try:
            claim = demand.get_claim(store, actor, row["claim_id"])
        except ApiError:  # pragma: no cover - concealed claim on our own register
            claim = None
        if claim is not None:
            cited = {"id": claim["id"], "publisher": claim["publisher"],
                     "figure": claim["figure"], "is_a_count": False,
                     "supports": claim["supports"]}
    return {
        "id": row["id"],
        "label": row["label"],
        "purpose": row["purpose"],
        "as_of": row["as_of"],
        "target": row["target"],
        "is_a_quota": False,
        "cited_claim": cited,
        "interviewees": [_public_person(person) for person in people],
        "closed_arrangements": [_public_arrangement(arrangements[ref])
                                for ref in sorted(arrangements)],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "rule": RULE,
    }


def list_registers(store: Store, actor: Actor) -> dict:
    _org(store, actor)
    rows = [dict(r) for r in store.q(
        "SELECT * FROM interview_registers WHERE organisation_id=? ORDER BY as_of, id",
        (actor.acting_org_id,))]
    return {"count": len(rows), "registers": [get_register(store, actor, row["id"])
                                              for row in rows], "rule": RULE}


# -------------------------------------------------------------------- people --
def record_interviewee(store: Store, actor: Actor, register_id, *, interviewee_ref,
                       display_name, organisation_label, role_in_decision, source_ref,
                       interview_date=None, interview_method="", asked="", answer="") -> dict:
    """One person on the register — before or after the call, but always with a source."""
    _org(store, actor)
    register = _register_or_404(store, actor, register_id)
    ref = _text(interviewee_ref)
    if not ref:
        raise missing_basis("interviewee_ref")
    if not _text(display_name):
        raise missing_basis("display_name (a fictional name)")
    role = _text(role_in_decision).upper()
    if role not in ROLES:
        raise validation("role_in_decision is not recognised.", code="ROLE_NOT_RECOGNISED",
                         allowed=list(ROLES))
    method = _text(interview_method).upper()
    if method and method not in METHODS:
        raise validation("interview_method is not recognised.", code="METHOD_NOT_RECOGNISED",
                         allowed=list(METHODS))
    if not _text(source_ref):
        raise ApiError(422, "PERSON_NEEDS_A_SOURCE",
                       "A person is on the register because something put them there — the "
                       "interview, a referral, a public roster. Record which.",
                       interviewee_ref=ref, next_actions=["RECORD_WHERE_THE_PERSON_CAME_FROM"])
    held = ""
    if _text(interview_date):
        held = str(parse_date(interview_date, "interview_date"))
        if not method:
            raise ApiError(422, "INTERVIEW_NEEDS_ITS_METHOD",
                           "A held interview records how it was held — call, visit, video or "
                           "in writing — because a written answer and a spoken one are "
                           "different weights of evidence.",
                           interviewee_ref=ref, next_actions=["RECORD_THE_INTERVIEW_METHOD"])
        if not _text(asked) or not _text(answer):
            raise ApiError(
                422, "INTERVIEW_NEEDS_ITS_QUESTION",
                "A held interview records what was asked and what was answered; otherwise "
                "what is stored is a memory of a conversation, not a record of one.",
                interviewee_ref=ref, next_actions=["RECORD_THE_QUESTION_AND_THE_ANSWER"])
    elif not _text(asked):
        raise ApiError(422, "INTERVIEW_NEEDS_ITS_QUESTION",
                       "Even a planned interview records the question to be asked, so the "
                       "call has a subject rather than an aim.",
                       interviewee_ref=ref, next_actions=["RECORD_THE_QUESTION"])
    if store.q1("SELECT id FROM interviewees WHERE register_id=? AND interviewee_ref=?",
                (register["id"], ref)) is not None:
        raise ApiError(409, "INTERVIEWEE_ALREADY_RECORDED",
                       "That reference is already on this register. Amend the person's record "
                       "rather than adding a second row for them.",
                       interviewee_ref=ref, next_actions=["AMEND_THE_EXISTING_PERSON"])
    person_id = new_id("IVP")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO interviewees(id,register_id,interviewee_ref,display_name,"
            "organisation_label,role_in_decision,interview_date,interview_method,asked_text,"
            "answer_text,source_ref,recorded_by,recorded_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (person_id, register["id"], ref, _text(display_name), _text(organisation_label),
             role, held, method, _text(asked), _text(answer), _text(source_ref),
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="INTERVIEWEE_RECORDED", entity_type="interviewee",
                           entity_id=person_id,
                           payload={"register_id": register["id"], "ref": ref,
                                    "role": role, "interview_date": held})
    return _public_person(_person_or_404(store, actor, register["id"], ref))


def record_motive(store: Store, actor: Actor, register_id, ref, *, motive_kind,
                  evidence_ref, evidence_on, note="") -> dict:
    """The one thing that earns a first call: a cost, evidenced."""
    _org(store, actor)
    register = _register_or_404(store, actor, register_id)
    person = _person_or_404(store, actor, register["id"], ref)
    kind = _text(motive_kind).upper().replace(" ", "_").replace("-", "_")
    if kind in INTEREST_WORDS:
        raise ApiError(
            422, "INTEREST_IS_NOT_A_MOTIVE",
            "Interest is not a motive. A first call follows something that already costs the "
            "person money, time or risk — a spend they pay, a budget line they hold, a "
            "proposal they asked for, or an obligation they name. Ask what it costs them.",
            interviewee_ref=person["interviewee_ref"], given=motive_kind,
            allowed=list(MOTIVES),
            next_actions=["ASK_WHAT_IT_COSTS_THEM"])
    if kind not in MOTIVES:
        raise validation("motive_kind is not a purchase motive this register records.",
                         code="MOTIVE_NOT_RECOGNISED", allowed=list(MOTIVES))
    if not _text(evidence_ref):
        raise ApiError(
            422, "MOTIVE_NEEDS_EVIDENCE",
            f"A {kind.replace('_', ' ').lower()} motive is recorded with the artefact that "
            f"shows it — {MOTIVES[kind]['evidence']} — because a motive with nothing behind "
            "it is the same as interest.",
            interviewee_ref=person["interviewee_ref"], motive_kind=kind,
            next_actions=["RECORD_THE_ARTEFACT"])
    on_date = parse_date(evidence_on, "evidence_on")
    with store.tx() as conn:
        conn.execute(
            "UPDATE interviewees SET motive_kind=?, motive_evidence_ref=?, motive_evidence_on=?,"
            " motive_note=? WHERE id=?",
            (kind, _text(evidence_ref), str(on_date), _text(note), person["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="PURCHASE_MOTIVE_RECORDED", entity_type="interviewee",
                           entity_id=person["id"],
                           payload={"register_id": register["id"],
                                    "ref": person["interviewee_ref"], "motive_kind": kind,
                                    "evidence_ref": _text(evidence_ref)})
    return _public_person(_person_or_404(store, actor, register["id"],
                                         person["interviewee_ref"]))


def exclude(store: Store, actor: Actor, register_id, ref, *, reason, note, basis_ref) -> dict:
    """Leave someone out of the first cohort, by one of §03's four named reasons."""
    _org(store, actor)
    register = _register_or_404(store, actor, register_id)
    person = _person_or_404(store, actor, register["id"], ref)
    wanted = _text(reason).upper().replace(" ", "_").replace("-", "_")
    if wanted not in EXCLUSIONS:
        raise validation("That is not one of the first-cohort exclusions.",
                         code="EXCLUSION_REASON_NOT_RECOGNISED",
                         allowed=list(EXCLUSIONS),
                         first_cohort_exclusions=[EXCLUSIONS[key]["means"]
                                                  for key in EXCLUSIONS])
    if not _text(basis_ref):
        raise ApiError(
            422, "EXCLUSION_NEEDS_A_BASIS",
            "An exclusion is a statement about a record, so it says which record: the "
            "connection document, the consent, the workaround, or the missing log.",
            interviewee_ref=person["interviewee_ref"], exclusion=wanted,
            next_actions=["RECORD_WHAT_SHOWS_THE_EXCLUSION"])
    if person["exclusion_reason"]:
        raise ApiError(409, "ALREADY_EXCLUDED",
                       "That person is already out of the first cohort, by a stated reason. "
                       "Withdrawing an exclusion is a separate act.",
                       interviewee_ref=person["interviewee_ref"],
                       exclusion_reason=person["exclusion_reason"],
                       next_actions=["WITHDRAW_THE_EXCLUSION"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE interviewees SET exclusion_reason=?, exclusion_note=?, "
            "exclusion_basis_ref=?, excluded_by=?, excluded_at=? WHERE id=?",
            (wanted, _text(note), _text(basis_ref), actor.person_id, now_iso(),
             person["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="INTERVIEWEE_EXCLUDED", entity_type="interviewee",
                           entity_id=person["id"],
                           payload={"register_id": register["id"],
                                    "ref": person["interviewee_ref"], "exclusion": wanted,
                                    "basis_ref": _text(basis_ref)})
    return _public_person(_person_or_404(store, actor, register["id"],
                                         person["interviewee_ref"]))


def withdraw_exclusion(store: Store, actor: Actor, register_id, ref, *, basis_ref) -> dict:
    """Bring someone back into the cohort, naming what changed."""
    _org(store, actor)
    register = _register_or_404(store, actor, register_id)
    person = _person_or_404(store, actor, register["id"], ref)
    if not person["exclusion_reason"]:
        raise ApiError(409, "NOT_EXCLUDED",
                       "That person is not out of the first cohort, so there is nothing to "
                       "withdraw.", interviewee_ref=person["interviewee_ref"])
    if not _text(basis_ref):
        raise ApiError(422, "WITHDRAWAL_NEEDS_A_BASIS",
                       "Withdrawing an exclusion names what changed — the connection, the "
                       "records, the end of the workaround.",
                       interviewee_ref=person["interviewee_ref"],
                       next_actions=["RECORD_WHAT_CHANGED"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE interviewees SET exclusion_reason='', exclusion_note=?, "
            "exclusion_basis_ref='', excluded_by='', excluded_at='' WHERE id=?",
            (_text(basis_ref), person["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="INTERVIEWEE_EXCLUSION_WITHDRAWN", entity_type="interviewee",
                           entity_id=person["id"],
                           payload={"register_id": register["id"],
                                    "ref": person["interviewee_ref"],
                                    "was": person["exclusion_reason"],
                                    "basis_ref": _text(basis_ref)})
    return _public_person(_person_or_404(store, actor, register["id"],
                                         person["interviewee_ref"]))


# ------------------------------------------------------- closed arrangements --
def record_closed_arrangement(store: Store, actor: Actor, register_id, ref, *,
                              arrangement_ref, known_party, unknown_party, basis_ref,
                              both_parties_reachable=False) -> dict:
    """The fallback: one side known, one side not — and never called clearance."""
    _org(store, actor)
    register = _register_or_404(store, actor, register_id)
    person = _person_or_404(store, actor, register["id"], ref)
    for field, value, hint in (
            ("arrangement_ref", arrangement_ref, "which arrangement this is"),
            ("known_party", known_party, "the side whose position is on the record"),
            ("unknown_party", unknown_party, "the side that has not been reached"),
            ("basis_ref", basis_ref, "the record that shows the known party's position")):
        if not _text(value):
            raise missing_basis(f"{field} ({hint})")
    if _text(known_party) == _text(unknown_party):
        raise ApiError(422, "KNOWN_AND_UNKNOWN_PARTY_ARE_THE_SAME",
                       "The fallback records which side is known and which is not, so the two "
                       "cannot be the same party.",
                       interviewee_ref=person["interviewee_ref"],
                       next_actions=["NAME_THE_PARTY_THAT_HAS_NOT_BEEN_REACHED"])
    if both_parties_reachable:
        raise ApiError(
            422, "TWO_PARTY_CLEARANCE_IS_A_DIFFERENT_RECORD",
            "Both sides are reachable, so this is not a closed arrangement and the fallback "
            "would understate what you have. Record each side's position instead of collapsing "
            "them into one.",
            interviewee_ref=person["interviewee_ref"],
            next_actions=["RECORD_EACH_PARTYS_POSITION"])
    existing = store.q1("SELECT id FROM closed_arrangements WHERE register_id=? AND "
                        "interviewee_ref=?", (register["id"], person["interviewee_ref"]))
    if existing is not None:
        raise ApiError(409, "CLOSED_ARRANGEMENT_ALREADY_RECORDED",
                       "That person already has a closed arrangement on this register.",
                       interviewee_ref=person["interviewee_ref"],
                       next_actions=["READ_THE_EXISTING_RECORD"])
    arrangement_id = new_id("CAA")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO closed_arrangements(id,register_id,interviewee_ref,arrangement_ref,"
            "known_party,unknown_party,basis_ref,is_two_party_clearance,created_by,created_at)"
            " VALUES(?,?,?,?,?,?,?,0,?,?)",
            (arrangement_id, register["id"], person["interviewee_ref"],
             _text(arrangement_ref), _text(known_party), _text(unknown_party),
             _text(basis_ref), actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="CLOSED_ARRANGEMENT_RECORDED",
                           entity_type="closed_arrangement", entity_id=arrangement_id,
                           payload={"register_id": register["id"],
                                    "ref": person["interviewee_ref"],
                                    "known_party": _text(known_party),
                                    "unknown_party": _text(unknown_party),
                                    "is_two_party_clearance": False})
    row = store.q1("SELECT * FROM closed_arrangements WHERE id=?", (arrangement_id,))
    return _public_arrangement(dict(row))


def get_closed_arrangement(store: Store, actor: Actor, register_id, ref) -> dict:
    _org(store, actor)
    register = _register_or_404(store, actor, register_id)
    row = store.q1("SELECT * FROM closed_arrangements WHERE register_id=? AND "
                   "interviewee_ref=?", (register["id"], _text(ref)))
    if row is None:
        raise concealed_not_found()
    return _public_arrangement(dict(row))


def attest_two_party_clearance(store: Store, actor: Actor, register_id, ref) -> dict:
    """Refuse, always.  A fallback is not the thing it stands in for."""
    _org(store, actor)
    register = _register_or_404(store, actor, register_id)
    row = store.q1("SELECT * FROM closed_arrangements WHERE register_id=? AND "
                   "interviewee_ref=?", (register["id"], _text(ref)))
    if row is None:
        raise concealed_not_found()
    raise ApiError(
        422, "CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE",
        "This arrangement is closed: one side's position is on the record and the other's is "
        f"not. It supports a single-party position and cannot be presented as two-party "
        f"clearance — {row['unknown_party']} has not been reached.",
        arrangement_ref=row["arrangement_ref"],
        known_party=row["known_party"],
        unknown_party=row["unknown_party"],
        is_two_party_clearance=False,
        supports=["a single-party position"],
        next_actions=["OBTAIN_THE_OTHER_PARTYS_RECORD"])


# ------------------------------------------------------------------ the cohort --
def first_cohort(store: Store, actor: Actor, register_id) -> dict:
    """Who gets the first call, and who not yet — with a reason for every answer."""
    register = get_register(store, actor, register_id)
    arrangements = {item["interviewee_ref"]: item
                    for item in register["closed_arrangements"]}
    first, not_yet, excluded = [], [], []
    for person in register["interviewees"]:
        motive = person["motive_kind"]
        item = {
            "interviewee_ref": person["interviewee_ref"],
            "display_name": person["display_name"],
            "organisation_label": person["organisation_label"],
            "role_in_decision": person["role_in_decision"],
            "interview_date": person["interview_date"],
        }
        if person["position"] == "FIRST_CALL":
            item["why_first"] = MOTIVES[motive]["why_first"]
            item["motive"] = motive
            item["motive_evidence_ref"] = person["motive_evidence_ref"]
            item["motive_evidence_on"] = person["motive_evidence_on"]
            item["basis"] = ("CLOSED_ARRANGEMENT_SINGLE_PARTY"
                             if person["interviewee_ref"] in arrangements
                             else "TWO_PARTY_RECORD_AVAILABLE")
            if person["interviewee_ref"] in arrangements:
                item["basis_note"] = (
                    "Only one side of this arrangement has been reached, so the call rests on "
                    "a single-party position.")
            item["what_the_call_is"] = (
                "A conversation about a cost they already carry, not a sale.")
            first.append(item)
        elif person["position"] == "EXCLUDED":
            entry = EXCLUSIONS[person["exclusion_reason"]]
            excluded.append({
                **item,
                "exclusion_reason": person["exclusion_reason"],
                "exclusion_means": entry["means"],
                "what_would_change_it": entry["what_would_change_it"],
                "next_action": entry["next_action"],
                "note": person["exclusion_note"],
                "is_a_statement_about_the_prospect": False,
            })
        else:
            reason = not_yet_reason(person)
            not_yet.append({
                **item,
                "not_yet_reason": reason,
                "what_would_change_it": {
                    "INTERVIEW_NOT_YET_HELD": "HOLD_THE_INTERVIEW",
                    "ROLE_IS_NOT_A_BUYING_ROLE": "ASK_FOR_THE_PERSON_WHO_BUYS",
                    "NO_PURCHASE_MOTIVE_RECORDED": "RECORD_THE_PURCHASE_MOTIVE",
                    "MOTIVE_EVIDENCE_IS_NOT_RECORDED": "RECORD_THE_ARTEFACT",
                }.get(reason, "REVIEW_THE_RECORD"),
            })
    first.sort(key=lambda item: (item["interview_date"], item["interviewee_ref"]))
    by_reason = {reason: [item["interviewee_ref"] for item in excluded
                          if item["exclusion_reason"] == reason]
                 for reason in EXCLUSIONS}
    target = register["target"]
    return {
        "register_id": register["id"],
        "label": register["label"],
        "purpose": register["purpose"],
        "as_of": register["as_of"],
        "target": target,
        "first_calls": first,
        "not_yet": not_yet,
        "excluded": excluded,
        "first_call_count": len(first),
        "shortfall": max(0, target - len(first)),
        "target_is_a_quota": False,
        "exclusions_by_reason": by_reason,
        "closed_arrangements": register["closed_arrangements"],
        "cited_claim": register["cited_claim"],
        "order": "by interview date, then by reference — not by promise",
        "is_a_ranking": False,
        "is_a_score": False,
        "decides": False,
        "not_a_purchase_recommendation": True,
        "nobody_here_has_bought_anything": True,
        "first_calls_are_conversations": True,
        "headline": (f"{len(first)} of {len(register['interviewees'])} on the register get the "
                     f"first call; {len(not_yet)} not yet; {len(excluded)} excluded by a named "
                     f"reason"),
        "rule": RULE,
    }


# --------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.interviews",
        description="PR-65: who gets the first call, and who not yet (Delivery Plan §03).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    opening = sub.add_parser("register", parents=[common])
    opening.add_argument("--label", required=True)
    opening.add_argument("--purpose", required=True)
    opening.add_argument("--as-of", required=True)
    opening.add_argument("--target", type=int, default=5)
    opening.add_argument("--claim", dest="claim_id", default="")

    person = sub.add_parser("person", parents=[common])
    person.add_argument("--register", dest="register_id", required=True)
    person.add_argument("--ref", dest="interviewee_ref", required=True)
    person.add_argument("--name", dest="display_name", required=True)
    person.add_argument("--org", dest="organisation_label", default="")
    person.add_argument("--role", dest="role_in_decision", required=True)
    person.add_argument("--source", dest="source_ref", required=True)
    person.add_argument("--date", dest="interview_date", default=None)
    person.add_argument("--method", dest="interview_method", default="")
    person.add_argument("--asked", default="")
    person.add_argument("--answer", default="")

    motive = sub.add_parser("motive", parents=[common])
    motive.add_argument("--register", dest="register_id", required=True)
    motive.add_argument("--ref", dest="interviewee_ref", required=True)
    motive.add_argument("--kind", dest="motive_kind", required=True)
    motive.add_argument("--evidence", dest="evidence_ref", required=True)
    motive.add_argument("--evidence-on", dest="evidence_on", required=True)

    excluding = sub.add_parser("exclude", parents=[common])
    excluding.add_argument("--register", dest="register_id", required=True)
    excluding.add_argument("--ref", dest="interviewee_ref", required=True)
    excluding.add_argument("--reason", required=True)
    excluding.add_argument("--note", default="")
    excluding.add_argument("--basis", dest="basis_ref", required=True)

    fallback = sub.add_parser("closed-arrangement", parents=[common])
    fallback.add_argument("--register", dest="register_id", required=True)
    fallback.add_argument("--ref", dest="interviewee_ref", required=True)
    fallback.add_argument("--arrangement", dest="arrangement_ref", required=True)
    fallback.add_argument("--known-party", required=True)
    fallback.add_argument("--unknown-party", required=True)
    fallback.add_argument("--basis", dest="basis_ref", required=True)

    cohort = sub.add_parser("cohort", parents=[common])
    cohort.add_argument("--register", dest="register_id", required=True)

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
        if args.command == "register":
            out = open_register(store, actor, label=args.label, purpose=args.purpose,
                                as_of=args.as_of, target=args.target,
                                claim_id=args.claim_id)
        elif args.command == "person":
            out = record_interviewee(store, actor, args.register_id,
                                     interviewee_ref=args.interviewee_ref,
                                     display_name=args.display_name,
                                     organisation_label=args.organisation_label,
                                     role_in_decision=args.role_in_decision,
                                     source_ref=args.source_ref,
                                     interview_date=args.interview_date,
                                     interview_method=args.interview_method,
                                     asked=args.asked, answer=args.answer)
        elif args.command == "motive":
            out = record_motive(store, actor, args.register_id, args.interviewee_ref,
                                motive_kind=args.motive_kind,
                                evidence_ref=args.evidence_ref,
                                evidence_on=args.evidence_on)
        elif args.command == "exclude":
            out = exclude(store, actor, args.register_id, args.interviewee_ref,
                          reason=args.reason, note=args.note, basis_ref=args.basis_ref)
        elif args.command == "closed-arrangement":
            out = record_closed_arrangement(
                store, actor, args.register_id, args.interviewee_ref,
                arrangement_ref=args.arrangement_ref, known_party=args.known_party,
                unknown_party=args.unknown_party, basis_ref=args.basis_ref)
        else:
            out = first_cohort(store, actor, args.register_id)
    except ApiError as exc:
        print(json.dumps(exc.body("CLI"), indent=2, sort_keys=True))
        return 2
    if args.command == "cohort" and not args.json:
        print(out["headline"])
        for item in out["first_calls"]:
            print(f"  FIRST CALL  {item['interviewee_ref']}  {item['display_name']}"
                  f"  — {item['why_first']}")
        for item in out["not_yet"]:
            print(f"  NOT YET     {item['interviewee_ref']}  {item['display_name']}"
                  f"  — {item['not_yet_reason']}")
        for item in out["excluded"]:
            print(f"  EXCLUDED    {item['interviewee_ref']}  {item['display_name']}"
                  f"  — {item['exclusion_reason']}")
    else:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())
