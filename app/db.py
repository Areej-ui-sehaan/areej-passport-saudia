"""SQLite store, schema (PRD 13/14 logical relations for the PR-1 slice),
append-only audit journal and idempotency store.

PR-1 owns identity + authority relations only.  Case/revision/signature
relations arrive in iterations 4-6; the audit journal shape (sequence,
previous_digest, payload_digest) is already the PRD 14 shape so those
iterations extend rather than replace it.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager

from .util import canonical_json, sha256_hex, now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS organisations (
    id TEXT PRIMARY KEY,
    legal_name TEXT NOT NULL,
    display_name TEXT NOT NULL,
    org_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_verification'
        CHECK (status IN ('pending_verification','verified','suspended')),
    verified_by TEXT, verified_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS persons (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    mfa_enrolled INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memberships (
    id TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES persons(id),
    organisation_id TEXT NOT NULL REFERENCES organisations(id),
    role TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked','suspended')),
    revoked_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(person_id, organisation_id, role)
);
CREATE TABLE IF NOT EXISTS invitations (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    organisation_id TEXT NOT NULL REFERENCES organisations(id),
    email TEXT NOT NULL,
    role TEXT NOT NULL,
    invited_by TEXT NOT NULL REFERENCES persons(id),
    expires_at TEXT NOT NULL,
    accepted_at TEXT, accepted_person_id TEXT,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    person_id TEXT NOT NULL REFERENCES persons(id),
    acting_organisation_id TEXT NOT NULL REFERENCES organisations(id),
    mfa_verified INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS grants (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL REFERENCES organisations(id),
    person_id TEXT NOT NULL REFERENCES persons(id),
    project_id TEXT,
    role TEXT NOT NULL,
    actions_json TEXT NOT NULL DEFAULT '[]',
    starts_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    issuer_person_id TEXT NOT NULL REFERENCES persons(id),
    delegation_ref TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    programme TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active')),
    created_by_org TEXT NOT NULL REFERENCES organisations(id),
    created_by_person TEXT NOT NULL REFERENCES persons(id),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_parties (
    project_id TEXT NOT NULL REFERENCES projects(id),
    party_role TEXT NOT NULL,
    organisation_id TEXT,
    person_id TEXT,
    legal_name_snapshot TEXT NOT NULL DEFAULT '',
    delegation_ref TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (project_id, party_role)
);
CREATE TABLE IF NOT EXISTS authority_profiles (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    programme TEXT NOT NULL,
    facility_id TEXT NOT NULL,
    parcel_ref TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL,
    created_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS authority_profile_versions (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES authority_profiles(id),
    version_no INTEGER NOT NULL,
    receiving_point TEXT NOT NULL,
    route TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    instrument_ref TEXT NOT NULL DEFAULT '',
    effective_from TEXT,
    effective_to TEXT,
    official_channel TEXT NOT NULL DEFAULT '',
    suspension_scope TEXT NOT NULL DEFAULT '',
    change_reason TEXT NOT NULL,
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(profile_id, version_no)
);
CREATE TABLE IF NOT EXISTS profile_assets (
    profile_id TEXT NOT NULL REFERENCES authority_profiles(id),
    facility_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    asset_type TEXT NOT NULL,
    alias TEXT NOT NULL DEFAULT '',
    UNIQUE(facility_id, asset_type, external_id)
);
CREATE TABLE IF NOT EXISTS instruments (
    id TEXT PRIMARY KEY,
    issuer_ref TEXT NOT NULL,
    instrument_type TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    holder_org_id TEXT,
    parcel_ref TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    stream_category TEXT NOT NULL DEFAULT '',
    validity_mode TEXT NOT NULL DEFAULT 'unknown'
        CHECK (validity_mode IN ('fixed','continuing','unknown')),
    printed_valid_from TEXT,
    printed_valid_to TEXT,
    supersedes_id TEXT,
    instrument_status TEXT NOT NULL DEFAULT 'recorded'
        CHECK (instrument_status IN ('recorded','active','superseded','cancelled')),
    recorded_by TEXT NOT NULL,
    verified_at TEXT,
    created_at TEXT NOT NULL,
    -- PR-33's six scope dimensions, plus PR-62's building_ref and process_ref
    -- (added by schema_pr62 for databases created by an earlier release).
    -- Phase, point and stream are above;
    -- jurisdiction, holder (holder_org_id) and parcel are the rest, plus the
    -- link to the profile version that relied on the instrument.
    jurisdiction TEXT NOT NULL DEFAULT '',
    profile_version_id TEXT,
    superseded_at TEXT,
    superseded_by_instrument_id TEXT,
    cancelled_at TEXT,
    cancelled_by TEXT,
    cancelled_basis_ref TEXT NOT NULL DEFAULT '',
    cancellation_reason TEXT NOT NULL DEFAULT '',
    transition_state TEXT NOT NULL DEFAULT 'none',
    transition_ref TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS scope_findings (
    id TEXT PRIMARY KEY,
    profile_version_id TEXT NOT NULL REFERENCES authority_profile_versions(id),
    instrument_id TEXT REFERENCES instruments(id),
    phase TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    stream_category TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL CHECK (decision IN
        ('satisfied','verified_inapplicable','prohibited','unresolved','mismatch')),
    basis_ref TEXT NOT NULL DEFAULT '',
    basis_kind TEXT NOT NULL DEFAULT 'source_text',
    obligation TEXT NOT NULL DEFAULT '',
    reviewer_person_id TEXT NOT NULL,
    reviewer_grant_id TEXT,
    created_at TEXT NOT NULL,
    -- PR-34: verified inapplicability needs a second officer.
    verification_status TEXT NOT NULL DEFAULT 'recorded',
    verified_by TEXT,
    verified_at TEXT,
    verification_note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS evidence_docs (
    id TEXT PRIMARY KEY,
    profile_version_id TEXT REFERENCES authority_profile_versions(id),
    kind TEXT NOT NULL,
    issuer_ref TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    stream_category TEXT NOT NULL DEFAULT '',
    verified INTEGER NOT NULL DEFAULT 0,
    verified_by TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    -- PR-34: what the document speaks to, and the event it decides.
    obligation TEXT NOT NULL DEFAULT '',
    event_ref TEXT NOT NULL DEFAULT '',
    event_class TEXT NOT NULL DEFAULT '',
    event_outcome TEXT NOT NULL DEFAULT '',
    valid_from TEXT,
    valid_to TEXT,
    verified_at TEXT
);
CREATE TABLE IF NOT EXISTS route_assessments (
    id TEXT PRIMARY KEY,
    profile_version_id TEXT NOT NULL REFERENCES authority_profile_versions(id),
    status TEXT NOT NULL,
    dimensions_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    evaluator_version TEXT NOT NULL,
    assessed_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    organisation_id TEXT,
    project_id TEXT,
    actor_person_id TEXT,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    previous_digest TEXT NOT NULL,
    digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS idempotency_keys (
    scope TEXT NOT NULL,
    idem_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status INTEGER NOT NULL,
    body_json TEXT NOT NULL,
    PRIMARY KEY (scope, idem_key)
);

-- ---------------------------------------------------------------------------
-- PR-2 iteration (Iteration 4): cases/batches, custody, evidence, transport.
-- These relations extend the PR-1 slice; the audit journal shape (seq,
-- previous_digest, payload_digest) is reused unchanged so PR-5/6 signing and
-- export iterations can rebuild projections from durable facts.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    opening_litres TEXT,
    opening_state TEXT NOT NULL DEFAULT 'unknown'
        CHECK (opening_state IN ('unknown','measured','estimated')),
    event_purpose TEXT NOT NULL DEFAULT '',
    responsible_person_id TEXT,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','submitted','closed')),
    created_by_org TEXT NOT NULL,
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL,
    current_revision_no INTEGER NOT NULL DEFAULT 0,
    closed_at TEXT
);

CREATE TABLE IF NOT EXISTS batch_revisions (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    revision_no INTEGER NOT NULL,
    parent_revision_id TEXT,
    kind TEXT NOT NULL DEFAULT 'material'
        CHECK (kind IN ('material','administrative')),
    change_reason TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    physical_boundary TEXT NOT NULL DEFAULT '',
    manifest_digest TEXT,
    sealed_at TEXT,
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(batch_id, revision_no)
);

CREATE TABLE IF NOT EXISTS batch_assets (
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    facility_id TEXT NOT NULL,
    asset_type TEXT NOT NULL,
    external_id TEXT NOT NULL,
    alias TEXT NOT NULL DEFAULT '',
    UNIQUE(revision_id, asset_type, external_id)
);

CREATE TABLE IF NOT EXISTS batch_quantities (
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    requested_raw TEXT,
    requested_litres TEXT,
    unit TEXT NOT NULL DEFAULT 'L',
    precision TEXT NOT NULL DEFAULT '',
    basis_of_estimate TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'measured'
        CHECK (state IN ('missing','zero','estimated','measured')),
    rate_unit TEXT,
    proposed_interval_start TEXT,
    proposed_interval_end TEXT,
    time_zone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    measurement_source TEXT NOT NULL DEFAULT '',
    UNIQUE(revision_id)
);

CREATE TABLE IF NOT EXISTS batch_declarations (
    id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    additive_name TEXT NOT NULL,
    product_id TEXT NOT NULL DEFAULT '',
    supplier TEXT NOT NULL DEFAULT '',
    sds_version TEXT NOT NULL DEFAULT '',
    reported_amount TEXT,
    unit TEXT NOT NULL DEFAULT 'L',
    source TEXT NOT NULL DEFAULT '',
    completeness_assertion TEXT NOT NULL DEFAULT '',
    restricted_ref TEXT,
    status TEXT NOT NULL DEFAULT 'unknown'
        CHECK (status IN ('unknown','declared','disclosed','restricted')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batch_splits (
    id TEXT PRIMARY KEY,
    parent_batch_id TEXT NOT NULL REFERENCES batches(id),
    child_batch_id TEXT NOT NULL REFERENCES batches(id),
    allocated_litres TEXT NOT NULL,
    reserved_at TEXT NOT NULL,
    created_by_person TEXT NOT NULL,
    UNIQUE(parent_batch_id, child_batch_id)
);

CREATE TABLE IF NOT EXISTS samples (
    id TEXT PRIMARY KEY,
    parent_sample_id TEXT,
    batch_revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    collection_actor TEXT NOT NULL,
    location_ref TEXT NOT NULL DEFAULT '',
    source_time TEXT NOT NULL,
    custodian TEXT NOT NULL DEFAULT '',
    seal_ref TEXT,
    final_disposition TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed','disputed')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS custody_handoffs (
    id TEXT PRIMARY KEY,
    sample_id TEXT NOT NULL REFERENCES samples(id),
    sender_org TEXT,
    sender_assertion TEXT NOT NULL,
    intended_recipient TEXT NOT NULL DEFAULT '',
    recipient_org TEXT,
    acceptance_ref TEXT,
    receipt_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (receipt_status IN ('pending','accepted','denied','broken')),
    handoff_status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    UNIQUE(sample_id, acceptance_ref)
);

CREATE TABLE IF NOT EXISTS evidence_files (
    id TEXT PRIMARY KEY,
    issuer TEXT NOT NULL,
    report_id TEXT NOT NULL DEFAULT '',
    issue_time TEXT,
    amendment_link TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL DEFAULT '',
    result_text TEXT NOT NULL DEFAULT '',
    qualifier TEXT NOT NULL DEFAULT '',
    unit TEXT NOT NULL DEFAULT '',
    reporting_limit TEXT NOT NULL DEFAULT '',
    analyst_or_org TEXT NOT NULL DEFAULT '',
    review_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (review_status IN ('pending','in_review','accepted','rejected','superseded')),
    provenance TEXT NOT NULL DEFAULT '',
    raw_digest TEXT NOT NULL,
    media_type TEXT NOT NULL DEFAULT '',
    file_length INTEGER NOT NULL DEFAULT 0,
    scan_status TEXT NOT NULL DEFAULT 'quarantined'
        CHECK (scan_status IN ('quarantined','scanned','cleared')),
    immutable_version INTEGER NOT NULL DEFAULT 1,
    supersedes_id TEXT,
    batch_revision_id TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(issuer, report_id, immutable_version)
);

CREATE TABLE IF NOT EXISTS lab_certificates (
    id TEXT PRIMARY KEY,
    certificate_number TEXT NOT NULL,
    scope_attachment_digest TEXT NOT NULL DEFAULT '',
    valid_from TEXT,
    valid_to TEXT,
    source_checked TEXT NOT NULL DEFAULT '',
    reviewer TEXT NOT NULL DEFAULT '',
    discrepancy TEXT NOT NULL DEFAULT '',
    follow_up TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'recorded',
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lab_certificate_scopes (
    certificate_id TEXT NOT NULL REFERENCES lab_certificates(id),
    matrix TEXT NOT NULL,
    parameter TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (certificate_id, matrix, parameter, method)
);

CREATE TABLE IF NOT EXISTS evidence_attestations (
    id TEXT PRIMARY KEY,
    evidence_id TEXT NOT NULL REFERENCES evidence_files(id),
    certificate_id TEXT NOT NULL REFERENCES lab_certificates(id),
    matrix_reported TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','in_scope','out_of_scope')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS consignments (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    carrier TEXT NOT NULL DEFAULT '',
    vehicle_ref TEXT NOT NULL DEFAULT '',
    dispatch_ref TEXT NOT NULL,
    receiving_ref TEXT NOT NULL DEFAULT '',
    declared_litres TEXT NOT NULL,
    movement_basis TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','in_transit','closed')),
    dispatched_at TEXT,
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS consignment_receipts (
    id TEXT PRIMARY KEY,
    consignment_id TEXT NOT NULL REFERENCES consignments(id),
    receipt_ref TEXT NOT NULL,
    accepted_litres TEXT NOT NULL DEFAULT '0',
    returned_litres TEXT NOT NULL DEFAULT '0',
    rejected_litres TEXT NOT NULL DEFAULT '0',
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(consignment_id, receipt_ref)
);

CREATE TABLE IF NOT EXISTS waste_documents (
    id TEXT PRIMARY KEY,
    consignment_id TEXT NOT NULL REFERENCES consignments(id),
    doc_type TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- PR-3 iteration (Iteration 5): immutable inputs — policy/checks (PR-11/12),
-- submission packet/seal/tracking (PR-13), review (PR-14), signing
-- challenges/signatures (PR-15), decisions (PR-16), native signed evidence
-- (PR-38).  Audit journal shape reused unchanged.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS policy_versions (
    id TEXT PRIMARY KEY,
    policy_key TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    owner_org_id TEXT NOT NULL,
    owner_person_id TEXT NOT NULL,
    jurisdiction TEXT NOT NULL DEFAULT '',
    instrument_ref TEXT NOT NULL DEFAULT '',
    event_class TEXT NOT NULL DEFAULT '',
    units_basis TEXT NOT NULL DEFAULT '',
    time_basis TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    effective_from TEXT,
    effective_to TEXT,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft','pending_approval','active','superseded')),
    delegation_ref TEXT NOT NULL DEFAULT '',
    change_reason TEXT NOT NULL DEFAULT '',
    created_by_person TEXT NOT NULL,
    approved_by_person TEXT,
    approved_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(policy_key, version_no)
);

CREATE TABLE IF NOT EXISTS policy_rules (
    id TEXT PRIMARY KEY,
    policy_version_id TEXT NOT NULL REFERENCES policy_versions(id),
    rule_code TEXT NOT NULL,
    clause_ref TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT 'SUBMISSION'
        CHECK (stage IN ('SUBMISSION','COVERAGE','CLOSEOUT')),
    checklist TEXT NOT NULL DEFAULT 'shared'
        CHECK (checklist IN ('contractor','utility','shared')),
    severity TEXT NOT NULL DEFAULT 'mandatory'
        CHECK (severity IN ('mandatory','prohibition','advisory')),
    evaluator_kind TEXT NOT NULL,
    required_evidence TEXT NOT NULL DEFAULT '',
    reason_text TEXT NOT NULL DEFAULT '',
    resolver TEXT NOT NULL DEFAULT '',
    params_json TEXT NOT NULL DEFAULT '{}',
    test_cases_json TEXT NOT NULL DEFAULT '[]',
    UNIQUE(policy_version_id, rule_code)
);

CREATE TABLE IF NOT EXISTS check_runs (
    id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    policy_version_id TEXT,
    policy_key TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL,
    checklist TEXT NOT NULL DEFAULT 'shared',
    event_class TEXT NOT NULL DEFAULT '',
    route TEXT NOT NULL DEFAULT '',
    input_digest TEXT NOT NULL,
    evaluator_version TEXT NOT NULL DEFAULT 'checks-v1',
    status TEXT NOT NULL,
    results_json TEXT NOT NULL DEFAULT '[]',
    blockers_json TEXT NOT NULL DEFAULT '[]',
    run_by_person TEXT NOT NULL,
    run_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS check_exceptions (
    id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    rule_code TEXT NOT NULL,
    authorised_by_person TEXT NOT NULL,
    authorised_by_org TEXT NOT NULL,
    reason TEXT NOT NULL,
    basis_ref TEXT NOT NULL DEFAULT '',
    expires_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL UNIQUE REFERENCES batch_revisions(id),
    batch_id TEXT NOT NULL REFERENCES batches(id),
    project_id TEXT NOT NULL,
    policy_version_id TEXT,
    check_run_id TEXT,
    destination TEXT NOT NULL DEFAULT '',
    declared_omissions_json TEXT NOT NULL DEFAULT '[]',
    unresolved_advisory_json TEXT NOT NULL DEFAULT '[]',
    attestation_text TEXT NOT NULL DEFAULT '',
    manifest_json TEXT NOT NULL,
    manifest_digest TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'sealed'
        CHECK (status IN ('sealed','dispatched','closed')),
    dispatch_status TEXT NOT NULL DEFAULT 'not_dispatched',
    dispatch_ref TEXT,
    dispatched_at TEXT,
    dispatched_by_person TEXT,
    reviewer_receipt_status TEXT NOT NULL DEFAULT 'pending',
    reviewer_receipt_ref TEXT,
    reviewer_receipt_at TEXT,
    official_receipt_status TEXT NOT NULL DEFAULT 'pending',
    official_receipt_ref TEXT,
    official_receipt_at TEXT,
    sealed_by_person TEXT NOT NULL,
    sealed_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reviews (
    id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    assignee_person_id TEXT NOT NULL,
    assignee_org_id TEXT,
    status TEXT NOT NULL DEFAULT 'assigned'
        CHECK (status IN ('assigned','in_review','changes_requested','completed')),
    assigned_by_person TEXT NOT NULL,
    due_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_questions (
    id TEXT PRIMARY KEY,
    review_id TEXT NOT NULL REFERENCES reviews(id),
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    category TEXT NOT NULL CHECK (category IN ('missing_evidence','substantive_objection')),
    field_ref TEXT NOT NULL DEFAULT '',
    clause_ref TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL,
    next_owner_person_id TEXT,
    next_owner_org_id TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
    resolution_text TEXT NOT NULL DEFAULT '',
    resolution_evidence_ref TEXT NOT NULL DEFAULT '',
    resolved_by_person TEXT,
    resolved_at TEXT,
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS signing_challenges (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    submission_id TEXT,
    manifest_digest TEXT NOT NULL,
    intent TEXT NOT NULL,
    role_ref TEXT NOT NULL DEFAULT '',
    statement TEXT NOT NULL DEFAULT '',
    delegation_ref TEXT NOT NULL DEFAULT '',
    packet_context_json TEXT NOT NULL DEFAULT '{}',
    actor_person_id TEXT NOT NULL,
    actor_org_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','consumed','refused','expired','stale')),
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS signatures (
    id TEXT PRIMARY KEY,
    challenge_id TEXT,
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    submission_id TEXT,
    manifest_digest TEXT NOT NULL,
    intent TEXT NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'signed' CHECK (outcome IN ('signed','refused')),
    signer_person_id TEXT NOT NULL,
    signer_org_id TEXT NOT NULL,
    role_ref TEXT NOT NULL DEFAULT '',
    delegation_ref TEXT NOT NULL DEFAULT '',
    statement TEXT NOT NULL DEFAULT '',
    provider_name TEXT NOT NULL DEFAULT '',
    provider_proof_ref TEXT NOT NULL DEFAULT '',
    proof_digest TEXT NOT NULL DEFAULT '',
    refusal_reason TEXT NOT NULL DEFAULT '',
    signed_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    submission_id TEXT,
    -- PRD §14: a later decision references the previous one.  Nullable: the
    -- first decision of a case references nothing.
    supersedes_decision_id TEXT,
    intent TEXT NOT NULL CHECK (intent IN
        ('RECEIPT','REQUEST_CHANGES','REFUSAL','TREATMENT_RETEST','DIVERSION',
         'EXTERNAL_AUTHORISATION')),
    is_authorisation INTEGER NOT NULL DEFAULT 0,
    issuer_org_id TEXT NOT NULL,
    issuer_person_id TEXT,
    issuer_ref TEXT NOT NULL DEFAULT '',
    recorder_person_id TEXT NOT NULL,
    recorder_org_id TEXT NOT NULL,
    external_ref TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    quantity_basis TEXT NOT NULL DEFAULT '',
    effective_from TEXT,
    effective_to TEXT,
    conditions_json TEXT NOT NULL DEFAULT '[]',
    verification_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (verification_status IN ('pending','verified','rejected')),
    verified_by_person TEXT,
    verified_at TEXT,
    reliance_status TEXT NOT NULL DEFAULT 'recorded_only',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- PRD §01/§14: "a signed passport can document a refusal, a withdrawal or an
-- unresolved disagreement just as clearly as an authorisation" and "a later
-- decision references the previous one and carries its own authority".  A
-- withdrawal is therefore its own signed record: it names the decision it
-- withdraws, the issuer that carried the original authority, and the evidence
-- of the withdrawing act.  It is verified like any other external decision.
CREATE TABLE IF NOT EXISTS decision_withdrawals (
    id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL REFERENCES decisions(id),
    revision_id TEXT NOT NULL REFERENCES batch_revisions(id),
    issuer_org_id TEXT NOT NULL,
    issuer_person_id TEXT,
    recorder_person_id TEXT NOT NULL,
    recorder_org_id TEXT NOT NULL,
    withdrawal_ref TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    effective_from TEXT,
    verification_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (verification_status IN ('pending','verified','rejected')),
    verified_by_person TEXT,
    verified_at TEXT,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_decision_withdrawals_decision
    ON decision_withdrawals(decision_id);

CREATE TABLE IF NOT EXISTS signed_artefacts (
    id TEXT PRIMARY KEY,
    artefact_kind TEXT NOT NULL CHECK (artefact_kind IN
        ('NATIVE_SIGNED_DOCUMENT','PROVIDER_PROOF','REGULATOR_ISSUED_DOCUMENT',
         'PARTY_ATTESTATION')),
    issuer_org_id TEXT NOT NULL,
    issuer_ref TEXT NOT NULL DEFAULT '',
    recorder_person_id TEXT NOT NULL,
    recorder_org_id TEXT NOT NULL,
    evidence_file_id TEXT,
    signature_id TEXT,
    raw_digest TEXT NOT NULL,
    media_type TEXT NOT NULL DEFAULT '',
    file_length INTEGER NOT NULL DEFAULT 0,
    provider_ref TEXT NOT NULL DEFAULT '',
    certificate_chain_digest TEXT NOT NULL DEFAULT '',
    validation_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (validation_status IN ('pending','verified','rejected')),
    validated_by_person TEXT,
    validated_at TEXT,
    device_facts TEXT NOT NULL DEFAULT 'unknown',
    batch_revision_id TEXT,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

"""

