"""PR-46, G5: the next project — what was delivered, what it cost in effort, what
it realised, and the policy the next project will run under.

The PRD's G5 row asks the Buyer and the receiving reviewer to attest:

    G5, next project — Buyer and receiving reviewer — Exact case counts by
    participation mode, measured burden, price realised and the next project's
    new policy approval.

...together with the rule that governs the whole row:

    Run A14–A21 with every affected release and before activating a new state or
    materially different receiver.  A new project may reuse data structures and
    fixture logic.  It may not inherit a prior site's discharge permissions.

Four items, and each one is a claim that is easy to dilute:

* **`case_counts_by_participation_mode`** — exact whole-number counts per mode,
  reconciled with the cases themselves, with an uploaded artefact named as
  excluded rather than quietly counted (A21, PR-40).
* **`measured_burden`** — minutes *measured* per organisation per case, with the
  waiting recorded beside the effort and left out of it.  A burden that was
  estimated is not a measurement, and a case with no measurement is a gap rather
  than a zero.
* **`price_realised`** — what the counted cases actually earned under a term that
  was in force *before* they were delivered.  A price agreed after the result is a
  negotiation against a result, and a project with nothing counted reports `null`
  for what it realised rather than zero.
* **`next_project_policy_approval`** — the next project is a *different* project,
  it inherited structure and no discharge permission, and the policy it will run
  under is active and was approved by somebody other than its author.

G5 follows G4's rule: an item that examined nothing is reported in
`nothing_checked` and does not block.  A project with no case has no delivery
whose burden could be measured, and a project with nothing counted has nothing
realised — saying so is the observation.  What blocks is a claim the observation
watched fail.
"""
import json

from decimal import Decimal, InvalidOperation

from . import decision_record, discovery, field, policies
from .auth import Actor
from .db import Store
from .errors import ApiError, validation
from .util import iso_z, new_id, now_dt, now_iso

#: The four G5 items, in the gate's order.  `GATES["G5"]["items"]` must equal this.
G5_ITEMS = ("case_counts_by_participation_mode", "measured_burden",
            "price_realised", "next_project_policy_approval")

VERDICTS = ("PASS", "FAIL", "NOTHING_TO_CHECK")

#: How a price is realised.  `PER_CASE` charges each counted case once; `PER_KL`
#: charges the volume on the counted revision, in kL as the case was declared.
PRICE_BASES = ("PER_CASE", "PER_KL")

#: The two sides whose effort the delivery plan compares.  A baseline is declared
#: per organisation *with its role*, so the target that applies to it is the one
#: its role carries rather than one inferred from who the organisation is.
BURDEN_ROLES = ("contractor", "utility")

#: Delivery Plan, staff-burden row: "Median contractor effort falls 20% or more.
#: Utility median rises by at most five minutes."  The pilot's targets, carried as
#: data with their source, not as this module's opinion.
BURDEN_TARGETS = {
    "contractor": {"metric": "median_reduction", "value": 0.20,
                   "source": "Delivery Plan, staff burden (fictional pilot)"},
    "utility": {"metric": "max_rise_minutes", "value": 5.0,
                "source": "Delivery Plan, staff burden (fictional pilot)"},
}

#: A14–A21, the acceptances a new project must run again before its own release.
RERUN_ACCEPTANCES = ("A14", "A15", "A16", "A17", "A18", "A19", "A20", "A21")


# --------------------------------------------------------------------- helpers --
def _project(store: Store, actor: Actor, project_id) -> dict:
    return discovery._project(store, actor, project_id)


def _require_write(store: Store, actor: Actor, project_id) -> None:
    """Recording the closeout observation needs the assessment grant: the buyer's
    office is measuring what it got, not acting on a case."""
    from . import auth
    auth.check_action(store, actor, "assessment_run", project_id=project_id)


def _require_read(store: Store, actor: Actor, project_id) -> None:
    from . import auth
    auth.check_action(store, actor, "search", project_id=project_id)


def _check(name, ok, detail="", *, subject=None, skipped=False, extra=None) -> dict:
    return {"name": name, "ok": bool(ok), "detail": str(detail or ""),
            "subject": subject, "skipped": bool(skipped), **(extra or {})}


def _verdict(checks) -> str:
    if any(not check["ok"] and not check["skipped"] for check in checks):
        return "FAIL"
    if all(check["skipped"] for check in checks):
        return "NOTHING_TO_CHECK"
    return "PASS"


def _whole(value, label, *, allow_zero=True) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise validation(f"{label} must be a whole number of minutes.",
                         code="INVALID_MINUTES", field=label, value=value)
    if number < 0 or (number == 0 and not allow_zero):
        raise validation(f"{label} must be greater than zero.",
                         code="INVALID_MINUTES", field=label, value=number)
    return number


def _money(value) -> Decimal:
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError, TypeError, ValueError):
        raise validation("The price must be a decimal amount in rupees.",
                         code="INVALID_PRICE", value=value)
    if not amount.is_finite() or amount <= 0:
        raise validation("The price must be a positive amount in rupees.",
                         code="INVALID_PRICE", value=str(value))
    if -amount.as_tuple().exponent > 2:
        raise validation("The price may carry at most two decimal places (paise).",
                         code="INVALID_PRICE", value=str(value))
    return amount


def _inr(amount) -> str:
    return str(Decimal(amount).quantize(Decimal("0.01")))


def _median(values) -> float | None:
    values = sorted(value for value in values if value is not None)
    if not values:
        return None
    middle = len(values) // 2
    if len(values) % 2:
        return float(values[middle])
    return round((values[middle - 1] + values[middle]) / 2.0, 2)


