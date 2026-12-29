"""PR-21 Reconciliation / closeout (extracted from actuals.py per ADR 26).

Closeout runs are immutable snapshots balancing opening stock against
network movements, off-site accepted/in-transit amounts from the transport
ledger, internal use, documented changes and the retained residual against
an explicit authorised tolerance basis.  Amounts already counted in the
transport ledger are cross-checked, not double-counted.  A partial
movement leaves its remainder explicit (in transit / retained), missing
off-site evidence blocks complete closeout, and ``EXCEPTION_CLOSED`` is
available only under an approved procedure when blockers exist — it never
counts as complete.
"""
from __future__ import annotations

import json
from decimal import Decimal

from . import actuals, auth, cases, transport
from .auth import Actor
from .db import Store
from .errors import validation, missing_basis, concealed_not_found
from .quantities import litres_to_str
from .util import new_id, now_iso, canonical_json, sha256_hex


def _classify_consignment(cons) -> str:
    # Prefix conventions (ADR 26): seeded network movements dispatch as
    # D-NET-* or declare a NETWORK movement basis.  Free text merely
    # mentioning "network" is off-site — substring matching suppressed
    # the off-site evidence blocker.
    dispatch = (cons.get("dispatch_ref") or "").strip().upper()
    basis = (cons.get("movement_basis") or "").strip().upper()
    return "NETWORK" if dispatch.startswith("D-NET") or basis.startswith("NETWORK") \
        else "OFF_SITE"


def _transport_buckets(store: Store, batch_id) -> dict:
    out = {"NETWORK": {"accepted": Decimal(0), "returned": Decimal(0),
                       "rejected": Decimal(0), "declared": Decimal(0),
                       "in_transit": Decimal(0), "receipt_refs": set(),
                       "dispatch_refs": set(), "receipt_count": 0},
           "OFF_SITE": {"accepted": Decimal(0), "returned": Decimal(0),
                        "rejected": Decimal(0), "declared": Decimal(0),
                        "in_transit": Decimal(0), "receipt_refs": set(),
                        "dispatch_refs": set(), "receipt_count": 0}}
    for c in store.q("SELECT * FROM consignments WHERE batch_id=?", (batch_id,)):
        cls = _classify_consignment(dict(c))
        b = out[cls]
        declared = Decimal(c["declared_litres"])
        b["declared"] += declared
        b["dispatch_refs"].add(c["dispatch_ref"])
        acc = ret = rej = Decimal(0)
        for r in store.q("SELECT * FROM consignment_receipts WHERE consignment_id=?",
                         (c["id"],)):
            acc += Decimal(r["accepted_litres"]); ret += Decimal(r["returned_litres"])
            rej += Decimal(r["rejected_litres"])
            b["receipt_refs"].add(r["receipt_ref"]); b["receipt_count"] += 1
        b["accepted"] += acc; b["returned"] += ret; b["rejected"] += rej
        b["in_transit"] += max(declared - (acc + ret + rej), Decimal(0))
    return out