from .schema_iter6 import ITER6_SCHEMA
from .schema_pr05 import PR05_SCHEMA
from .schema_pr06 import BATCH_QUANTITY_COLUMNS
from .schema_pr07 import PR07_SCHEMA
from .schema_pr08 import PR08_SCHEMA
from .schema_pr09 import CUSTODY_HANDOFF_COLUMNS, SAMPLE_COLUMNS
from .schema_pr10 import DECISION_COLUMNS
from .schema_pr11 import CHECK_RUN_COLUMNS
from .schema_pr13 import SUBMISSION_COLUMNS
from .schema_pr21 import CLOSEOUT_RUN_COLUMNS
from .schema_pr24 import PR24_COLUMNS, PR24_SCHEMA
from .schema_pr25 import PR25_COLUMNS, PR25_SCHEMA
from .schema_pr29 import PR29_COLUMNS, PR29_SCHEMA
from .schema_pr30 import PR30_COLUMNS, PR30_SCHEMA
from .schema_pr32 import PR32_COLUMNS, PR32_SCHEMA
from .schema_pr33 import PR33_COLUMNS
from .schema_pr34 import PR34_COLUMNS
from .schema_pr35 import PR35_COLUMNS
from .schema_pr36 import PR36_COLUMNS, PR36_SCHEMA
from .schema_pr37 import PR37_COLUMNS, PR37_SCHEMA
from .schema_pr38 import (PR38_COLUMNS, PR38_SCHEMA, PR38_SIGNER_KEYS_REBUILD)
from .schema_pr39 import PR39_COLUMNS, PR39_SCHEMA
from .schema_pr40 import PR40_COLUMNS, PR40_SCHEMA
from .schema_acceptance_suite import ACCEPTANCE_SUITE_SCHEMA
from .schema_pilot_signoff import PILOT_SIGNOFF_SCHEMA
from .schema_register import REGISTER_SCHEMA
from .schema_handover import HANDOVER_SCHEMA
from .schema_plan_change import PLAN_CHANGE_SCHEMA
from .schema_leads import SCHEMA as LEADS_SCHEMA
from .schema_probe import SCHEMA as PROBE_SCHEMA
from .schema_parties import PARTIES_COLUMNS
from .schema_counting import COUNTING_SCHEMA
from .schema_demand import DEMAND_SCHEMA
from .schema_interviews import INTERVIEWS_SCHEMA
from .schema_smallest_sale import SMALLEST_SALE_SCHEMA
from .schema_offers import OFFERS_SCHEMA
from .schema_alternatives import ALTERNATIVES_SCHEMA
from .schema_replays import REPLAYS_SCHEMA
from .schema_gap_claims import GAP_CLAIMS_SCHEMA
from .schema_sales_surface import SALES_SURFACE_SCHEMA
from .schema_pr62 import PR62_COLUMNS
from .schema_advisory_inbox import ADVISORY_INBOX_SCHEMA
from .schema_decision_record import DECISION_RECORD_SCHEMA
from .schema_discovery import DISCOVERY_COLUMNS, DISCOVERY_SCHEMA
from .schema_next_project import NEXT_PROJECT_SCHEMA
from .schema_planning_study import PLANNING_STUDY_SCHEMA
from .schema_release_acceptance import RELEASE_ACCEPTANCE_SCHEMA
from .schema_shadow_observation import SHADOW_OBSERVATION_SCHEMA
from .schema_signed_history import SIGNED_HISTORY_SCHEMA
from .schema_workflow import WORKFLOW_SCHEMA
from .schema_pr41 import PR41_COLUMNS

