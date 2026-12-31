"""PR-64: demand is an intention, not a count (Delivery Plan §03).

§03's first paragraph is a warning about a particular kind of arithmetic:

> CBRE's December 2026 survey reports Mumbai as an expansion location for 83% of its
> surveyed operators and Chennai for 67%. These are stated intentions within a survey. They
> support an interview sequence. They cannot be converted into flush counts, market share or
> software spending.

An 83% is a real number and a tempting one. Multiply it by a market size and a price and you
have a forecast that nobody can check, built from a question nobody answered. So this module
keeps the two things apart:

**A claim is a stated intention.** Publisher, title, source, the date, the **surveyed base**
(who was asked), the statement, the figure and its geography — and, required, what the claim
does **not** support. ``convert_claim`` refuses every conversion by name:
``INTENTION_IS_NOT_A_COUNT``, ``MARKET_SHARE_IS_NOT_DERIVED``,
``SPEND_ESTIMATE_IS_NOT_DERIVED``, ``PROBABILITY_IS_NOT_DERIVED``. What a claim *does*
support is an interview sequence, and that is what the register says on every read.

**A prospect list is arithmetic that names its inputs.** Accounts are records, not a number
typed into a cell; every other input (projects per account, cases per project, reachable
share, and optionally how many buy) carries the source it was obtained from and the date.
``size_list`` will not compute with an input missing — ``INPUTS_NOT_SOURCED`` — because a
forecast with a hole in it is a forecast with an assumption in it. The output is a **ceiling**
and, if a conversion is supplied, a downside: never a forecast, never a market share, never a
spend figure, and never a verdict about whether the number funds anything.

§03's own arithmetic is the acceptance test. Ten accounts, two projects each, six cases a
project, half reachable: **60 cases**, which is ten six-case packages at the fee, so the
ceiling is ₹18,00,000; four of those ten buying is ₹7,20,000. §03's closing sentence is
carried as an instruction rather than a conclusion — *identify repeat programmes, paid
integration work or an owner-level licence before underwriting scale* — because the product
supports that judgement and does not make it.

**A developer and its contractor are one account.** ``record_account`` accepts
``parent_account_ref``: the contractor working on that developer's own project is rolled up
and reported as *not counted separately*, so the arithmetic cannot inflate itself by adding
both sides of one deal.
"""
from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal, InvalidOperation

from . import auth
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso, parse_date

#: What a claim can be asked to become, and the code that refuses each one.
CONVERSIONS = {
    "flush_count": "INTENTION_IS_NOT_A_COUNT",
    "flush_counts": "INTENTION_IS_NOT_A_COUNT",
    "cases": "INTENTION_IS_NOT_A_COUNT",
    "units": "INTENTION_IS_NOT_A_COUNT",
    "market_share": "MARKET_SHARE_IS_NOT_DERIVED",
    "share": "MARKET_SHARE_IS_NOT_DERIVED",
    "spend": "SPEND_ESTIMATE_IS_NOT_DERIVED",
    "software_spend": "SPEND_ESTIMATE_IS_NOT_DERIVED",
    "budget": "SPEND_ESTIMATE_IS_NOT_DERIVED",
    "probability": "PROBABILITY_IS_NOT_DERIVED",
    "probability_of_purchase": "PROBABILITY_IS_NOT_DERIVED",
}

#: What an intention *is* good for, said the same way on every read.
SUPPORTS = ("an interview sequence",)

#: The inputs a list needs before it will compute, and the unit each is counted in.
INPUTS = {
    "projects_per_account": "projects",
    "cases_per_project": "cases",
    "reachable_share": "share",
    "conversion": "projects",
}

#: Inputs that must be present before ``size_list`` will answer at all.
REQUIRED_INPUTS = ("projects_per_account", "cases_per_project", "reachable_share")

#: Where an input's value may come from.  A claim is not one of them.
SOURCE_KINDS = ("count", "register", "log", "interview", "contract", "survey_claim")

#: §03's instruction to the reader, carried as an instruction and not a finding.
BEFORE_UNDERWRITING_SCALE = ("IDENTIFY_REPEAT_PROGRAMMES", "PRICE_INTEGRATION_WORK",
                             "CONSIDER_OWNER_LEVEL_LICENCE")