# ------------------------------------------------------- the commercial basis --
def declare_terms(store: Store, actor: Actor, *, project_id, next_project_id,
                  policy_version_id, price_basis, price_amount_inr,
                  price_basis_ref, receiver_mode="", baselines=None,
                  baseline_ref="") -> dict:
    """Declare the basis G5 is judged against: what the next project pays, which
    project it is, which approved policy governs it, and what today's effort was.

    A version supersedes the one before it, so a term cannot be edited into
    retrospect: the version in force when a case was delivered is the one that
    prices it.
    """
    _project(store, actor, project_id)
    _require_write(store, actor, project_id)
    next_project_id = str(next_project_id or "").strip()
    if not next_project_id:
        raise validation("The next project must be named.", code="MISSING_BASIS",
                         field="next_project_id")
    if next_project_id == project_id:
        raise validation(
            "The next project cannot be the project being closed; a new project "
            "is a different site, not this one renamed.",
            code="NEXT_PROJECT_IS_CURRENT", project_id=project_id)
    if store.q1("SELECT id FROM projects WHERE id=?", (next_project_id,)) is None:
        raise validation("The next project is not a project on this platform.",
                         code="NEXT_PROJECT_UNKNOWN",
                         next_project_id=next_project_id)
    policy_version_id = str(policy_version_id or "").strip()
    if not policy_version_id:
        raise validation("The next project's policy version must be named.",
                         code="MISSING_BASIS", field="policy_version_id")
    policy = policies._policy_or_404(store, policy_version_id)
    basis = str(price_basis or "").strip().upper()
    if basis not in PRICE_BASES:
        raise validation("price_basis is not recognised.",
                         code="PRICE_BASIS_UNKNOWN", allowed=list(PRICE_BASES))
    amount = _money(price_amount_inr)
    if not str(price_basis_ref or "").strip():
        raise validation(
            "An agreed price must cite the agreement it comes from; a bare number "
            "is not a commercial term.", code="MISSING_BASIS",
            field="price_basis_ref")
    mode = str(receiver_mode or "").strip()
    if not mode:
        raise validation(
            "The next project's receiver mode must be named: activating a "
            "materially different receiver is one of the three events that "
            "require A14–A21 again.", code="MISSING_BASIS", field="receiver_mode")
    clean = []
    for entry in baselines or []:
        entry = entry if isinstance(entry, dict) else {}
        organisation_id = str(entry.get("organisation_id") or "").strip()
        role = str(entry.get("role") or "").strip().lower()
        if not organisation_id:
            raise validation("A baseline must name its organisation.",
                             code="MISSING_BASIS",
                             field="baselines[].organisation_id")
        if role not in BURDEN_ROLES:
            raise validation("A baseline's role is contractor or utility.",
                             code="BURDEN_ROLE_UNKNOWN",
                             allowed=list(BURDEN_ROLES))
        if store.q1("SELECT id FROM organisations WHERE id=?",
                    (organisation_id,)) is None:
            raise validation("A baseline names an organisation that is unknown.",
                             code="ORGANISATION_UNKNOWN",
                             organisation_id=organisation_id)
        clean.append({"organisation_id": organisation_id, "role": role,
                      "median_minutes": _whole(entry.get("median_minutes"),
                                               "baselines[].median_minutes"),
                      "basis_ref": str(entry.get("basis_ref") or "").strip()})
    if clean and not str(baseline_ref or "").strip():
        raise validation("A baseline must cite the measurement it rests on.",
                         code="MISSING_BASIS", field="baseline_ref")
    term_id = new_id("NPT")
    with store.tx() as conn:
        previous = store.q1(
            "SELECT id FROM next_project_terms WHERE project_id=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1", (project_id,))
        conn.execute(
            "INSERT INTO next_project_terms(id,project_id,next_project_id,"
            "policy_version_id,policy_key,receiver_mode,price_basis,"
            "price_amount_inr,price_basis_ref,baselines_json,baseline_ref,"
            "declared_by_person,supersedes_id,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (term_id, project_id, next_project_id, policy["id"],
             policy["policy_key"], mode, basis, _inr(amount),
             str(price_basis_ref).strip(), json.dumps(clean, sort_keys=True),
             str(baseline_ref or "").strip(), actor.person_id,
             previous["id"] if previous else None, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="NEXT_PROJECT_TERMS_DECLARED",
            entity_type="next_project_terms", entity_id=term_id,
            payload={"next_project_id": next_project_id,
                     "policy_version_id": policy["id"], "price_basis": basis,
                     "price_amount_inr": _inr(amount), "baselines": len(clean)})
    return _terms_view(store.q1("SELECT * FROM next_project_terms WHERE id=?",
                                (term_id,)))


def _terms_view(row) -> dict:
    row = dict(row)
    return {"terms_id": row["id"], "project_id": row["project_id"],
            "next_project_id": row["next_project_id"],
            "policy_version_id": row["policy_version_id"],
            "policy_key": row["policy_key"],
            "receiver_mode": row["receiver_mode"],
            "price_basis": row["price_basis"],
            "price_amount_inr": row["price_amount_inr"],
            "price_basis_ref": row["price_basis_ref"],
            "baselines": json.loads(row["baselines_json"] or "[]"),
            "baseline_ref": row["baseline_ref"],
            "declared_by_person": row["declared_by_person"],
            "supersedes": row["supersedes_id"],
            "created_at": row["created_at"],
            "never_grants_permission": (
                "Agreeing a price does not authorise a case: a term is a "
                "commercial basis, not a discharge permission.")}


def current_terms(store: Store, project_id):
    if not project_id:
        return None
    row = store.q1(
        "SELECT * FROM next_project_terms WHERE project_id=? "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (project_id,))
    return _terms_view(row) if row is not None else None


# --------------------------------------------------------- measured burden ----
def record_burden(store: Store, actor: Actor, *, project_id, batch_id,
                  organisation_id, role, active_minutes, waiting_minutes=0,
                  revisions=1, basis_ref="", note="") -> dict:
    """Record how much *active* staff effort one case took one organisation.

    Waiting is recorded, because the delivery plan excludes it from the effort
    figure and a measurement that cannot say how long it waited cannot show what
    it left out.
    """
    _project(store, actor, project_id)
    _require_write(store, actor, project_id)
    if store.q1("SELECT id FROM batches WHERE id=? AND project_id=?",
                (batch_id, project_id)) is None:
        raise validation("The case is not one of this project's cases.",
                         code="CASE_NOT_IN_PROJECT", batch_id=batch_id)
    organisation_id = str(organisation_id or "").strip()
    if not organisation_id:
        raise validation("A measurement must name the organisation whose effort "
                         "it measured.", code="MISSING_BASIS",
                         field="organisation_id")
    if store.q1("SELECT id FROM organisations WHERE id=?",
                (organisation_id,)) is None:
        raise validation("That organisation is unknown.",
                         code="ORGANISATION_UNKNOWN",
                         organisation_id=organisation_id)
    role = str(role or "").strip().lower()
    if role not in BURDEN_ROLES:
        raise validation("The burdening role is contractor or utility.",
                         code="BURDEN_ROLE_UNKNOWN", allowed=list(BURDEN_ROLES))
    active = _whole(active_minutes, "active_minutes", allow_zero=False)
    waiting = _whole(waiting_minutes, "waiting_minutes")
    rework = _whole(revisions, "revisions", allow_zero=False)
    if not str(basis_ref or "").strip():
        raise validation(
            "A measurement must cite how it was taken (a time log, an export); a "
            "number with no basis is an estimate.", code="MISSING_BASIS",
            field="basis_ref")
    mode = field.mode_for(field._batch_facts(store, batch_id))
    measurement_id = new_id("BUR")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO burden_measurements(id,project_id,batch_id,"
            "organisation_id,role,participation_mode,active_minutes,"
            "waiting_minutes,revisions,basis_ref,note,measured_by_person,"
            "measured_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (measurement_id, project_id, batch_id, organisation_id, role, mode,
             active, waiting, rework, str(basis_ref).strip(), str(note or ""),
             actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="BURDEN_MEASURED",
            entity_type="batch", entity_id=batch_id,
            payload={"measurement_id": measurement_id,
                     "organisation_id": organisation_id, "role": role,
                     "active_minutes": active, "waiting_minutes": waiting,
                     "participation_mode": mode})
    return _measurement_view(store.q1(
        "SELECT * FROM burden_measurements WHERE id=?", (measurement_id,)))


