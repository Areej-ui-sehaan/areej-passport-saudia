"""Fictional two-organisation Maharashtra fixture (PRD 20 flavour, PR-1 slice).

Everything here is invented: organisations, people, the TTC-demo site,
instruments O-1/N-2 and the receiving point P-2.  No real operator is
represented as accepting commissioning water.
"""
from __future__ import annotations

import json
from datetime import timedelta

from . import (actuals, auth, authority, cases, closeout, followups, holds, native_evidence,
               operations, policies, projects, signing, transport)
from .db import Store
from .util import new_id, now_dt, now_iso

EPC_ORG = "ORG-EPC-DEMO"
UTIL_ORG = "ORG-UTIL-DEMO"
DEV_ORG = "ORG-DEV-DEMO"
ISSUER_ORG = "ORG-ISSUER-DEMO"
ASHA = "PER-ASHA-DEMO"      # EPC contractor preparer
NIKHIL = "PER-NIKHIL-DEMO"  # EPC contractor signatory (MFA)
FARAH = "PER-FARAH-DEMO"    # EPC org admin (MFA)
ROHAN = "PER-ROHAN-DEMO"    # utility reviewer
MEERA = "PER-MEERA-DEMO"    # utility decision officer (MFA)
KABIR = "PER-KABIR-DEMO"    # utility records officer (MFA)
DEMO_PEOPLE = [
    (ASHA, "asha.preparer@epc.example", "Asha (fictional EPC preparer)", EPC_ORG, "contractor_preparer", 0),
    (NIKHIL, "nikhil.signatory@epc.example", "Nikhil (fictional EPC signatory)", EPC_ORG, "contractor_signatory", 1),
    (FARAH, "farah.admin@epc.example", "Farah (fictional EPC admin)", EPC_ORG, "org_admin", 1),
    (ROHAN, "rohan.reviewer@utility.example", "Rohan (fictional utility reviewer)", UTIL_ORG, "utility_reviewer", 0),
    (MEERA, "meera.officer@utility.example", "Meera (fictional utility decision officer)", UTIL_ORG, "utility_decision_officer", 1),
    (KABIR, "kabir.records@utility.example", "Kabir (fictional utility records officer)", UTIL_ORG, "records_officer", 1),
]
DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"


