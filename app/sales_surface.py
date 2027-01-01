"""PR-73: the briefing a buyer is shown (§04's sales surface).

§04 ends with a decision a buyer has to make — fund a replacement platform, or licence a connector or
an evidence verification service — and everything before this module exists so that the document
put in front of them has nothing in it that a record does not support:

* **A briefing presents a claim, and a claim points at a replay.** No claim, no briefing
  (``BRIEFING_NEEDS_A_CLAIM``); a withdrawn claim cannot be presented (``CLAIM_WAS_WITHDRAWN``); a
  claim that supports nothing cannot be either (``BRIEFING_NEEDS_A_SUPPORTED_CLAIM``). There is no
  route that assembles a briefing out of a citation, an intention or a price.
* **The sections are fixed, and the limits are one of them.** ``the_case``,
  ``what_was_observed``, ``the_one_assertion``, ``what_is_not_established``,
  ``alternatives_considered``, ``effort``, ``what_you_can_do_next``, ``limits``. A body that tries
  to choose its own sections is refused ``SURFACE_SECTIONS_ARE_FIXED``, because the one section a
  seller would drop is the one that says what the evidence does not show.
* **Nothing on the surface is a number that was not measured.** Demonstrations asked, offered,
  refused; tasks reproduced and failed; staff minutes on both sides; the one-day setup test. A price,
  a discount or a quote is refused ``SURFACE_CANNOT_CARRY_A_PRICE``; a score, ranking, forecast,
  recommendation or market share is refused ``SURFACE_CANNOT_CARRY_A_VERDICT``.
* **The surface is a snapshot.** Its eight sections are stored as rendered, with a digest over them.
  What the buyer was shown stays what they were shown — after a withdrawal, after a new alternative,
  after anything — and reading it re-hashes the content to say whether it still matches. A
  correction is a later briefing that supersedes this one with a reason (``BRIEFING_ALREADY_
  SUPERSEDED`` otherwise), never an edit.

The product still does not decide anything: ``decides: False`` and
``not_a_purchase_recommendation: True`` are printed in the payload and in the text, and
``what_you_can_do_next`` is a list of things a reader can *check*, not a list of things to buy.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import auth
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import canonical_json, new_id, now_iso, parse_date, sha256_hex

#: The eight sections, in the order a buyer reads them.  There is no way to issue fewer.
SECTIONS = ("the_case", "what_was_observed", "the_one_assertion", "what_is_not_established",
            "alternatives_considered", "effort", "what_you_can_do_next", "limits")

#: Bodies that would put a commercial number on the surface.  There is no column for any of them.
PRICE_KEYS = ("price", "prices", "fee", "fees", "quote", "quotation", "discount", "amount",
              "currency", "cost", "costs", "roi", "payback", "budget", "annual_value", "mrr",
              "arr", "unit_price", "total")

#: Bodies that would let the surface reach the conclusion for the buyer.
VERDICT_KEYS = ("recommendation", "recommended", "recommend", "decision", "decides", "verdict",
                "score", "scores", "ranking", "rank", "rating", "forecast", "projection",
                "market_share", "share", "probability", "confidence", "urgency", "win_probability",
                "buy", "purchase")

#: The keys that would let a caller choose which sections the buyer sees.
SECTION_KEYS = ("sections", "omit", "include", "hide", "sections_to_hide")

RULE = ("A briefing presents what the records show for one redacted case: the demonstrations that "
        "were played, the one demonstration that failed, the measured effort on both sides, and the "
        "three things §04 leaves unresolved. It carries no price, no score and no recommendation, "
        "and it does not decide anything for the buyer.")

#: What a reader can check next.  Not a call to action with a price on it.
NEXT_STEPS = (
    "Hold the replay with the incumbent present, and ask for the demonstration again.",
    "Ask the other alternatives to play the same redacted case.",
    "Read the register's citations and what each one does not establish.",
    "Check the measured minutes against your own team's numbers.",
    "Record a new replay if anything here is out of date; a briefing is never edited.",
)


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


def _briefing_or_404(store: Store, actor: Actor, briefing_id) -> dict:
    row = store.q1("SELECT * FROM briefings WHERE id=? AND organisation_id=?",
                   (_text(briefing_id), _org(store, actor)))
    if row is None:
        raise concealed_not_found()
    return dict(row)


def _refuse_surface(body: dict) -> None:
    """The surface may carry measured facts and nothing commercial."""
    body = body or {}
    priced = sorted(key for key in PRICE_KEYS if key in body)
    if priced:
        raise ApiError(
            422, "SURFACE_CANNOT_CARRY_A_PRICE",
            "This surface carries measured effort in staff minutes and nothing priced. There is no "
            "column for a fee, a quote, a discount or a budget, and no evidence here that would "
            "make one honest.",
            next_actions=["REMOVE_THE_PRICE"], fields=priced)
    verdicts = sorted(key for key in VERDICT_KEYS if key in body)
    if verdicts:
        raise ApiError(
            422, "SURFACE_CANNOT_CARRY_A_VERDICT",
            "The briefing presents what the records show. It does not score, rank, forecast or "
            "recommend: those are the reader's decisions, and §04's one supported finding is a "
            "single failed demonstration on a single case.",
            next_actions=["PRESENT_THE_RECORDS"], fields=verdicts)
    chosen = sorted(key for key in SECTION_KEYS if key in body)
    if chosen:
        raise ApiError(
            422, "SURFACE_SECTIONS_ARE_FIXED",
            "A briefing has eight sections, and 'what is not established' is one of them. A surface "
            "that can drop its own limits is the deck this module exists to replace.",
            next_actions=["PRESENT_ALL_EIGHT_SECTIONS"], fields=chosen,
            sections=list(SECTIONS))


def _digest(sections: dict) -> str:
    return sha256_hex(canonical_json(sections))


# ------------------------------------------------------------------- issue --
def issue_briefing(store: Store, actor: Actor, alternative_id, *, briefing_ref, claim,
                   issued_to, purpose="", issued_on=None, extra=None) -> dict:
    """Render and record the eight sections a buyer is shown, against a supported claim."""
    alternative = _alternative_or_404(store, actor, alternative_id)
    auth.check_action(store, actor, "sales_surface")
    body = extra or {}
    _refuse_surface(body)
    if not _text(briefing_ref):
        raise missing_basis("briefing_ref (the reference this briefing is issued under)")
    if not _text(issued_to):
        raise missing_basis("issued_to (the buying organisation this briefing is for)")
    if not _text(claim):
        standing = store.q("SELECT id FROM gap_claims WHERE alternative_id=? "
                           "ORDER BY created_at, rowid", (alternative["id"],))
        if not standing:
            raise ApiError(
                409, "BRIEFING_NEEDS_A_CLAIM",
                "Nothing has been claimed against this alternative, so there is nothing to present. "
                "A briefing with no claim behind it is a deck; ask for the replay, then record the "
                "claim that points at it.",
                next_actions=["RECORD_THE_REPLAY_AGAINST_THE_CASE"])
        raise missing_basis("claim (the claim this briefing presents)")
    from .gap_claims import get_claim
    presented = get_claim(store, actor, claim)
    if presented["alternative_id"] != alternative["id"]:
        raise ApiError(
            422, "BRIEFING_IS_ABOUT_ANOTHER_ALTERNATIVES_CLAIM",
            "That claim is recorded against a different alternative. A briefing presents the claim "
            "of the alternative it is about.",
            next_actions=["PRESENT_THIS_ALTERNATIVES_CLAIM"],
            claim_alternative_id=presented["alternative_id"])
    if presented["state"] == "WITHDRAWN":
        raise ApiError(
            409, "CLAIM_WAS_WITHDRAWN",
            "That claim was taken back, so there is nothing left to present. A surface cannot show "
            "a finding its own record has withdrawn.",
            next_actions=["READ_THE_CLAIM"],
            withdrawal_reason=presented["withdrawal_reason"])
    if not presented["gap_established"]:
        raise ApiError(
            409, "BRIEFING_NEEDS_A_SUPPORTED_CLAIM",
            "That claim supports nothing on its own record, so a briefing built on it would assert "
            "more than the evidence. Record a replay that observed a failure first.",
            next_actions=["READ_THE_CLAIM"], claim_state=presented["state"])
    if store.q1("SELECT id FROM briefings WHERE organisation_id=? AND briefing_ref=?",
                (_org(store, actor), _text(briefing_ref))):
        raise ApiError(
            409, "BRIEFING_REFERENCE_ALREADY_USED",
            "This organisation already holds a briefing under that reference. A correction is a "
            "later briefing that supersedes the first; it is not issued under the same reference.",
            next_actions=["READ_THE_EXISTING_BRIEFING"])
    issued = parse_date(_text(issued_on) if issued_on else now_iso()[:10], "issued_on")
    if str(issued) < str(presented["asserted_on"]):
        raise validation("A briefing cannot be issued before the claim it presents.",
                         code="BRIEFING_PREDATES_THE_CLAIM",
                         asserted_on=presented["asserted_on"], issued_on=str(issued))
    sections = _sections(store, actor, alternative, presented)
    briefing_id = new_id("BRF")
    content = canonical_json(sections)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO briefings(id,organisation_id,alternative_id,claim_id,replay_id,"
            "briefing_ref,issued_to,purpose,issued_on,content_json,digest,issued_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (briefing_id, alternative["organisation_id"], alternative["id"], presented["id"],
             presented["replay_id"], _text(briefing_ref), _text(issued_to), _text(purpose),
             str(issued), content, _digest(sections), actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=alternative["organisation_id"], project_id=None,
                           actor_person_id=actor.person_id, action="BRIEFING_ISSUED",
                           entity_type="briefing", entity_id=briefing_id,
                           payload={"alternative_id": alternative["id"],
                                    "claim_id": presented["id"],
                                    "briefing_ref": _text(briefing_ref),
                                    "issued_to": _text(issued_to),
                                    "digest": _digest(sections)})
    return get_briefing(store, actor, briefing_id)


# ----------------------------------------------------------------- sections --
def _sections(store: Store, actor: Actor, alternative: dict, claim: dict) -> dict:
    """The eight sections, in order, built only from records."""
    from . import alternatives as register
    from . import replays as replay_service

    replay = replay_service.get_replay(store, actor, claim["replay_id"])
    effort = replay.get("effort") or {}
    listing = register.list_alternatives(store, actor)["alternatives"]

    observed = []
    for task in replay["tasks"]:
        observed.append({
            "demonstration": task["task"],
            "means": task.get("task_means", ""),
            "result": task["result"],
            "observed_by": task["observed"],
            "evidence_of_the_result": task["basis_ref"],
            "is_evidence": task["observed"] == "OBSERVED",
        })

    considered = [{
        "listed": index + 1,
        "alternative_ref": item["alternative_ref"],
        "label": item["label"],
        "kind": item["kind"],
        "citation": item["citation"],
        "establishes": item["establishes"],
        "does_not_establish": item["does_not_establish"],
        "demonstrations_asked": len(item["demonstrations"]),
        "offered": sum(1 for ask in item["demonstrations"] if ask["response"] == "OFFERED"),
        "refused": sum(1 for ask in item["demonstrations"] if ask["response"] == "REFUSED"),
        "is_the_one_presented": item["id"] == alternative["id"],
    } for index, item in enumerate(listing)]

    return {
        "the_case": {
            "case_ref": claim["case_ref"],
            "what_was_redacted": replay.get("case", {}).get("case_basis", ""),
            "replayed_on": replay.get("case", {}).get("replayed_on", ""),
            "one_case_only": True,
            "sentence": ("One disputed case, redacted, played by the incumbent and watched by us. "
                         "Every finding below is about this case."),
        },
        "what_was_observed": {
            "replay_id": claim["replay_id"],
            "alternative": alternative["label"],
            "disposition": claim["replay_disposition"],
            "reasons": claim["replay_reasons"],
            "demonstrations": observed,
            "sentence": ("Each demonstration below was asked of this alternative in the register "
                         "and agreed to before the case was played. A result marked "
                         "SELF_REPORTED was not watched and settles nothing."),
        },
        "the_one_assertion": {
            "asserts": claim["asserts"],
            "scope": claim["scope"],
            "claim_ref": claim["claim_ref"],
            "asserted_on": claim["asserted_on"],
            "failed_demonstrations": list(claim["demonstrations"]),
            "sentence": claim["shows"],
        },
        "what_is_not_established": {
            "items": {name: {"state": item["state"],
                             "what_would_settle": item["what_would_settle"]}
                      for name, item in claim["items"].items()
                      if name != "feature_absence"},
            "beyond_one_case": list(claim["does_not_establish"]),
            "sentence": ("Three of §04's four items are not established by anything on this "
                         "surface, and this section is not optional."),
        },
        "alternatives_considered": {
            "count": len(considered),
            "order": "as recorded; this list is not a ranking",
            "alternatives": considered,
            "sentence": ("The alternatives this study looked at, in the order they were recorded. "
                         "Each is a citation, not a feature set."),
        },
        "effort": {
            "our_minutes": effort.get("our_minutes"),
            "incumbent_minutes": effort.get("incumbent_minutes"),
            "incumbent_setup_minutes": effort.get("incumbent_setup_minutes"),
            "incumbent_errors": effort.get("incumbent_errors"),
            "our_errors": effort.get("our_errors"),
            "measured_by": effort.get("incumbent_source"),
            "one_day_minutes": replay.get("one_day_test", {}).get("one_day_minutes"),
            "within_one_day": replay.get("one_day_test", {}).get("within_one_day"),
            "sentence": ("Staff minutes measured on both sides, and the incumbent's setup minutes: "
                         "§04's one-day test, printed with its own threshold."),
        },
        "what_you_can_do_next": {
            "steps": list(NEXT_STEPS),
            "note": "None of these is a purchase. Each is something a reader can check.",
        },
        "limits": {
            "decides": False,
            "not_a_purchase_recommendation": True,
            "no_price_on_this_surface": True,
            "no_score_or_ranking": True,
            "not_a_market_study": True,
            "sections_are_fixed": list(SECTIONS),
            "sentence": RULE,
        },
    }


def render_text(sections: dict) -> str:
    """The briefing as a reader sees it, rendered from the same eight sections."""
    case = sections["the_case"]
    observed = sections["what_was_observed"]
    assertion = sections["the_one_assertion"]
    open_items = sections["what_is_not_established"]
    considered = sections["alternatives_considered"]
    effort = sections["effort"]
    limits = sections["limits"]

    lines = [f"BRIEFING — {case['case_ref']}", "", case["sentence"], ""]
    lines.append(f"What was observed ({observed['disposition']})")
    for item in observed["demonstrations"]:
        mark = "evidence" if item["is_evidence"] else "reported, not evidence"
        lines.append(f"  {item['demonstration']}: {item['result']} ({mark})")
    lines.append("")
    lines.append("The one assertion")
    lines.append(f"  {assertion['sentence']}")
    lines.append(f"  {', '.join(assertion['failed_demonstrations'])} — "
                 f"{assertion['scope'].lower().replace('_', ' ')}, claim {assertion['claim_ref']}")
    lines.append("")
    lines.append("What is not established")
    for name, item in open_items["items"].items():
        lines.append(f"  {name}: {item['state']} — {item['what_would_settle']}")
    lines.append("")
    lines.append(f"Alternatives considered ({considered['count']}, {considered['order']})")
    for item in considered["alternatives"]:
        lines.append(f"  {item['listed']}. {item['label']} — asked {item['demonstrations_asked']}, "
                     f"offered {item['offered']}, refused {item['refused']}")
    lines.append("")
    lines.append("Effort")
    lines.append(f"  ours {effort['our_minutes']} min, theirs {effort['incumbent_minutes']} min, "
                 f"setup {effort['incumbent_setup_minutes']} min "
                 f"(one day = {effort['one_day_minutes']} min, "
                 f"within one day: {effort['within_one_day']})")
    lines.append("")
    lines.append("What you can do next")
    for step in sections["what_you_can_do_next"]["steps"]:
        lines.append(f"  - {step}")
    lines.append("")
    lines.append(f"Limits: decides {limits['decides']}, purchase recommendation "
                 f"{limits['not_a_purchase_recommendation']}, no price, no score.")
    return "\n".join(lines)


# --------------------------------------------------------------------- read --
def _public(row: dict) -> dict:
    stored = json.loads(row["content_json"])
    # the canonical form sorts its keys; a briefing is read in the order §04 is argued in.
    sections = {name: stored[name] for name in SECTIONS if name in stored}
    expected = _digest(sections)
    superseded = bool(row["superseded_at"])
    return {
        "id": row["id"], "organisation_id": row["organisation_id"],
        "alternative_id": row["alternative_id"], "claim_id": row["claim_id"],
        "replay_id": row["replay_id"], "briefing_ref": row["briefing_ref"],
        "issued_to": row["issued_to"], "purpose": row["purpose"],
        "issued_on": row["issued_on"], "issued_by": row["issued_by"],
        "state": "SUPERSEDED" if superseded else "ISSUED",
        "sections": sections,
        "section_names": list(SECTIONS),
        "digest": row["digest"],
        "digest_matches": expected == row["digest"],
        "text": render_text(sections),
        "superseded_at": row["superseded_at"],
        "superseded_by": row["superseded_by"],
        "supersede_reason": row["supersede_reason"],
        "created_at": row["created_at"],
        "decides": False, "not_a_purchase_recommendation": True,
        "rule": RULE,
    }


def get_briefing(store: Store, actor: Actor, briefing_id) -> dict:
    return _public(_briefing_or_404(store, actor, briefing_id))


def list_briefings(store: Store, actor: Actor, alternative_id=None) -> dict:
    params, where = [_org(store, actor)], "organisation_id=?"
    if alternative_id:
        where += " AND alternative_id=?"
        params.append(_alternative_or_404(store, actor, alternative_id)["id"])
    rows = [dict(row) for row in store.q(
        f"SELECT * FROM briefings WHERE {where} ORDER BY created_at, rowid", tuple(params))]
    items = [_public(row) for row in rows]
    return {"briefings": [{key: item[key] for key in
                           ("id", "briefing_ref", "alternative_id", "claim_id", "issued_to",
                            "issued_on", "state", "digest", "digest_matches")}
                          for item in items],
            "count": len(items),
            "by_state": {"ISSUED": sum(1 for item in items if item["state"] == "ISSUED"),
                         "SUPERSEDED": sum(1 for item in items
                                           if item["state"] == "SUPERSEDED")},
            "sections": list(SECTIONS), "rule": RULE,
            "decides": False, "not_a_purchase_recommendation": True}


def report(store: Store, actor: Actor, briefing_id) -> dict:
    """The briefing as the buyer receives it: the eight sections, the text, the digest."""
    return get_briefing(store, actor, briefing_id)


def supersede_briefing(store: Store, actor: Actor, briefing_id, *, reason, extra=None) -> dict:
    """Mark the briefing as replaced by a later one, naming why.  Nothing is edited."""
    row = _briefing_or_404(store, actor, briefing_id)
    auth.check_action(store, actor, "sales_surface")
    _refuse_surface(extra or {})
    if not _text(reason):
        raise missing_basis("reason (why this briefing is being superseded)")
    if row["superseded_at"]:
        raise ApiError(
            409, "BRIEFING_ALREADY_SUPERSEDED",
            "This briefing has already been superseded. Its content is what the buyer was shown, "
            "and it stays that; issue the later briefing on its own reference.",
            next_actions=["READ_THE_BRIEFING"], superseded_at=row["superseded_at"],
            supersede_reason=row["supersede_reason"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE briefings SET superseded_at=?, superseded_by=?, supersede_reason=? "
            "WHERE id=?", (now_iso(), actor.person_id, _text(reason), row["id"]))
        store.append_event(conn, organisation_id=row["organisation_id"], project_id=None,
                           actor_person_id=actor.person_id, action="BRIEFING_SUPERSEDED",
                           entity_type="briefing", entity_id=row["id"],
                           payload={"briefing_ref": row["briefing_ref"],
                                    "digest": row["digest"], "reason": _text(reason)})
    return get_briefing(store, actor, row["id"])


def for_alternative(store: Store, alternative_id) -> list:
    """Briefing summaries for a register row — used by `alternatives` without an actor."""
    rows = store.q("SELECT * FROM briefings WHERE alternative_id=? ORDER BY created_at, rowid",
                   (alternative_id,))
    return [{"id": row["id"], "briefing_ref": row["briefing_ref"],
             "claim_id": row["claim_id"], "issued_to": row["issued_to"],
             "issued_on": row["issued_on"],
             "state": "SUPERSEDED" if row["superseded_at"] else "ISSUED"} for row in rows]


def summary_for_org(store: Store, organisation_id) -> dict:
    rows = store.q("SELECT * FROM briefings WHERE organisation_id=?", (organisation_id,))
    rows = [dict(row) for row in rows]
    return {"briefings_issued": len(rows),
            "superseded": sum(1 for row in rows if row["superseded_at"]),
            "issued": sum(1 for row in rows if not row["superseded_at"])}


# --------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.sales_surface",
        description="PR-73: the briefing a buyer is shown (Delivery Plan §04).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    issuing = sub.add_parser("issue", parents=[common])
    issuing.add_argument("--alternative", required=True)
    issuing.add_argument("--claim", required=True)
    issuing.add_argument("--briefing-ref", required=True)
    issuing.add_argument("--issued-to", required=True)
    issuing.add_argument("--purpose", default="")
    issuing.add_argument("--issued-on", default=None)

    showing = sub.add_parser("show", parents=[common])
    showing.add_argument("--briefing", required=True)

    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--alternative", default=None)

    superseding = sub.add_parser("supersede", parents=[common])
    superseding.add_argument("--briefing", required=True)
    superseding.add_argument("--reason", required=True)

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
        if args.command == "issue":
            out = issue_briefing(store, actor, args.alternative, briefing_ref=args.briefing_ref,
                                 claim=args.claim, issued_to=args.issued_to,
                                 purpose=args.purpose, issued_on=args.issued_on)
        elif args.command == "supersede":
            out = supersede_briefing(store, actor, args.briefing, reason=args.reason)
        elif args.command == "show":
            out = get_briefing(store, actor, args.briefing)
        else:
            out = list_briefings(store, actor, args.alternative)
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command == "list":
        for item in out["briefings"]:
            print(f"{item['id']:<16} {item['briefing_ref']:<12} {item['state']:<11} "
                  f"{item['issued_to']}  {item['issued_on']}")
        return 0
    print(out["text"])
    if out["state"] == "SUPERSEDED":
        print(f"\nSUPERSEDED: {out['supersede_reason']}")
    print(f"\ndigest {out['digest']}  matches: {out['digest_matches']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