def _measurement_view(row) -> dict:
    row = dict(row)
    return {"measurement_id": row["id"], "project_id": row["project_id"],
            "batch_id": row["batch_id"],
            "organisation_id": row["organisation_id"], "role": row["role"],
            "participation_mode": row["participation_mode"],
            "active_minutes": row["active_minutes"],
            "waiting_minutes": row["waiting_minutes"],
            "revisions": row["revisions"], "basis_ref": row["basis_ref"],
            "note": row["note"],
            "measured_by_person": row["measured_by_person"],
            "measured_at": row["measured_at"]}


def burden_measurements(store: Store, actor: Actor, project_id) -> list:
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    return [_measurement_view(row) for row in store.q(
        "SELECT * FROM burden_measurements WHERE project_id=? "
        "ORDER BY measured_at, id", (project_id,))]


# ------------------------------------------------------------------ the case --
def _cases(store: Store, actor: Actor, project_id) -> dict:
    return field.participation(store, actor, project_id)


def _counted_cases(cases: dict) -> list:
    """A case earns a price only when it was jointly signed: a case nobody
    authorised is not a delivery, and it is named rather than charged."""
    return [row for row in cases["items"] if row["mode"] == "jointly_signed"]


def _case_kl(store: Store, revision_id) -> Decimal | None:
    if not revision_id:
        return None
    row = store.q1("SELECT requested_litres FROM batch_quantities WHERE "
                   "revision_id=?", (revision_id,))
    if row is None or row["requested_litres"] in (None, ""):
        return None
    try:
        litres = Decimal(str(row["requested_litres"]))
    except (InvalidOperation, ValueError):
        return None
    return (litres / Decimal(1000)).quantize(Decimal("0.001"))


# ---------------------------------------------------------------- the items ---
def _count_checks(cases: dict) -> list:
    counts = cases["counts"]
    modes = [mode for mode, _ in field.PARTICIPATION_MODES]
    return [
        _check("every_participation_mode_is_counted",
               all(mode in counts for mode in modes),
               ", ".join(f"{mode}={counts.get(mode)}" for mode in modes),
               extra={"counts": {mode: counts.get(mode) for mode in modes}}),
        _check("the_modes_sum_to_the_project_cases",
               sum(counts.get(mode) or 0 for mode in modes)
               == cases["performance"]["cases"] == len(cases["items"]),
               f"{sum(counts.get(mode) or 0 for mode in modes)} counted of "
               f"{len(cases['items'])} cases"),
        _check("each_count_reconciles_with_the_cases_themselves",
               all(counts.get(mode) == sum(1 for row in cases["items"]
                                           if row["mode"] == mode)
                   for mode in modes),
               "every mode count equals the cases carrying that mode"),
        _check("an_uploaded_artefact_is_named_and_not_counted",
               all(entry["counted"] is False
                   for entry in cases["excluded_artefacts"])
               and cases["excluded_upload_count"]
               == len(cases["excluded_artefacts"]),
               f"{cases['excluded_upload_count']} uploaded artefact(s) recorded "
               f"as evidence, none as a joint act"),
    ]


def _burden_checks(store: Store, project_id, cases, terms) -> list:
    measurements = [dict(row) for row in store.q(
        "SELECT * FROM burden_measurements WHERE project_id=? "
        "ORDER BY measured_at, id", (project_id,))]
    case_ids = {row["batch_id"] for row in cases["items"]}
    measured_ids = {row["batch_id"] for row in measurements}
    if not case_ids:
        return [_check("a_case_was_measured_for_effort", True,
                       "The project holds no case, so no effort was spent to "
                       "measure.", subject=None, skipped=True)]
    checks = [
        _check("a_case_was_measured_for_effort", bool(measurements),
               f"{len(measurements)} measurement(s) over {len(measured_ids)} "
               f"case(s)"),
        # An abstention is in the denominator: a case nobody signed still cost
        # somebody time, and dropping it is how a burden figure improves itself.
        _check("every_case_carries_a_measurement_including_the_abstentions",
               case_ids <= measured_ids,
               "unmeasured: " + (", ".join(sorted(case_ids - measured_ids))
                                 or "none")),
        _check("every_measurement_rests_on_a_basis_and_a_person",
               all(row["basis_ref"] for row in measurements)
               and all(row["measured_by_person"] for row in measurements),
               f"{sum(1 for row in measurements if not row['basis_ref'])} "
               f"measurement(s) without a basis"),
        _check("no_measurement_claims_effort_it_did_not_spend",
               all(row["active_minutes"] > 0 for row in measurements),
               f"{sum(1 for row in measurements if row['active_minutes'] <= 0)} "
               f"recording no active time"),
    ]
    by_org = {}
    for row in measurements:
        by_org.setdefault(row["organisation_id"], []).append(row)
    medians = {}
    for org_id, rows in by_org.items():
        active = _median([row["active_minutes"] for row in rows])
        with_waiting = _median([row["active_minutes"] + row["waiting_minutes"]
                                for row in rows])
        medians[org_id] = {"organisation_id": org_id,
                           "measurements": len(rows),
                           "median_active_minutes": active,
                           "median_including_waiting": with_waiting,
                           "waiting_minutes_excluded": sum(row["waiting_minutes"]
                                                           for row in rows),
                           "roles": sorted({row["role"] for row in rows})}
    # The published figure has to be the active-time figure.  Recomputing it from
    # the rows is what makes the exclusion checkable: were the code to publish the
    # median including waiting, the two numbers would part company here.
    recomputed = {org_id: _median([row["active_minutes"] for row in rows])
                  for org_id, rows in by_org.items()}
    publishes_active = all(
        entry["median_active_minutes"] == recomputed[org_id]
        and entry["median_active_minutes"] <= entry["median_including_waiting"]
        for org_id, entry in medians.items())
    checks.append(_check(
        "the_effort_figure_is_active_time_and_the_waiting_is_beside_it",
        publishes_active,
        ", ".join(f"{entry['organisation_id']}: {entry['median_active_minutes']} "
                  f"min active, {entry['median_including_waiting']} min if waiting "
                  f"were counted ({entry['waiting_minutes_excluded']} min waiting "
                  f"excluded)" for entry in medians.values())
        or "no measurement to report"))
    # The targets apply only where a baseline was declared, and the role on the
    # baseline decides which target applies to it.
    declared = (terms or {}).get("baselines") or []
    comparison = []
    for baseline in declared:
        entry = medians.get(baseline["organisation_id"])
        if entry is None:
            comparison.append({**baseline, "measured_minutes": None,
                               "target_met": False,
                               "reason": "no measurement for this organisation"})
            continue
        target = BURDEN_TARGETS[baseline["role"]]
        measured = entry["median_active_minutes"]
        change = round(measured - baseline["median_minutes"], 2)
        if target["metric"] == "median_reduction":
            hurdle_minutes = round(baseline["median_minutes"]
                                   * (1 - target["value"]), 2)
            met = measured <= hurdle_minutes
            hurdle = (f"median must fall to {hurdle_minutes} min or less "
                      f"({int(target['value'] * 100)}% below "
                      f"{baseline['median_minutes']})")
        else:
            ceiling = round(baseline["median_minutes"] + target["value"], 2)
            met = measured <= ceiling
            hurdle = (f"median must rise by no more than {target['value']} min "
                      f"(ceiling {ceiling})")
        comparison.append({"organisation_id": baseline["organisation_id"],
                           "role": baseline["role"],
                           "baseline_minutes": baseline["median_minutes"],
                           "measured_minutes": measured,
                           "change_minutes": change,
                           "change_pct": (round(change / baseline["median_minutes"], 4)
                                          if baseline["median_minutes"] else None),
                           "target": target, "hurdle": hurdle,
                           "target_met": met, "reason": ""})
    if not declared:
        checks.append(_check(
            "each_declared_burden_target_is_met", True,
            "No baseline is declared for this project, so there is no target to "
            "compare a measurement against; the comparison is null, not zero.",
            skipped=True, extra={"comparison": []}))
    else:
        checks.append(_check(
            "each_declared_burden_target_is_met",
            all(item["target_met"] for item in comparison),
            "; ".join(
                (f"{item['role']} {item['organisation_id']}: "
                 f"{item['measured_minutes']} vs {item['baseline_minutes']} min — "
                 f"{item['hurdle']}" if item["measured_minutes"] is not None
                 else f"{item['organisation_id']}: {item['reason']}")
                for item in comparison),
            extra={"comparison": comparison}))
    for check in checks:
        check.setdefault("medians", medians)
    return checks


