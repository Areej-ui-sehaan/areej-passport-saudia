"""PR-69: an alternative is a citation with a demonstration to request (§04).

Delivery Plan §04 opens with the sentence the product has to live inside:

> The hardest competitor may be a permit specialist using an existing portal, a shared folder
> and a well-run checklist. Ask the incumbent team to perform the same disputed-case replay
> before claiming a capability gap.

The tables in §04 look like a competitive analysis and are deliberately not one. Each row
carries a **citation** to public materials, a note that those materials establish less than
they appear to, and a **demonstration to request** — the same redacted case, played by the
incumbent. The section then forbids the obvious next move: *"Until directly tested, leave
feature absence, category uniqueness, exclusive datasets and willingness to pay unresolved. A
vendor funding round cannot establish buyer budget for this product."*

So this module records **alternatives**, not competitors, and four rules hold:

* **A citation, not a capability.** Every alternative carries the publisher, title, item,
  source, retrieval date and page, plus the sentence §04 keeps writing: what the public
  materials do **not** establish. A body that offers a feature list, a capability matrix, a
  weakness list, a marketing claim, a funding round or a ranking is refused by name
  (``PUBLIC_MATERIAL_IS_NOT_A_FEATURE_SET``, ``MARKETING_IS_NOT_EVIDENCE``,
  ``FUNDING_ROUND_IS_NOT_A_CAPABILITY``, ``ALTERNATIVE_CANNOT_BE_RANKED``). None of those is
  a field, so none of them can arrive by another door.
* **A demonstration to request, in §04's own vocabulary.** Each ask is one of nine tasks —
  the operative instrument after an amendment, a receipt that does not duplicate statutory
  submission, acceptance of the exact consignment, an independent export after the contractor
  loses access, signatory history, route-change history, post-contract retrieval, a
  reconciliation beyond the vehicle trace, and the minutes an uninvolved reviewer needs to find
  the operative revision. Free text can say *anything*; the codes make two alternatives
  comparable.
* **An answer, not a result.** What comes back is ``OFFERED`` or ``REFUSED`` (with the reason),
  never a score. A body carrying ``result``, ``outcome``, ``reproduced``, ``passed``,
  ``failed``, ``minutes`` or ``gap`` is refused ``DEMONSTRATION_RESULT_NEEDS_A_REPLAY``:
  a demonstration that has actually run is a replay, bound to one redacted case and measured on
  both sides — its own record (PR-70), not a field here.
* **No gap, ever, from this register.** Every payload says ``gap_established: False`` with the
  reason, and the summary counts the four things §04 leaves unresolved *as* unresolved: feature
  absence, category uniqueness, exclusive datasets, willingness to pay. There is no endpoint
  that raises any of them.

And §02's rule still holds: **no named company is represented as a customer or a violator.**
An alternative may be named as an alternative — that is what §04 does — but a body carrying a
customer, violator or fault finding is refused ``NO_FINDING_AGAINST_A_NAMED_PARTY``.

The register starts empty on purpose. §04's rows are discovery hypotheses about the Indian
market; the pilot team adds the ones it can cite, with the sentence saying what the citation
does not prove.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import auth
from .auth import Actor
from .leads import FINDING_KEYS
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso, parse_date

#: The kinds of tool §04 asks the team to look at.  The distinction is not cosmetic: a
#: statutory portal and a shared drive fail different demonstrations, and a simulation model
#: raises a licensing question the other seven do not.
KINDS = ("STATUTORY_PORTAL", "CETP_GATE_RECORD", "MONITORING_PLATFORM", "TELEMETRY",
         "SITE_PAPERWORK", "SHARED_PORTAL", "PRETREATMENT_SOFTWARE", "SIMULATION_MODEL")

KIND_MEANS = {
    "STATUTORY_PORTAL": ("A filing or records portal run by an authority — §04's MPCB "
                         "filing process and MIDC drainage records."),
    "CETP_GATE_RECORD": ("A common effluent treatment plant's membership and gate records — "
                         "an operator to identify, subject to actual parcel mapping."),
    "MONITORING_PLATFORM": ("A commercial platform that markets used-water tracking or "
                            "treatment performance monitoring."),
    "TELEMETRY": ("Vehicle or effluent telemetry — tanker tracking, flow and quality "
                  "instrumentation."),
    "SITE_PAPERWORK": ("The shared drive, spreadsheet, messaging handoff, lab email and "
                       "signed gate or weighbridge slip a site actually uses."),
    "SHARED_PORTAL": ("A shared drive or a client portal — §04's discovery hypothesis, to be "
                      "checked against an actual returned application and final receipt."),
    "PRETREATMENT_SOFTWARE": ("Software that markets wastewater pretreatment or compliance "
                              "management."),
    "SIMULATION_MODEL": ("A treatment simulation model.  Its vendor describes simulation; "
                         "that description does not establish permission to train or resell "
                         "derived models."),
}

#: §04's nine demonstrations, each with the sentence behind the code.
TASK_MEANS = {
    "OPERATIVE_INSTRUMENT_AFTER_AMENDMENT":
        "Retrieve the operative instrument and show its scope after an amendment.",
    "RECEIPT_WITHOUT_DUPLICATE_SUBMISSION":
        "Link a specific receipt without duplicating statutory submission.",
    "EXACT_CONSIGNMENT_RECEIPT":
        "Prove acceptance, partial receipt or rejection of the exact consignment.",
    "INDEPENDENT_EXPORT":
        "Produce an independent export — with signed revisions — after the contractor "
        "loses access.",
    "SIGNATORY_HISTORY":
        "Show who signed which revision, in what order, and when a signature was withdrawn.",
    "ROUTE_CHANGE_HISTORY":
        "Show a change of route and what happened to the water that had already moved.",
    "POST_CONTRACT_RETRIEVAL":
        "Retrieve the case after the contract has ended and the team has moved on.",
    "RECONCILE_BEYOND_VEHICLE_TRACE":
        "Reconcile acceptance, rejected consignments, amended reports and quantities "
        "beyond the vehicle trace.",
    "TIME_TO_FIND_OPERATIVE_REVISION":
        "Test how long an uninvolved reviewer takes to identify the operative revision.",
}

TASKS = tuple(TASK_MEANS)

#: How an alternative's asks leave it.  Derived from the rows, never stored as a judgement.
STATES = ("PUBLIC_MATERIAL_ONLY", "DEMONSTRATION_REQUESTED", "DEMONSTRATION_OFFERED",
          "DEMONSTRATION_REFUSED", "DEMONSTRATION_PARTLY_ANSWERED")

#: What an alternative can answer.  "RAN" is deliberately absent.
RESPONSES = ("UNANSWERED", "OFFERED", "REFUSED")

#: Bodies that would turn a citation into a capability judgement.
FEATURE_KEYS = ("features", "feature_list", "capabilities", "capability", "feature_gap",
                "missing_features", "does_not_have", "lacks", "lacking", "weaknesses",
                "weakness", "shortcomings")
#: Bodies that would turn marketing into evidence.  §04: "Growth investment and stormwater
#: acquisitions indicate activity in adjacent markets" — activity, not capability.
MARKETING_KEYS = ("claims", "claim", "marketing", "benchmark", "benchmarks", "award",
                  "awards", "case_study", "case_studies", "testimonial", "press_release",
                  "growth", "acquisitions")
#: §04: "A vendor funding round cannot establish buyer budget for this product."
FUNDING_KEYS = ("funding", "funding_round", "raised", "valuation", "investment",
                "investment_round", "series", "growth_stage", "investors")
#: Two alternatives may differ; neither may be ranked, because the demonstration has not run.
RANKING_KEYS = ("score", "scoring", "rank", "ranking", "rating", "better_than",
                "worse_than", "superior", "preferred", "winner", "beats", "best_in_class")
#: A demonstration's *result* is a replay's business (PR-70), not this register's.
RESULT_KEYS = ("result", "results", "outcome", "reproduced", "reproducibility", "gap",
               "gap_established", "passed", "failed", "minutes", "staff_minutes",
               "error_count", "errors", "score_result")

#: §02's rule, imported rather than re-invented: no named company as customer or violator.
RULE = ("An alternative is a citation and a demonstration to request. Nothing in this register "
        "can say that it lacks a capability, that a category is unique, that a dataset is "
        "exclusive, or that a buyer will pay — a workflow gap remains unproven until the same "
        "redacted case has been replayed.")

DISCIPLINE = ("Feature absence, category uniqueness, exclusive datasets and willingness to pay "
              "stay unresolved until a replay on the same redacted case is recorded, and a "
              "funding round is never evidence of buyer budget.")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _refuse_keys(body: dict, keys, code: str, message: str, action: str) -> None:
    present = sorted(key for key in keys if key in (body or {}))
    if present:
        raise ApiError(422, code, message, next_actions=[action], fields=present)


def _refuse_unsupported(body: dict) -> None:
    """Everything a citation is not.  Each refusal names the field that carried it."""
    _refuse_keys(
        body, FEATURE_KEYS, "PUBLIC_MATERIAL_IS_NOT_A_FEATURE_SET",
        "A citation of public materials cannot establish a feature, a capability or an "
        "absence. Record what the materials show and what they do not; a capability gap is "
        "unproven until the same redacted case has been replayed.",
        "REQUEST_THE_DEMONSTRATION")
    _refuse_keys(
        body, MARKETING_KEYS, "MARKETING_IS_NOT_EVIDENCE",
        "A marketing claim, a benchmark, an award or a press item is not evidence that a "
        "product does or does not do something. Cite the material and say what it fails to "
        "establish.",
        "CITE_THE_PUBLIC_MATERIAL")
    _refuse_keys(
        body, FUNDING_KEYS, "FUNDING_ROUND_IS_NOT_A_CAPABILITY",
        "A funding round establishes that money was raised. It does not establish a "
        "capability, a buyer budget for this product, or anything a demonstration would show.",
        "REQUEST_THE_DEMONSTRATION")
    _refuse_keys(
        body, RANKING_KEYS, "ALTERNATIVE_CANNOT_BE_RANKED",
        "Alternatives are not ranked, scored or compared as better or worse. The register "
        "records what each can be asked to demonstrate; the replay decides what it showed.",
        "RECORD_THE_DEMONSTRATION_ASK")
    _refuse_keys(
        body, RESULT_KEYS, "DEMONSTRATION_RESULT_NEEDS_A_REPLAY",
        "This register records what was asked and what was answered. The result of a "
        "demonstration — reproduced, not reproduced, minutes taken, errors made — is a replay "
        "against one redacted case, recorded on its own.",
        "RECORD_A_REPLAY_AGAINST_THE_CASE")
    _refuse_keys(
        body, FINDING_KEYS, "NO_FINDING_AGAINST_A_NAMED_PARTY",
        "This register records a tool a buyer already uses, not a company as a customer, a "
        "violator or a party at fault. No field here can carry that finding.",
        "RECORD_WHAT_THE_MATERIAL_SHOWS")


def _org(store: Store, actor: Actor) -> str:
    return actor.acting_org_id


def _alternative_or_404(store: Store, actor: Actor, alternative_id) -> dict:
    row = store.q1("SELECT * FROM alternatives WHERE id=?", (_text(alternative_id),))
    if not row or row["organisation_id"] != _org(store, actor):
        raise concealed_not_found()      # another organisation's register is not disclosed
    return dict(row)


def _asks(store: Store, alternative_id) -> list:
    rows = store.q(
        # insertion order: the sequence in which the demonstrations were asked, which is
        # what a reader is reconstructing (two asks on the same day still have an order).
        "SELECT * FROM alternative_asks WHERE alternative_id=? ORDER BY rowid",
        (alternative_id,))
    return [dict(row) for row in rows]


def state_of(asks) -> str:
    """Derived from the answers, never stored.  An unasked alternative is a citation only."""
    asked = list(asks)
    if not asked:
        return "PUBLIC_MATERIAL_ONLY"
    offered = any(ask["response"] == "OFFERED" for ask in asked)
    refused = any(ask["response"] == "REFUSED" for ask in asked)
    pending = any(ask["response"] == "UNANSWERED" for ask in asked)
    if not offered and not refused:
        return "DEMONSTRATION_REQUESTED"
    if pending:
        return "DEMONSTRATION_PARTLY_ANSWERED"
    if offered and not refused:
        return "DEMONSTRATION_OFFERED"
    if refused and not offered:
        return "DEMONSTRATION_REFUSED"
    return "DEMONSTRATION_PARTLY_ANSWERED"


def _ask_public(row: dict) -> dict:
    return {
        "id": row["id"], "task": row["task"],
        "task_means": TASK_MEANS.get(row["task"], ""),
        "asked_of": row["asked_of"], "asked_at": row["asked_at"],
        "asked_by": row["asked_by"], "response": row["response"],
        "basis_ref": row["basis_ref"],
        "responded_at": row["responded_at"], "responded_by": row["responded_by"],
    }


def _replays(store: Store, alternative_id) -> list:
    """The replays recorded against this alternative (PR-71), summarised for the register."""
    from .replays import for_alternative      # local: replays imports this module too
    return for_alternative(store, alternative_id)


def _claims(store: Store, alternative_id) -> list:
    """The gap claims recorded against this alternative (PR-72), summarised for the register."""
    from .gap_claims import for_alternative   # local: gap_claims imports replays too
    return for_alternative(store, alternative_id)


def _briefings(store: Store, alternative_id) -> list:
    """The briefings issued against this alternative (PR-73), summarised for the register."""
    from .sales_surface import for_alternative   # local: the surface reads the register too
    return for_alternative(store, alternative_id)


def _next_action(state: str, replays, claims=None, briefings=None) -> str:
    if briefings:
        return "READ_THE_BRIEFING"
    if claims:
        return "READ_THE_GAP_CLAIM"
    if replays:
        return "READ_THE_REPLAY"
    return ("REQUEST_A_DEMONSTRATION" if state == "PUBLIC_MATERIAL_ONLY"
            else "RECORD_THE_REPLAY_AGAINST_THE_CASE")


def _public(row: dict, asks, replays=None, claims=None, briefings=None) -> dict:
    """The alternative as it is shown.  `gap_established` is not stored: it cannot be true.

    PR-72: the row can now sit beside a **gap claim**, which is its own record. The register still
    asserts nothing itself — it reports which claim supports a gap, on what case, and leaves the
    three other items unresolved.
    """
    state = state_of(asks)
    replays = replays or []
    claims = claims or []
    supported = [claim for claim in claims if claim["gap_established"]]
    latest_claim = claims[-1] if claims else None
    briefings = briefings or []
    out = {
        "id": row["id"], "organisation_id": row["organisation_id"],
        "alternative_ref": row["alternative_ref"], "label": row["label"],
        "kind": row["kind"], "kind_means": KIND_MEANS.get(row["kind"], ""),
        "citation": {
            "publisher": row["publisher"], "title": row["title"],
            "item_ref": row["item_ref"], "source_ref": row["source_ref"],
            "retrieved_at": row["retrieved_at"], "page_ref": row["page_ref"],
        },
        "establishes": row["establishes"],
        "does_not_establish": row["does_not_establish"],
        "demonstration": row["demonstration"],
        "note": row["note"],
        "demonstrations": [_ask_public(ask) for ask in asks],
        "state": state,
        # §04's boundary, stated on every response.
        "gap_established": False,
        "gap_basis": RULE,
        "capability_inferred": False,
        # PR-71: the register says whether the demonstration was ever replayed, and what the
        # replay found — the one thing that can move a workflow gap off "unproven".
        "replays": replays,
        "replay": replays[-1] if replays else None,
        "replay_basis": ("A workflow gap remains unproven until the same redacted case has "
                         "been replayed; that replay is its own record."),
        # PR-72: the claim is a record of its own, and it is the only thing that can support a
        # gap.  The register names it rather than restating what it found.
        "claims": claims,
        "claim": latest_claim,
        "gap_established_by": ({"claim_id": supported[-1]["id"],
                                "claim_ref": supported[-1]["claim_ref"],
                                "scope": supported[-1]["scope"],
                                "case_ref": supported[-1]["case_ref"]}
                               if supported else None),
        # PR-73: the briefing is what a buyer reads; the register only says one was issued.
        "briefings": briefings,
        "briefing": briefings[-1] if briefings else None,
        "briefing_basis": ("A briefing presents one claim and its fixed eight sections; what the "
                           "buyer was shown stays what they were shown."),
        "feature_absence": "CLAIMED_IN_ONE_CASE" if supported else "UNRESOLVED",
        "category_uniqueness": "UNRESOLVED",
        "exclusive_dataset": "UNRESOLVED",
        "willingness_to_pay": "UNRESOLVED",
        "next_action": _next_action(state, replays, claims, briefings),
        "recorded_by": row["recorded_by"], "created_at": row["created_at"],
    }
    return out


# ------------------------------------------------------------------ records --
def record_alternative(store: Store, actor: Actor, *, alternative_ref, label, kind,
                       publisher, title, retrieved_at, establishes, does_not_establish,
                       demonstration, item_ref="", source_ref="", page_ref="", note="",
                       extra=None) -> dict:
    """Record a tool a buyer may already use: a citation and a demonstration to request."""
    auth.check_action(store, actor, "alternative_register")
    _refuse_unsupported(extra or {})
    for field, value, hint in (
            ("alternative_ref", alternative_ref, "the register's handle for this tool"),
            ("label", label, "what the tool is called"),
            ("publisher", publisher, "who published the material"),
            ("title", title, "what the material is called"),
            ("retrieved_at", retrieved_at, "when the material was retrieved"),
            ("establishes", establishes, "what the public materials show"),
            ("does_not_establish", does_not_establish,
             "what the public materials do not establish — the sentence that gives the "
             "citation its value"),
            ("demonstration", demonstration,
             "the demonstration to request against the same redacted case")):
        if not _text(value):
            raise missing_basis(f"{field} ({hint})")
    kind_value = _text(kind).upper()
    if kind_value not in KINDS:
        raise validation("kind is not one of §04's alternative kinds.",
                         code="KIND_NOT_RECOGNISED", allowed=list(KINDS))
    retrieved = parse_date(_text(retrieved_at), "retrieved_at")
    org_id = _org(store, actor)
    ref = _text(alternative_ref)
    if store.q1("SELECT id FROM alternatives WHERE organisation_id=? AND "
                "alternative_ref=?", (org_id, ref)):
        raise ApiError(409, "ALTERNATIVE_ALREADY_RECORDED",
                       "This register already holds an alternative with that reference. "
                       "Amend what is there rather than recording it twice.",
                       next_actions=["READ_THE_EXISTING_ENTRY"],
                       alternative_ref=ref)
    alternative_id = new_id("ALT")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO alternatives(id,organisation_id,alternative_ref,label,kind,"
            "publisher,title,item_ref,source_ref,retrieved_at,page_ref,establishes,"
            "does_not_establish,demonstration,note,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (alternative_id, org_id, ref, _text(label), kind_value, _text(publisher),
             _text(title), _text(item_ref), _text(source_ref), str(retrieved),
             _text(page_ref), _text(establishes), _text(does_not_establish),
             _text(demonstration), _text(note), actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="ALTERNATIVE_RECORDED",
                           entity_type="alternative", entity_id=alternative_id,
                           payload={"alternative_ref": ref, "kind": kind_value,
                                    "source_ref": _text(source_ref),
                                    "demonstration": _text(demonstration)})
    return get_alternative(store, actor, alternative_id)


def get_alternative(store: Store, actor: Actor, alternative_id) -> dict:
    row = _alternative_or_404(store, actor, alternative_id)
    return _public(row, _asks(store, row["id"]), _replays(store, row["id"]),
                   _claims(store, row["id"]), _briefings(store, row["id"]))


def list_alternatives(store: Store, actor: Actor, *, kind=None, state=None) -> dict:
    rows = [dict(row) for row in store.q(
        "SELECT * FROM alternatives WHERE organisation_id=? ORDER BY created_at, id",
        (_org(store, actor),))]
    items = [_public(row, _asks(store, row["id"]), _replays(store, row["id"]),
                     _claims(store, row["id"]), _briefings(store, row["id"]))
             for row in rows]
    if kind:
        wanted = _text(kind).upper()
        if wanted not in KINDS:
            raise validation("kind is not one of §04's alternative kinds.",
                             code="KIND_NOT_RECOGNISED", allowed=list(KINDS))
        items = [item for item in items if item["kind"] == wanted]
    if state:
        wanted_state = _text(state).upper()
        if wanted_state not in STATES:
            raise validation("state is not one of the register's states.",
                             code="STATE_NOT_RECOGNISED", allowed=list(STATES))
        items = [item for item in items if item["state"] == wanted_state]
    return {"alternatives": items, "count": len(items),
            "kinds": list(KINDS), "tasks": list(TASKS),
            "gap_established": False, "rule": RULE}


def ask_for_demonstration(store: Store, actor: Actor, alternative_id, *, task,
                          asked_of="", asked_at=None, extra=None) -> dict:
    """Ask an alternative to play the same redacted case, in §04's vocabulary."""
    row = _alternative_or_404(store, actor, alternative_id)
    auth.check_action(store, actor, "alternative_register")
    _refuse_keys(
        extra or {}, RESULT_KEYS, "DEMONSTRATION_RESULT_NEEDS_A_REPLAY",
        "A demonstration is asked for here; its result is a replay against one redacted "
        "case, recorded on its own. This request cannot carry an outcome, a duration or a "
        "verdict.",
        "RECORD_A_REPLAY_AGAINST_THE_CASE")
    task_value = _text(task).upper()
    if task_value not in TASK_MEANS:
        raise validation("task is not one of §04's nine demonstrations.",
                         code="TASK_NOT_RECOGNISED", allowed=list(TASKS))
    asked_on = parse_date(_text(asked_at) if asked_at else now_iso()[:10], "asked_at")
    ask_id = new_id("ASK")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO alternative_asks(id,alternative_id,task,asked_of,asked_at,asked_by,"
            "response,created_at) VALUES(?,?,?,?,?,?,'UNANSWERED',?)",
            (ask_id, row["id"], task_value, _text(asked_of), str(asked_on),
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=row["organisation_id"], project_id=None,
                           actor_person_id=actor.person_id,
                           action="ALTERNATIVE_DEMONSTRATION_REQUESTED",
                           entity_type="alternative_ask", entity_id=ask_id,
                           payload={"alternative_id": row["id"], "task": task_value,
                                    "asked_of": _text(asked_of)})
    return get_alternative(store, actor, row["id"])


def _ask_or_404(store: Store, alternative: dict, ask_id) -> dict:
    row = store.q1("SELECT * FROM alternative_asks WHERE id=?", (_text(ask_id),))
    if not row or row["alternative_id"] != alternative["id"]:
        raise concealed_not_found()
    return dict(row)


def record_response(store: Store, actor: Actor, alternative_id, ask_id, *, response,
                    basis_ref="", extra=None) -> dict:
    """Record what the alternative answered: offered, or refused and why.  Never a result."""
    alternative = _alternative_or_404(store, actor, alternative_id)
    auth.check_action(store, actor, "alternative_register")
    ask = _ask_or_404(store, alternative, ask_id)
    _refuse_keys(
        extra or {}, RESULT_KEYS, "DEMONSTRATION_RESULT_NEEDS_A_REPLAY",
        "What came back is an answer — offered or refused, with its reason. Whether the "
        "demonstration reproduced the workflow is a replay against one redacted case, "
        "recorded on its own.",
        "RECORD_A_REPLAY_AGAINST_THE_CASE")
    answer = _text(response).upper()
    if answer not in ("OFFERED", "REFUSED"):
        raise validation("response must be OFFERED or REFUSED.",
                         code="RESPONSE_NOT_RECOGNISED",
                         allowed=[name for name in RESPONSES if name != "UNANSWERED"])
    if ask["response"] != "UNANSWERED":
        raise ApiError(409, "DEMONSTRATION_ALREADY_ANSWERED",
                       "This demonstration has already been answered. Answers are kept as "
                       "they were given; ask again as a new request if the position changes.",
                       next_actions=["ASK_AGAIN_AS_A_NEW_REQUEST"],
                       recorded_response=ask["response"])
    if answer == "REFUSED" and not _text(basis_ref):
        raise missing_basis("basis_ref (why the demonstration was refused)")
    with store.tx() as conn:
        conn.execute(
            "UPDATE alternative_asks SET response=?, basis_ref=?, responded_at=?, "
            "responded_by=? WHERE id=?",
            (answer, _text(basis_ref), now_iso(), actor.person_id, ask["id"]))
        store.append_event(conn, organisation_id=alternative["organisation_id"],
                           project_id=None, actor_person_id=actor.person_id,
                           action="ALTERNATIVE_DEMONSTRATION_ANSWERED",
                           entity_type="alternative_ask", entity_id=ask["id"],
                           payload={"alternative_id": alternative["id"],
                                    "task": ask["task"], "response": answer,
                                    "basis_ref": _text(basis_ref)})
    return get_alternative(store, actor, alternative["id"])


# ------------------------------------------------------------------ summary --
def summary(store: Store, actor: Actor) -> dict:
    """What §04 asks a reader to hold open: which alternatives were never asked, and what
    stays unresolved no matter how many were."""
    items = list_alternatives(store, actor)["alternatives"]

    def refs(state):
        return [item["alternative_ref"] for item in items if item["state"] == state]

    from .replays import summary_for_org
    from .gap_claims import summary_for_org as claims_summary
    from .sales_surface import summary_for_org as briefing_summary
    replay_counts = summary_for_org(store, _org(store, actor))
    claim_counts = claims_summary(store, _org(store, actor))
    briefing_counts = briefing_summary(store, _org(store, actor))
    tasks_asked = sorted({ask["task"] for item in items
                          for ask in item["demonstrations"]})
    tasks_never_asked = [task for task in TASKS if task not in tasks_asked]
    return {
        "alternatives": len(items),
        "by_kind": {kind: sum(1 for i in items if i["kind"] == kind) for kind in KINDS},
        "by_state": {state: len(refs(state)) for state in STATES},
        "public_material_only": refs("PUBLIC_MATERIAL_ONLY"),
        "demonstration_requested": refs("DEMONSTRATION_REQUESTED"),
        "demonstration_offered": refs("DEMONSTRATION_OFFERED"),
        "demonstration_refused": refs("DEMONSTRATION_REFUSED"),
        "partly_answered": refs("DEMONSTRATION_PARTLY_ANSWERED"),
        "tasks_asked": tasks_asked,
        "tasks_never_asked": tasks_never_asked,
        "replays_recorded": replay_counts["replays_recorded"],
        "replays_open": replay_counts["open"],
        "replays_by_disposition": replay_counts["by_disposition"],
        # PR-72: a gap is supported only by a claim, and a claim only by a replay.
        "gap_claims_recorded": claim_counts["gap_claims_recorded"],
        "gap_claims_supported": claim_counts["supported"],
        "gap_claims_withdrawn": claim_counts["withdrawn"],
        "gap_claims_by_item": claim_counts["by_item"],
        # PR-73: what was put in front of a buyer, and how much of it is still standing.
        "briefings_issued": briefing_counts["briefings_issued"],
        "briefings_superseded": briefing_counts["superseded"],
        # The register itself still claims nothing: the count below counts alternatives that
        # assert a gap on their own evidence, which is none of them, at any time.
        "gap_established": 0,
        "unresolved": {"feature_absence": ("CLAIMED_IN_ONE_CASE"
                                           if claim_counts["supported"] else "UNRESOLVED"),
                       "category_uniqueness": "UNRESOLVED",
                       "exclusive_dataset": "UNRESOLVED",
                       "willingness_to_pay": "UNRESOLVED"},
        "rule": RULE,
        "discipline": DISCIPLINE,
        "next": ("Ask the incumbent team to play the same redacted case, then record the claim "
                 "that points at what that replay found. Until a claim exists, no capability gap "
                 "is claimed."),
    }


# --------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.alternatives",
        description="PR-69: alternatives as citations with a demonstration to request "
                    "(Delivery Plan §04).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    recording = sub.add_parser("record", parents=[common])
    recording.add_argument("--ref", dest="alternative_ref", required=True)
    recording.add_argument("--label", required=True)
    recording.add_argument("--kind", required=True)
    recording.add_argument("--publisher", required=True)
    recording.add_argument("--title", required=True)
    recording.add_argument("--source", dest="source_ref", default="")
    recording.add_argument("--item-ref", default="")
    recording.add_argument("--page-ref", default="")
    recording.add_argument("--retrieved-at", required=True)
    recording.add_argument("--establishes", required=True)
    recording.add_argument("--does-not-establish", required=True)
    recording.add_argument("--demonstration", required=True)
    recording.add_argument("--note", default="")

    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--kind", default=None)
    listing.add_argument("--state", default=None)

    showing = sub.add_parser("show", parents=[common])
    showing.add_argument("--alternative", required=True)

    asking = sub.add_parser("ask", parents=[common])
    asking.add_argument("--alternative", required=True)
    asking.add_argument("--task", required=True)
    asking.add_argument("--asked-of", default="")
    asking.add_argument("--asked-at", default=None)

    answering = sub.add_parser("answer", parents=[common])
    answering.add_argument("--alternative", required=True)
    answering.add_argument("--ask", dest="ask_id", required=True)
    answering.add_argument("--response", required=True)
    answering.add_argument("--basis-ref", default="")

    sub.add_parser("summary", parents=[common])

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
            out = record_alternative(
                store, actor, alternative_ref=args.alternative_ref, label=args.label,
                kind=args.kind, publisher=args.publisher, title=args.title,
                item_ref=args.item_ref, source_ref=args.source_ref,
                page_ref=args.page_ref, retrieved_at=args.retrieved_at,
                establishes=args.establishes,
                does_not_establish=args.does_not_establish,
                demonstration=args.demonstration, note=args.note)
        elif args.command == "list":
            out = list_alternatives(store, actor, kind=args.kind, state=args.state)
        elif args.command == "show":
            out = get_alternative(store, actor, args.alternative)
        elif args.command == "ask":
            out = ask_for_demonstration(
                store, actor, args.alternative, task=args.task,
                asked_of=args.asked_of, asked_at=args.asked_at)
        elif args.command == "answer":
            out = record_response(store, actor, args.alternative, args.ask_id,
                                  response=args.response, basis_ref=args.basis_ref)
        else:
            out = summary(store, actor)
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command in {"record", "show", "ask", "answer"}:
        print(f"{out['id']}  {out['state']}  {out['label']} ({out['kind']})")
        print(f"  gap established: {out['gap_established']}   "
              f"capability inferred: {out['capability_inferred']}")
        print(f"  establishes: {out['establishes']}")
        print(f"  does not establish: {out['does_not_establish']}")
        for ask in out["demonstrations"]:
            print(f"  asked  {ask['task']}  -> {ask['response']}  {ask['basis_ref']}")
        return 0
    if args.command == "list":
        for item in out["alternatives"]:
            print(f"{item['alternative_ref']:<28} {item['kind']:<22} {item['state']}")
        print(f"  {out['count']} alternative(s); gap established: {out['gap_established']}")
        return 0
    print(f"alternatives: {out['alternatives']}")
    for state in STATES:
        print(f"  {state:<32} {out['by_state'][state]}")
    print(f"  tasks never asked: {', '.join(out['tasks_never_asked']) or 'none'}")
    print(f"  gap established: {out['gap_established']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