RULE = ("A survey reports a stated intention. It supports an interview sequence and cannot "
        "be converted into flush counts, market share or software spend. A prospect list is "
        "arithmetic over judged inputs, each of which names the source it came from; its "
        "result is an indicative ceiling, not a forecast.")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _org(store: Store, actor: Actor, action="demand_study"):
    auth.check_action(store, actor, action)


def _list_or_404(store: Store, actor: Actor, list_id) -> dict:
    row = store.q1("SELECT * FROM prospect_lists WHERE id=?", (_text(list_id),))
    if row is None or row["organisation_id"] != actor.acting_org_id:
        raise concealed_not_found()
    return dict(row)


def _claim_or_404(store: Store, actor: Actor, claim_id) -> dict:
    row = store.q1("SELECT * FROM demand_claims WHERE id=?", (_text(claim_id),))
    if row is None or row["organisation_id"] != actor.acting_org_id:
        raise concealed_not_found()
    return dict(row)


def inr(amount) -> str:
    """Indian digit grouping: 1800000 → ``₹18,00,000``."""
    value = int(amount)
    digits = str(abs(value))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups) + "," + tail
    return ("-₹" if value < 0 else "₹") + digits


# ------------------------------------------------------------------- claims --
def _public_claim(row: dict) -> dict:
    out = {key: row[key] for key in (
        "id", "publisher", "title", "source_ref", "published_on", "surveyed_base",
        "statement", "figure", "geography", "supports_text", "recorded_by",
        "recorded_at") if key in row}
    out["does_not_support"] = json.loads(row["does_not_support_json"] or "[]")
    out["supports"] = list(SUPPORTS)
    out["is_a_count"] = False
    out["satisfies_nothing"] = True
    out["cannot_be_converted_into"] = sorted({code for code in CONVERSIONS.values()})
    return out


def record_claim(store: Store, actor: Actor, *, publisher, title, source_ref,
                 published_on, surveyed_base, statement, does_not_support,
                 figure="", geography="", supports_text="") -> dict:
    """Record a published intention as an intention, with what it does not support."""
    _org(store, actor)
    for field, value, hint in (
            ("publisher", publisher, "who published the survey"),
            ("title", title, "what the document is called"),
            ("source_ref", source_ref, "where the copy was retrieved from"),
            ("surveyed_base", surveyed_base, "who was surveyed, and how many"),
            ("statement", statement, "what the document states")):
        if not _text(value):
            raise missing_basis(f"{field} ({hint})")
    published = parse_date(published_on, "published_on")
    if isinstance(does_not_support, str):
        does_not_support = [does_not_support]
    limits = [_text(item) for item in (does_not_support or []) if _text(item)]
    if not limits:
        raise ApiError(
            422, "CLAIM_NEEDS_WHAT_IT_DOES_NOT_SUPPORT",
            "An intention is recorded with what it does not support — that sentence is "
            "what stops the figure being multiplied into a forecast. At minimum: flush "
            "counts, market share and software spending.",
            next_actions=["STATE_WHAT_THE_CLAIM_DOES_NOT_SUPPORT"],
            suggested=["flush counts", "market share", "software spending"])
    claim_id = new_id("CLM")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO demand_claims(id,organisation_id,publisher,title,source_ref,"
            "published_on,surveyed_base,statement,figure,geography,supports_text,"
            "does_not_support_json,recorded_by,recorded_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (claim_id, actor.acting_org_id, _text(publisher), _text(title),
             _text(source_ref), str(published), _text(surveyed_base), _text(statement),
             _text(figure), _text(geography), _text(supports_text) or SUPPORTS[0],
             json.dumps(limits), actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="DEMAND_CLAIM_RECORDED", entity_type="demand_claim",
                           entity_id=claim_id,
                           payload={"publisher": _text(publisher),
                                    "figure": _text(figure),
                                    "does_not_support": limits})
    return get_claim(store, actor, claim_id)


def get_claim(store: Store, actor: Actor, claim_id) -> dict:
    _org(store, actor)
    return _public_claim(_claim_or_404(store, actor, claim_id))