def _price_checks(store: Store, terms, cases) -> list:
    counted = _counted_cases(cases)
    if terms is None:
        return [_check("a_price_term_is_in_force", False,
                       "No price term has been declared for this project, so "
                       "there is no agreed price for any case to realise."),
                _check("the_agreed_price_names_the_agreement_it_comes_from", False,
                       "no term, no agreement to cite")]
    checks = [
        _check("a_price_term_is_in_force", True,
               f"{terms['price_basis']} {terms['price_amount_inr']} INR per "
               f"{'case' if terms['price_basis'] == 'PER_CASE' else 'kL'}",
               subject=terms["terms_id"]),
        _check("the_agreed_price_names_the_agreement_it_comes_from",
               bool(terms["price_basis_ref"]),
               terms["price_basis_ref"] or "no agreement reference"),
    ]
    rate = Decimal(terms["price_amount_inr"])
    per_case, shortages = [], []
    for row in counted:
        units = (Decimal(1) if terms["price_basis"] == "PER_CASE"
                 else _case_kl(store, row["counted_revision"]))
        if units is None or units <= 0:
            shortages.append(row["batch_id"])
            continue
        per_case.append({"batch_id": row["batch_id"],
                         "counted_revision": row["counted_revision"],
                         "units": str(units),
                         "amount_inr": _inr(units * rate)})
    if not counted:
        checks.append(_check(
            "a_counted_case_has_been_delivered", True,
            "No case has been jointly signed, so nothing has been realised: the "
            "realised amount is null, not zero.", skipped=True))
        checks.append(_check(
            "the_price_was_agreed_before_the_case_was_delivered", True,
            "No counted case, so no delivery to compare the term's date against.",
            skipped=True))
    else:
        # A counted case must be one of *this project's* cases: a case that was
        # counted elsewhere is not a delivery to charge against this project.
        own = {row["batch_id"] for row in cases["items"]}
        delivered = [row for row in counted if row["batch_id"] in own]
        checks.append(_check(
            "a_counted_case_has_been_delivered",
            len(delivered) == len(counted),
            f"{len(delivered)} of {len(counted)} counted case(s) belong to this "
            f"project"))
        sealed = [row["sealed_at"] for row in counted if row["sealed_at"]]
        checks.append(_check(
            "the_price_was_agreed_before_the_case_was_delivered",
            bool(sealed) and terms["created_at"] <= min(sealed),
            f"term declared {terms['created_at']}, first counted case sealed "
            f"{min(sealed) if sealed else 'never'}"))
    checks.append(_check(
        "every_counted_case_has_the_units_the_price_is_charged_in",
        not shortages,
        "cases without a volume: " + (", ".join(shortages) or "none"),
        skipped=not counted))
    checks.append(_check(
        "only_a_jointly_signed_case_is_charged",
        len(per_case) <= len(counted) <= len(cases["items"])
        and len(counted) == len([row for row in cases["items"]
                                 if row["mode"] == "jointly_signed"]),
        f"{len(per_case)} of {len(cases['items'])} cases charged; "
        f"{len(cases['items']) - len(per_case)} named as not counted"))
    realised = (_inr(sum((Decimal(row["amount_inr"]) for row in per_case),
                         Decimal(0))) if per_case else None)
    checks.append(_check(
        "the_realised_amount_exists_only_where_a_case_earned_it",
        (realised is not None) == bool(counted),
        (f"realised {realised} INR over {len(per_case)} case(s)" if realised
         else "nothing counted, so the realised amount is null rather than 0.00"),
        extra={"per_case": per_case, "realised_inr": realised,
               "counted_cases": len(counted)}))
    return checks