SCHEMA += PR24_SCHEMA
SCHEMA += PR25_SCHEMA
SCHEMA += PR29_SCHEMA
SCHEMA += PR30_SCHEMA
SCHEMA += PR32_SCHEMA
SCHEMA += PR39_SCHEMA
SCHEMA += PR40_SCHEMA
SCHEMA += DECISION_RECORD_SCHEMA
SCHEMA += DISCOVERY_SCHEMA
SCHEMA += WORKFLOW_SCHEMA
SCHEMA += SIGNED_HISTORY_SCHEMA
SCHEMA += SHADOW_OBSERVATION_SCHEMA
SCHEMA += NEXT_PROJECT_SCHEMA
SCHEMA += RELEASE_ACCEPTANCE_SCHEMA
SCHEMA += PLANNING_STUDY_SCHEMA
SCHEMA += ADVISORY_INBOX_SCHEMA
SCHEMA += ACCEPTANCE_SUITE_SCHEMA
SCHEMA += PILOT_SIGNOFF_SCHEMA
SCHEMA += REGISTER_SCHEMA
SCHEMA += HANDOVER_SCHEMA
SCHEMA += PLAN_CHANGE_SCHEMA
SCHEMA += LEADS_SCHEMA
SCHEMA += COUNTING_SCHEMA
SCHEMA += DEMAND_SCHEMA
SCHEMA += INTERVIEWS_SCHEMA
SCHEMA += SMALLEST_SALE_SCHEMA
SCHEMA += OFFERS_SCHEMA
SCHEMA += ALTERNATIVES_SCHEMA
SCHEMA += REPLAYS_SCHEMA
SCHEMA += GAP_CLAIMS_SCHEMA
SCHEMA += SALES_SURFACE_SCHEMA
SCHEMA += PROBE_SCHEMA
SCHEMA += PR36_SCHEMA
SCHEMA += PR37_SCHEMA
SCHEMA += PR38_SCHEMA
SCHEMA += ITER6_SCHEMA
SCHEMA += PR05_SCHEMA
SCHEMA += PR07_SCHEMA
SCHEMA += PR08_SCHEMA