def _closeout_or_404(store: Store, closeout_id) -> dict:
    row = store.q1("SELECT * FROM closeout_runs WHERE id=?", (closeout_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _public_closeout(row: dict) -> dict:
    out = dict(row)
    out["counts_as_complete"] = bool(out["counts_as_complete"])
    out["retained_inferred"] = bool(out["retained_inferred"])
    out["blockers"] = json.loads(out.pop("blockers_json") or "[]")
    out["warnings"] = json.loads(out.pop("warnings_json") or "[]")
    out["buckets"] = json.loads(out.pop("buckets_json") or "{}")
    return out


def create_closeout(store: Store, actor: Actor, batch_id, *, revision_id=None,
                    tolerance_litres_raw=None, tolerance_litres=None,
                    tolerance_percent=None, tolerance_basis_ref="",
                    retained_observed_litres_raw=None, retained_source_ref="",
                    documented_change_litres_raw=None, documented_change_basis_ref="",
                    exception_close=False, exception_procedure_ref="",
                    exception_reason="", exception_accepted_by_person=None) -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    auth.check_action(store, actor, "closeout_exception" if exception_close else "closeout_run",
                      project_id=batch["project_id"])
    if revision_id:
        rev = store.q1("SELECT id FROM batch_revisions WHERE id=? AND batch_id=?",
                       (revision_id, batch_id))
        if not rev:
            raise concealed_not_found()
    if not tolerance_basis_ref or not str(tolerance_basis_ref).strip():
        raise missing_basis("tolerance_basis_ref (authorised tolerance basis)")
    if exception_close and not exception_procedure_ref:
        raise missing_basis("exception_procedure_ref (approved procedure)")
    if exception_accepted_by_person:
        auth.resolve_party_refs(store, exception_accepted_by_person, None,
                                person_field="exception_accepted_by_person",
                                org_field="exception_accepted_by_org")
    opening = Decimal(batch["opening_litres"]) if batch.get("opening_litres") is not None else None
    if tolerance_percent is not None:
        if opening is None:
            raise missing_basis("opening volume for percentage tolerance")
        if isinstance(tolerance_percent, bool):
            raise validation("tolerance_percent must be a number.",
                             field="tolerance_percent")
        try:
            pct = Decimal(str(tolerance_percent).replace(",", ""))
        except Exception:
            raise validation("tolerance_percent must be a number.",
                             field="tolerance_percent")
        if pct < 0:
            raise validation("tolerance_percent cannot be negative.")
        tolerance = opening * pct / Decimal(100)
    else:
        tol_raw = tolerance_litres_raw if tolerance_litres_raw is not None else tolerance_litres
        if tol_raw is None or str(tol_raw).strip() == "":
            # A stated zero tolerance is legitimate; absence is not.
            raise missing_basis("tolerance_litres (or tolerance_percent)")
        tolerance, _, _ = actuals.parse_amount(tol_raw, field="tolerance_litres")

    buckets_t = _transport_buckets(store, batch_id)
    all_refs = set()
    for b in buckets_t.values():
        all_refs |= b["receipt_refs"] | b["dispatch_refs"]
    effective = actuals.effective_executions(store, batch_id)
    def exec_sum(bucket):
        return sum((Decimal(r["quantity_litres"]) for r in effective
                    if r["bucket"] == bucket), Decimal(0))
    def exec_unmatched(bucket):
        return sum((Decimal(r["quantity_litres"]) for r in effective
                    if r["bucket"] == bucket and r["source_ref"] not in all_refs), Decimal(0))
    def exec_matched(bucket):
        return sum((Decimal(r["quantity_litres"]) for r in effective
                    if r["bucket"] == bucket and r["source_ref"] in all_refs), Decimal(0))

    network_exec_total = exec_sum("NETWORK_MOVEMENT")
    network_unmatched = exec_unmatched("NETWORK_MOVEMENT")
    network_matched = exec_matched("NETWORK_MOVEMENT")
    offsite_exec_total = exec_sum("OFF_SITE_ACCEPTED")
    offsite_unmatched = exec_unmatched("OFF_SITE_ACCEPTED")
    offsite_matched = exec_matched("OFF_SITE_ACCEPTED")
    offsite_dispatch_unmatched = exec_unmatched("OFF_SITE_DISPATCHED")
    internal_use = exec_sum("INTERNAL_USE")
    doc_exec_net = Decimal(0)
    has_doc_exec = False
    for r in effective:
        if r["bucket"] == "DOCUMENTED_CHANGE":
            has_doc_exec = True
            doc_exec_net += Decimal(r["quantity_litres"]) if r["direction"] != "incoming" \
                else -Decimal(r["quantity_litres"])
    splits = sum((Decimal(r["allocated_litres"]) for r in store.q(
        "SELECT allocated_litres FROM batch_splits WHERE parent_batch_id=?", (batch_id,))),
        Decimal(0))
    # Documented changes are single-channel (ADR 26): the same change
    # reported as an execution and as direct input must not sum twice.
    input_supplied = (documented_change_litres_raw is not None
                      and str(documented_change_litres_raw).strip() != "")
    if input_supplied and has_doc_exec:
        raise validation("Documented changes were reported both as execution "
                         "reports and as direct input; use one channel per "
                         "closeout.", code="DOCUMENTED_CHANGE_AMBIGUOUS")
    if input_supplied and not (documented_change_basis_ref
                               and str(documented_change_basis_ref).strip()):
        raise missing_basis("documented_change_basis_ref (authorised basis "
                            "for direct documented-change input)")
    input_doc = actuals.optional_amount(documented_change_litres_raw,
                                        "documented_change_litres") or Decimal(0)
    documented_changes = splits + doc_exec_net + input_doc

    network_litres = buckets_t["NETWORK"]["accepted"] + network_unmatched
    offsite_accepted = buckets_t["OFF_SITE"]["accepted"] + offsite_unmatched
    in_transit = sum((b["in_transit"] for b in buckets_t.values()), Decimal(0)) + offsite_dispatch_unmatched
    returned = sum((b["returned"] for b in buckets_t.values()), Decimal(0))
    rejected = sum((b["rejected"] for b in buckets_t.values()), Decimal(0))

    retained_rows = [r for r in effective if r["bucket"] == "RETAINED_OBSERVED"]
    retained_override = actuals.optional_amount(retained_observed_litres_raw,
                                                "retained_observed_litres")
    retained_observed = None
    retained_ref = retained_source_ref or ""
    if retained_override is not None:
        if not retained_ref:
            raise missing_basis("retained_source_ref for retained_observed_litres")
        retained_observed = retained_override
    elif retained_rows:
        # Insertion-latest (ADR 26): stable sort over the
        # insertion-ordered effective list — never a random-ID tiebreak.
        last = sorted(retained_rows, key=lambda r: (r.get("ended_at") or r["started_at"],
                                                    r["created_at"]))[-1]
        retained_observed = Decimal(last["quantity_litres"])
        retained_ref = retained_ref or last["source_ref"] or last["id"]

    blockers: list[dict] = []
    warnings: list[dict] = []
    def block(code, message, amount=None):
        item = {"code": code, "message": message}
        if amount is not None:
            item["litres"] = litres_to_str(amount)
        blockers.append(item)

    expected_retained = None
    unexplained = None
    if opening is None:
        block("OPENING_VOLUME_UNKNOWN", "Opening stock is unknown; the balance cannot be stated.")
    else:
        expected_retained = opening - network_litres - internal_use - offsite_accepted \
            - in_transit - documented_changes
        if expected_retained < 0:
            block("NEGATIVE_RESIDUAL", "Recorded outflows exceed opening stock.", expected_retained)
    if in_transit > 0:
        block("IN_TRANSIT_UNRESOLVED", "Material remains in transit without destination evidence.", in_transit)
    if buckets_t["OFF_SITE"]["declared"] > 0 and buckets_t["OFF_SITE"]["receipt_count"] == 0:
        block("OFFSITE_DESTINATION_EVIDENCE_MISSING",
              "An off-site dispatch has no destination receipt; complete closeout is blocked.",
              buckets_t["OFF_SITE"]["declared"])
    if retained_observed is None:
        block("RETAINED_NOT_OBSERVED",
              "The retained residual is inferred, not observed; complete closeout is blocked.")
    if expected_retained is not None and retained_observed is not None:
        unexplained = expected_retained - retained_observed
        if tolerance is not None and abs(unexplained) > tolerance:
            block("UNEXPLAINED_BEYOND_TOLERANCE",
                  "Unexplained difference exceeds the authorised tolerance.", unexplained)
    if network_matched and abs(network_matched - buckets_t["NETWORK"]["accepted"]) > 0:
        block("NETWORK_CROSSCHECK_MISMATCH",
              "Network execution reports matched to transport refs disagree with the transport ledger.",
              network_matched - buckets_t["NETWORK"]["accepted"])
    if offsite_matched and abs(offsite_matched - buckets_t["OFF_SITE"]["accepted"]) > 0:
        block("OFFSITE_CROSSCHECK_MISMATCH",
              "Off-site execution reports matched to transport refs disagree with the transport ledger.",
              offsite_matched - buckets_t["OFF_SITE"]["accepted"])
    # PR-36: the receiver's record, the rejected material's whereabouts and the
    # statutory waste records are closure facts, not reconciliation decoration.
    # Material that left the gate without a destination record keeps the trip
    # open, and an open trip cannot close completely.
    ledger = transport.reconcile_batch(store, actor, batch_id)
    proof_missing = sum((Decimal(t["unproven_accepted_litres"])
                         for t in ledger["open_trips"]), Decimal(0))
    if proof_missing > 0:
        block("DESTINATION_PROOF_MISSING",
              "Accepted material has no receiver-supplied record; the trip stays "
              "open and complete closeout is blocked.", proof_missing)
    rejected_pending = sum((Decimal(t["rejected_awaiting_disposition_litres"])
                            for t in ledger["open_trips"]), Decimal(0))
    if rejected_pending > 0:
        block("REJECTION_AWAITING_DISPOSITION",
              "Rejected material has no disposition; it is still in custody and "
              "earns no destination credit.", rejected_pending)
    waste_codes = set()
    for trip in ledger["trips"]:
        for code in trip["custody"]["waste"]["codes"]:
            if code not in waste_codes:
                waste_codes.add(code)
                block(code, ("A statutory waste record required by the applicable "
                             "regime is missing or has been substituted."),
                      None)
    if offsite_unmatched > 0:
        warnings.append({"code": "OFFSITE_UNMATCHED_EXECUTION_REPORTS",
                         "message": "Off-site acceptance reported without a transport receipt reference.",
                         "litres": litres_to_str(offsite_unmatched)})
    if expected_retained is not None and retained_observed is not None and abs(unexplained or 0) > 0:
        warnings.append({"code": "UNEXPLAINED_WITHIN_TOLERANCE",
                         "message": "A non-zero difference sits within the authorised tolerance.",
                         "litres": litres_to_str(unexplained)})

    if exception_close and not blockers:
        raise validation("The balance reconciles without blockers; an "
                         "exception closeout is not needed.",
                         code="EXCEPTION_CLOSE_UNNECESSARY")
    retained_litres = retained_observed if retained_observed is not None else expected_retained
    retained_inferred = retained_observed is None
    if exception_close:
        outcome = "EXCEPTION_CLOSED"
    elif blockers:
        outcome = "BLOCKED"
    else:
        outcome = "COMPLETE"
    counts_complete = outcome == "COMPLETE"
    doc_basis = str(documented_change_basis_ref or "").strip()
    buckets = {
        "network_execution_matched_litres": litres_to_str(network_matched),
        "network_execution_unmatched_litres": litres_to_str(network_unmatched),
        "network_execution_total_litres": litres_to_str(network_exec_total),
        "off_site_execution_matched_litres": litres_to_str(offsite_matched),
        "off_site_execution_unmatched_litres": litres_to_str(offsite_unmatched),
        "off_site_execution_total_litres": litres_to_str(offsite_exec_total),
        "splits_documented_litres": litres_to_str(splits),
        "documented_change_executions_litres": litres_to_str(doc_exec_net),
        "documented_change_input_litres": litres_to_str(input_doc),
        "documented_change_basis_ref": doc_basis,
        "retained_source_ref": retained_ref,
        "returned_included_in_retained_basis": True,
        "conversion_version": "quantities-v1 (canonical litres)",
        "unit_family": "volume (litres)",
    }
    digest_src = {
        "batch_id": batch_id, "opening": litres_to_str(opening),
        "network": litres_to_str(network_litres),
        "internal_use": litres_to_str(internal_use),
        "off_site_accepted": litres_to_str(offsite_accepted),
        "in_transit": litres_to_str(in_transit),
        "documented_changes": litres_to_str(documented_changes),
        "documented_change_basis_ref": doc_basis,
        "returned": litres_to_str(returned), "rejected": litres_to_str(rejected),
        "expected_retained": litres_to_str(expected_retained),
        "retained_observed": litres_to_str(retained_observed),
        "unexplained": litres_to_str(unexplained),
        "tolerance": litres_to_str(tolerance), "outcome": outcome,
        "blocker_codes": [b["code"] for b in blockers],
    }
    digest = sha256_hex(canonical_json(digest_src))
    closeout_id = new_id("CLS")
    accepted_by = (exception_accepted_by_person or actor.person_id) if exception_close else None
    accepted_org = actor.acting_org_id if exception_close else None
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO closeout_runs(id,batch_id,revision_id,project_id,outcome,"
            "counts_as_complete,opening_litres,network_litres,internal_use_litres,"
            "off_site_accepted_litres,off_site_dispatched_litres,in_transit_litres,"
            "documented_changes_litres,returned_litres,rejected_litres,"
            "expected_retained_litres,retained_observed_litres,retained_litres,"
            "retained_inferred,unexplained_litres,tolerance_litres,"
            "tolerance_basis_ref,documented_change_basis_ref,blockers_json,warnings_json,buckets_json,"
            "exception_procedure_ref,exception_accepted_by_person,"
            "exception_accepted_by_org,exception_reason,digest,created_by_person,"
            "created_by_org,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (closeout_id, batch_id, revision_id, batch["project_id"], outcome,
             1 if counts_complete else 0, litres_to_str(opening),
             litres_to_str(network_litres), litres_to_str(internal_use),
             litres_to_str(offsite_accepted), litres_to_str(buckets_t["OFF_SITE"]["declared"]),
             litres_to_str(in_transit), litres_to_str(documented_changes),
             litres_to_str(returned), litres_to_str(rejected),
             litres_to_str(expected_retained), litres_to_str(retained_observed),
             litres_to_str(retained_litres), 1 if retained_inferred else 0,
             litres_to_str(unexplained), litres_to_str(tolerance),
             str(tolerance_basis_ref).strip(), doc_basis, json.dumps(blockers, sort_keys=True),
             json.dumps(warnings, sort_keys=True), json.dumps(buckets, sort_keys=True),
             exception_procedure_ref or "", accepted_by, accepted_org,
             exception_reason or "", digest, actor.person_id, actor.acting_org_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action=("EXCEPTION_CLOSEOUT_RECORDED" if exception_close
                                   else "CLOSEOUT_RECORDED"),
                           entity_type="closeout_run", entity_id=closeout_id,
                           payload={"outcome": outcome, "digest": digest,
                                    "blocker_codes": [b["code"] for b in blockers]})
    return get_closeout(store, actor, closeout_id)


def get_closeout(store: Store, actor: Actor, closeout_id) -> dict:
    row = _closeout_or_404(store, closeout_id)
    cases.require_batch_access(store, actor, row["batch_id"])
    return _public_closeout(row)


def list_closeouts(store: Store, actor: Actor, batch_id) -> list:
    cases.require_batch_access(store, actor, batch_id)
    return [_public_closeout(dict(r)) for r in store.q(
        "SELECT * FROM closeout_runs WHERE batch_id=? ORDER BY created_at, rowid",
        (batch_id,))]