def _policy_checks(store: Store, project_id, terms) -> list:
    if terms is None:
        return [_check("the_next_project_is_declared", False,
                       "No terms are declared, so no next project and no policy "
                       "are named.")]
    next_project_id = terms["next_project_id"]
    project_row = store.q1(
        "SELECT id, name, programme, created_at FROM projects WHERE id=?",
        (next_project_id,))
    project = dict(project_row) if project_row is not None else None
    checks = [
        _check("the_next_project_is_declared", project is not None,
               (project or {}).get("name") or "no such project",
               subject=next_project_id),
        _check("the_next_project_is_not_this_one",
               next_project_id != project_id,
               f"{next_project_id} is a different project from {project_id}"),
    ]
    # "A new project may reuse data structures and fixture logic.  It may not
    # inherit a prior site's discharge permissions."  Inheriting would mean the
    # next project carrying something recorded *before it existed* — so the test
    # is not that it is empty forever (it will record its own evidence today), it
    # is that nothing on it predates it and nothing is shared with this project.
    next_created = project["created_at"] if project is not None else now_iso()
    carried = {
        "instruments": store.q1(
            "SELECT COUNT(*) AS n FROM instruments WHERE created_at < ? AND "
            "profile_version_id IN (SELECT v.id FROM authority_profile_versions v "
            "JOIN authority_profiles p ON p.id=v.profile_id WHERE p.project_id=?)",
            (next_created, next_project_id))["n"],
        "standing_determinations": store.q1(
            "SELECT COUNT(*) AS n FROM standing_determinations WHERE "
            "created_at < ? AND project_id=?", (next_created,
                                                next_project_id))["n"],
        "decision_record_rows": store.q1(
            "SELECT COUNT(*) AS n FROM decision_record_rows WHERE created_at < ? "
            "AND project_id=?", (next_created, next_project_id))["n"],
        "signed_artefacts": store.q1(
            "SELECT COUNT(*) AS n FROM signed_artefacts WHERE created_at < ? AND "
            "batch_revision_id IN (SELECT r.id FROM batch_revisions r JOIN "
            "batches b ON b.id=r.batch_id WHERE b.project_id=?)",
            (next_created, next_project_id))["n"],
    }
    shared_instruments = store.q1(
        "SELECT COUNT(*) AS n FROM (SELECT i.issuer_ref, i.source_ref FROM "
        "instruments i JOIN authority_profile_versions v ON "
        "v.id=i.profile_version_id JOIN authority_profiles p ON p.id=v.profile_id "
        "WHERE p.project_id IN (?,?) GROUP BY i.issuer_ref, i.source_ref, "
        "i.printed_valid_from HAVING COUNT(DISTINCT p.project_id) > 1)",
        (project_id, next_project_id))["n"]
    checks.append(_check(
        "the_next_project_inherits_structure_and_no_discharge_permission",
        not any(carried.values()) and shared_instruments == 0,
        ", ".join(f"{key} recorded before the project existed={value}"
                  for key, value in sorted(carried.items()))
        + f", instruments shared with this project={shared_instruments}",
        extra={"inherited": carried,
               "shared_instruments": shared_instruments,
               "next_project_created_at": next_created}))
    policy = store.q1("SELECT * FROM policy_versions WHERE id=?",
                      (terms["policy_version_id"],))
    checks.append(_check(
        "the_next_projects_policy_is_in_force",
        policy is not None and policy["status"] == "active",
        f"{policy['policy_key'] if policy else 'no such policy'} "
        f"v{policy['version_no'] if policy else '?'} "
        f"{policy['status'] if policy else 'absent'}",
        subject=terms["policy_version_id"]))
    checks.append(_check(
        "the_policy_was_approved_by_somebody_other_than_its_author",
        policy is not None and bool(policy["approved_by_person"])
        and policy["approved_by_person"] != policy["created_by_person"],
        (f"created by {policy['created_by_person']}, approved by "
         f"{policy['approved_by_person']}" if policy is not None
         else "no policy to approve"),
        subject=terms["policy_version_id"]))
    checks.append(_check(
        "the_next_projects_receiver_mode_is_named",
        bool(terms["receiver_mode"]),
        terms["receiver_mode"] or "no receiver mode declared"))
    matrix = decision_record.rerun_matrix()
    acceptances = sorted(matrix["acceptances"])
    checks.append(_check(
        "a14_to_a21_are_declared_again_for_the_next_project",
        tuple(acceptances) == RERUN_ACCEPTANCES,
        f"{len(acceptances)} acceptances and {len(matrix['triggers'])} triggers "
        f"carried into the next project's release",
        extra={"acceptances": acceptances,
               "triggers": sorted(matrix["triggers"])}))
    return checks


# ------------------------------------------------------------ the record -----
def _item(item, verdict, checks, *, detail=None) -> dict:
    failed = [check["name"] for check in checks
              if not check["ok"] and not check["skipped"]]
    executed = [check for check in checks if not check["skipped"]]
    return {"item": item, "verdict": verdict, "checked": len(executed),
            "failed": failed, "detail": detail or {}, "checks": checks}


def record_next_project(store: Store, actor: Actor, *, project_id,
                        batch_id=None) -> dict:
    """Observe what the project delivered, and record what G5 would be signed on."""
    _project(store, actor, project_id)
    _require_write(store, actor, project_id)
    terms = current_terms(store, project_id)
    cases = _cases(store, actor, project_id)

    counts = _count_checks(cases)
    items = [_item("case_counts_by_participation_mode", _verdict(counts), counts,
                   detail={"counts": cases["counts"],
                           "summary": cases["summary"],
                           "excluded_artefacts": cases["excluded_artefacts"]})]

    burden = _burden_checks(store, project_id, cases, terms)
    medians = next((check.get("medians") for check in burden
                    if check.get("medians")), {})
    comparison = next((check.get("comparison") for check in burden
                       if check["name"] == "each_declared_burden_target_is_met"),
                      [])
    items.append(_item("measured_burden", _verdict(burden), burden,
                       detail={"medians": medians,
                               "comparison": comparison or [],
                               "measurements": int(store.q1(
                                   "SELECT COUNT(*) AS n FROM burden_measurements "
                                   "WHERE project_id=?", (project_id,))["n"])}))

    price = _price_checks(store, terms, cases)
    order = next((check for check in price
                  if check["name"]
                  == "the_realised_amount_exists_only_where_a_case_earned_it"), {})
    counted = _counted_cases(cases)
    items.append(_item(
        "price_realised", _verdict(price), price,
        detail={"terms_id": (terms or {}).get("terms_id"),
                "basis": (terms or {}).get("price_basis"),
                "amount_inr": (terms or {}).get("price_amount_inr"),
                "counted_cases": len(counted),
                "realised_inr": order.get("realised_inr"),
                "per_case": order.get("per_case") or [],
                "not_counted": [{"batch_id": row["batch_id"], "mode": row["mode"]}
                                for row in cases["items"]
                                if row["mode"] != "jointly_signed"]}))

    policy = _policy_checks(store, project_id, terms)
    inherited = next((check.get("inherited") for check in policy
                      if check["name"] == "the_next_project_inherits_structure_and_"
                                           "no_discharge_permission"), {})
    items.append(_item(
        "next_project_policy_approval", _verdict(policy), policy,
        detail={"next_project_id": (terms or {}).get("next_project_id"),
                "policy_version_id": (terms or {}).get("policy_version_id"),
                "policy_key": (terms or {}).get("policy_key"),
                "receiver_mode": (terms or {}).get("receiver_mode"),
                "inherited": inherited,
                "rerun": sorted(decision_record.rerun_matrix()["acceptances"])}))

    items.sort(key=lambda entry: G5_ITEMS.index(entry["item"]))
    failing = [entry["item"] for entry in items if entry["verdict"] == "FAIL"]
    nothing = [entry["item"] for entry in items
               if entry["verdict"] == "NOTHING_TO_CHECK"]
    complete = not failing
    record_id = new_id("NPR")
    with store.tx() as conn:
        previous = store.q1(
            "SELECT id, version FROM next_project_records WHERE project_id=? AND "
            "superseded_by IS NULL ORDER BY version DESC LIMIT 1", (project_id,))
        version = int(previous["version"]) + 1 if previous else 1
        if previous:
            conn.execute(
                "UPDATE next_project_records SET superseded_by=? WHERE id=?",
                (record_id, previous["id"]))
        conn.execute(
            "INSERT INTO next_project_records(id,project_id,next_project_id,"
            "version,supersedes_id,superseded_by,items_json,failing_items_json,"
            "nothing_checked_json,detail_json,complete,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, project_id, (terms or {}).get("next_project_id"), version,
             previous["id"] if previous else None, None, json.dumps(items),
             json.dumps(failing), json.dumps(nothing),
             json.dumps({"terms_id": (terms or {}).get("terms_id")}),
             1 if complete else 0, actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="NEXT_PROJECT_RECORDED",
            entity_type="next_project_record", entity_id=record_id,
            payload={"version": version, "complete": complete,
                     "failing_items": failing, "nothing_checked": nothing,
                     "counts": cases["counts"],
                     "realised_inr": order.get("realised_inr")})
    return _record_view(store.q1("SELECT * FROM next_project_records WHERE id=?",
                                 (record_id,)))