def list_claims(store: Store, actor: Actor) -> dict:
    _org(store, actor)
    rows = [dict(r) for r in store.q(
        "SELECT * FROM demand_claims WHERE organisation_id=? ORDER BY published_on, id",
        (actor.acting_org_id,))]
    items = [_public_claim(row) for row in rows]
    return {"count": len(items), "claims": items,
            "conversions_refused": sorted(set(CONVERSIONS.values())),
            "supports": list(SUPPORTS), "rule": RULE}


def convert_claim(claim: dict, to) -> dict:
    """Refuse the conversion, by name.  There is no branch in which this returns a number."""
    wanted = _text(to).lower().replace(" ", "_").replace("-", "_")
    if wanted in {"interview_sequence", "interviews"}:
        # The one thing an intention is good for: it tells you who to ask.
        return {"claim_id": claim["id"], "supports": list(SUPPORTS),
                "means": "A stated intention supports asking people questions.",
                "not_a_count": True}
    code = CONVERSIONS.get(wanted)
    if code is None:
        raise validation("That is not a conversion this register knows about.",
                         code="CONVERSION_NOT_RECOGNISED",
                         allowed=sorted(CONVERSIONS))
    raise ApiError(
        422, code,
        "A survey reports a stated intention within its own base. It is not a count of "
        "flushes, not a market share and not a spending figure, and this register will not "
        "carry one into the other.",
        claim_id=claim["id"],
        statement=claim["statement"],
        surveyed_base=claim["surveyed_base"],
        supports=list(SUPPORTS),
        does_not_support=claim["does_not_support"],
        next_actions=["ASK_THE_PROSPECTS_YOURSELF", "OBTAIN_A_COUNTED_SOURCE"])


# -------------------------------------------------------------------- lists --
def create_list(store: Store, actor: Actor, *, label, as_of, fee_per_case,
                fee_basis_ref, currency="INR") -> dict:
    """A prospect list: the fee is recorded with what agreed it, never as a price list."""
    _org(store, actor)
    if not _text(label):
        raise missing_basis("label")
    as_of_date = parse_date(as_of, "as_of")
    basis = _text(fee_basis_ref)
    if not basis:
        raise ApiError(422, "FEE_NEEDS_A_BASIS",
                       "The trial fee is recorded with what agreed it; arithmetic resting "
                       "on a price nobody agreed is a guess with a currency symbol.",
                       next_actions=["RECORD_WHAT_AGREED_THE_FEE"])
    try:
        fee = int(fee_per_case)
    except (TypeError, ValueError):
        raise validation("fee_per_case must be a whole number of currency units.",
                         code="FEE_NOT_A_NUMBER")
    if fee <= 0:
        raise validation("fee_per_case must be greater than zero.", code="FEE_NOT_POSITIVE")
    if _text(currency).upper() != "INR":
        raise validation("This study is denominated in INR; another currency would make "
                         "the arithmetic incomparable.", code="CURRENCY_NOT_SUPPORTED",
                         allowed=["INR"])
    list_id = new_id("PLS")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO prospect_lists(id,organisation_id,label,as_of,currency,"
            "fee_per_case,fee_basis_ref,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (list_id, actor.acting_org_id, _text(label), str(as_of_date), "INR", fee,
             basis, actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="PROSPECT_LIST_CREATED", entity_type="prospect_list",
                           entity_id=list_id,
                           payload={"label": _text(label), "fee_per_case": fee,
                                    "fee_basis_ref": basis})
    return get_list(store, actor, list_id)


def _inputs(store: Store, list_id) -> dict:
    rows = store.q("SELECT * FROM prospect_inputs WHERE list_id=? ORDER BY name",
                   (list_id,))
    return {row["name"]: dict(row) for row in rows}