class Store:
    """One sqlite connection per operation; PR-1 is a single-node pilot
    store.  Mutations run inside explicit transactions so the journal
    row and the state change commit (or fail) together (PRD 09)."""

    def __init__(self, path: str = ":memory:"):
        self.path = path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self._rebuild_signer_keys()
        self._ensure_columns("batch_quantities", BATCH_QUANTITY_COLUMNS)
        self._ensure_columns("samples", SAMPLE_COLUMNS)
        self._ensure_columns("custody_handoffs", CUSTODY_HANDOFF_COLUMNS)
        self._ensure_columns("decisions", DECISION_COLUMNS)
        self._ensure_columns("check_runs", CHECK_RUN_COLUMNS)
        self._ensure_columns("submissions", SUBMISSION_COLUMNS)
        self._ensure_columns("closeout_runs", CLOSEOUT_RUN_COLUMNS)
        for table, columns in PR24_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR25_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR29_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR30_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR32_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR39_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR40_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR41_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in DISCOVERY_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR33_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR34_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR35_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR36_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PARTIES_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR62_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR37_COLUMNS.items():
            self._ensure_columns(table, columns)
        for table, columns in PR38_COLUMNS.items():
            self._ensure_columns(table, columns)

    def _rebuild_signer_keys(self):
        """Drop `signer_keys`' UNIQUE(org_id, purpose) so a key can be rotated.

        SQLite cannot alter a table constraint, so the table is rebuilt and every
        row carried across unchanged.  No foreign key references `signer_keys`
        (packages and timestamps store the key id as a plain column), so the
        rebuild cannot orphan a row.  A no-op once the table is already rebuilt
        and on a database created by this version.
        """
        row = self.conn.execute("SELECT sql FROM sqlite_master WHERE type='table'"
                                " AND name='signer_keys'").fetchone()
        if not row or "UNIQUE(org_id, purpose)" not in (row[0] or "").replace("\n", " "):
            return
        self.conn.executescript(PR38_SIGNER_KEYS_REBUILD)
        self.conn.commit()

    def _ensure_columns(self, table, columns):
        """Additive, idempotent column migration (ADR 11).  ``table`` and
        column names/DDLs are internal constants from schema modules -
        never user input - so formatting them into DDL is safe here."""
        existing = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
        for name, ddl in columns.items():
            if name not in existing:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
        self.conn.commit()

    @contextmanager
    def tx(self):
        with self._lock:
            try:
                yield self.conn
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def q(self, sql, params=()):
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def q1(self, sql, params=()):
        rows = self.q(sql, params)
        return rows[0] if rows else None

    # -- append-only audit journal (PRD 14: Event, outbox row shape) --
    def append_event(self, conn, *, organisation_id, project_id, actor_person_id,
                     action, entity_type, entity_id, payload) -> dict:
        last = conn.execute(
            "SELECT digest FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
        previous = last["digest"] if last else "GENESIS"
        recorded_at = now_iso()
        body = {
            "organisation_id": organisation_id, "project_id": project_id,
            "actor_person_id": actor_person_id, "action": action,
            "entity_type": entity_type, "entity_id": entity_id,
            "payload": payload, "recorded_at": recorded_at,
            "previous_digest": previous,
        }
        digest = sha256_hex(canonical_json(body))
        from .util import new_id
        event_id = new_id("EV")
        conn.execute(
            "INSERT INTO audit_events(event_id, organisation_id, project_id,"
            " actor_person_id, action, entity_type, entity_id, payload_json,"
            " recorded_at, previous_digest, digest)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (event_id, organisation_id, project_id, actor_person_id, action,
             entity_type, entity_id, json.dumps(payload, sort_keys=True),
             recorded_at, previous, digest))
        return {"event_id": event_id, "digest": digest, "recorded_at": recorded_at}

    def verify_chain(self) -> bool:
        prev = "GENESIS"
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM audit_events ORDER BY seq").fetchall()
        for r in rows:
            if r["previous_digest"] != prev:
                return False
            body = {
                "organisation_id": r["organisation_id"], "project_id": r["project_id"],
                "actor_person_id": r["actor_person_id"], "action": r["action"],
                "entity_type": r["entity_type"], "entity_id": r["entity_id"],
                "payload": json.loads(r["payload_json"]),
                "recorded_at": r["recorded_at"], "previous_digest": prev,
            }
            if sha256_hex(canonical_json(body)) != r["digest"]:
                return False
            prev = r["digest"]
        return True

    def events_for(self, entity_type, entity_id):
        return self.q(
            "SELECT * FROM audit_events WHERE entity_type=? AND entity_id=?"
            " ORDER BY seq", (entity_type, entity_id))
