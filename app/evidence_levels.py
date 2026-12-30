"""PR-58: evidence levels as a machine-readable scale (Delivery Plan §01, Gap 4).

The §01 review left two gaps.  PR-57 closed the first — a change of plan as a
first-class outcome.  This closes the second: *evidence levels as a machine-readable
scale instead of prose*.

Today an artefact's standing is spread across a dozen truthful but unconnected facts:

* ``evidence_files.scan_status`` — quarantined / scanned / cleared (PR-10 import review);
* ``evidence_files.review_status`` — pending / in_review / accepted / rejected /
  superseded (the human who verified the extracted fields against the original, ADR 15);
* ``evidence_attestations.status`` — the independent report-level verification of the
  issuer's claim (PR-37), with its certificate, verifier and recognition status;
* ``signed_artefacts.validation_status`` — an externally issued document whose
  identity an independent person verified (PR-38);
* ``deficiencies`` — what is documented as wrong, open or resolved;
* and the PRD's own warning that every evidence row must answer *who supplied it, what
  it refers to, when it became known, which version was used and whether it remains
  disputed* (§05).

Each fact is recorded well.  What was missing is the **scale**: nothing could answer
"what level is this artefact at, and what exactly does that level assert?" without
re-implementing the whole mandatory-evidence test and reading its blocker codes.  That
is what "prose instead of a machine-readable scale" means in practice, and this module
is the scale.

**The rungs name what has been checked, not how good the evidence is.** ``E0_HELD``
says the bytes and their digest are held.  ``E1_CLEARED`` says the import scan cleared
the file.  ``E2_FIELDS_VERIFIED`` says a named person accepted the extracted fields
against the original bytes.  ``E3_ISSUER_SCOPE_VERIFIED`` says an independent verifier
established the issuer's claim at report level (a certificate in date covering the
matrix).  ``E4_EXTERNALLY_SIGNED`` says the artefact carries an externally issued
document whose identity an independent person verified.  Every rung carries what it
**does not** assert as well: no rung asserts that the figures are accurate, and no rung
asserts admissibility or weight — the forum decides those (PRD §10).

**The rungs are a set, not a score.** An artefact can be externally signed and still
have nobody verify its fields (``{E0, E1, E4}``), so the record reports the whole set,
the highest rung, and the *holes* beneath it.  ``meets`` is cumulative — "at least E2"
means E1 and E2 are both established — so a high rung at the top cannot buy past a hole
in the middle.  There is no confidence number and no weighting: an ordinal scale of
checks is the most this product can honestly say.

**Currency is not a rung.** A superseded version keeps its rungs and is history; a
rejected one keeps its rungs and may not be used; a disputed one keeps its rungs with
the open deficiencies named.  The projection reports ``current_use`` and ``disputed``
beside the level rather than folding them into it, because "which version" and "how far
was it checked" are different questions (ADR 15).

**A level is derived from the record, never declared.** There is no table of asserted
grades and no way to type a level in: the projection reads the facts the product already
holds, and names the person and the moment from the audit journal where a person was
involved.  If a rung's fact is absent the rung is absent, and the answer says which
action would establish it (``VERIFY_THE_FIELDS``, ``VERIFY_THE_ISSUER_SCOPE``, …).  A
declared "this is high-quality evidence" is exactly the prose this PR replaces.

**Where a level is load-bearing.** PR-11's policy rules may name a minimum level
(``min_evidence_level``); the ``EVIDENCE_MANDATORY`` evaluator passes it to the evidence
test, which reports ``EVIDENCE_BELOW_REQUIRED_LEVEL`` with the level it saw, the level it
needed and the next action — instead of the answer hiding inside a rationale sentence.
PR-55's §01 register listing carries a per-case ladder, so "evidence available at
decision time" is countable rather than narrated.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import cases
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, validation

#: The boundary, quoted in every answer this module returns.
RULE = ("A level names what has been checked about an artefact, never how good it is: "
        "no level asserts that the figures are accurate or that the evidence is "
        "admissible, and a high rung does not fill a hole beneath it.")

#: The scale, lowest first.  Each rung is established by a fact the product already
#: holds; none of them is typed in by a caller.
LEVELS = ("E0_HELD", "E1_CLEARED", "E2_FIELDS_VERIFIED",
          "E3_ISSUER_SCOPE_VERIFIED", "E4_EXTERNALLY_SIGNED")

RUNGS = {
    "E0_HELD": {
        "rank": 0,
        "asserts": ("The bytes and their digest are held: this is the file that was "
                    "supplied, and it has not been overwritten."),
        "does_not_assert": ("That anything about it has been checked. An E0 artefact "
                            "is a stored file and nothing more."),
        "established_by": "evidence_files.row",
        "next_action": None},
    "E1_CLEARED": {
        "rank": 1,
        "asserts": ("The import scan cleared the file, so it is out of quarantine "
                    "(PR-10 import review)."),
        "does_not_assert": ("That a person has read it, that the issuer is who it "
                            "claims, or that any extracted field is right."),
        "established_by": "evidence_files.scan_status = 'cleared'",
        "next_action": "CLEAR_THE_SCAN"},
    "E2_FIELDS_VERIFIED": {
        "rank": 2,
        "asserts": ("A named person accepted the extracted fields against the "
                    "original bytes (ADR 15)."),
        "does_not_assert": ("That the issuer's claim about scope, accreditation or "
                            "method is true, or that the report's figures are right."),
        "established_by": "evidence_files.review_status = 'accepted'",
        "next_action": "VERIFY_THE_FIELDS"},
    "E3_ISSUER_SCOPE_VERIFIED": {
        "rank": 3,
        "asserts": ("An independent verifier established the issuer's claim at "
                    "report level: a certificate in date whose scope covers the "
                    "reported matrix (PR-37)."),
        "does_not_assert": ("That the figures are accurate, that the method was "
                            "right, or that any other matrix is covered."),
        "established_by": "evidence_attestations.status = 'in_scope'",
        "next_action": "VERIFY_THE_ISSUER_SCOPE"},
    "E4_EXTERNALLY_SIGNED": {
        "rank": 4,
        "asserts": ("An externally issued signed artefact linked to this file has "
                    "had its identity verified by an independent person (PR-38)."),
        "does_not_assert": ("That the document's content was checked, that the "
                            "extracted fields match it, or that it is admissible."),
        "established_by": "signed_artefacts.validation_status = 'verified'",
        "next_action": "VERIFY_THE_SIGNED_ARTEFACT"},
}

#: What the record says about which version is in use.  Not a rung: a superseded
#: report keeps every check it passed and is still history.
CURRENCY = ("CURRENT", "SUPERSEDED", "REJECTED")

#: A positive report-level verification (PR-37's vocabulary).
POSITIVE_SCOPE = "in_scope"


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def scale() -> dict:
    """The scale itself: what each rung asserts, and what it does not."""
    return {"levels": [{"level": name, **RUNGS[name]} for name in LEVELS],
            "currency": list(CURRENCY),
            "rule": RULE,
            "notes": [
                "Rungs are established by recorded facts, never declared.",
                "The rungs are a set: a high rung does not fill a hole beneath it.",
                "No rung asserts accuracy, admissibility or weight."]}


def normalise_level(value) -> str:
    """Accept a level name or its rank; refuse anything the scale does not have."""
    if value is None:
        return ""
    if not isinstance(value, str):
        # A number here would silently mean a rank; the scale is named, so a
        # caller that sends 3 is told which names exist instead of guessing.
        raise validation("The evidence level is not on the scale.",
                         code="EVIDENCE_LEVEL_UNKNOWN", level=value,
                         allowed=list(LEVELS))
    text = value.strip().upper()
    if not text:
        return ""
    if text in RUNGS:
        return text
    if text.isdigit() and int(text) < len(LEVELS):
        return LEVELS[int(text)]
    raise validation("The evidence level is not on the scale.",
                     code="EVIDENCE_LEVEL_UNKNOWN", level=_text(value),
                     allowed=list(LEVELS))


def _audit_lookups(store: Store, evidence_ids: list[str]) -> dict:
    """Who did what, per artefact — from the audit journal, not from memory.

    Statuses are collected rather than only the latest: superseding an accepted
    version moves ``review_status`` to ``superseded``, but the moment somebody
    accepted the fields is still a fact, and the rung records that the check
    happened.  Leaving use moves ``current_use``; it does not rewrite history.
    """
    found: dict[str, dict] = {eid: {"scan": {}, "review": {}} for eid in evidence_ids}
    if not evidence_ids:
        return found
    placeholders = ",".join("?" for _ in evidence_ids)
    rows = store.q(
        f"SELECT actor_person_id, action, entity_id, payload_json, recorded_at "
        f"FROM audit_events WHERE entity_type='evidence_file' AND "
        f"entity_id IN ({placeholders}) AND action IN "
        f"('EVIDENCE_SCAN_STATUS','EVIDENCE_REVIEW_STATUS') "
        f"ORDER BY seq", tuple(evidence_ids))
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        entry = found.setdefault(row["entity_id"], {"scan": {}, "review": {}})
        bucket = "scan" if row["action"] == "EVIDENCE_SCAN_STATUS" else "review"
        status = payload.get("scan_status") if bucket == "scan" \
            else payload.get("review_status")
        if not status:
            continue
        # Keep the *first* time each status was reached: that is when the fact
        # became known, and it is what "when it became known" has to answer.
        entry.setdefault(bucket, {}).setdefault(
            status, {"person_id": row["actor_person_id"], "at": row["recorded_at"],
                     "status": status})
    return found


def _open_deficiencies(store: Store, evidence_id, certificate_ids) -> list[dict]:
    """What is documented as still wrong, on the report or on its certificates.

    A deficiency is preserved forever (PR-37); ``resolved_at`` is what makes one
    closed, so an open one is the artefact's ``disputed`` flag.
    """
    subjects = [("evidence", evidence_id)]
    subjects += [("certificate", cid) for cid in certificate_ids if cid]
    out: list[dict] = []
    for subject_type, subject_id in subjects:
        for item in store.q(
                "SELECT id, code, reason, detail, created_at FROM "
                "evidence_deficiencies WHERE subject_type=? AND subject_id=? AND "
                "resolved_at IS NULL ORDER BY created_at, id",
                (subject_type, subject_id)):
            out.append({"deficiency_id": item["id"], "code": item["code"],
                        "reason": item["reason"], "detail": item["detail"],
                        "subject_type": subject_type, "subject_id": subject_id})
    return out


def _evidence_row(store: Store, evidence_id) -> dict:
    row = store.q1("SELECT * FROM evidence_files WHERE id=?", (_text(evidence_id),))
    if row is None:
        raise concealed_not_found()
    return dict(row)


def level_for(store: Store, actor: Actor, evidence_id, *, audit=None) -> dict:
    """One artefact's level: the rungs established, the holes, and who checked what."""
    ev = _evidence_row(store, evidence_id)
    if ev.get("batch_revision_id"):
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (ev["batch_revision_id"],))
        if rev is None:
            raise concealed_not_found()
        batch = cases.require_batch_access(store, actor, rev["batch_id"])
        project_id = batch["project_id"]
    else:
        project_id = None
    journal = audit if audit is not None else _audit_lookups(store, [ev["id"]])
    trail = journal.get(ev["id"], {})

    attestations = [dict(row) for row in store.q(
        "SELECT * FROM evidence_attestations WHERE evidence_id=? "
        "ORDER BY created_at, id", (ev["id"],))]
    scope_hits = [row for row in attestations if row["status"] == POSITIVE_SCOPE]
    signed_all = [dict(row) for row in store.q(
        "SELECT * FROM signed_artefacts WHERE batch_revision_id=? "
        "ORDER BY created_at, id", (ev["batch_revision_id"] or "",))] \
        if ev["batch_revision_id"] else []
    # Only an artefact *linked to this file* and independently verified counts, so a
    # verified signature on another document cannot lift this one.
    signed = [row for row in signed_all
              if row["evidence_file_id"] == ev["id"]
              and row["validation_status"] == "verified"]

    established: dict[str, dict] = {"E0_HELD": {
        "established": True,
        "by": {"raw_digest": ev["raw_digest"], "media_type": ev["media_type"],
               "file_length": ev["file_length"],
               "immutable_version": ev["immutable_version"]}}}
    scan_seen = trail.get("scan") or {}
    review_seen = trail.get("review") or {}
    cleared = scan_seen.get("cleared") or (
        {"person_id": None, "at": None, "status": ev["scan_status"]}
        if ev["scan_status"] == "cleared" else None)
    if cleared:
        established["E1_CLEARED"] = {"established": True, "by": {
            "scan_status": "cleared", "person_id": cleared["person_id"],
            "at": cleared["at"], "current_status": ev["scan_status"]}}
    accepted = review_seen.get("accepted") or (
        {"person_id": None, "at": None, "status": ev["review_status"]}
        if ev["review_status"] == "accepted" else None)
    if accepted:
        established["E2_FIELDS_VERIFIED"] = {"established": True, "by": {
            "review_status": "accepted", "person_id": accepted["person_id"],
            "at": accepted["at"], "current_status": ev["review_status"]}}
    if scope_hits:
        best = scope_hits[-1]
        established["E3_ISSUER_SCOPE_VERIFIED"] = {"established": True, "by": {
            "attestation_id": best["id"], "certificate_id": best["certificate_id"],
            "matrix_reported": best["matrix_reported"],
            "as_of": best["as_of"], "as_of_basis": best["as_of_basis"],
            "recognition_status": best["recognition_status"],
            "person_id": best["verified_by"], "at": best["created_at"]}}
    if signed:
        best = signed[-1]
        established["E4_EXTERNALLY_SIGNED"] = {"established": True, "by": {
            "signed_artefact_id": best["id"],
            "artefact_kind": best["artefact_kind"],
            "issuer_org_id": best["issuer_org_id"],
            "provider_ref": best["provider_ref"],
            "person_id": best["validated_by_person"],
            "at": best["validated_at"]}}

    rungs = [name for name in LEVELS if name in established]
    highest = rungs[-1] if rungs else "E0_HELD"
    holes = [name for name in LEVELS[:LEVELS.index(highest) + 1]
             if name not in established]
    higher = [name for name in LEVELS[LEVELS.index(highest) + 1:]]
    next_rung = higher[0] if higher else None
    next_action = (RUNGS[holes[0]]["next_action"] if holes
                   else RUNGS[next_rung]["next_action"] if next_rung else None)

    successor = store.q1("SELECT id FROM evidence_files WHERE supersedes_id=? "
                         "LIMIT 1", (ev["id"],))
    if ev["review_status"] == "superseded":
        current_use = "SUPERSEDED"
    elif ev["review_status"] == "rejected":
        current_use = "REJECTED"
    else:
        current_use = "CURRENT"
    deficiencies = _open_deficiencies(
        store, ev["id"], [row["certificate_id"] for row in attestations])
    usable = (current_use == "CURRENT" and "E1_CLEARED" in established
              and "E2_FIELDS_VERIFIED" in established and not deficiencies)
    why_not = []
    if current_use != "CURRENT":
        why_not.append(f"the version is {current_use.lower()}")
    if "E1_CLEARED" not in established:
        why_not.append(f"the file is {ev['scan_status']}")
    if "E2_FIELDS_VERIFIED" not in established:
        why_not.append(f"no person has accepted its fields "
                       f"({ev['review_status']})")
    if deficiencies:
        why_not.append(f"{len(deficiencies)} open deficienc"
                       f"{'y' if len(deficiencies) == 1 else 'ies'}")

    return {
        "evidence_id": ev["id"],
        "project_id": project_id,
        "batch_revision_id": ev["batch_revision_id"],
        "issuer": ev["issuer"],
        "report_id": ev["report_id"],
        "level": highest,
        "rank": RUNGS[highest]["rank"],
        "rungs": rungs,
        "established": {name: {**established[name],
                               **{key: RUNGS[name][key] for key in
                                  ("asserts", "does_not_assert")}}
                        for name in rungs},
        "holes": holes,
        "next_rung": next_rung,
        "next_action": next_action,
        "current_use": current_use,
        "superseded_by_evidence_id": successor["id"] if successor else None,
        "disputed": bool(deficiencies),
        "deficiencies": deficiencies,
        "usable_by_rules": usable,
        "why_not_usable": why_not,
        "signed_artefacts": [
            {"signed_artefact_id": row["id"], "artefact_kind": row["artefact_kind"],
             "validation_status": row["validation_status"],
             "evidence_file_id": row["evidence_file_id"],
             "counts_for_this_file": any(inner["id"] == row["id"]
                                         for inner in signed)}
            for row in signed_all],
        "asserts": RUNGS[highest]["asserts"],
        "does_not_assert": RUNGS[highest]["does_not_assert"],
        "levels_above": higher,
        "changes_status": False,
        "decides": False,
        "rule": RULE,
    }