def _accounts(store: Store, list_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM prospect_accounts WHERE list_id=? ORDER BY account_ref", (list_id,))]


def _public_list(store: Store, row: dict) -> dict:
    inputs = _inputs(store, row["id"])
    accounts = _accounts(store, row["id"])
    return {
        "id": row["id"],
        "label": row["label"],
        "as_of": row["as_of"],
        "currency": row["currency"],
        "fee_per_case": row["fee_per_case"],
        "fee_display": inr(row["fee_per_case"]),
        "fee_basis_ref": row["fee_basis_ref"],
        "inputs": {name: {"value": item["value_text"], "unit": item["unit"],
                          "source_ref": item["source_ref"],
                          "source_kind": item["source_kind"],
                          "obtained_on": item["obtained_on"], "note": item["note"]}
                   for name, item in inputs.items()},
        "inputs_recorded": sorted(inputs),
        "inputs_missing": [name for name in REQUIRED_INPUTS if name not in inputs],
        "accounts": accounts,
        "accounts_recorded": len(accounts),
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "rule": RULE,
    }


def get_list(store: Store, actor: Actor, list_id) -> dict:
    _org(store, actor)
    return _public_list(store, _list_or_404(store, actor, list_id))


def list_lists(store: Store, actor: Actor) -> dict:
    _org(store, actor)
    rows = [dict(r) for r in store.q(
        "SELECT * FROM prospect_lists WHERE organisation_id=? ORDER BY as_of, id",
        (actor.acting_org_id,))]
    items = [_public_list(store, row) for row in rows]
    return {"count": len(items), "lists": items, "rule": RULE}


def record_input(store: Store, actor: Actor, list_id, *, name, value, source_ref,
                 obtained_on, source_kind="count", note="", replace=False) -> dict:
    """One judged input, with the source it came from.  A claim cannot source a count."""
    row = _list_or_404(store, actor, list_id)
    _org(store, actor)
    key = _text(name)
    if key not in INPUTS:
        raise validation("That is not an input this study takes.", code="INPUT_NOT_RECOGNISED",
                         allowed=sorted(INPUTS))
    kind = _text(source_kind) or "count"
    if kind not in SOURCE_KINDS:
        raise validation("source_kind is not recognised.", code="SOURCE_KIND_NOT_RECOGNISED",
                         allowed=list(SOURCE_KINDS))
    if kind == "survey_claim":
        raise ApiError(
            422, "INTENTION_IS_NOT_A_COUNT",
            "A survey states an intention, so it cannot fill a counted input. Use it to "
            "decide who to interview, and fill this input from a register, a log, a "
            "contract or an interview.",
            input_name=key,
            next_actions=["ASK_THE_PROSPECTS_YOURSELF", "OBTAIN_A_COUNTED_SOURCE"])
    if not _text(source_ref):
        raise ApiError(
            422, "INPUT_NEEDS_A_SOURCE",
            "Every input is recorded with where it came from — the register, log, contract "
            "or interview that produced it — because an unsourced number is an assumption "
            "with a decimal point.",
            input_name=key, next_actions=["RECORD_THE_SOURCE_OF_THE_INPUT"])
    obtained = parse_date(obtained_on, "obtained_on")
    unit = INPUTS[key]
    parsed = _parse_value(key, unit, value)
    existing = store.q1("SELECT * FROM prospect_inputs WHERE list_id=? AND name=?",
                        (row["id"], key))
    if existing is not None and not replace:
        raise ApiError(409, "INPUT_ALREADY_RECORDED",
                       "This input is already recorded with a source. Replacing it is a "
                       "separate act, so the earlier figure is not silently overwritten.",
                       input_name=key, current_source_ref=existing["source_ref"],
                       next_actions=["REPLACE_THE_INPUT"])
    with store.tx() as conn:
        if existing is not None:
            conn.execute(
                "UPDATE prospect_inputs SET value_text=?, unit=?, source_ref=?,"
                " source_kind=?, obtained_on=?, note=?, recorded_at=? WHERE id=?",
                (parsed, unit, _text(source_ref), kind, str(obtained), _text(note),
                 now_iso(), existing["id"]))
            action = "PROSPECT_INPUT_REPLACED"
            entity = existing["id"]
        else:
            entity = new_id("PIN")
            conn.execute(
                "INSERT INTO prospect_inputs(id,list_id,name,value_text,unit,source_ref,"
                "source_kind,obtained_on,note,recorded_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (entity, row["id"], key, parsed, unit, _text(source_ref), kind,
                 str(obtained), _text(note), now_iso()))
            action = "PROSPECT_INPUT_RECORDED"
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id, action=action,
                           entity_type="prospect_input", entity_id=entity,
                           payload={"list_id": row["id"], "name": key, "value": parsed,
                                    "source_ref": _text(source_ref), "source_kind": kind})
    return _public_list(store, row)