def _record_view(row) -> dict:
    items = json.loads(row["items_json"] or "[]")
    return {
        "record_id": row["id"],
        "project_id": row["project_id"],
        "next_project_id": row["next_project_id"],
        "version": row["version"],
        "supersedes": row["supersedes_id"],
        "superseded_by": row["superseded_by"],
        "current": row["superseded_by"] is None,
        "items": items,
        "by_item": {entry["item"]: entry for entry in items},
        "failing_items": json.loads(row["failing_items_json"] or "[]"),
        "nothing_checked": json.loads(row["nothing_checked_json"] or "[]"),
        "complete": bool(row["complete"]),
        "recorded_by": row["recorded_by"],
        "recorded_at": row["created_at"],
        "never_grants_permission": (
            "A next-project record reports what a project delivered and what the "
            "next one will run under. It is not a discharge permission for any "
            "case, on this site or the next."),
    }


def _current_record_row(store: Store, project_id):
    """The project's current record, without an access check: the gate resolver
    calls this once the signer's access to the project is established."""
    if not project_id:
        return None
    return store.q1(
        "SELECT * FROM next_project_records WHERE project_id=? AND "
        "superseded_by IS NULL ORDER BY version DESC, created_at DESC LIMIT 1",
        (project_id,))


def current_next_project(store: Store, actor: Actor, project_id):
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    row = _current_record_row(store, project_id)
    return _record_view(row) if row is not None else None


def next_project_history(store: Store, actor: Actor, project_id) -> list:
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    return [_record_view(row) for row in store.q(
        "SELECT * FROM next_project_records WHERE project_id=? "
        "ORDER BY version DESC", (project_id,))]


def next_project_snapshot(store: Store, actor: Actor, project_id) -> dict:
    """What G5 asks for, item by item, and what is outstanding."""
    current = current_next_project(store, actor, project_id)
    terms = current_terms(store, project_id)
    if current is None:
        return {
            "project_id": project_id, "record": None, "history": [], "terms": terms,
            "items": {item: {"item": item, "verdict": "NOT_RUN", "checked": 0,
                             "failed": []} for item in G5_ITEMS},
            "failing_items": list(G5_ITEMS), "nothing_checked": [],
            "complete": False, "next_reviewer": "utility_decision_officer",
            "next_task": {
                "action": "RECORD_WHAT_THE_PROJECT_DELIVERED",
                "satisfied_by": ("a next-project record: exact case counts by "
                                 "participation mode, measured burden, the price "
                                 "realised and the next project's approved policy"),
                "owner_roles": ["utility_decision_officer", "records_officer"]},
            "rule": ("G5 is signed by the buyer and the receiving reviewer; the "
                     "record carries what the project delivered and what the next "
                     "one will run under."),
        }
    return {
        "project_id": project_id,
        "record": current,
        "history": [{"record_id": row["record_id"], "version": row["version"],
                     "superseded_by": row["superseded_by"],
                     "recorded_at": row["recorded_at"]}
                    for row in next_project_history(store, actor, project_id)],
        "terms": terms,
        "items": current["by_item"],
        "failing_items": current["failing_items"],
        "nothing_checked": current["nothing_checked"],
        "complete": current["complete"],
        "next_reviewer": ("utility_decision_officer"
                          if current["failing_items"] else None),
        "next_task": None if current["complete"] else {
            "action": "CLOSE_THE_FAILING_ITEM",
            "failing_items": current["failing_items"],
            "owner_roles": ["utility_decision_officer", "records_officer"]},
        "rule": ("G5 is signed by the buyer and the receiving reviewer; the record "
                 "carries what the project delivered and what the next one will "
                 "run under."),
    }


def g5_evidence(store: Store, actor: Actor, project_id) -> dict:
    """What a G5 signature cites: the record, and the terms it was observed on."""
    snapshot = next_project_snapshot(store, actor, project_id)
    if snapshot["record"] is None:
        raise validation(
            "G5 has no next-project record to cite, so there is nothing to sign.",
            code="G5_RECORD_MISSING", project_id=project_id,
            required_items=list(G5_ITEMS))
    record = snapshot["record"]
    if record["failing_items"]:
        raise validation(
            "The next-project record has failing items; a claim that failed is "
            "work to do, not a result to sign.",
            code="G5_EVIDENCE_INCOMPLETE", project_id=project_id,
            record_id=record["record_id"], failing_items=record["failing_items"],
            owners=["utility_decision_officer", "records_officer"])
    return {
        "project_id": project_id,
        "record_id": record["record_id"],
        "next_project_id": record["next_project_id"],
        "items": [{"item": entry["item"], "ref": record["record_id"],
                   "verdict": entry["verdict"], "checked": entry["checked"]}
                  for entry in record["items"]],
        "nothing_checked": record["nothing_checked"],
        "counts": (record["by_item"]["case_counts_by_participation_mode"]["detail"]
                   .get("counts")),
        "realised_inr": (record["by_item"]["price_realised"]["detail"]
                         .get("realised_inr")),
        "policy_version_id": (record["by_item"]["next_project_policy_approval"]
                              ["detail"].get("policy_version_id")),
        "signers": ["utility_decision_officer", "records_officer"],
        "accountable": "Buyer and receiving reviewer",
        "rule": ("Every G5 item resolves to this record, the counts reconcile with "
                 "the cases, the price is the one that was agreed before delivery, "
                 "and the next project carries no prior discharge permission."),
    }