def meets(rungs, minimum) -> dict:
    """Does a set of rungs satisfy "at least this level"?

    Cumulative on purpose: "at least E2" needs E1 and E2 both established, so the top
    rung cannot buy past a hole beneath it.
    """
    wanted = normalise_level(minimum)
    if not wanted:
        return {"required": "", "satisfied": True, "missing": [], "next_action": None}
    index = LEVELS.index(wanted)
    needed = LEVELS[:index + 1]
    missing = [name for name in needed if name not in set(rungs)]
    return {
        "required": wanted,
        "satisfied": not missing,
        "missing": missing,
        "next_action": RUNGS[missing[0]]["next_action"] if missing else None,
    }


def ladder(store: Store, actor: Actor, batch_id, *, revision_id=None) -> dict:
    """A case's evidence on the scale: what reaches which rung, and what does not."""
    batch = cases.require_batch_access(store, actor, _text(batch_id))
    if revision_id:
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=? AND batch_id=?",
                       (_text(revision_id), batch["id"]))
        if rev is None:
            raise concealed_not_found()
    else:
        rev = store.q1("SELECT * FROM batch_revisions WHERE batch_id=? AND "
                       "revision_no=?", (batch["id"],
                                         batch["current_revision_no"] or 0))
        if rev is None:
            rev = store.q1("SELECT * FROM batch_revisions WHERE batch_id=? "
                           "ORDER BY revision_no DESC LIMIT 1", (batch["id"],))
    evidence_ids = [row["id"] for row in store.q(
        "SELECT id FROM evidence_files WHERE batch_revision_id=? "
        "ORDER BY created_at, id", (rev["id"],))] if rev else []
    audit = _audit_lookups(store, evidence_ids)
    items = [level_for(store, actor, eid, audit=audit) for eid in evidence_ids]
    by_level: dict[str, int] = {name: 0 for name in LEVELS}
    by_current_use: dict[str, int] = {name: 0 for name in CURRENCY}
    rung_counts: dict[str, int] = {name: 0 for name in LEVELS}
    for item in items:
        by_level[item["level"]] += 1
        by_current_use[item["current_use"]] += 1
        for rung in item["rungs"]:
            rung_counts[rung] += 1
    holes = sum(1 for item in items if item["holes"])
    disputed = [item["evidence_id"] for item in items if item["disputed"]]
    usable = [item["evidence_id"] for item in items if item["usable_by_rules"]]
    return {
        "batch_id": batch["id"], "project_id": batch["project_id"],
        "revision_id": rev["id"] if rev else None,
        "evidence": items, "count": len(items),
        "by_level": by_level, "reached": rung_counts,
        "by_current_use": by_current_use,
        "unrecorded": {
            "not_cleared": len(items) - rung_counts["E1_CLEARED"],
            "fields_unverified": len(items) - rung_counts["E2_FIELDS_VERIFIED"],
            "scope_unverified": len(items) - rung_counts["E3_ISSUER_SCOPE_VERIFIED"],
            "not_externally_signed": len(items) - rung_counts["E4_EXTERNALLY_SIGNED"],
        },
        "with_holes": holes,
        "disputed": disputed,
        "usable_by_rules": usable,
        "scale": list(LEVELS),
        "changes_status": False,
        "decides": False,
        "rule": RULE,
    }