def _plain(value: Decimal) -> str:
    """A Decimal as a plain number: 6E+1 is 60, and 0.50 is 0.5."""
    return format(value.normalize(), "f")


def _parse_value(key, unit, value) -> str:
    if unit == "share":
        try:
            number = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            raise validation("reachable_share must be a proportion between 0 and 1.",
                             code="SHARE_NOT_A_NUMBER")
        if not (Decimal("0") < number <= Decimal("1")):
            raise ApiError(422, "SHARE_MUST_BE_A_PROPORTION",
                           "Reachable share is a proportion of the reachable cases, so it "
                           "is greater than zero and no more than one.",
                           input_name=key, given=str(value),
                           next_actions=["RECORD_A_PROPORTION_BETWEEN_0_AND_1"])
        return _plain(number)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise validation(f"{key} must be a whole number.", code="INPUT_NOT_A_WHOLE_NUMBER",
                         input_name=key)
    if number < 0:
        raise validation(f"{key} cannot be negative.", code="INPUT_NOT_NEGATIVE",
                         input_name=key)
    if key in {"projects_per_account", "cases_per_project"} and number == 0:
        raise ApiError(422, "INPUT_IS_ZERO",
                       "An input of zero makes every result zero; record the number the "
                       "source actually shows, or leave the input out.",
                       input_name=key, next_actions=["CHECK_THE_SOURCE"])
    return str(number)