# ------------------------------------------------------------------- replay ---
def _actor_for(store: Store, person_id: str) -> Actor:  # pragma: no cover
    from . import auth as authsvc
    return authsvc.Actor(
        person_id=person_id,
        display_name=store.q1("SELECT display_name FROM persons WHERE id=?",
                              (person_id,))["display_name"],
        email="",
        acting_org_id=store.q1(
            "SELECT organisation_id FROM memberships WHERE person_id=? AND "
            "status='active' ORDER BY organisation_id",
            (person_id,))["organisation_id"],
        roles={row["role"] for row in store.q(
            "SELECT role FROM memberships WHERE person_id=? AND status='active'",
            (person_id,))},
        mfa_verified=True, session_id="replay")


def _next_policy(store: Store, creator: Actor, approver: Actor,
                 policy_key: str) -> dict:  # pragma: no cover
    """The next project's policy: drafted by one person, approved by another."""
    rules = [{"rule_code": "NEXT-QTY", "clause_ref": "Condition 4 (fictional)",
              "stage": "SUBMISSION", "checklist": "shared",
              "severity": "mandatory", "evaluator_kind": "QUANTITY_PRESENT",
              "required_evidence": "A measured opening quantity.",
              "reason_text": "The next project starts from its own quantities.",
              "resolver": "utility_reviewer", "params": {},
              "test_cases": [{"name": "12 kL opens the case",
                              "expected_outcome": "satisfied"}]}]
    policy = policies.create_policy_version(
        store, creator, policy_key=policy_key, jurisdiction="IN-MH (fictional)",
        instrument_ref="Consent for the next site (fictional)",
        change_reason="Policy for the next project (fictional)", rules=rules)
    policies.submit_for_approval(store, creator, policy["id"])
    return policies.approve_policy(store, approver, policy["id"])


