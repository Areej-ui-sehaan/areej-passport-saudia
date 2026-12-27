"""PR-24..PR-28 schema: evidence package, verification, retention,
disclosure and exit (PRD 10 / 16 / 23).

Additive only: ``CREATE TABLE IF NOT EXISTS`` plus the ADR 11
``PRAGMA table_info`` + ``ALTER TABLE`` column pattern applied by
``Store.__init__``.  Nothing here rewrites existing relations — an export
must be reconstructable from the durable facts older iterations already
write, so this module adds the archive ledger around them, never a second
copy of the case state.
"""

PR24_SCHEMA = """
-- ---------------------------------------------------------------------------
-- PR-24 export packages.  The package content (files) is retained so the
-- delivered copy can be verified after the billed account closes (PR-28);
-- packaging metadata (package id, packaging time, archive timestamp,
-- detached signature) is deliberately outside the signed content digest so
-- the same committed sequence exports to the same signed content hash.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS export_packages (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    batch_id TEXT REFERENCES batches(id),
    as_of_seq INTEGER NOT NULL,
    cutoff_recorded_at TEXT NOT NULL,
    profile TEXT NOT NULL DEFAULT 'FULL'
        CHECK (profile IN ('FULL','REDACTED')),
    completeness TEXT NOT NULL,
    claims_original_completeness INTEGER NOT NULL DEFAULT 0,
    content_digest TEXT NOT NULL,
    signature_value TEXT NOT NULL DEFAULT '',
    signer_key_id TEXT NOT NULL DEFAULT '',
    signer_person_id TEXT NOT NULL DEFAULT '',
    signer_org_id TEXT NOT NULL DEFAULT '',
    derivative_of_package_id TEXT,
    derivative_of_content_digest TEXT NOT NULL DEFAULT '',
    redaction_categories_json TEXT NOT NULL DEFAULT '[]',
    omissions_json TEXT NOT NULL DEFAULT '[]',
    authority_ref TEXT NOT NULL DEFAULT '',
    disclosure_review_id TEXT,
    created_by_person TEXT NOT NULL,
    created_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_export_packages_project
    ON export_packages(project_id, created_at);
-- Two exports of the same committed sequence intentionally share a content
-- digest: the packaging date differs, the signed content does not (PR-24).
CREATE INDEX IF NOT EXISTS idx_export_packages_content
    ON export_packages(content_digest, profile);

CREATE TABLE IF NOT EXISTS export_package_files (
    package_id TEXT NOT NULL REFERENCES export_packages(id),
    path TEXT NOT NULL,
    logical_id TEXT NOT NULL DEFAULT '',
    entry_kind TEXT NOT NULL DEFAULT 'record',
    signed_content INTEGER NOT NULL DEFAULT 1,
    inclusion TEXT NOT NULL DEFAULT 'supplied',
    length INTEGER NOT NULL DEFAULT 0,
    digest TEXT NOT NULL,
    content BLOB NOT NULL,
    PRIMARY KEY (package_id, path)
);

CREATE TABLE IF NOT EXISTS export_verifications (
    id TEXT PRIMARY KEY,
    package_id TEXT NOT NULL REFERENCES export_packages(id),
    outcome TEXT NOT NULL,
    files_verdict TEXT NOT NULL DEFAULT 'unknown',
    signer_verdict TEXT NOT NULL DEFAULT 'unknown',
    time_verdict TEXT NOT NULL DEFAULT 'unknown',
    history_verdict TEXT NOT NULL DEFAULT 'unknown',
    freshness_verdict TEXT NOT NULL DEFAULT 'unknown',
    scope_verdict TEXT NOT NULL DEFAULT 'unknown',
    witnessed_seq INTEGER,
    detail_json TEXT NOT NULL DEFAULT '{}',
    verifier_version TEXT NOT NULL,
    verified_by_person TEXT NOT NULL,
    verified_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_export_verifications_package
    ON export_verifications(package_id, created_at);

-- Pilot signer keys.  The verification interface is a trust policy handed
-- over through an independent administrative channel; a key that appears
-- only inside the archive is never trusted (PRD 16 / PR-25).
CREATE TABLE IF NOT EXISTS signer_keys (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES organisations(id),
    person_id TEXT,
    purpose TEXT NOT NULL,
    secret TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
    created_at TEXT NOT NULL,
    UNIQUE(org_id, purpose)
);

CREATE TABLE IF NOT EXISTS archive_timestamps (
    id TEXT PRIMARY KEY,
    package_id TEXT NOT NULL REFERENCES export_packages(id),
    content_digest TEXT NOT NULL,
    tsa_key_id TEXT NOT NULL,
    token_digest TEXT NOT NULL,
    timestamped_at TEXT NOT NULL,
    chain_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- PR-27 disclosure register: restricted / shared / releasable fields and
-- the review that authorises an omission in a signed derivative.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS field_classifications (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id),
    field_ref TEXT NOT NULL,
    classification TEXT NOT NULL
        CHECK (classification IN ('restricted','shared','releasable')),
    reason TEXT NOT NULL DEFAULT '',
    authority_ref TEXT NOT NULL DEFAULT '',
    defined_by_person TEXT NOT NULL,
    defined_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(project_id, field_ref)
);

CREATE TABLE IF NOT EXISTS disclosure_reviews (
    id TEXT PRIMARY KEY,
    package_id TEXT NOT NULL REFERENCES export_packages(id),
    requested_by_person TEXT NOT NULL,
    requested_by_org TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN
        ('PUBLIC_AUTHORITY','SHARED_REVIEW','LIMITED_PARTNER')),
    authority_ref TEXT NOT NULL DEFAULT '',
    categories_json TEXT NOT NULL DEFAULT '[]',
    designated_reviewer_person TEXT NOT NULL,
    designated_reviewer_org TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'requested'
        CHECK (status IN ('requested','approved','rejected')),
    decision_ref TEXT NOT NULL DEFAULT '',
    decided_by_person TEXT,
    decided_by_org TEXT,
    decided_at TEXT,
    second_check_person TEXT,
    second_check_at TEXT,
    derivative_package_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_disclosure_reviews_package
    ON disclosure_reviews(package_id, status);

-- PR-27 amendment (ADR 37): the Right to Information procedure behind a
-- public-authority release - the exemption each withheld category relies on,
-- the severability decision, and the third-party notice and representation.
CREATE TABLE IF NOT EXISTS disclosure_exemptions (
    id TEXT PRIMARY KEY,
    review_id TEXT NOT NULL REFERENCES disclosure_reviews(id),
    category TEXT NOT NULL,
    clause TEXT NOT NULL,
    basis TEXT NOT NULL DEFAULT '',
    public_interest_override INTEGER NOT NULL DEFAULT 0,
    override_basis TEXT NOT NULL DEFAULT '',
    recorded_by_person TEXT NOT NULL,
    recorded_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(review_id, category)
);

CREATE TABLE IF NOT EXISTS disclosure_third_parties (
    id TEXT PRIMARY KEY,
    review_id TEXT NOT NULL REFERENCES disclosure_reviews(id),
    organisation_id TEXT NOT NULL REFERENCES organisations(id),
    notice_ref TEXT NOT NULL DEFAULT '',
    notice_served_at TEXT,
    representation_due_at TEXT,
    representation_ref TEXT NOT NULL DEFAULT '',
    representation_outcome TEXT NOT NULL DEFAULT ''
        CHECK (representation_outcome IN ('','NO_OBJECTION','OBJECTION','WAIVED')),
    objection_basis TEXT NOT NULL DEFAULT '',
    confidentiality_mark INTEGER NOT NULL DEFAULT 0,
    waived_reason TEXT NOT NULL DEFAULT '',
    responded_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(review_id, organisation_id)
);
CREATE INDEX IF NOT EXISTS idx_disclosure_third_parties_review
    ON disclosure_third_parties(review_id, responded_at);

-- ---------------------------------------------------------------------------
-- PR-26 retention: schedule rules by record class and party, preservation
-- holds owned by one organisation, and the disposition ledger.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS retention_schedules (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id),
    record_class TEXT NOT NULL,
    party_org_id TEXT NOT NULL DEFAULT '*',
    jurisdiction TEXT NOT NULL DEFAULT 'IN-MH',
    trigger_kind TEXT NOT NULL DEFAULT 'CASE_CLOSED'
        CHECK (trigger_kind IN ('CASE_CLOSED','CONTRACT_END','RECORDED')),
    minimum_days INTEGER NOT NULL,
    extension_days INTEGER NOT NULL DEFAULT 0,
    disclosure_status TEXT NOT NULL DEFAULT 'shared'
        CHECK (disclosure_status IN ('restricted','shared','releasable')),
    basis_ref TEXT NOT NULL DEFAULT '',
    approved_by_person TEXT NOT NULL,
    approved_by_org TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded')),
    created_at TEXT NOT NULL,
    UNIQUE(project_id, record_class, party_org_id)
);

CREATE TABLE IF NOT EXISTS retention_preservation_holds (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    scope_ref TEXT NOT NULL,
    record_class TEXT NOT NULL,
    owner_org_id TEXT NOT NULL REFERENCES organisations(id),
    owner_person_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    basis_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','released')),
    released_by_person TEXT,
    released_by_org TEXT,
    released_at TEXT,
    release_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_retention_holds_scope
    ON retention_preservation_holds(project_id, scope_ref, status);

CREATE TABLE IF NOT EXISTS retention_dispositions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    batch_id TEXT REFERENCES batches(id),
    request_kind TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    requested_effective_at TEXT,
    outcome TEXT NOT NULL
        CHECK (outcome IN ('RETAINED','AUTHORISED')),
    blockers_json TEXT NOT NULL DEFAULT '[]',
    requested_by_person TEXT NOT NULL,
    requested_by_org TEXT NOT NULL,
    decided_by_person TEXT,
    decided_by_org TEXT,
    decided_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_retention_dispositions_batch
    ON retention_dispositions(batch_id, created_at);

CREATE TABLE IF NOT EXISTS disposition_log (
    id TEXT PRIMARY KEY,
    disposition_id TEXT NOT NULL REFERENCES retention_dispositions(id),
    record_class TEXT NOT NULL,
    party_org_id TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    basis_ref TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- PR-28 exit: copies and verifier to both approved destinations, recorded
-- acceptance, residual obligations, successor and account deactivation.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS exit_deliveries (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    package_id TEXT NOT NULL REFERENCES export_packages(id),
    verifier_version TEXT NOT NULL,
    verifier_ref TEXT NOT NULL,
    successor_org_id TEXT,
    residual_obligations_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','delivered','accepted','account_closed')),
    deactivation_ref TEXT NOT NULL DEFAULT '',
    deactivated_at TEXT,
    created_by_person TEXT NOT NULL,
    created_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- PR-28 amendment (ADR 38): the exit plan that must exist before the first
-- live case, recorded transfer/cost/successor responsibility, the retention
-- horizon the delivered verifier has to outlive, and the holds in force when
-- the billed account closes.
CREATE TABLE IF NOT EXISTS exit_plans (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    successor_org_id TEXT REFERENCES organisations(id),
    transfer_responsibility TEXT NOT NULL DEFAULT '',
    cost_responsibility TEXT NOT NULL DEFAULT '',
    funding_ref TEXT NOT NULL DEFAULT '',
    retrieval_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','superseded')),
    supersedes_id TEXT REFERENCES exit_plans(id),
    approved_by_person TEXT NOT NULL,
    approved_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exit_plans_project
    ON exit_plans(project_id, status);

CREATE TABLE IF NOT EXISTS exit_delivery_destinations (
    id TEXT PRIMARY KEY,
    delivery_id TEXT NOT NULL REFERENCES exit_deliveries(id),
    destination_org_id TEXT NOT NULL REFERENCES organisations(id),
    destination_role TEXT NOT NULL,
    package_id TEXT NOT NULL,
    package_content_digest TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','delivered','accepted')),
    delivered_at TEXT,
    accepted_by_person TEXT,
    accepted_at TEXT,
    acceptance_ref TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(delivery_id, destination_org_id, destination_role)
);
-- ---------------------------------------------------------------------------
-- PRD 17 export contract (PR-24 surface, PR-25 amendment): a request returns
-- a job id, the package is assembled later for the requested cutoff, and
-- entitlement is rechecked at assembly *and* at download.  Keeping the job
-- makes "the requester was entitled when they asked" and "the downloader is
-- entitled now" two separate, auditable facts.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS export_jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    batch_id TEXT REFERENCES batches(id),
    purpose TEXT NOT NULL,
    audience_json TEXT NOT NULL DEFAULT '[]',
    profile TEXT NOT NULL DEFAULT 'FULL',
    as_of_seq INTEGER NOT NULL,
    cutoff_recorded_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','assembling','assembled','downloaded','failed')),
    package_id TEXT REFERENCES export_packages(id),
    content_digest TEXT NOT NULL DEFAULT '',
    completeness TEXT NOT NULL DEFAULT '',
    failure_code TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    requested_by_person TEXT NOT NULL,
    requested_by_org TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    assembled_at TEXT,
    last_downloaded_at TEXT,
    last_downloaded_by TEXT,
    download_count INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_export_jobs_project
    ON export_jobs(project_id, requested_at);

-- ---------------------------------------------------------------------------
-- PR-26 amendment: obligations that cannot be resolved, the owner approval
-- that must precede retirement, the disposal evidence that records it, the
-- conflict referral when one party seeks deletion under another party's hold,
-- and the restore that applies the disposition ledger before records become
-- searchable again.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS retention_reviews (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    batch_id TEXT REFERENCES batches(id),
    record_class TEXT NOT NULL,
    party_org_id TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
    accountable_person TEXT NOT NULL,
    accountable_org TEXT NOT NULL,
    review_due_at TEXT NOT NULL,
    resolution TEXT NOT NULL DEFAULT '',
    resolved_by_person TEXT,
    resolved_by_org TEXT,
    resolved_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_retention_reviews_batch
    ON retention_reviews(batch_id, status);

CREATE TABLE IF NOT EXISTS disposal_certificates (
    id TEXT PRIMARY KEY,
    disposition_id TEXT NOT NULL UNIQUE
        REFERENCES retention_dispositions(id),
    project_id TEXT NOT NULL REFERENCES projects(id),
    batch_id TEXT REFERENCES batches(id),
    disposed_json TEXT NOT NULL DEFAULT '[]',
    backup_expires_at TEXT NOT NULL,
    ledger_digest TEXT NOT NULL,
    executed_by_person TEXT NOT NULL,
    executed_by_org TEXT NOT NULL,
    executed_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS retention_conflicts (
    id TEXT PRIMARY KEY,
    disposition_id TEXT NOT NULL REFERENCES retention_dispositions(id),
    project_id TEXT NOT NULL REFERENCES projects(id),
    batch_id TEXT REFERENCES batches(id),
    hold_ids_json TEXT NOT NULL DEFAULT '[]',
    referred_to_org_id TEXT NOT NULL,
    segregated_to_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'referred'
        CHECK (status IN ('referred','resolved')),
    resolution TEXT NOT NULL DEFAULT '',
    resolved_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_retention_conflicts_batch
    ON retention_conflicts(batch_id, status);

CREATE TABLE IF NOT EXISTS retention_restores (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    batch_id TEXT NOT NULL REFERENCES batches(id),
    searchable_json TEXT NOT NULL DEFAULT '[]',
    withheld_json TEXT NOT NULL DEFAULT '[]',
    applied_by_person TEXT NOT NULL,
    applied_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

# Additive columns that keep the original bytes an export must ship.
# They are applied to fresh and existing databases alike (ADR 11), so a
# database created by an earlier iteration gains them without a rewrite.
PR24_COLUMNS = {
    "evidence_files": {"content_blob": "BLOB"},
    "signed_artefacts": {"content_blob": "BLOB"},
    # PR-26 amendment (ADR 36): a schedule names the instrument that creates
    # the duty and may pin an explicit trigger date; a disposition records the
    # approval that precedes retirement and the disposal evidence that follows.
    "retention_schedules": {
        "instrument": "TEXT NOT NULL DEFAULT ''",
        "trigger_date": "TEXT",
    },
    # PR-27 amendment (ADR 37): the statutory route a public-authority
    # release took, recorded on the review itself.
    "disclosure_reviews": {
        "reviewer_capacity": "TEXT NOT NULL DEFAULT ''",
        "third_party_procedure": "TEXT NOT NULL DEFAULT ''",
        "severability": "TEXT NOT NULL DEFAULT ''",
        "severability_refusal": "TEXT NOT NULL DEFAULT ''",
        "override_clause": "TEXT NOT NULL DEFAULT ''",
        "override_basis": "TEXT NOT NULL DEFAULT ''",
        "mark_treatment": "TEXT NOT NULL DEFAULT ''",
        "decision_basis_json": "TEXT NOT NULL DEFAULT '[]'",
    },
    # PR-28 amendment (ADR 38): the plan a delivery is made under, the
    # horizon the verifier must outlive, and the holds in force at closure.
    "exit_deliveries": {
        "plan_id": "TEXT",
        "retention_horizon_at": "TEXT",
        "verifier_support_until": "TEXT",
        "custodian_org_id": "TEXT",
        "holds_at_closure_json": "TEXT NOT NULL DEFAULT '[]'",
        "verifier_release_id": "TEXT",
    },
    "retention_dispositions": {
        "state": "TEXT NOT NULL DEFAULT ''",
        "approval_note": "TEXT NOT NULL DEFAULT ''",
        "approved_by_person": "TEXT",
        "approved_by_org": "TEXT",
        "approved_at": "TEXT",
        "executed_at": "TEXT",
        "certificate_id": "TEXT",
        "execution_checks_json": "TEXT NOT NULL DEFAULT '[]'",
    },
}