def record_account(store: Store, actor: Actor, list_id, *, account_ref, relationship,
                   source_ref, legal_name="", parent_account_ref="") -> dict:
    """One account, and the rule that a developer's own contractor is not a second one."""
    row = _list_or_404(store, actor, list_id)
    _org(store, actor)
    ref = _text(account_ref)
    if not ref:
        raise missing_basis("account_ref")
    if _text(relationship).upper() not in {"DEVELOPER", "CONTRACTOR", "BOTH"}:
        raise validation("relationship is not recognised.", code="RELATIONSHIP_NOT_RECOGNISED",
                         allowed=["DEVELOPER", "CONTRACTOR", "BOTH"])
    if not _text(source_ref):
        raise ApiError(422, "ACCOUNT_NEEDS_A_SOURCE",
                       "An account is on the list because something said it was — an "
                       "interview, a register or a contract. Record which.",
                       account_ref=ref, next_actions=["RECORD_THE_ACCOUNT_SOURCE"])
    parent = _text(parent_account_ref)
    if parent:
        if parent == ref:
            raise ApiError(422, "ACCOUNT_CANNOT_BE_ITS_OWN_PARENT",
                           "An account cannot be rolled up into itself.",
                           account_ref=ref)
        known = store.q1("SELECT account_ref FROM prospect_accounts WHERE list_id=? "
                         "AND account_ref=?", (row["id"], parent))
        if known is None:
            raise ApiError(422, "PARENT_ACCOUNT_UNKNOWN",
                           "A rolled-up account names the account it belongs to, and that "
                           "account has to be on the list first.",
                           account_ref=ref, parent_account_ref=parent,
                           next_actions=["RECORD_THE_PARENT_ACCOUNT_FIRST"])
        walk, seen = parent, {parent}
        while walk:
            above = store.q1("SELECT parent_account_ref FROM prospect_accounts "
                             "WHERE list_id=? AND account_ref=?", (row["id"], walk))
            walk = above["parent_account_ref"] if above else ""
            if walk in seen:
                raise ApiError(422, "ACCOUNT_ROLLUP_CYCLE",
                               "That roll-up closes a loop, so the accounts it contains "
                               "have no single owner.",
                               account_ref=ref, parent_account_ref=parent)
            if walk:
                seen.add(walk)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO prospect_accounts(id,list_id,account_ref,legal_name,relationship,"
            "parent_account_ref,source_ref,recorded_at) VALUES(?,?,?,?,?,?,?,?)",
            (new_id("ACC"), row["id"], ref, _text(legal_name),
             _text(relationship).upper(), parent, _text(source_ref), now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="PROSPECT_ACCOUNT_RECORDED", entity_type="prospect_account",
                           entity_id=f"{row['id']}:{ref}",
                           payload={"list_id": row["id"], "account_ref": ref,
                                    "relationship": _text(relationship).upper(),
                                    "parent_account_ref": parent})
    except_duplicate = None
    return _public_list(store, row)


def _counted_accounts(accounts: list) -> tuple:
    counted = [a for a in accounts if not a["parent_account_ref"]]
    rolled_up = [{"account_ref": a["account_ref"],
                  "parent_account_ref": a["parent_account_ref"],
                  "reason": "CONTRACTOR_ON_A_DEVELOPERS_OWN_PROJECT"} for a in accounts
                 if a["parent_account_ref"]]
    return counted, rolled_up


# --------------------------------------------------------------------- size --
def size_list(store: Store, actor: Actor, list_id, *, purchases=None) -> dict:
    """Compute the ceiling — and, with a conversion, the downside — or refuse to compute."""
    row = _list_or_404(store, actor, list_id)
    _org(store, actor)
    inputs = _inputs(store, row["id"])
    missing = [name for name in REQUIRED_INPUTS if name not in inputs]
    if missing:
        raise ApiError(
            422, "INPUTS_NOT_SOURCED",
            "This study will not compute with an input missing: an unsourced cell is an "
            "assumption, and an assumption in a forecast is what this register exists to "
            "refuse.",
            missing=missing,
            next_actions=["RECORD_THE_INPUT_AND_ITS_SOURCE"])
    accounts = _accounts(store, row["id"])
    counted, rolled_up = _counted_accounts(accounts)
    if not counted:
        raise ApiError(
            422, "NO_ACCOUNTS_RECORDED",
            "A prospect list is arithmetic over accounts, and none are recorded on this "
            "one. Add the accounts — each with where it came from — before sizing.",
            next_actions=["RECORD_THE_ACCOUNTS"])
    per_account = int(inputs["projects_per_account"]["value_text"])
    cases_per_project = int(inputs["cases_per_project"]["value_text"])
    share = Decimal(inputs["reachable_share"]["value_text"])
    fee = int(row["fee_per_case"])

    projects = len(counted) * per_account
    cases = projects * cases_per_project
    reachable = Decimal(cases) * share
    packages = int(reachable // cases_per_project)
    remainder = reachable - packages * cases_per_project
    ceiling = packages * fee
    conversion = purchases if purchases is not None else (
        int(inputs["conversion"]["value_text"]) if "conversion" in inputs else None)
    downside = None
    if conversion is not None:
        if conversion < 0:
            raise validation("purchases cannot be negative.", code="PURCHASES_NEGATIVE")
        downside = {
            "purchases": conversion,
            "gross_bookings": conversion * fee,
            "display": inr(conversion * fee),
            "share_of_ceiling": (str((Decimal(conversion) / Decimal(packages)).quantize(
                Decimal("0.0001"))) if packages else None),
        }
    return {
        "list_id": row["id"],
        "label": row["label"],
        "as_of": row["as_of"],
        "currency": row["currency"],
        "accounts_counted": len(counted),
        "accounts_rolled_up": rolled_up,
        "inputs": {name: {"value": item["value_text"], "unit": item["unit"],
                          "source_ref": item["source_ref"],
                          "obtained_on": item["obtained_on"]}
                   for name, item in inputs.items() if name != "conversion"},
        "arithmetic": {
            "accounts": len(counted),
            "projects_per_account": per_account,
            "cases_per_project": cases_per_project,
            "reachable_share": str(share),
            "projects": projects,
            "cases": cases,
            "reachable_cases": _plain(reachable),
            "case_packages": packages,
            "remainder_cases": _plain(Decimal(remainder)),
            "fee_per_case": fee,
        },
        "indicative_gross_bookings_ceiling": ceiling,
        "ceiling_display": inr(ceiling),
        "downside": downside,
        "headline": (f"{len(counted)} accounts → {projects} projects → {cases} cases → "
                     f"{_plain(reachable)} reachable → {packages} packages → "
                     f"{inr(ceiling)} ceiling"
                     + (f"; {conversion} buying is {inr(conversion * fee)}" if downside
                        else "")),
        "before_underwriting_scale": list(BEFORE_UNDERWRITING_SCALE),
        "not_a_forecast": True,
        "is_a_ceiling": True,
        "decides": False,
        "rule": RULE,
        "means": ("An indicative ceiling on stated assumptions, computed from inputs that "
                  "each name their source. It is not a forecast, not a market share and not "
                  "a spending estimate, and it says nothing about whether it funds a team."),
    }


# --------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.demand",
        description="PR-64: demand is an intention, not a count (Delivery Plan §03).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    claim = sub.add_parser("claim", parents=[common])
    claim.add_argument("--publisher", required=True)
    claim.add_argument("--title", required=True)
    claim.add_argument("--source", dest="source_ref", required=True)
    claim.add_argument("--published-on", required=True)
    claim.add_argument("--base", dest="surveyed_base", required=True)
    claim.add_argument("--statement", required=True)
    claim.add_argument("--figure", default="")
    claim.add_argument("--geography", default="")
    claim.add_argument("--does-not-support", action="append", default=[])

    claims = sub.add_parser("claims", parents=[common])

    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--label", required=True)
    listing.add_argument("--as-of", required=True)
    listing.add_argument("--fee", type=int, required=True)
    listing.add_argument("--fee-basis", required=True)

    adding_input = sub.add_parser("input", parents=[common])
    adding_input.add_argument("--list", dest="list_id", required=True)
    adding_input.add_argument("--name", required=True)
    adding_input.add_argument("--value", required=True)
    adding_input.add_argument("--source", dest="source_ref", required=True)
    adding_input.add_argument("--obtained-on", required=True)
    adding_input.add_argument("--source-kind", default="count")
    adding_input.add_argument("--replace", action="store_true")

    adding_account = sub.add_parser("account", parents=[common])
    adding_account.add_argument("--list", dest="list_id", required=True)
    adding_account.add_argument("--ref", dest="account_ref", required=True)
    adding_account.add_argument("--relationship", default="DEVELOPER")
    adding_account.add_argument("--source", dest="source_ref", required=True)
    adding_account.add_argument("--parent", dest="parent_account_ref", default="")

    sizing = sub.add_parser("size", parents=[common])
    sizing.add_argument("--list", dest="list_id", required=True)
    sizing.add_argument("--purchases", type=int, default=None)

    converting = sub.add_parser("convert", parents=[common])
    converting.add_argument("--claim", dest="claim_id", required=True)
    converting.add_argument("--to", required=True)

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
        if args.command == "claim":
            out = record_claim(store, actor, publisher=args.publisher, title=args.title,
                               source_ref=args.source_ref,
                               published_on=args.published_on,
                               surveyed_base=args.surveyed_base,
                               statement=args.statement, figure=args.figure,
                               geography=args.geography,
                               does_not_support=args.does_not_support or
                               ["flush counts", "market share", "software spending"])
        elif args.command == "list":
            out = create_list(store, actor, label=args.label, as_of=args.as_of,
                              fee_per_case=args.fee, fee_basis_ref=args.fee_basis)
        elif args.command == "input":
            out = record_input(store, actor, args.list_id, name=args.name,
                               value=args.value, source_ref=args.source_ref,
                               obtained_on=args.obtained_on,
                               source_kind=args.source_kind, replace=args.replace)
        elif args.command == "account":
            out = record_account(store, actor, args.list_id,
                                 account_ref=args.account_ref,
                                 relationship=args.relationship,
                                 source_ref=args.source_ref,
                                 parent_account_ref=args.parent_account_ref)
        elif args.command == "size":
            out = size_list(store, actor, args.list_id, purchases=args.purchases)
        elif args.command == "convert":
            out = convert_claim(get_claim(store, actor, args.claim_id), args.to)
        else:
            out = list_claims(store, actor)
    except ApiError as exc:
        print(json.dumps(exc.body("CLI"), indent=2, sort_keys=True))
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
    elif args.command == "size":
        print(out["headline"])
    elif args.command == "claims":
        for item in out["claims"]:
            print(f"{item['id']}  {item['publisher']}  {item['figure']}  "
                  f"supports={item['supports']}")
    else:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())