def seed_demo(store: Store) -> dict:
    """Idempotent: calling twice returns the existing fixture."""
    existing = store.q1("SELECT id FROM organisations WHERE id=?", (EPC_ORG,))
    if existing:
        return _summary(store)
    now = now_iso()
    orgs = [
        (EPC_ORG, "Airoli Commissioning EPC Pvt. Ltd. (fictional)", "Airoli EPC", "contractor"),
        (DEV_ORG, "Konkan Data Estates LLP (fictional)", "Data Estates (developer)", "developer"),
        (UTIL_ORG, "Navi Mumbai Network & CETP Operator (fictional)", "Utility / CETP Operator", "utility"),
        (ISSUER_ORG, "State Pollution Control Board - Issuer, TTC Region (fictional)", "Statutory Issuer (fictional)", "statutory_issuer"),
    ]
    with store.tx() as conn:
        for org_id, legal, display, otype in orgs:
            conn.execute(
                "INSERT INTO organisations(id,legal_name,display_name,org_type,status,"
                "verified_by,verified_at,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (org_id, legal, display, otype, "verified", FARAH, now, now))
        for person_id, email, name, org_id, role, mfa in DEMO_PEOPLE:
            conn.execute(
                "INSERT INTO persons(id,email,display_name,mfa_enrolled,created_at)"
                " VALUES(?,?,?,?,?)", (person_id, email, name, mfa, now))
            conn.execute(
                "INSERT INTO memberships(id,person_id,organisation_id,role,created_at)"
                " VALUES(?,?,?,?,?)",
                (new_id("MEM"), person_id, org_id, role, now))
        store.append_event(conn, organisation_id=EPC_ORG, project_id=None,
                           actor_person_id=FARAH, action="DEMO_FIXTURE_SEEDED",
                           entity_type="organisation", entity_id=EPC_ORG,
                           payload={"fixture": "TTC-DEMO fictional"})

    # Actor handles for service-layer seeding (same code paths as HTTP).
    def actor_for(person_id):
        person = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
        mems = store.q("SELECT * FROM memberships WHERE person_id=? AND status='active'",
                       (person_id,))
        return auth.Actor(person_id=person_id, display_name=person["display_name"],
                          email=person["email"], acting_org_id=mems[0]["organisation_id"],
                          roles={m["role"] for m in mems}, mfa_verified=True,
                          session_id="seed")
    admin = actor_for(FARAH)
    util_admin = auth.Actor(person_id=MEERA, display_name="Meera", email="meera.officer@utility.example",
                            acting_org_id=UTIL_ORG, roles={"utility_decision_officer", "org_admin"},
                            mfa_verified=True, session_id="seed")
    # Meera needs org_admin membership to issue utility grants - add it.
    with store.tx() as conn:
        conn.execute("INSERT INTO memberships(id,person_id,organisation_id,role,created_at)"
                     " VALUES(?,?,?,?,?)",
                     (new_id("MEM"), MEERA, UTIL_ORG, "org_admin", now))

    preparer = actor_for(ASHA)
    project = projects.create_project(
        store, preparer, name="TTC Data Centre Extension - Commissioning Water (fictional)",
        programme="IN-MH-TTC-DEMO",
        parties={
            "owner": {"organisation_id": DEV_ORG, "legal_name_snapshot": "Konkan Data Estates LLP (fictional)", "delegation_ref": DELEGATION},
            "consent_holder": {"organisation_id": DEV_ORG, "legal_name_snapshot": "Konkan Data Estates LLP (fictional)"},
            "epc_contractor": {"organisation_id": EPC_ORG, "delegation_ref": DELEGATION},
            "preparer": {"person_id": ASHA, "organisation_id": EPC_ORG, "delegation_ref": DELEGATION},
            "network_controller": {"organisation_id": UTIL_ORG, "delegation_ref": DELEGATION},
            "destination_operator": {"organisation_id": UTIL_ORG, "delegation_ref": DELEGATION},
            "statutory_issuer": {"organisation_id": ISSUER_ORG, "delegation_ref": "Issuer order O-1 (fictional)"},
            # ehs_lead deliberately unresolved in the fixture draft.
        })
    project_id = project["id"]

    start = (now_dt() - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    end = (now_dt() + timedelta(days=365)).isoformat().replace("+00:00", "Z")
    for person_id, role, actions in [
        (ROHAN, "utility_reviewer",
         ["search", "assessment_run", "instrument_record", "checks_run",
          "review_assign", "review_question", "decision_record", "receipt_record",
          "signing_challenge", "signing_complete", "signing_refuse", "policy_approve",
          "restricted_disclosure_access", "hold_report", "hold_confirm",
          "escalation_record", "execution_report",
          "closeout_run", "followup_admin", "followup_assign", "followup_report",
          "dispute_open", "dispute_review",
          # PR-24..PR-28 evidence access and disclosure, and the PR-25
          # verifier handover (pinned release, fixtures, kit, retirement).
          "export_build", "export_verify", "retention_admin",
          "disclosure_review", "exit_deliver", "verifier_admin"]),
        (MEERA, "utility_decision_officer",
         ["search", "finding_record", "finding_verify", "assessment_run",
          # PR-63 (§03): the utility side agrees which cases count.
          "case_count", "instrument_record",
          "checks_run", "exception_record", "review_assign", "review_question",
          "decision_record", "decision_verify", "receipt_record",
          "signing_challenge", "signing_complete", "signing_refuse",
          "policy_approve", "restricted_disclosure_access",
          "native_evidence_record", "native_evidence_verify",
          "hold_report", "hold_programme", "hold_confirm", "hold_broaden",
          "hold_release", "escalation_record", "execution_report", "closeout_run",
          "closeout_exception", "followup_admin", "followup_assign",
          "followup_report", "dispute_open", "dispute_review",
          "export_build", "export_verify", "retention_admin",
          "disclosure_review", "exit_deliver", "verifier_admin"]),
        (KABIR, "records_officer",
         ["search", "export_metadata", "evidence_verify", "checks_run",
          "finding_verify",
          "decision_verify", "policy_approve", "restricted_disclosure_access",
          "native_evidence_record",
          "native_evidence_verify", "hold_report", "hold_confirm", "hold_release",
          "escalation_record", "execution_report", "closeout_run",
          "followup_admin", "followup_assign", "followup_report", "dispute_open",
          "dispute_review", "export_build", "export_verify", "retention_admin",
          "disclosure_review", "exit_deliver", "verifier_admin"]),
    ]:
        auth.issue_grant(store, util_admin, organisation_id=UTIL_ORG, person_id=person_id,
                         role=role, actions=actions, starts_at=start, expires_at=end,
                         delegation_ref=DELEGATION, project_id=project_id)

    profile = authority.create_profile(
        store, admin, project_id=project_id, programme="IN-MH-TTC-DEMO",
        facility_id="TTC-DC1", parcel_ref="PLOT-DEMO-9 (fictional, Rabale)", phase="PHASE-1",
        receiving_point="P-2", route="INDUSTRIAL_NETWORK",
        instrument_ref="O-1 (fictional)",
        official_channel="Utility portal acknowledgement + duty phone (fictional contacts)",
        suspension_scope="Network route at point P-2",
        assets=[
            {"external_id": "T-9", "asset_type": "SOURCE_TANK", "alias": "Tank T-9"},
            {"external_id": "P-2", "asset_type": "RECEIVING_POINT", "alias": "Point P-2"},
            {"external_id": "V-9", "asset_type": "VALVE", "alias": "Valve V-9"},
        ],
        change_reason="Initial fictional authority profile")
    version_id = profile["versions"][0]["id"]
    reviewer = actor_for(ROHAN)

    # A15 fixture documents: membership + connection + domestic STP only.
    authority.record_evidence_doc(store, reviewer, profile_version_id=version_id,
                                  kind="membership", issuer_ref=UTIL_ORG,
                                  source_ref="CETP membership certificate (fictional), no stream scope",
                                  point_ref="P-2", verified=True)
    authority.record_evidence_doc(store, reviewer, profile_version_id=version_id,
                                  kind="connection", issuer_ref=UTIL_ORG,
                                  source_ref="Drainage connection record N-2 (fictional)",
                                  point_ref="P-2", verified=True)
    dom = authority.record_instrument(
        store, reviewer, profile_version_id=version_id, issuer_ref="MPCB-style issuer (fictional)",
        instrument_type="DOMESTIC_STP_ORDER", source_ref="Order O-1 (fictional): domestic sewage only",
        holder_org_id=DEV_ORG, parcel_ref="PLOT-DEMO-9", phase="PHASE-1", point_ref="P-2",
        stream_category="DOMESTIC_SEWAGE", validity_mode="fixed",
        printed_valid_from="2026-01-01", printed_valid_to="2027-12-31")
    authority.record_evidence_doc(store, reviewer, profile_version_id=version_id,
                                  kind="domestic_stp", issuer_ref="MPCB-style issuer (fictional)",
                                  source_ref="O-1 domestic scope (fictional)",
                                  phase="PHASE-1", point_ref="P-2",
                                  stream_category="DOMESTIC_SEWAGE", verified=True)
    officer = actor_for(MEERA)
    # PR-34 fixture: the three kinds of support, kept apart and none of them
    # treated as an acceptance on its own.
    #   * a standing basis that is recorded but not verified;
    #   * an event-specific decision for one fictional event;
    #   * an inapplicability recorded by the reviewer but not yet verified.
    authority.record_evidence_doc(store, reviewer, profile_version_id=version_id,
                                  kind="standing_basis", obligation="destination",
                                  issuer_ref="CETP operator (fictional)",
                                  source_ref="Standing acceptance of a stream class "
                                             "(fictional), not yet verified",
                                  point_ref="P-2",
                                  stream_category="INDUSTRIAL_COMMISSIONING",
                                  verified=False)
    authority.record_evidence_doc(store, reviewer, profile_version_id=version_id,
                                  kind="event_decision", obligation="destination",
                                  issuer_ref="CETP operator (fictional)",
                                  source_ref="Event acceptance EVT-DEMO-1 (fictional)",
                                  point_ref="P-2",
                                  stream_category="INDUSTRIAL_COMMISSIONING",
                                  event_ref="EVT-DEMO-1 (fictional)",
                                  event_class="COMMISSIONING_DISCHARGE",
                                  event_outcome="accepted", verified=True)
    authority.record_finding(store, officer, profile_version_id=version_id,
                             decision="verified_inapplicable", phase="PHASE-1",
                             point_ref="P-2", stream_category="DOMESTIC_SEWAGE",
                             basis_ref="Network obligation does not arise for the "
                                       "domestic stream (fictional)",
                             obligation="network")

    authority.record_finding(store, officer, profile_version_id=version_id,
                             decision="mismatch", instrument_id=dom["id"], phase="PHASE-1",
                             point_ref="P-2", stream_category="DOMESTIC_SEWAGE",
                             basis_ref="O-1 clause 2 (fictional): domestic sewage only",
                             obligation="site")
    authority.record_evidence_doc(store, reviewer, profile_version_id=version_id,
                                  kind="generic_continuing_validity_rule",
                                  source_ref="Generic continuing-validity note (fictional)",
                                  verified=True)

    # --- A14 fixture (PR-33): an expired-looking historical order ------------
    # The order reads 2019-2020 on its face.  A generic continuing-validity rule
    # is on file and is *not* a scope determination: the order cannot be relied
    # on until a reviewer records one, by document, against this instrument.
    historic = authority.record_instrument(
        store, reviewer, profile_version_id=version_id,
        issuer_ref="MPCB-style issuer (fictional)", instrument_type="CTO",
        source_ref="Consent O-1 (fictional), printed validity 2019-01-01 to 2020-12-31",
        holder_org_id=EPC_ORG, parcel_ref="PLOT-DEMO-9 (fictional, Rabale)",
        phase="PHASE-1", point_ref="P-2", stream_category="INDUSTRIAL_COMMISSIONING",
        validity_mode="fixed", printed_valid_from="2019-01-01",
        printed_valid_to="2020-12-31", jurisdiction="IN-MH (fictional)")
    authority.record_finding(store, officer, profile_version_id=version_id,
                             decision="satisfied", instrument_id=historic["id"],
                             phase="PHASE-1", point_ref="P-2",
                             stream_category="INDUSTRIAL_COMMISSIONING",
                             basis_ref="O-1 clause 2 (fictional): industrial stream at P-2",
                             obligation="site")
    # The same issuer's renewal is under consideration and unresolved: an
    # expired instrument in transition is not the same thing as an expiry a
    # reviewer has determined to continue.
    authority.record_instrument(
        store, reviewer, profile_version_id=version_id,
        issuer_ref="MPCB-style issuer (fictional)", instrument_type="CTO",
        source_ref="Consent O-1 renewal application (fictional), pending",
        holder_org_id=EPC_ORG, parcel_ref="PLOT-DEMO-9 (fictional, Rabale)",
        phase="PHASE-1", point_ref="P-2", stream_category="INDUSTRIAL_COMMISSIONING",
        validity_mode="fixed", printed_valid_from="2021-01-01",
        printed_valid_to="2021-12-31", jurisdiction="IN-MH (fictional)",
        transition_state="renewal_pending",
        transition_ref="RENEWAL-O-1 (fictional)")

    # An exemption is a species of instrument, not a hole in the record: it is
    # scoped, printed and (here) cancelled by the issuer with a basis, so it can
    # never quietly cover a dimension it was never meant to.
    exempt = authority.record_instrument(
        store, reviewer, profile_version_id=version_id,
        issuer_ref="MPCB-style issuer (fictional)", instrument_type="EXEMPTION",
        source_ref="Site exemption E-3 (fictional): commissioning-phase site works",
        holder_org_id=EPC_ORG, parcel_ref="PLOT-DEMO-9 (fictional, Rabale)",
        phase="PHASE-1", point_ref="P-2", stream_category="INDUSTRIAL_COMMISSIONING",
        validity_mode="fixed", printed_valid_from="2026-01-01",
        printed_valid_to="2026-06-30", jurisdiction="IN-MH (fictional)")
    authority.cancel_instrument(
        store, officer, exempt["id"],
        basis_ref="MPCB-style cancellation letter C-3 (fictional)",
        reason="The issuer cancelled the site exemption before use (fictional).")

    # Baseline assessment: must be REVIEW_REQUIRED (A15) and must show the
    # expired order as awaiting a determination, not as valid (A14).
    authority.evaluate(store, reviewer, profile_version_id=version_id,
                       stream_category="INDUSTRIAL_COMMISSIONING")

    # PR-2 fictional B-047-style batch (PRD 20 flavour): 12 kL opening,
    # 4.5 kL network delivery, then a 7 kL off-site trip accepted at
    # 6.8 kL with 0.2 kL returned -> 0.7 kL site balance (A17).
    batch = cases.create_batch(
        store, preparer, project_id=project_id, opening_litres_raw="12 kL",
        opening_state="measured",
        event_purpose="Commissioning water disposition (fictional)",
        responsible_person_id=ASHA, source="Tank T-9 gauge (fictional)",
        physical_boundary="TTC-DC1 commissioning loop (fictional)")
    cases.set_assets(
        store, preparer, revision_id=batch["revisions"][0]["id"],
        facility_id="TTC-DC1",
        assets=[{"asset_type": "TANK", "external_id": "T-9"},
                {"asset_type": "POINT", "external_id": "P-2"},
                {"asset_type": "VALVE", "external_id": "V-9"}])
    # PRD §20 08:00: the declared additive register links a supplier document.
    cases.add_declaration(
        store, preparer, revision_id=batch["revisions"][0]["id"],
        additive_name="Commissioning inhibitor (fictional)",
        product_id="INH-DEMO-1", supplier="ChemCo demo (fictional)",
        sds_version="SDS-DEMO-3", reported_amount="5 L",
        source="Supplier document (fictional)",
        completeness_assertion="Complete additive register for the loop (fictional)")
    route1 = transport.create_consignment(
        store, preparer, batch_id=batch["id"], dispatch_ref="D-NET-1 (fictional)",
        declared_litres_raw="4.5 kL", movement_basis="Industrial network P-2 (fictional)")
    transport.record_receipt(store, officer, consignment_id=route1["id"],
                             receipt_ref="RCPT-NET-1 (fictional)",
                             accepted_litres_raw="4.5 kL",
                             source="Network receiving log NR-1 (fictional)",
                             observed_at="2026-10-07T09:20:00+05:30")
    route2 = transport.create_consignment(
        store, preparer, batch_id=batch["id"], dispatch_ref="D-7 (fictional)",
        declared_litres_raw="7 kL", movement_basis="Off-site route D-7 (fictional)")
    transport.record_receipt(store, officer, consignment_id=route2["id"],
                             receipt_ref="RCPT-D7 (fictional)",
                             accepted_litres_raw="6.8 kL",
                             returned_litres_raw="0.2 kL",
                             source="Receiving slip RS-7 (fictional)")

    # PR-3 fictional policy (Iteration 5): utility policy owner Meera creates;
    # independent approval by Rohan.  SUBMISSION rules gate sealing; COVERAGE
    # rules (seeded A15 route assessment) stay blocked until O-2 scope exists.
    def _rule(code, kind, stage, checklist, severity, clause, reason, resolver,
              params=None):
        return {"rule_code": code, "evaluator_kind": kind, "stage": stage,
                "checklist": checklist, "severity": severity,
                "clause_ref": clause,
                "required_evidence": f"Stored evidence for {code} (fictional)",
                "reason_text": reason, "resolver": resolver,
                "params": params or {},
                "test_cases": [{"name": f"{code} boundary fixture (fictional)",
                                "expected_outcome": "satisfied"},
                               {"name": f"{code} unknown-input fixture (fictional)",
                                "expected_outcome": "unknown"}]}
    policy = policies.create_policy_version(
        store, officer, policy_key="IN-MH-TTC-DEMO:COMMISSIONING",
        jurisdiction="IN-MH (fictional)", instrument_ref="Demo policy instrument (fictional)",
        event_class="COMMISSIONING_DISCHARGE", units_basis="litres (canonical)",
        delegation_ref=DELEGATION, change_reason="Initial fictional policy",
        rules=[
            _rule("QTY_PRESENT", "QUANTITY_PRESENT", "SUBMISSION", "contractor",
                  "mandatory", "Demo cl. 1 (fictional)", "Recorded quantity required.", "Preparer"),
            _rule("PARTIES_READY", "PARTIES_READY", "SUBMISSION", "shared",
                  "mandatory", "Demo cl. 2 (fictional)", "Required parties with delegation.", "Project administrator"),
            _rule("DECLARATIONS_COMPLETE", "DECLARATIONS_COMPLETE", "SUBMISSION", "shared",
                  "mandatory", "Demo cl. 3 (fictional)", "No unknown/restricted declaration may pass silently.", "Preparer"),
            _rule("CUSTODY_COMPLETE", "CUSTODY_COMPLETE", "SUBMISSION", "contractor",
                  "mandatory", "Demo cl. 4 (fictional)", "Custody must be acknowledged.", "Preparer"),
            _rule("QTY_SOURCE_ADVISORY", "MANUAL_ATTESTATION", "SUBMISSION", "contractor",
                  "advisory", "Demo cl. 9 (fictional)", "Record the measurement source.", "Preparer",
                  {"attestation_field": "measurement_source"}),
            _rule("ROUTE_RECORDED", "ROUTE_ASSESSMENT", "COVERAGE", "utility",
                  "mandatory", "Demo cl. 5 (fictional)", "Route obligations must be recorded.", "Utility reviewer"),
            _rule("LAB_EVIDENCE", "EVIDENCE_MANDATORY", "COVERAGE", "utility",
                  "mandatory", "Demo cl. 6 (fictional)", "In-scope lab evidence required.", "Utility reviewer",
                  {"required_matrix": "WASTEWATER"}),
        ])
    policies.submit_for_approval(store, officer, policy["id"])
    policies.approve_policy(store, reviewer, policy["id"])

    # PR-38 fictional external order import: Asha (contractor) records an
    # issuer-org document; she is recorder, never issuer.  Verification pending.
    native_evidence.register_signed_artefact(
        store, preparer, artefact_kind="REGULATOR_ISSUED_DOCUMENT",
        issuer_org_id=ISSUER_ORG, issuer_ref="Order O-1 (fictional)",
        raw_content=b"fictional external order bytes (demo)",
        media_type="application/pdf", batch_revision_id=batch["revisions"][0]["id"],
        note="Imported via contractor account; verification pending (fictional)")

    # PR-4 fictional Iteration 6 fixture on the seeded batch: a verified
    # external authorisation (A-6 style), a reported 4.5 kL network movement,
    # a verbal stop recorded as a protective hold with a separate field
    # cessation confirmation, a 700 L retained observation (0.5 kL untouched
    # + 0.2 kL returned), a complete closeout and an open follow-up whose
    # missing report stays "Unknown".
    seed_rev = batch["revisions"][0]["id"]
    win_from = (now_dt() - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    win_to = (now_dt() + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    demo_dec = signing.record_decision(
        store, reviewer, revision_id=seed_rev, intent="EXTERNAL_AUTHORISATION",
        issuer_org_id=ISSUER_ORG, issuer_ref="Order A-6 (fictional)",
        external_ref="A-6 (fictional)", point_ref="P-2",
        quantity_basis="12000 L", effective_from=win_from, effective_to=win_to,
        conditions=[{"code": "NETWORK_READY", "description":
                     "Network prerequisites recorded (fictional)", "met": True}])
    signing.verify_decision(store, officer, demo_dec["id"])
    actuals.record_execution_report(
        store, preparer, batch_id=batch["id"], revision_id=seed_rev,
        bucket="NETWORK_MOVEMENT", route="INDUSTRIAL_NETWORK",
        started_at=(now_dt() - timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
        ended_at=(now_dt() - timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        quantity_raw="4.5 kL", quantity_basis="Flow meter total (fictional)",
        operator_ref="Shift operator (fictional)", receiving_point="P-2",
        source_ref="RCPT-NET-1 (fictional)",
        deviations_text="None reported (fictional)")
    demo_hold = holds.record_hold(
        store, preparer, batch_id=batch["id"], revision_id=seed_rev,
        scope_type="BATCH", kind="reported_direction", source="call",
        concern_text="Verbal stop direction received at site (fictional)",
        source_event_ref="CALL-1640-DEMO", contact_ref="Duty phone (fictional)",
        occurred_at=(now_dt() - timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
        backup_ref="Duty backup records desk (fictional)",
        backup_person_id=KABIR, backup_org_id=UTIL_ORG)
    holds.record_field_confirmation(
        store, preparer, demo_hold["id"], cessation_status="ceased",
        observed_at=(now_dt() - timedelta(minutes=10)).isoformat().replace("+00:00", "Z"),
        method="call", source_ref="Field log (fictional)",
        note="Cessation reported separately; the hold itself is not lifted (fictional)")
    actuals.record_execution_report(
        store, preparer, batch_id=batch["id"], revision_id=seed_rev,
        bucket="RETAINED_OBSERVED", route="RETAINED",
        started_at=now_dt().isoformat().replace("+00:00", "Z"),
        quantity_raw="700 L", quantity_basis="Tank gauge (fictional)",
        operator_ref="Shift operator (fictional)", receiving_point="T-9",
        source_ref="GAUGE-RETAINED-DEMO (fictional)")
    closeout.create_closeout(
        store, officer, batch["id"], revision_id=seed_rev,
        tolerance_litres_raw="500 L",
        tolerance_basis_ref="Demo tolerance basis (fictional)")
    demo_definition = followups.create_definition(
        store, officer, project_id=project_id, code="DEMO-FOLLOWUP-7D",
        title="Seven-day observation window (fictional)",
        definition_ref="Utility-approved demo definition (fictional)", window_days=7)
    followups.assign_followup(
        store, officer, batch_id=batch["id"], definition_id=demo_definition["id"],
        revision_id=seed_rev, assignee_person_id=ROHAN, assignee_org_id=UTIL_ORG)
    _seed_operations(store)
    _seed_pr39(store)
    _seed_pr40(store)
    return _summary(store)


#: The fictional staffed roster (PR-32).  Every reference is invented; the
#: windows are 24x7 so the fixture works at any hour, and each contact carries
#: the test record that makes "staffed" mean something.
DEMO_ROSTER = [
    ("duty_engineer", "Duty engineer shift line (fictional)", None, EPC_ORG,
     "phone", "+91-22-0000-0100 (fictional)", "00:00", "23:59"),
    ("utility_owner", "Meera, utility decision officer (fictional)", MEERA, UTIL_ORG,
     "phone", "+91-22-0000-0200 (fictional)", "00:00", "23:59"),
    ("records_lead", "Kabir, utility records officer (fictional)", KABIR, UTIL_ORG,
     "phone", "+91-22-0000-0300 (fictional)", "00:00", "23:59"),
    ("delivery_operator", "Utility duty desk portal (fictional)", ROHAN, UTIL_ORG,
     "portal", "PORTAL-DUTY-DESK-1 (fictional)", "00:00", "23:59"),
    ("security_lead", "Farah, EPC administrator (fictional)", FARAH, EPC_ORG,
     "phone", "+91-22-0000-0400 (fictional)", "00:00", "23:59"),
]

DEMO_FALLBACKS = {
    "database": ("Work from the isolated restored copy; do not answer current "
                 "status until the head comparison passes.",
                 "Recovery runbook section 2 (fictional)"),
    "current_status": ("Show no current authority; tell callers the status check "
                       "is unavailable and name the covering hold.",
                       "Status outage card SC-1 (fictional)"),
    "receipt_journal": ("Write receipts to the secondary journal path and record "
                        "the path in the incident.",
                        "Receipt journal runbook RJ-2 (fictional)"),
    "sequence_witness": ("Freeze reliance and full-verification claims; preserve "
                         "originals and independent copies.",
                         "Archive gap procedure AG-1 (fictional)"),
    "notification_delivery": ("Use the staffed backup contact path by telephone "
                              "and log each attempt.",
                              "Escalation card ESC-3 (fictional)"),
    "task_queue": ("Replay parked work with the original message identifiers.",
                   "Queue replay guide QR-4 (fictional)"),
    "export_assembler": ("Reassemble from the sealed packet; do not hand-edit a "
                         "package.", "Export reassembly card EX-2 (fictional)"),
    "signer_provider": ("Use the offline signing ceremony with the pinned verifier "
                        "kit.", "Offline signing card SG-1 (fictional)"),
    "grant_expiry": ("Revoke the expired grant and reissue only with a fresh "
                     "delegation reference.", "Grant hygiene card GR-2 (fictional)"),
    "escalation_roster": ("Staff the roster from the on-call rota before accepting "
                          "live dependence.",
                          "On-call rota procedure OR-1 (fictional)"),
}


def _seed_operations(store: Store) -> None:
    """Roster and fallbacks, inserted directly so seeding stays side-effect free."""
    if store.q1("SELECT id FROM operations_contacts LIMIT 1"):
        return
    now = now_iso()
    expiry = (now_dt() + timedelta(days=180)).isoformat().replace("+00:00", "Z")
    record = {
        "release": "pr-32", "fixture": "staffed escalation contact (fictional)",
        "performer": "Operations owner (fictional)",
        "performed_at": now,
        "expected": "The staffed number answers and names the duty engineer.",
        "observed": "Answered on the second ring; duty engineer named.",
        "evidence_ref": "Call log DEMO-CALL-1 (fictional)",
        "approver": "Operations owner (fictional)", "outcome": "PASSED",
        "note": "Fictional fixture attestation; not a real call.",
    }
    with store.tx() as conn:
        for group_key, display, person_id, org_id, channel, ref, start, end in DEMO_ROSTER:
            conn.execute(
                "INSERT INTO operations_contacts(id,group_key,display_name,"
                "person_id,organisation_id,channel,contact_ref,staffed_from,"
                "staffed_to,days_json,time_zone,status,attested_at,"
                "attested_by_person,attestation_ref,test_record_json,"
                "created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?, '[]', 'Asia/Kolkata', 'active', ?,?,?,?,?,?)",
                (new_id("CON"), group_key, display, person_id, org_id, channel,
                 ref, start, end, now, FARAH,
                 "Call log DEMO-CALL-1 (fictional)",
                 json.dumps(record, sort_keys=True), now, now))
        drill = {
            "release": "pr-32", "fixture": "tested fallback instruction (fictional)",
            "performer": "Operations owner (fictional)", "performed_at": now,
            "expected": "The instruction can be followed and reaches a decision.",
            "observed": "Followed end to end; the decision point was reached.",
            "evidence_ref": "Drill note DEMO-DRILL-1 (fictional)",
            "approver": "Operations owner (fictional)", "outcome": "PASSED",
            "note": "Fictional fixture drill; not a real rehearsal.",
        }
        for key, (instruction, ref) in DEMO_FALLBACKS.items():
            conn.execute(
                "INSERT INTO operations_fallbacks(dependency_key,instruction,"
                "instruction_ref,owner_group,tested_at,tested_by_person,"
                "test_record_json,outcome,expires_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?, 'PASSED', ?,?)",
                (key, instruction, ref,
                 operations.CHECK_INDEX[key]["owner_group"],
                 now, FARAH, json.dumps(drill, sort_keys=True), expiry, now))


def _summary(store: Store) -> dict:
    project = store.q1("SELECT * FROM projects WHERE programme='IN-MH-TTC-DEMO'")
    profile = store.q1("SELECT * FROM authority_profiles WHERE programme='IN-MH-TTC-DEMO'")
    batch = store.q1("SELECT id FROM batches ORDER BY created_at, id LIMIT 1")
    pol = store.q1("SELECT id FROM policy_versions WHERE status='active' ORDER BY created_at DESC LIMIT 1")
    return {"policy_id": pol["id"] if pol else None,
            "project_id": project["id"] if project else None,
            "profile_id": profile["id"] if profile else None,
            "demo_batch_id": batch["id"] if batch else None,
            "fictional_fixture": "IN-MH-TTC-DEMO"}


#: Log classes and the period each is kept, with the basis that fixes it
#: (PR-39).  The days are fixtures: a pilot site replaces them with the
#: period its own records officer determines.
DEMO_LOG_OBLIGATIONS = [
    ("security_log", 180, "Security log retention note SL-1 (fictional); the "
                          "cyber-incident clock is CERT-In's six hours."),
    ("access_log", 180, "Access log retention note AL-1 (fictional)."),
    ("operations_log", 365, "Operations log retention note OL-1 (fictional)."),
    ("notification_log", 365, "Notification log retention note NL-1 (fictional)."),
    ("export_log", 365, "Export log retention note EL-1 (fictional)."),
]

#: DPDP provisions this pilot carries, with the commencement date that makes
#: them apply.  One is deliberately not commenced: the console must show that
#: state rather than assume the obligation.
DEMO_PROVISIONS = [
    ("dpdp.8.6", "Breach notification to the Data Protection Board",
     "2025-11-13T00:00:00+05:30", "v1.0",
     "Commencement notification extract DP-1 (fictional)."),
    ("dpdp.16", "Cross-border transfer restrictions", None, "v1.0",
     "Commencement schedule extract DP-2 (fictional); date not notified."),
]


def _seed_pr39(store: Store) -> None:
    """Declared log retention and the DPDP commencement record (fictional)."""
    if store.q1("SELECT id FROM log_retention_obligations LIMIT 1"):
        return
    now = now_iso()
    # The retention notes predate the pilot: their effective date is a named
    # past date so an incident noticed today resolves the version in force
    # rather than a declaration written after the fact (PR-39).
    effective = "2025-04-01T00:00:00+05:30"
    with store.tx() as conn:
        for log_class, days, basis in DEMO_LOG_OBLIGATIONS:
            obligation_id = new_id("LRO")
            conn.execute(
                "INSERT INTO log_retention_obligations(id,log_class,days,"
                "basis_ref,version,created_at) VALUES(?,?,?,?,1,?)",
                (obligation_id, log_class, days, basis, now))
            conn.execute(
                "INSERT INTO log_retention_versions(id,log_class,days,basis_ref,"
                "version,organisation_id,effective_from,declared_by_person,"
                "created_at) VALUES(?,?,?,?,1,NULL,?,?,?)",
                (new_id("LRV"), log_class, days, basis, effective,
                 KABIR if "KABIR" in globals() else None, now))
        for ref, title, commenced, version, basis in DEMO_PROVISIONS:
            conn.execute(
                "INSERT INTO data_protection_provisions(id,provision_ref,title,"
                "commenced_on,version,basis_ref,supersedes_id,created_at) "
                "VALUES(?,?,?,?,?,?,NULL,?)",
                (new_id("DPP"), ref, title, commenced, version, basis, now))


#: The channels a field user may actually use, with the reference that makes
#: each one official (PR-40).  All references are fictional.
DEMO_CHANNELS = [
    ("decision", "portal", "State consent portal receipt procedure (fictional) "
                           "PP-1", UTIL_ORG),
    ("notification", "phone", "Duty line +91-22-0000-0100 (fictional)",
     EPC_ORG),
    ("notification", "formal_notice", "Written notice to the utility records "
                                      "desk (fictional) WN-2", UTIL_ORG),
    ("grievance", "email", "Grievance desk mailbox (fictional) GR-3", UTIL_ORG),
    ("records", "portal", "Records request procedure (fictional) RR-4",
     UTIL_ORG),
]


def _seed_pr40(store: Store) -> None:
    """Official-channel references for the field surface (fictional)."""
    if store.q1("SELECT id FROM field_channels LIMIT 1"):
        return
    now = now_iso()
    with store.tx() as conn:
        for purpose, channel, reference, org in DEMO_CHANNELS:
            conn.execute(
                "INSERT INTO field_channels(id,purpose,channel,reference,"
                "issued_by_org,version,created_at) VALUES(?,?,?,?,?,1,?)",
                (new_id("FCH"), purpose, channel, reference, org, now))