def level_requirement(store: Store, actor: Actor, evidence_id, minimum) -> dict:
    """The check a policy rule makes: is this artefact at least this level?"""
    projection = level_for(store, actor, evidence_id)
    outcome = meets(projection["rungs"], minimum)
    return {
        "evidence_id": projection["evidence_id"],
        "level": projection["level"],
        "rungs": projection["rungs"],
        "holes": projection["holes"],
        "current_use": projection["current_use"],
        "disputed": projection["disputed"],
        "required_level": outcome["required"],
        "satisfied": outcome["satisfied"],
        "missing": outcome["missing"],
        "next_action": outcome["next_action"],
    }


# --------------------------------------------------------------------- CLI --
def _default_batch(store: Store) -> str:
    row = store.q1("SELECT id FROM batches ORDER BY created_at, id LIMIT 1")
    if row is None:
        raise ApiError(404, "NOT_FOUND", "No case exists in this database.")
    return row["id"]


def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.evidence_levels",
        description="PR-58: the evidence level scale (Delivery Plan §01, Gap 4).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-ASHA-DEMO")
    sub = parser.add_subparsers(dest="command")
    showing = sub.add_parser("show", parents=[common])
    showing.add_argument("--evidence", required=True)
    ladder_parser = sub.add_parser("ladder", parents=[common])
    ladder_parser.add_argument("--batch", default=None)
    sub.add_parser("scale", parents=[common])
    args = parser.parse_args(argv)

    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db or ":memory:")
    seed_demo(store)
    membership = store.q1(
        "SELECT organisation_id FROM memberships WHERE person_id=? AND "
        "status='active' ORDER BY role LIMIT 1", (args.person,))
    if not membership:
        print(f"REFUSED PERSON_UNRESOLVED: {args.person} holds no active "
              f"membership.")
        return 2
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=membership["organisation_id"],
                                     mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    try:
        if args.command == "show":
            out = level_for(store, actor, args.evidence)
        elif args.command == "ladder":
            out = ladder(store, actor, args.batch or _default_batch(store))
        else:
            out = scale()
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command == "scale":
        for rung in out["levels"]:
            print(f"{rung['level']} — {rung['asserts']}")
            print(f"    does not assert: {rung['does_not_assert']}")
        return 0
    if args.command == "show":
        print(f"{out['evidence_id']}  {out['level']}  use={out['current_use']}  "
              f"usable_by_rules={out['usable_by_rules']}")
        print(f"  asserts: {out['asserts']}")
        for hole in out["holes"]:
            print(f"  hole: {hole} — {RUNGS[hole]['asserts']}")
        if out["next_action"]:
            print(f"  next: {out['next_action']}")
        return 0
    print(f"{out['batch_id']}  {out['count']} evidence file(s)  "
          f"usable_by_rules={len(out['usable_by_rules'])}  "
          f"with_holes={out['with_holes']}  disputed={len(out['disputed'])}")
    for name in LEVELS:
        print(f"  {name}: {out['by_level'][name]}")
    for name, count in out["unrecorded"].items():
        print(f"  unrecorded {name}: {count}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