def pr46_replay(store: Store, actor: Actor, project_id=None) -> dict:  # pragma: no cover
    """Replay G5: observe, refuse, agree a basis, measure, sign, supersede."""
    from . import cases, projects, signing, submissions
    from .seed import (ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA, ROHAN,
                       UTIL_ORG)
    project_id = project_id or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    admin = _actor_for(store, FARAH)
    officer = _actor_for(store, MEERA)
    records = _actor_for(store, KABIR)
    reviewer = _actor_for(store, ROHAN)
    preparer = _actor_for(store, ASHA)

    # 1. the project's own delivery: one case that was jointly signed, so there is
    #    a counted case to price and a burden that was actually carried.
    projects.set_party(store, admin, project_id, "ehs_lead", {
        "organisation_id": EPC_ORG,
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    projects.set_party(store, admin, project_id, "consent_holder", {
        "organisation_id": "ORG-DEV-DEMO",
        "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    batch = cases.create_batch(store, preparer, project_id=project_id,
                               opening_litres_raw="12 kL",
                               opening_state="measured")
    revision_id = batch["revisions"][0]["id"]
    cases.set_quantity(store, preparer, revision_id=revision_id, raw="12 kL",
                       state="measured",
                       measurement_source="Tank gauge (fictional)")
    cases.set_declaration_assertion(store, preparer, revision_id=revision_id,
                                    assertion="none")
    submissions.seal_revision(store, preparer, revision_id=revision_id,
                              destination="Utility review desk (fictional)")
    decision = signing.record_decision(
        store, officer, revision_id=revision_id, intent="EXTERNAL_AUTHORISATION",
        issuer_org_id=ISSUER_ORG, external_ref="EXT-G5 (fictional)")
    signing.verify_decision(store, records, decision["id"])

    # 2. the first observation: no basis has been agreed, so there is no price to
    #    realise and no next project to approve.
    refused = None
    try:
        record_next_project(store, admin, project_id=project_id)
        g5_evidence(store, admin, project_id)
    except ApiError as exc:
        refused = {"code": exc.code, "failing_items":
                   list(dict(exc.extra).get("failing_items") or []),
                   "owners": list(dict(exc.extra).get("owners") or [])}

    # 3. the next project: structure reused from this one, permissions not.
    created = decision_record.create_from_template(
        store, admin,
        template=decision_record.structure_template(store, admin, project_id),
        name="Second site (fictional)", programme="IN-MH-TTC-DEMO-2")
    next_project_id = created["project"]["id"]
    next_policy = _next_policy(store, officer, reviewer,
                               "IN-MH-TTC-DEMO-2:COMMISSIONING")

    # 4. the commercial basis: a price agreed today, and today's effort as the
    #    baseline the next project will be measured against.
    terms = declare_terms(
        store, admin, project_id=project_id, next_project_id=next_project_id,
        policy_version_id=next_policy["id"], price_basis="PER_CASE",
        price_amount_inr="1200.00",
        price_basis_ref="Pilot rate card R-2 (fictional)",
        receiver_mode="RECEIVER_LETTER",
        baselines=[{"organisation_id": EPC_ORG, "role": "contractor",
                    "median_minutes": 60,
                    "basis_ref": "Time log TL-1 (fictional)"},
                   {"organisation_id": UTIL_ORG, "role": "utility",
                    "median_minutes": 15,
                    "basis_ref": "Time log TL-1 (fictional)"}],
        baseline_ref="Baseline measured over the pilot's own cases (fictional)")

    # 5. the burden, measured per organisation per case, waiting kept beside it.
    for row in store.q("SELECT id FROM batches WHERE project_id=? ORDER BY id",
                       (project_id,)):
        record_burden(store, admin, project_id=project_id, batch_id=row["id"],
                      organisation_id=EPC_ORG, role="contractor",
                      active_minutes=45, waiting_minutes=20, revisions=2,
                      basis_ref="Time log TL-1 (fictional)")
        record_burden(store, admin, project_id=project_id, batch_id=row["id"],
                      organisation_id=UTIL_ORG, role="utility",
                      active_minutes=12, waiting_minutes=40,
                      basis_ref="Time log TL-1 (fictional)")

    # 6. the second observation, and both accountable roles signing it.
    repaired = record_next_project(store, admin, project_id=project_id)
    evidence_sheet = g5_evidence(store, admin, project_id)
    signatures = []
    for person, role in ((MEERA, "utility_decision_officer"),
                         (KABIR, "records_officer")):
        signatures.append(_sign(store, _actor_for(store, person), project_id,
                                repaired["record_id"], role))

    # 7. a newer observation supersedes the one the gate cited.
    third = record_next_project(store, admin, project_id=project_id)
    stale = None
    try:
        _sign(store, reviewer, project_id, repaired["record_id"],
              "utility_decision_officer", release="REL-G5-STALE")
    except ApiError as exc:
        stale = {"code": exc.code, **dict(exc.extra)}

    counts = repaired["by_item"]["case_counts_by_participation_mode"]["detail"]
    burden = repaired["by_item"]["measured_burden"]["detail"]
    price = repaired["by_item"]["price_realised"]["detail"]
    policy = repaired["by_item"]["next_project_policy_approval"]["detail"]
    checks = {
        "every_g5_item_examined_what_the_project_delivered":
            all(entry["checked"] > 0 for entry in repaired["items"]),
        "the_unagreed_project_refuses_the_signature":
            refused is not None and refused["code"] == "G5_EVIDENCE_INCOMPLETE",
        "the_refusal_names_the_items_that_failed":
            bool(refused and refused.get("failing_items")),
        "every_participation_mode_is_counted_as_a_whole_number":
            all(isinstance(value, int) for value in counts["counts"].values()),
        "the_modes_sum_to_the_cases":
            sum(counts["counts"].values()) == 2,
        "an_uploaded_artefact_is_named_and_not_counted":
            counts["excluded_artefacts"] and not any(
                entry["counted"] for entry in counts["excluded_artefacts"]),
        "the_burden_was_measured_for_both_sides":
            burden["measurements"] >= 4 and len(burden["medians"]) == 2,
        "the_waiting_is_beside_the_effort_and_not_in_it":
            all(entry["waiting_minutes_excluded"] > 0
                for entry in burden["medians"].values())
            and all(entry["median_active_minutes"]
                    < entry["median_including_waiting"]
                    for entry in burden["medians"].values()),
        "the_contractor_median_falls_by_the_agreed_share":
            any(item["role"] == "contractor" and item["target_met"]
                for item in burden["comparison"]),
        "the_utility_median_rises_by_no_more_than_five_minutes":
            any(item["role"] == "utility" and item["target_met"]
                for item in burden["comparison"]),
        "the_price_is_realised_on_a_counted_case":
            price["realised_inr"] == "1200.00" and price["counted_cases"] == 1,
        "the_price_was_agreed_before_delivery":
            terms["created_at"] <= min(
                row["sealed_at"] for row in field.participation(
                    store, officer, project_id)["items"] if row["sealed_at"]),
        "the_next_project_is_a_different_project":
            policy["next_project_id"] == next_project_id != project_id,
        "the_next_project_inherits_no_discharge_permission":
            not any(policy["inherited"].values()),
        "the_next_policy_is_active_and_independently_approved":
            next_policy["status"] == "active"
            and next_policy["approved_by_person"] != next_policy["created_by_person"],
        "a14_to_a21_are_carried_into_the_next_project":
            policy["rerun"] == list(RERUN_ACCEPTANCES),
        "both_accountable_roles_sign_the_record":
            [sig["signer_role"] for sig in signatures]
            == ["utility_decision_officer", "records_officer"]
            and all(sig["evidence_items"] for sig in signatures),
        "the_signature_cites_the_record_not_the_item_names":
            all(entry["ref"] == repaired["record_id"]
                for entry in evidence_sheet["items"]),
        "a_newer_observation_supersedes_the_one_the_gate_cited":
            third["supersedes"] == repaired["record_id"]
            and third["version"] == repaired["version"] + 1,
        "a_gate_may_not_cite_a_superseded_next_project_record":
            stale is not None and stale["code"] == "GATE_EVIDENCE_STALE",
        "a_next_project_record_is_not_a_permission":
            "not a discharge permission" in repaired["never_grants_permission"],
    }
    return {"checks": checks, "record": repaired, "refusal": refused,
            "stale_refusal": stale, "evidence": evidence_sheet,
            "terms": terms, "next_project_id": next_project_id,
            "passed": all(checks.values())}


def _sign(store: Store, actor: Actor, project_id, record_id, role,
          *, release="REL-G5") -> dict:  # pragma: no cover
    from . import decision_record as dr
    return dr.record_gate_evidence(
        store, actor, release_ref=release, gate="G5",
        items=list(dr.GATES["G5"]["items"]),
        evidence_items=[{"item": item, "ref": record_id,
                         "kind": "next_project_record"} for item in G5_ITEMS],
        evidence_ref="G5 evidence (fictional)", signer_role=role,
        project_id=project_id)


def _print_replay(result: dict) -> None:  # pragma: no cover
    for name, ok in result["checks"].items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    record = result["record"]
    print("\nthe four G5 items:")
    for entry in record["items"]:
        mark = {"PASS": "✓", "FAIL": "✗", "NOTHING_TO_CHECK": "–"}[entry["verdict"]]
        print(f"  {mark} {entry['item']:<36} {entry['verdict']:<17} "
              f"checked {entry['checked']}")
    counts = record["by_item"]["case_counts_by_participation_mode"]["detail"]
    print("counts: " + ", ".join(f"{mode}={value}"
                                 for mode, value in counts["counts"].items()))
    burden = record["by_item"]["measured_burden"]["detail"]
    for entry in burden["medians"].values():
        print(f"  burden {entry['organisation_id']}: "
              f"{entry['median_active_minutes']} min active "
              f"({entry['waiting_minutes_excluded']} min waiting excluded)")
    price = record["by_item"]["price_realised"]["detail"]
    print(f"price: {price['basis']} {price['amount_inr']} INR × "
          f"{price['counted_cases']} case(s) = realised {price['realised_inr']} INR")
    policy = record["by_item"]["next_project_policy_approval"]["detail"]
    print(f"next project: {policy['next_project_id']} under "
          f"{policy['policy_key']} ({policy['receiver_mode']})")
    print(f"first refusal: {(result['refusal'] or {}).get('code')} "
          f"{(result['refusal'] or {}).get('failing_items')}")
    print(f"superseded citation: {(result['stale_refusal'] or {}).get('code')}")
    print("result: " + (
        "G5 holds: the counts reconcile with the cases, the burden was measured "
        "per side with the waiting kept out of it, the price was agreed before "
        "delivery and realised on every counted case, the next project is a "
        "different project under an independently approved policy with no "
        "inherited permission, and both accountable roles signed."
        if result["passed"] else
        "G5 does not hold; see the failed checks."))


def _cli(argv=None) -> int:  # pragma: no cover
    import argparse
    parser = argparse.ArgumentParser(prog="python3 -m app.next_project")
    parser.add_argument("command", nargs="?", default="pr46",
                        choices=["pr46", "snapshot", "g5"])
    parser.add_argument("--project", default=None)
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(":memory:")
    seed_demo(store)
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=args.org, mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    project_id = args.project or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    if args.command == "pr46":
        out = pr46_replay(store, actor, project_id)
        _print_replay(out)
        return 0 if out["passed"] else 3
    if args.command == "snapshot":
        out = next_project_snapshot(store, actor, project_id)
    else:
        out = g5_evidence(store, actor, project_id)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
