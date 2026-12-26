# Batch Passport for India — Product requirements and technical design

**Revision 2.0, 26 December 2026. Proposed Maharashtra pilot.**

A commissioning team needs to show which site conditions covered a batch of rinse water, what each party confirmed and how the final quantity was accounted for. Preserve the reason for a refusal as carefully as the evidence for acceptance. The site, regulator, network operator and receiving facility each retain their own powers and obligations.

**Release scope** — 40 pilot requirements, seven optional research requirements and 21 test groups. Start with the [India release requirements](#32-india-release-requirements) and the [worked example](#20-follow-batch-b-047-through-a-stop). The India requirements apply throughout the core design. A generic workflow cannot override a local restriction.

**Companion** — [India product and delivery plan](BatchPassport-Delivery-Plan.md). The proposed pilot is in the Trans Thane Creek (TTC) industrial belt of Navi Mumbai. All case records are fictional. No actual operator is represented as accepting commissioning water.

## Contents

- [01. The decision this product records](#01-the-decision-this-product-records)
- [02. Identity, delegation and separation](#02-identity-delegation-and-separation)
- [03. Organizations and authority scope](#03-organizations-and-authority-scope)
- [04. Build a batch passport](#04-build-a-batch-passport)
- [05. Custody and laboratory evidence](#05-custody-and-laboratory-evidence)
- [06. Policy and readiness checks](#06-policy-and-readiness-checks)
- [07. Review and countersignature](#07-review-and-countersignature)
- [08. Current status and emergency stops](#08-current-status-and-emergency-stops)
- [09. Actual disposition and closeout](#09-actual-disposition-and-closeout)
- [10. Evidence access and disclosure](#10-evidence-access-and-disclosure)
- [11. Reliability and usability](#11-reliability-and-usability)
- [12. Keep four state histories](#12-keep-four-state-histories)
- [13. Relational model and invariants](#13-relational-model-and-invariants)
- [14. Decision and audit records](#14-decision-and-audit-records)
- [15. Seal the exact evidence reviewed](#15-seal-the-exact-evidence-reviewed)
- [16. Export and verify without the vendor](#16-export-and-verify-without-the-vendor)
- [17. Command and query contract](#17-command-and-query-contract)
- [18. Concurrency and delivery semantics](#18-concurrency-and-delivery-semantics)
- [19. What users see under pressure](#19-what-users-see-under-pressure)
- [20. Follow batch B-047 through a stop](#20-follow-batch-b-047-through-a-stop)
- [21. Make uncertainty a visible state](#21-make-uncertainty-a-visible-state)
- [22. Trust boundaries and failure controls](#22-trust-boundaries-and-failure-controls)
- [23. Retention, rights and deletion](#23-retention-rights-and-deletion)
- [24. Observable failure and recovery](#24-observable-failure-and-recovery)
- [25. Decide what counts as an outcome](#25-decide-what-counts-as-an-outcome)
- [26. A bounded decision-support contract](#26-a-bounded-decision-support-contract)
- [27. Worked uncertainty and release gates](#27-worked-uncertainty-and-release-gates)
- [28. Route reviewed aggregate advisories](#28-route-reviewed-aggregate-advisories)
- [29. Acceptance suite for the pilot](#29-acceptance-suite-for-the-pilot)
- [30. Release and recovery tests](#30-release-and-recovery-tests)
- [31. Who signs off and what remains open](#31-who-signs-off-and-what-remains-open)
- [32. India release requirements](#32-india-release-requirements)
- [Linked sources](#linked-sources)

## 01. The decision this product records

A batch passport is the versioned record of a specific quantity of commissioning water, the evidence submitted about it, the authority’s response and its eventual disposition. A signed passport can document a refusal, a withdrawal or an unresolved disagreement just as clearly as an authorisation.

### Reading paths

- **Product and field teams** can start with the [fictional case](#20-follow-batch-b-047-through-a-stop), [screens](#19-what-users-see-under-pressure) and [role matrix](#02-identity-delegation-and-separation).
- **Engineering** can start with the [state histories](#12-keep-four-state-histories), [data model](#13-relational-model-and-invariants), [proof protocol](#15-seal-the-exact-evidence-reviewed) and [command contract](#17-command-and-query-contract).
- **Utility and records teams** can review the [stop path](#08-current-status-and-emergency-stops), [verification package](#16-export-and-verify-without-the-vendor), [retention rules](#23-retention-rights-and-deletion) and [signoff matrix](#31-who-signs-off-and-what-remains-open).
- **Founders and delivery leads** can pair the [acceptance tests](#29-acceptance-suite-for-the-pilot) with the [pilot scorecard](BatchPassport-Delivery-Plan.md#15-design-the-pilot-before-the-first-case) and [staffing budget](BatchPassport-Delivery-Plan.md#13-what-the-pilot-would-cost).

### Essential distinctions

| Term | Meaning in this specification |
| --- | --- |
| Batch | An identified body of material with defined physical boundaries and traceable history. |
| Revision | The exact version of the submitted description and attached evidence. It can change without the physical batch changing. |
| Proposal | A request for a bounded route, receiving point, quantity and time period. |
| Attestation | A person’s signed statement with a specific intent and scope. |
| Authorization | A decision independently issued through the accepted authority process. |
| Current status | A time-sensitive view of whether a recorded external decision still matches the known facts and restrictions. |
| Observation | An attributed statement about actual activity or later conditions. It can conflict with the authorised plan. |
| Protective hold | A product restriction pending review. It does not by itself create or cancel a legal authorisation. |
| Scope epoch | A version number that changes when a restriction or policy affecting a set of cases changes. |
| p95 | The value at or below which 95% of the measured observations fall. |

### Product promise

A reviewer who was absent from the project can later reconstruct what each party knew, signed, disputed and communicated at any given time. A field user can see whether an independently issued decision is on file, what it covers and whether the current record can still be relied upon.

| Release | Included | Explicit boundary |
| --- | --- | --- |
| P0, pilot | PR-01 through PR-40. Shared records, policy checks, signed revision, external disposition, stop directions, reconciliation, reproducible evidence package and audit. | One verified Maharashtra site profile at a time. Every official action stays with the appropriate party and accepted channel. |
| P1, repeat sites | Configuration templates, reviewed read-only connectors, structured response imports, portfolio metrics and improved onboarding. | No cross-site pooling by default. Templates carry structure only. Local policy requires fresh approval. |
| Research | R2-01 through R2-04 for optional decision support. R3-01 through R3-03 for an aggregate utility advisory inbox. | Feature flags off. No field recommendation until separate evaluation and release review. |

### Out of scope

No physical valve or controller interface, automatic permission, automatic regulatory filing, universal discharge thresholds, biological testing protocol, treatment recipe, guarantee of admissibility or determination of fault. A plant’s authorised professionals retain operational and technical decisions.

### Normative language

“Must” denotes a pilot acceptance condition. Targets marked proposed require partner ratification. All sample identifiers, event times, quantities and rules in the examples are fictional. The delivery plan supplies the business case and release gates G1 to G5.

> Success requires an independently verifiable record of what happened, including cases in which nobody authorised a discharge.

### How to interpret authority in the Indian release

“Utility” refers to the identified receiving or network organisation. It can be a municipal body, an industrial estate operator or an independent common effluent treatment plant (CETP) operator. These roles may be separate. A utility reviewer has no implied statutory powers. “Authority” means the actual issuer for the decision being recorded. An operational acceptance and a statutory consent have different issuers and purposes.

The product uses a site-specific list of applicable decisions. It does not assume India has a universal per-batch government passport. A standing instrument may be sufficient for a particular obligation if a competent reviewer confirms scope. A separate acceptance is required only where the reviewed arrangement calls for it. Never manufacture an event letter to complete a screen.

| Indian term | Data to preserve | Unsafe inference to prevent |
| --- | --- | --- |
| SPCB or PCC | State Pollution Control Board or Pollution Control Committee, jurisdiction and relevant instruments | A national default resolves every site-specific question |
| MPCB | Maharashtra Pollution Control Board, order and amendment references | Committee minutes are the final operative consent |
| MIDC | Maharashtra Industrial Development Corporation, estate and connection evidence where applicable | Every parcel in Navi Mumbai has the same operator |
| EC, CTE, CTO | Environmental clearance, Consent to Establish, Consent to Operate or supported exemption, each with scope | A CTE, EC or domestic connection alone covers commissioning discharge |
| STP, ETP, CETP | Sewage treatment plant, effluent treatment plant or common effluent treatment plant, with operator and scope | An available plant or a membership certificate proves stream acceptance |
| ZLD | Zero liquid discharge wording, boundary, exceptions and issuer | Closed-loop cooling by itself establishes a legal ZLD condition or an exception |
| EHS | Responsible environment, health and safety lead and deputy | The project administrator may sign for every party |

## 02. Identity, delegation and separation

One person can work across projects and one project can span multiple legal entities. Derive access from a verified person, organisation, case membership, scoped grant and current role. Resolve authority again on every sensitive request.

| Actor | Permitted within scope | Always prohibited |
| --- | --- | --- |
| Contractor preparer | Draft, invite approved collaborators, attach records, propose corrections and report an issue. | Issue an authority decision or alter a sealed revision. |
| Contractor signatory | Attest the submission and acknowledge conditions within a verified delegation. | Countersign for the receiving authority on the same case. |
| Utility reviewer | Inspect permitted materials, request changes, record receipt or flag an external stop. | Issue or replace a final decision without separate delegated power. |
| Utility decision officer | Confirm an external decision, record a suspension, reject or supersede within mandate. | Rewrite contractor assertions, restore withdrawn evidence or silently remove a stop. |
| Records officer | Apply holds, oversee disclosure and produce scoped exports with omissions identified. | Modify original evidence or lift another owner’s hold. |
| Field reporter or custodian | Record observations, handoffs, partial quantities, verbal directions and discrepancies. | Backdate server receipt, clear a protective hold or assert receipt for a different person. |
| Laboratory contributor | Submit an assigned report or amendment with source identity and limited context. | Browse unrelated cases or replace an existing result in place. |
| Auditor or support | Auditor reads an approved snapshot. Support sees service metadata by default. | Sign on behalf of a user or grant itself unreviewed access to case contents. |

### Dual affiliations

Where one human represents multiple organisations, the session must show the acting organisation and scope. In jointly signed mode the two primary signers must represent distinct parties and distinct people. If identity matching cannot resolve a conflict, block countersignature and ask the utility to verify the roster.

> Revocation ends future actions and invalidates pending ceremonies. Preserve historical authority evidence and record later challenges without changing prior signatures.

### Participation modes and independence

| Recorded party | May attest | Limit of the assertion |
| --- | --- | --- |
| Developer or documented occupier | Identity of premises, source, operating phase and site decision | Cannot assert acceptance by another organisation |
| Engineering, procurement and construction (EPC) or mechanical, electrical and plumbing (MEP) contractor | Work package, material declarations and reported activity | Needs a verified mandate to act for a consent holder |
| Board or public authority | Its own orders, usually imported through an accepted external process | No product account or platform signature assumed |
| Network controller | Point, route and operational restrictions within mandate | Cannot establish permissions beyond its powers |
| CETP or other receiver | Receipt, refusal, acceptance conditions and quantity | Cannot remove a binding restriction at the source site |
| Transporter | Dispatch, vehicle and custody facts | Cannot establish destination acceptance solely through trip completion |
| Lab and records custodian | Issued report or preserved history | Cannot issue a discharge permission or determine liability |

**Jointly signed** requires two distinct people authorised by their respective organisations to attest the same manifest digest with explicit intents. **Externally evidenced** means a verified outside record is linked to the case. **Unilateral** means only one party supplied the assertion. Report the modes separately per revision and decision. An internal transfer within one entity cannot earn a two-organisation countersignature badge. A person uploading an order is its recorder, not its issuer.

## 03. Organizations and authority scope

A project administrator needs to know which organisation is responsible for each assertion before assigning signers. The name on the invoice must never be used as evidence of authority.

| ID and owner | Required behaviour | Observable acceptance test |
| --- | --- | --- |
| **PR-01** / Identity | Verify the organisation and responsible administrator. Require strong multifactor authentication for sensitive roles, a unique person ID and an explicit acting organisation. | Invite a user through a forwarded link. An unverified recipient receives no case data. The intended user sees the correct organisation and role. |
| **PR-02** / Access | Scope every grant to organisation, case, role, allowed actions, start and expiry, issuer and delegation evidence. Recheck grants at commit. | Suspend a delegate after preview. Signing fails without a new decision event. Search, exports and attachments obey the same restriction. |
| **PR-03** / Project | Store owner, account holder, EPC or MEP contractor, preparer, occupier, consent holder, EHS lead, network controller, destination operator and statutory issuer independently. Permit unresolved roles in draft. | Use three different legal entities on a project. Export all three roles and surface any missing required delegation before submission. |
| **PR-04** / Site | Bind authority programme, facility, receiving point, physical asset IDs, route, time zone, applicable instrument, effective interval, official channel and scope of suspensions. | Change the receiving point or cross an instrument expiry. Preserve the old revision. Clear eligibility for the new scope pending review. |

### Required setup records

Each authority profile has an owner and backup, an approved contact route for urgent notices, a policy revision, the system holding the official copy and review dates. An absent or stale setup record blocks positive status. A stop report must remain recordable through the approved fallback even during setup failure.

### Default scope

Use one destination and one identified route per proposal in P0. A proposal can carry several independent decisions from different issuers. For a second destination, create an independently scoped proposal with a link to the same physical lineage and a volume reservation check.

> Acceptance evidence includes a signed delegation roster, access-denial report and a cross-organisation case export with the intended visibility for each role.

### Parcel and phase setup

Create separate objects for legal entity, industrial estate, plot reference, project, building or phase, mechanical package, source, connection and receiving facility. Preserve the consent holder’s legal name as shown in the source. Use a Corporate Identity Number or GSTIN only where necessary for identity resolution or billing. Never require a personal Aadhaar number to create a case.

MPCB minutes distinguish a proposed development in Rabale from a part-consent matter in Airoli. MIDC’s published drainage form lists a consent record, a drainage agreement and CETP membership separately. These documents have different functions. [IN2](https://www.mpcb.gov.in/sites/default/files/inline-files/Webhost_Minutes_6th_CAC_Booklet_no_6_2024-25.pdf#page=47) [IN3](https://mpcb.gov.in/sites/default/files/inline-files/Webhost_of_Minutes_of_2nd_CAC_Meeting.pdf#page=74) [IN4](https://services.midcindia.org/services/FillFormAnon.aspx?AMId=36)

One proposal has one destination. A case may have several linked proposals. Link each to a batch, quantity reservation, route and independent decision set. A replacement destination requires its own verified basis. An earlier stop remains in force for the scope defined by its issuer.

## 04. Build a batch passport

The preparer must be able to save a partial draft, identify exactly what is missing and return later. Draft edits create an audit entry. A submission freezes the reviewed version so the recipient can reproduce what was presented.

| ID and owner | Required behaviour | Observable acceptance test |
| --- | --- | --- |
| **PR-05** / Case | Issue server-generated batch and revision IDs. Store project, system, tank, valve or point IDs, source, physical boundary, event purpose, responsible person and prior lineage. | Reuse a tank name on another site. A scan or typed ID resolves only inside the verified context. Ambiguity blocks binding. |
| **PR-06** / Quantity | Capture requested quantity and unit, basis of estimate, precision, proposed interval, time zone, rate if required and measurement source. Retain both raw and normalised fields. | Round-trip 12 kL and 12,000 L. Preserve missing, zero, estimated and measured states. Reject an unqualified comparison to a daily rate. |
| **PR-07** / Declaration | Capture each declared additive, product identifier, supplier, versioned safety data sheet where required, reported amount and unit, source and completeness assertion. | An unknown component remains visible. A restricted disclosure cannot satisfy a required check when the authorised reviewer lacks access. |
| **PR-08** / Lineage | Link transfers, splits, merges, changed contents and remaining inventory. Track administrative revisions separately from changed physical material. | Split the [fictional batch](#20-follow-batch-b-047-through-a-stop). Reserve the child volumes once. Reject a second child allocation exceeding the parent remainder. |

### Material change rule

A new composition, receiving point, changed quantity, different tank or revised planned interval triggers re-evaluation. A physical change creates a new related batch when the earlier description is no longer representative. Correcting a transcription error creates a new revision with a reason. Retain the signed predecessor in either case.

### Duplicate detection

Warn on overlapping facility, asset and time windows or a reused external reference. Offer a side-by-side review. Never merge physical records automatically. Log the person and basis for treating two similar cases as distinct.

> A passport identifies declared evidence for a physical batch. It cannot establish that the physical contents were represented accurately.

### Field-level contract for the first form

Fields marked conditional must be documented in the local policy. Keep unrecognized legislation or permit terms as attributed source text for manual review. Do not turn an unfamiliar condition into a passing default.

| Path | Type and cardinality | Validation and effect |
| --- | --- | --- |
| `draft.case_id` | Opaque ID, one | Resolve from verified membership. Client-supplied ownership is insufficient. |
| `draft.batch_id` | Opaque ID, one | Identifies physical lineage. Never reuse after closure. |
| `draft.revision` | Positive integer, one | Server allocates monotonically within the batch. |
| `project.parties` | List of role bindings | A required unresolved role blocks sealing. A billing contact cannot substitute for the required consent holder. |
| assets | List of facility-scoped IDs | Resolve source system, tank and point. Each applicable valve is linked by stable ID and displayed alias. |
| `proposal.amount` | Decimal string, unit and measurement basis | Positive for a proposal. Use an explicit unit convention and bounded precision. Zero is valid on a cancelled actuals record. |
| `proposal.window` | Start, exclusive end, zone and source | End must follow start. Keep original input, offset and approved source. |
| `proposal.route` | Enumerated value | Industrial network, municipal sewer, internal ETP, permitted reuse, off-site, retained, cancelled or unresolved. Unresolved can be saved as draft only. |
| `declaration.entries` | List plus completeness assertion | An empty list needs an explicit declaration of none, if permitted. Unknown additives remain unresolved. |
| `declaration.restricted_refs` | Optional artefact IDs | Require access by the responsible reviewer independently of full audience visibility. |
| samples and lab_reports | Linked IDs, conditional | Require exact revision and source binding. Preserve report amendments and qualified results. |
| `custody.exceptions` | Enumerated reason, status and resolver | A mandatory disputed or missing handoff remains visible across revisions. |
| `disposition.actuals` | Append-only movement list | Actual reports may arrive after closure and must remain discoverable. |
| `disposition.balance` | Derived decimal with source version | Compute only after units and scope resolve. Unknown opening volume yields unknown balance. |

Record every source-field transformation with a mapping version. If the first utility calls an asset a connection and the second calls it an outfall, a reviewer must verify semantic equivalence before reusing the mapping.

### Indian quantities, rounding and reporting dates

Use canonical litres for volumes and litres per day or per hour for rates only when the source supplies a rate. Accept kL, m³ and L with a versioned conversion. Treat KLD and CMD as daily quantities only after confirming the instrument’s definition and reporting basis. Preserve original string, precision, unit, time zone and meter or estimate reference.

| Input | Accepted interpretation | Refuse or flag |
| --- | --- | --- |
| 12 kL, 12 m³ or 12,000 L | The same volume of 12,000 L | Deriving a rate without a documented interval |
| 1,20,000 L | Indian grouping for 120,000 litres | Malformed grouping, ambiguous decimal separators or a silent factor-of-ten correction |
| 12 KLD | A daily basis of 12,000 L per day when confirmed | A claim that one 12 kL batch automatically fits the allowance |
| Weighbridge reading in kg | Mass evidence with gross, tare and net where supplied | Converting to volume without approved basis and uncertainty |
| Receipt at 00:10 IST | Local reporting day as defined by the instrument | UTC-only grouping or automatically resetting a rolling allocation at midnight |

Plant design capacity, contracted share, authorised quantity and remaining allowance in the applicable period are different fields. An incomplete period ledger is a blocking uncertainty where cumulative quantity matters. Never infer spare capacity from the absence of records in the application.

## 05. Custody and laboratory evidence

A split-sample registry connects existing independently produced records. Preserve each party’s assertions, including missing receipts and disagreement. The application does not prescribe laboratory methods or how to collect or handle material.

| ID and owner | Required behaviour | Observable acceptance test |
| --- | --- | --- |
| **PR-09** / Custody | Record sample ID, parent or split relationship, batch revision, collection actor, location reference, source time, custodian, seal reference if provided, handoff parties, receipt, storage record reference and final disposition. | Create two split IDs. One has a sender assertion only. The second is fully acknowledged. The first remains unresolved and any applicable completeness check fails. |
| **PR-10** / Evidence | Attach immutable source files with issuer, report ID, issue time, amendment link, method as reported, result text, qualifier, unit, reporting limit if given, analyst or organisation, review status and provenance. | Import a corrected report. Preserve both byte streams and show the differences. A previously signed decision is flagged for review before current reliance. |

### Distinguish three kinds of absence

An unreported value is missing. A non-detect is a reported outcome with its own qualifier and reporting context. A report withdrawn by the issuer is historical evidence with invalidated current use. Never turn any of these into a measured zero or a passing comparison by default.

### Custody transition rules

A transfer offer names the intended recipient and asset. Acceptance references exactly that offer. A denial, broken link, time inconsistency, duplicate identifier or unresolved identity creates a discrepancy record. No party can assert another party’s receipt. A documented external receipt has an identified recorder and a separate source.

### Import review

Quarantine uploads until scanned. Store the original byte digest, media type, file length, scan status and immutable version. A human verifies extracted fields against the original before a rule uses them. A restricted or quarantined original cannot silently disappear from the manifest.

> Every evidence row must answer who supplied it, what it refers to, when it became known, which version was used and whether it remains disputed.

### Verify the laboratory claim at report level

The National Accreditation Board for Testing and Calibration Laboratories (NABL) defines testing scope by factors including material, parameter and method. Where required, verify laboratory location, dates, scope version, activity, matrix and method against the actual report. Track regulatory recognition or designation separately where applicable. MPCB’s published list includes dated entries. A logo or listing does not establish current status. [W9](https://nabl-india.org/nabl/file_download1.php?filename=202508280508-NABL-100B-doc.pdf#page=20) [W10](https://mpcb.gov.in/en/about-us/list-of-laboratory)

Store certificate number, applicable dates, scope attachment digest, source checked, reviewer, discrepancy and follow-up. An out-of-scope report remains evidence of what was submitted. It cannot satisfy a disputed mandatory requirement. Do not invalidate relevant earlier work solely because a certificate subsequently expired.

Distinguish contractual custody from a statutory record under Water Act sections 21–22. Preserve official references, issuer, documented exceptions and report links when supplied. The application cannot recreate the statutory process, certify it or sign on behalf of a missing party. [W1](https://www.indiacode.nic.in/bitstream/123456789/21436/1/the_water_%28prevention_and_control_of_pollution%29_act%2C_1974.pdf#page=20)

## 06. Policy and readiness checks

The designated policy owner needs a controlled way to describe its actual requirements. Configuration must preserve applicability, evidence sources and decision authority. A passing checklist means the packet can enter review.

| ID and owner | Required behaviour | Observable acceptance test |
| --- | --- | --- |
| **PR-11** / Policy | Version each rule with policy owner, jurisdiction, instrument and clause, event class, required evidence, severity, effective interval, units or time basis, reason text and test cases. Require independent approval for activation. | Activate a new policy during review. Retain the earlier result and its inputs. Require a new evaluation before the current version can be relied on. |
| **PR-12** / Checks | Run independent contractor and utility checklists. Return satisfied, failed, unknown or inapplicable per rule, with source, actual input, rationale and resolver. Record authorised exceptions explicitly. | An unknown mandatory input, expired evidence or incompatible basis blocks its named stage. An inapplicable rule requires a reason and scoped policy basis. |
| **PR-13** / Submission | Show the final packet, all included files, declared omissions, unresolved advisory items, exact attestation and destination. Seal one revision, record dispatch and track official receipt separately. | Submit twice after a lost response. One sealed revision exists. Delivery is visible independently of reviewer receipt and official filing. |

### Separate submission from permission

Classify each rule by when it must pass. A SUBMISSION rule controls whether a complete declaration can be sealed and sent for review. A COVERAGE rule controls whether an external decision can be shown as applicable. A CLOSEOUT rule controls final accounting. Missing evidence at one stage never suppresses the record of what actually occurred.

B-047 can therefore be signed as a truthful request while a reviewer still needs to establish stream scope. The missing custody receipt blocks its initial submission under the fictional policy. The separate missing coverage finding blocks any indication of current permission. Once a stop is recorded the case can still accept a correction, a factual observation or return documentation.

### Evaluation precedence

Apply a current verified prohibition or suspension first. Next evaluate scope and mandatory information, then deterministic requirements, then advisory items. Keep all reasons even when one is sufficient to stop the evaluation. A reviewer cannot override a binding prohibition with a note.

### Missing policy

If the relevant authority, jurisdiction, decision basis or approved policy cannot be resolved, return “Review blocked. Confirm the applicable requirements with the authority.” Allow a draft export carrying explicit limits. Preserve the emergency communication path.

> The commissioning label establishes neither an exemption nor an approval. Each policy decision needs a cited legal or contractual basis and evidence of scope. [W1](https://www.indiacode.nic.in/bitstream/123456789/21436/1/the_water_%28prevention_and_control_of_pollution%29_act%2C_1974.pdf#page=20) [W4](https://egazette.gov.in/WriteReadData/2026/269603.pdf#page=5) [IN4](https://services.midcindia.org/services/FillFormAnon.aspx?AMId=36)

### Consent, route and applicability model

Build an obligation set for the precise source, project stage and proposal. The central water consent amendment, historic instruments and state overview can describe different validity arrangements. Preserve every source independently. [W1](https://www.indiacode.nic.in/bitstream/123456789/21436/1/the_water_%28prevention_and_control_of_pollution%29_act%2C_1974.pdf#page=20) [W2](https://egazette.gov.in/WriteReadData/2024/252144.pdf#page=1) [W4](https://egazette.gov.in/WriteReadData/2026/269603.pdf#page=5) [W11](https://mpcb.gov.in/en/consentmgt/water-and-air-act)

| Object | Fields the evaluator needs | Invariant |
| --- | --- | --- |
| Jurisdiction profile | State or Union territory, regulator, network, receiver, relevant dates, sources, reviewer, review due | No automatic interstate inheritance |
| Instrument | Type, issuer, holder, version, source, printed dates, legal basis, verification time, status and supersession | Preserve source dates. Continuing validity needs an identified basis and current verification. |
| Obligation | Clause, phase, point, stream, route, unit, period definition, evidence, responsible party and applicability | A missing portal field never implies exemption |
| Scope determination | Instrument, revision, phase, activity, reviewer, reason, supporting evidence and next check | A finding for one building cannot authorise another |
| Receiver requirement | Standing, event-specific, inapplicable with evidence, or unknown | A receipt cannot supply prior acceptance retrospectively |
| Restriction | Scope, source, effective facts, status, issuing party and authorised resolution | A narrower approval cannot clear a wider restriction |

Represent validity basis as FIXED_TERM, UNTIL_CANCELLED or UNRESOLVED. Keep legal status, including suspension, supersession and cancellation, separate. Store the next verification date independently of legal expiry. When source and interpretation disagree, display both and require review. Never infer perpetual coverage from an empty expiry or discard the printed date of an older order.

The 2026 central amendment describes CTO validity until cancellation under its terms and a transition to an online process. Determine applicable state implementation and transition. The 2024 Act’s territorial provision, central exemption materials and state guidance require a separate applicability finding. An IT industry label alone is insufficient. [W2](https://egazette.gov.in/WriteReadData/2024/252144.pdf#page=1) [W4](https://egazette.gov.in/WriteReadData/2026/269603.pdf#page=5) [W5](https://www.pib.gov.in/Pressreleaseshare.aspx?PRID=2073234&lang=2&reg=48) [W12](https://www.mpcb.gov.in/sites/default/files/standing_orders/Circular_White_Category_MPCB_16062025.pdf#page=1)

### Precedence under conflict

1. Resolve prohibitions, stops and restrictions across the site, route, point and batch.
2. Verify the stream, phase and relevant instruments. Unknown applicability blocks a positive result.
3. Evaluate each mandatory clause against declared units, reporting period and evidence. Confirm destination-specific qualifications including those for public sewers. [W6](https://www.cpcb.nic.in/GeneralStandards.pdf#page=1)
4. Confirm receiver scope at the required level. Standing coverage must be evidenced.
5. Require remaining statements and verification. Display the references and underlying reasons.

For example, a consent mentions domestic sewage and plant capacity. A contractor attaches a report for commissioning water and a general industrial network account. The reviewer cannot find a clause covering the stream. Return STREAM_SCOPE_UNRESOLVED even if all attachment slots are filled. Assign it to site EHS for clarification with the appropriate issuer.

## 07. Review and countersignature

In jointly signed mode, the two signatures serve distinct purposes. The submitting party attests to a specific manifest. The receiving party signs a statement referencing that manifest and the first signature, with a clearly identified intent.

| ID and owner | Required behaviour | Observable acceptance test |
| --- | --- | --- |
| **PR-14** / Review | Assign the review, collect item-level questions, distinguish missing evidence from substantive objections and preserve resolution with actor and time. | Return a single field. The preparer sees the reason, source clause and next owner. The reviewer can compare both versions after resubmission. |
| **PR-15** / Signature | Reauthenticate each person, present the signed scope, bind a single-use challenge to the exact bytes, record delegation evidence and support explicit refusal to sign. | A second browser tab edits a field after the signing preview. Finalization fails with a stale-revision response and the signer must inspect the new version. |
| **PR-16** / Decision | Record receipt, request changes, refusal, utility-directed treatment and retest, diversion or externally issued authorisation as distinct intents. Capture issuer, reference, effective window, point, quantity basis and conditions as applicable. | A utility receipt cannot appear as authorisation. A conditional decision with an unmet prerequisite remains blocked even if both people have signed. |

### Identity of a decision

An uploaded letter is an externally sourced artefact. A reviewer with the relevant mandate verifies its origin and scope. A recorder who enters an external decision is identified separately from its issuer. A pending verification never upgrades itself on a timer. The pilot never represents internal signatures as an approved regulatory filing.

### Signing language

The contractor sees “I attest to the submission identified below.” A utility receipt uses “I acknowledge receipt of this revision for review.” Confirmation of an official decision displays the external reference, operative conditions and the separate scope of the signer’s verification. Counsel approves actual local wording.

> Preserve the artefact each person saw. A hash alone cannot demonstrate informed intent, physical accuracy or delegated authority.

### Signature and external decision sequence

```mermaid
sequenceDiagram
    participant C as Contractor signer
    participant P as Passport service
    participant U as Utility officer
    participant R as Official channel
    C->>P: Review and attest revision 2
    P-->>U: Request review of the sealed revision
    U->>P: Acknowledge receipt only
    C->>R: File through the accepted route
    R-->>U: Supply official record and reference
    U->>P: Verify scope and sign decision statement
    alt Current revision and no covering hold
        P-->>C: Show decision, conditions and effective time
    else Hold, missing proof or supersession
        P-->>C: Show blocker and preserve signed history
    end
```

The filing order shown is illustrative. If the official channel requires filing before review, configure the matching sequence. A receipt issued by that channel must have its own reference and purpose even if the same utility officer also signed the passport.

### External records without a government login

Capture authority, portal version, submission type, fee receipt, query, response, final order and later amendments separately. Retain old and new IDs when a portal migrates. Confirm the designated process at onboarding. Never request credentials or store a portal OTP. [IN7](https://mpcb.gov.in/index.php/en/consentmgt/water-and-air-act/procedure) [W4](https://egazette.gov.in/WriteReadData/2026/269603.pdf#page=5)

When an independently issued document is uploaded, preserve the native signature container. An internal countersignature binds the dossier. It must never appear to be an order issued by a regulator.

## 08. Current status and emergency stops

An official decision is a historical fact. Whether it can be relied on now is a separate, time-dependent calculation. A previously valid document must remain retrievable even when later events prevent reliance.

| ID and owner | Required behaviour | Observable acceptance test |
| --- | --- | --- |
| **PR-17** / Status | Compute status from all applicable verified instruments and decisions, exact revision, any time window, scope, policy, conditions, conflicts, allocation and freshness. Show last confirmation time and source. | At the exclusive end of the window the detail view and refreshed list show expired. A saved PDF only describes its creation-time snapshot. |
| **PR-18** / Stop | Let scoped users record a verbal or written concern quickly. Impose a protective hold immediately in the application. Separately record confirmation, issuer, scope, effective time, contact route and acknowledgement. | A verbal direction arrives during countersignature. The hold wins for current reliance. Both the attempted action and the original decision history remain auditable. |
| **PR-19** / Escalation | Show the site-approved direct contact action immediately. Track dispatch, failure, acknowledgement, backup assignment, escalation and reconciliation with formal notices. | Primary delivery fails. Alert the staffed backup, log the failure and keep the case blocked. Email delivery alone never counts as acknowledgement. |

### Scope and recovery

A hold may cover a batch, project, connection, event class or whole authority. Resolve every covering hold on each sensitive read. Store original and corrected scope separately. A confirmed revocation requires a new verified authority decision before renewed reliance. Clearing a mistaken concern requires documented utility review.

### Urgent notices

For a possible incident, present the approved direct contact route immediately. A competent site lead assesses Water Act section 31, Environment (Protection) Act section 9, the operative order and emergency plan. Where their statutory triggers apply, those sections require immediate intimation to the appropriate bodies. Do not wait for application entry. Log each required recipient, actual attempt and response independently. A support ticket is insufficient proof of official notice. [W1](https://www.indiacode.nic.in/bitstream/123456789/21436/1/the_water_%28prevention_and_control_of_pollution%29_act%2C_1974.pdf#page=20) [W7](https://upload.indiacode.nic.in/showfile?actid=AC_CEN_16_18_00011_198629_1517807327582&filename=a1986-29.pdf&type=actfile#page=6)

> The system cannot close a valve or confirm physical cessation. A recorded stop, delivered instruction and field confirmation are separate facts.

### Current-status decision table

Evaluate from the top down. Return one leading status and all applicable reasons. For any unknown source, preserve visible last-known restrictions and the fallback contact. A case with a verified hold and a stale connection remains visibly restricted.

| Priority | Condition | Leading status | Permitted next action |
| ---: | --- | --- | --- |
| 1 | Known prohibition, revocation, stop or unresolved protective hold covers the scope | HELD | Show direction and direct contact, capture acknowledgement, preserve factual reports |
| 2 | Source unavailable, uncertain clock, stale session or unresolved history gap | UNVERIFIED | Refresh or reconcile with the authorised source |
| 3 | External decision refuses the proposal or requires diversion | REFUSED_OR_DIVERTED | Record alternative disposition or submit a new proposal when permitted |
| 4 | No verified basis for a required decision, unresolved applicability, conflicting evidence or superseded scope | REVIEW_REQUIRED | Show the specific missing or conflicting basis |
| 5 | A decision is verified but a mandatory prerequisite remains open, including a requested retest | CONDITIONS_OPEN | Record the authority’s requested evidence and return for review |
| 6 | An applicable, confirmed start falls in the future | FUTURE | Display the exact local and UTC interval |
| 7 | A confirmed time limit or covered quantity is exhausted | EXPIRED_OR_EXHAUSTED | Preserve history and seek a new decision where applicable |
| 8 | All prior conditions clear for the exact scope | EXTERNAL_AUTHORIZATION_ON_FILE | Display the applicable references, basis type, scope, restrictions, remaining allocation and confirmation time |

The last status reports verified external documentary coverage, including standing instruments when they apply. Label it “Standing basis verified” or “Event-specific decision verified” according to the actual proof. For purely internal retention or reuse with no applicable external authorisation, return INTERNAL_DISPOSITION_RECORDED instead. A record without a confirmed route never reaches either status. It does not direct equipment operation. The field screen must show the underlying authority statement and the site’s approved contact path.

For an urgent case, choose the smallest immediately known scope and allow an authorised duty owner to broaden it. Uncertain scope also flags the parent programme for urgent review and blocks positive reliance for potentially covered cases until the duty owner resolves the ambiguity. A user without programme-wide permissions can report a concern but cannot issue a programme-wide legal order.

## 09. Actual disposition and closeout

Authorization, actual activity and final accounting have different clocks. Keep them separate so a cancelled release or a partial diversion does not become a false example of a completed discharge.

| ID and owner | Required behaviour | Observable acceptance test |
| --- | --- | --- |
| **PR-20** / Execution | Record reported start, end, actual quantity, unit, basis, operator, receiving point, source record and deviations. Accept factual reports even where no matching authorisation exists. | Record activity after an expired window. Preserve the observation, flag the exception and trigger the agreed incident review. Do not manufacture approval. |
| **PR-21** / Reconcile | Balance opening stock, documented changes, network quantity, in-transit amount, accepted delivery, internal use, residual and unexplained difference. Track the supporting receipt and authorised tolerance basis. | A partial movement leaves an explicit remaining amount. Missing evidence for off-site disposition blocks complete closeout. |
| **PR-22** / Follow-up | Assign observation windows using utility-approved definitions. Record coverage, source, reported outcome, uncertainty, competing events, reviewer and correction history. | A declined case with no execution receives “No exposure under proposed route.” A missing report becomes “Unknown,” never “No impact.” |
| **PR-23** / Dispute | Allow either party to challenge an assertion, add evidence, preserve previously signed facts, record the counterstatement and assign independent review. | Reopen a closed record when a report is amended. Retain the old closeout with its original time, link the new review and notify both owners. |

### Balance and exception policy

Use decimal quantities with explicit unit families and conversion versions. A negative residual, disputed estimate or difference beyond the site’s documented tolerance is a reconciliation exception. A factual report of excess volume remains admissible to the ledger even when a planned allocation would have been refused.

### Closed does not mean exonerated

Closeout means the operational record is sufficiently accounted for under the agreed procedure. Open disputes, retained obligations, future observations and a legal hold are persistent independent flags.

> When evidence is insufficient, permit an explicit exception closeout only under an approved procedure. Keep it out of complete-outcome metrics and show who accepted the remaining uncertainty.

### Off-site transport and receipt reconciliation

A tanker is a transport method. Track the ultimate disposition independently. The custody ledger distinguishes material at the source, in transit, returned, accepted at the destination, reused internally and unexplained.

| Event | Evidence | Accounting treatment |
| --- | --- | --- |
| Proposed trip | Verified scope, destination, transporter and estimated quantity | Reserve stock without recording a completed movement |
| Gate out | Dispatch ID, vehicle, challan, time, custodian and quantity | Decrease source stock and increase transit once |
| Partial acceptance | Receiver-supplied record, accepted amount, units and exceptions | Move only the accepted portion to the destination. Keep the balance in transit until resolved. |
| Rejection | Issuer, reason, time and current custody | No destination credit. Do not select another site automatically. |
| Return | Matched trip, source receipt, measured quantity and time | Move material back to source. Never count a return as newly produced water. |
| Closure | Source, transit and receiver balances and applicable statutory records | No unexplained variance beyond the documented tolerance. Preserve disputes. |

From 12 kL, the original route accounts for 4.5 kL. Another 7 kL leaves under separately verified transport arrangements. At dispatch, 0.5 kL remains at the source. If the destination accepts 6.8 kL and 0.2 kL returns, the final balance is 4.5 + 6.8 + 0.7 = 12 kL. A duplicate slip must not add another 6.8 kL movement.

Record wastewater and separately classified residues independently. Rule 2 of the 2016 Hazardous and Other Wastes Rules excludes certain wastewater covered under the Water Act. Where a competent determination places the movement within the applicable waste regime, link the prescribed authorisation, manifest and destination evidence, including Form 10 where required. A challan cannot replace a statutory manifest. Unresolved classification goes to EHS. [W8](https://mpcb.gov.in/sites/default/files/hazardous-waste/rules/HWMRules2016_English.pdf#page=1)

## 10. Evidence access and disclosure

Both parties must be able to reconstruct the history after the job ends, even if the paying contractor changes vendors. The export must disclose its scope and any restrictions without exposing other organisations’ confidential material.

| ID and owner | Required behaviour | Observable acceptance test |
| --- | --- | --- |
| **PR-24** / Export | Build a package as of a committed sequence with readable chronology, originals, signed manifests, decisions, delegation evidence, receipts, disputed entries and a machine-readable inventory. | Export the same sequence twice. Signed content hashes agree despite different packaging dates. A redacted derivative cannot claim original completeness. |
| **PR-25** / Verify | Provide a documented offline verification path with independently trusted signer roots, archived trust evidence, per-file checks and explicit unknown outcomes. | Modify one byte, remove an attachment and omit a timestamp trust chain in separate tests. The verifier reports different failure reasons. |
| **PR-26** / Retain | Resolve obligations by record class and party. Retain applicable originals and proof material through all binding periods and holds. Log authorised disposition. | Cancel a contract during an unresolved hold. Required records remain retrievable. One owner cannot lift another owner’s hold. |
| **PR-27** / Disclose | Separate restricted, shared and releasable fields. Record the authority, review decision, omissions and derivative identity. | A limited export removes restricted contact details and hidden metadata. Public-authority disclosures go to the designated reviewer under applicable procedures. [E3](https://www.indiacode.nic.in/bitstream/123456789/18971/1/rti_act%2C_2005_%28amended%29-english_version_22_pages.pdf#page=9) |
| **PR-28** / Exit | Deliver copies and a verifier to both approved destinations. Record acceptance, residual retention obligations, successor and account deactivation. | After the billed account closes, a designated utility custodian independently verifies the retained package. |

### Record-copy boundary

Keep the official receipt and link to the accepted procedure. Distinguish an upload, query, fee transaction, accepted application and final order. Changes to portal processing must be reviewed and versioned. [IN7](https://mpcb.gov.in/index.php/en/consentmgt/water-and-air-act/procedure) [W4](https://egazette.gov.in/WriteReadData/2026/269603.pdf#page=5)

> Verification establishes a bounded technical claim about the supplied records. The applicable law and forum govern admissibility and weight. [E1](https://www.indiacode.nic.in/indiacode/bitstream/123456789/20063/1/aa202347.pdf#page=30)

### Indian electronic-evidence package

Section 63 and the Schedule of the Bharatiya Sakshya Adhiniyam, 2023 address certification of computer outputs in relevant proceedings. Preserve the facts the responsible person and expert may need. The application cannot determine admissibility or attest to unavailable facts. [E1](https://www.indiacode.nic.in/indiacode/bitstream/123456789/20063/1/aa202347.pdf#page=30)

| Component | Preserve | Limitation |
| --- | --- | --- |
| Origin | Identifiers, system or device facts actually known, custodian and ordinary workflow | A screenshot does not establish the originating system’s operation. |
| Production | Operator, software version, cutoff, selection criteria, relevant device identifiers and reproduction procedure | A contractor cannot attest to a laboratory’s internal system. |
| Integrity | Hash profile, values, report, originals, proof and transformation history | Each derivative has an independent digest. |
| Certificate support | Separate party and expert information, references to facts, names of responsible signers and execution status | Never prefill a declaration of truth, assume expert findings or invent a signature. |

Preserve the native report and any provider validation evidence. Keep the supporting worksheet visibly separate from an executed statutory certificate.

## 11. Reliability and usability

These are proposed pilot targets, measured during the staffed operating window unless stated otherwise. Confirm hosting, traffic and support assumptions with the partner. A safety-relevant defect blocks release even when the monthly percentage looks good.

| ID and owner | Required behaviour | Observable acceptance test |
| --- | --- | --- |
| **PR-29** / Availability | Target 99.9% availability for core reads and writes. At 50 concurrent sessions and 100,000 case revisions, aim for a 95th-percentile response time under two seconds for case detail and three seconds for a normal commit, excluding external signing. | Run a 30-minute mixed test with 10% writes and file workers active. Report the 50th, 95th and 99th percentiles, errors and sample sizes. A stale response cannot count as a successful live read. |
| **PR-30** / Recovery | Target recovery within four hours and at most five minutes of primary database loss after regional failure. Preserve independent receipts for acknowledged evidence. Block current reliance until reconciled. | Restore an isolated copy. Compare sequence heads and object inventory with independent receipts. A missing committed stop must prevent reopening. |
| **PR-31** / Access | Target WCAG 2.2 AA for core paths. Provide keyboard navigation, visible focus, text equivalents, screen-reader status, zoom support and review before signing. [T8](https://www.w3.org/TR/WCAG22/) | Complete a return, stop report and export using keyboard and screen reader. At 200% zoom no decision text is hidden. Status never depends on colour. |
| **PR-32** / Operations | Show dependency health, queue age, archive gaps, expired grants and delivery failures. Maintain staffed escalation contacts and tested fallback instructions. | Interrupt a dependency. The appropriate group receives an alert, the UI names the unavailable check and new reliance remains blocked. |

### Status freshness objective

For connected clients, aim to show a hold within five seconds of commit for at least 95% of updates. Revalidate at every sensitive action against the authoritative state. After 30 seconds without confirmation hide any indication of current authority. Loss of connectivity should mark the view stale immediately when detected.

> Service objectives measure software behaviour. They cannot guarantee message delivery, site response time or uninterrupted physical supervision.

## 12. Keep four state histories

A single green or red status will lose information. A fully signed revision can be contested, a historical authorisation can be expired and the physical event can be incomplete at the same time. Store independent histories and derive a safe summary.

| State history | Example states |
| --- | --- |
| Passport | Draft, submitted, returned, superseded |
| Decision | Pending, refused, conditional, authorised externally |
| Reliance | Unverified, held, expired, current record on file |
| Disposition | Unreported, partial, diverted, reconciled |

| Command | Required guard | Atomic effect |
| --- | --- | --- |
| Submit revision | Current draft version, current delegation, submission-stage checks and accepted signer assertion. | Freeze revision, append submission event and create reviewer task. |
| Confirm decision | Exact manifest, verified officer, external evidence and current case version. | Store signed statement and external dates. Recompute current status separately. |
| Record concern | Authenticated scoped reporter or documented fallback record. No dependence on an active decision. | Add protective hold, advance scope version, queue direct-channel follow-up. |
| Report actuals | Reporter can identify a batch or provisional incident. Authorization is not a prerequisite. | Append observed facts and reconcile discrepancies. Never alter the historical decision. |
| Close review | Disposition reconciled or approved exception, required tasks assigned and closure statement signed. | Record a closure snapshot. Continue any independent holds, disputes and follow-up. |

### State precedence

If the source cannot be checked, show unknown or the last known restriction. A verified stop takes precedence over a positive historical decision. Missing prerequisites or conflicting evidence block reliance. Expiration and exhaustion are evaluated at read time. Only then may the UI display the matching external or internal status for that route.

> A late event can change today’s summary while leaving the earlier “known at the time” view intact. Use effective time for events and recorded time for knowledge.

### Revision history

```mermaid
flowchart TD
    D["Working draft"] --> S["Sealed submission"]
    S --> T["Utility review"]
    T --> Q{"Evidence adequate?"}
    Q -->|No| N["Return with reasons"]
    N --> V["Create successor revision"]
    V --> S
    Q -->|Yes| E["Record external decision"]
    E --> A["Record actual disposition"]
    A --> B{"Evidence reconciled?"}
    B -->|No| I["Investigate discrepancy"]
    I --> A
    B -->|Yes| C["Close record"]
    C -->|New evidence| V
```

This diagram shows one routine review route. Independent holds and factual incident reports are accepted from every stage. A refusal or off-site decision bypasses any expectation of a sewer movement. A dispute about a closed case can reopen the review without changing the physical batch.

### Write invariants

1. An authorisation record cannot reference a different batch or revision than the signed statement.
2. Only one successor can be promoted as current for a given proposal version. Competing edits remain available for comparison.
3. A later acknowledgement cannot release an earlier stop. A hold release must name its own target and authorizing source.
4. A signed event is corrected by a linked event. Never replace the source payload with normalised values.
5. A planned allocation must fit the available balance. An observation exceeding that balance must still be recorded and escalated.
6. Neither a model output nor a monitoring event has a database permission to write an official decision.

## 13. Relational model and invariants

Use opaque primary IDs and stable external references scoped to issuer and programme. A shared case has organisation memberships. Private drafts belong to the originating organisation. A row’s organisation alone cannot express a two-party case.

| Logical relation | Key fields beyond ID | Constraint or index |
| --- | --- | --- |
| Organisation, person, grant | organization_id, person_id, case_id, role, validity, issuer, mandate_ref, revoked_at | No overlapping grants with conflicting scope. Index person and case for revocation. |
| Project, case, party | project_id, case_id, organization_id, legal_role, source_ref, program_id | Multiple roles can point to a single organisation. Require explicit role resolution. |
| Batch, revision | batch_id, revision_no, parent_revision, manifest_digest, policy_id, sealed_at | Unique batch plus revision. Prevent update or deletion of sealed payloads by application roles. |
| Material movement | source_id, destination_id, quantity, unit, kind, observed_at, source_artifact | Prevent lineage cycles. Serialize planned allocations against the same remaining stock. |
| Asset, receiving point | facility_id, source_namespace, external_id, type, valid_interval | Uniqueness scoped to facility and time. Retain renamed identifiers as dated aliases. |
| Sample, transfer | sample_id, parent_sample, revision_id, actor, intended_recipient, acceptance_ref | Reject cyclic split references. One effective acceptance per handoff. Preserve reversals. |
| Artefact, result | object_version, raw_digest, length, scan_state, issue_time, supersedes, raw_value, qualifier, unit | No duplicate issuer, report and version unless the bytes agree. Amendments link to predecessor. |

### Types and time

Store quantities as bounded exact decimals with a declared unit code and precision. Use decimal strings in signed payloads. Record UTC instants, local time zone identifier, original offset and source precision. Reject ambiguous local times without an offset. Preserve date-only statements as dates, without manufacturing midnight.

> Validate cross-case foreign keys, including parent records and source artefacts. A valid ID from another project must never be enough to bind it to the current case.

### Additional relations required for the India release

| Relation | Identifier and contents | Constraint to test |
| --- | --- | --- |
| instrument_version | instrument_id, issuer, type, source_ref, holder, printed_dates, validity_mode, supersedes_id, verified_at, review_due_at | An amendment carries a new version. Treat missing validity evidence as unresolved. |
| scope_finding | case_revision, instrument_version, phase, point, stream_category, decision, reviewer_grant, basis_ref | Scope changes require new findings. No default cross-building inheritance. |
| obligation_finding | proposal_id, clause_id, required_or_exempt, basis_ref, assessment, evaluated_at | Missing classifier, unsupported waiver or a stale review cannot yield a positive status. |
| route_decision | proposal_id, network_ref, receiver_ref, evidence_mode, confirming_party, reference, effective_window | Standing and case-specific decisions have distinct proof rules. |
| consignment | case_id, proposal_id, carrier, vehicle_ref, dispatch_ref, receiving_ref, declared_amount, movement_basis | More than one trip may belong to the same case. Unique dispatch references are scoped to the issuing party. |
| quantity_posting | movement_id, from_account, to_account, unit, quantity, source_event, reverses_id | Within a material dimension, every movement has equal and opposite postings. Reverse by new entry rather than mutation. |
| regulatory_notice | incident_id, duty_basis, recipient, triggered_at, due_basis, direct_contact_at, evidence_ref, acknowledged_at | Distinct recipients and obligations have separate clocks. A failed delivery cannot be recorded as completed notice. |
| evidence_export | export_id, case_cutoff, production_method, custodian_ref, proof_status, certificate_support_ref | Re-running an export cannot alter the original signed inventory or create an expert statement. |

## 14. Decision and audit records

Represent the current view as a projection that can be rebuilt from durable facts. Persist the exact historical inputs and outputs of each evaluation so a future software release never silently reinterprets a signed record.

| Logical relation | Required facts | Important invariant |
| --- | --- | --- |
| Policy, check run | owner, version, clause, input_digest, evaluator_version, applicability, outcome, reason, resolver | Immutable runs. Preserve evaluation basis and applicability explanation per rule. |
| Signature, decision | intent, signer, organisation, mandate, payload_digest, proof_ref, external_ref, effective interval, constraints | One intent per signed statement. A later decision references the previous one and carries its own authority. |
| Scope hold, challenge | scope_type, scope_id, reason, source, reported_at, effective_at, verified_by, release_ref | Covering holds are additive. Resolving one cannot release others. |
| Event, outbox | case_id, sequence, event_id, actor, occurred_at, recorded_at, previous_digest, payload_digest, schema, delivery_id | Unique case and sequence. Commit event and pending delivery together. No user-controlled sequence. |
| Receipt, delivery | destination, attempt, provider_ref, dispatch_time, delivery_time, human_ack, official_ref | Record each separately. A receipt references the submitted digest and purpose. |
| Outcome, adjudication | exposure_ref, window, source, coverage, state, reviewer, limitations, adjudicated_at | One current interpretation per versioned outcome definition. Preserve disagreements. |
| Retention, grant of use | record_class, controller, purpose, expiry_basis, hold_ids, permitted_use, withdrawal | Recheck at export and dataset build. Blocking holds outrank deletion jobs. |

### Operational indexes

Index pending review by authority and due date, unacknowledged alerts by assigned team, active holds by covered scope, expiring decisions by end time and unprocessed outbox rows by next attempt. Apply membership filtering before counts and pagination. Build historical views using a recorded-time cutoff and stable event order.

> A case history answers what the system knew at a given time. An effective-time view answers what a later investigation says was true then. Label these views separately.

### Event schema for a corrected report

The following example uses opaque fixture identifiers. Real digest references resolve to stored digests and verifiable immutable originals. The event time can predate the server receipt.

```json
{
  "schema": "evidence.report_amended.v1",
  "event_id": "EV-047-021",
  "case_id": "C-47",
  "batch_id": "B-047",
  "sequence": 21,
  "observed_at": "2026-10-07T05:58:00Z",
  "recorded_at": "2026-10-07T06:00:00Z",
  "actor": {
    "organization_id": "LAB-3",
    "person_id": "PERSON-41",
    "grant_ref": "GRANT-7"
  },
  "subject": {
    "sealed_revision": 1,
    "superseded_artifact": "REPORT-9-V1",
    "new_artifact": "REPORT-9-V2"
  },
  "reason_code": "ISSUER_CORRECTION",
  "prior_checkpoint": "CP-047-020",
  "correlation_id": "IMPORT-18"
}
```

Persist the event, invalidate the current evidence assessment, append a review task and queue notices in one transaction. A worker may later deliver the notices. If it retries, the same amendment and review task remain linked through the event ID. The submitted revision remains intact until its successor is deliberately sealed.

## 15. Seal the exact evidence reviewed

The verifier must work without a vendor database. Use established signing and timestamp services with independently managed trust material. Separate the human’s act of signing from an organisation’s seal and the archive’s timestamp. [T1](https://www.rfc-editor.org/rfc/rfc8785.html) [T2](https://www.rfc-editor.org/rfc/rfc3161.html) [T3](https://csrc.nist.gov/pubs/fips/180-4/upd1/final) [T4](https://csrc.nist.gov/pubs/fips/186-5/final) [T5](https://www.rfc-editor.org/rfc/rfc7515.html)

### Internal signing profile for the pilot

Use UTF-8 JSON under RFC 8785 canonicalization and SHA-256 file digests. Reject duplicate keys and unsupported input types before canonicalization. Preserve original file bytes. Represent quantities as decimal strings with explicit units. Sort manifest entries by unique artefact ID because array order matters.

```text
manifest_v1 = {case_id, batch_id, revision, policy_digest,
  parties, declaration, evidence_inventory, omissions, scope}
M = SHA256(JCS(manifest_v1))
A = sign(submitter, {purpose, M, role_ref, statement, nonce, time})
B = sign(reviewer, {purpose, M, digest(A), role_ref, external_ref,
  decision_digest, statement, nonce, time})
```

### Signing and archival protocol

For a jointly signed case, use a managed provider with independently identifiable signers and verifiable per-person proofs. Bind a short-lived one-use challenge to the preview, acting role and payload digest. Recheck state and mandate before accepting the returned proof. A shared platform key may attest archive receipt only. It cannot stand in for the two individuals.

Use a documented JSON Web Signature profile with a fixed supported algorithm list, protected key identifiers and an independently provisioned trust store. Archive the exact signed bytes, certificate path, validation evidence, provider transaction receipt, consent text and trusted timestamp token. Record verification policy and version.

### Partial failure

If the submission is signed and the counterparty refuses, retain the signature and explicit refusal. If timestamping or independent preservation fails, show incomplete proof and retry idempotently. Do not substitute server time or silently create a second signature.

> A timestamp supports a claim about when bytes existed. It cannot demonstrate when a physical event occurred or who was physically present.

### DSC and eSign interoperability

Select the signature format accepted by the actual recipient. The Controller of Certifying Authorities (CCA) describes an eSign service with authentication, subscriber consent and digital signing. A Digital Signature Certificate or eSign provider supplies evidence about a signature. Organisational authority, submission purpose and permission to accept a particular filing remain separate checks. [E2](https://cca.gov.in/eSign.html)

For a native signed document, archive the original container, provider reference, certificate chain, verification result, validation time, status information and the independent delegation evidence. Link its exact byte digest to the manifest. The internal JSON signature profile applies to the platform’s own statements. It does not convert a native external signature into a new statement by its issuer.

Never collect a signing token PIN, portal OTP, raw biometric record or Aadhaar copy in the passport. Redirect sensitive verification to the approved provider. If the signer refuses, the provider is unavailable, or a required validation result is missing, preserve pending status and the external fallback. Never downgrade a required signature to a typed name.

## 16. Export and verify without the vendor

Produce a versioned archive and a readable chronology. Hash the original evidence bytes independently from the readable PDF. The package inventory describes the snapshot and references prior signed manifests without recursively hashing itself.

| Package path | Contents | Verifier responsibility |
| --- | --- | --- |
| index.json | Format version, case, cutoff sequence, file lengths, digests, omissions and export scope. | Validate schema, duplicate paths, declared limits and required entries. |
| proof/ | Detached index signature, timestamps, signer evidence, signed revisions and checkpoint receipts. | Use independently trusted roots. A root supplied only in the archive cannot establish trust. |
| objects/ | Original source bytes with opaque names mapped to artefact and issuer IDs. | Check length and digest before use. Reject unexpected executable content and unsafe archive paths. |
| events/ | Ordered records, previous digests, statement references and supersession links. | Check sequence continuity and archived checkpoint head. Report gaps separately. |
| readable/ | Chronology, scope, decisions, correction log, inventory, redaction summary and verifier instructions. | Compare case, revision and cutoff with the signed index. Display historical status explicitly. |

### Independent verification procedure

First validate the detached index proof and allowed profile. Then resolve trust at the stated signing time, check the file inventory, recompute digests and verify party statements. Rebuild event links and compare against a checkpoint held outside the archive. Report the newest externally witnessed sequence. A valid prefix alone cannot exclude missing later events.

### Distinct outcomes

Return verified within scope, limited by declared scope, missing required evidence, failed integrity or indeterminate trust. Produce separate verdicts for individual files, signer identity, time evidence, history completeness and freshness. An intact but outdated export cannot indicate current authority.

> For disclosure, generate a new signed derivative with the authorised omission categories and original reference. Do not include sensitive hidden text, metadata or filenames in the redacted package.

### Verifier handover and version support

Publish a human-readable specification, a checksum-pinned verifier release, a signed example bundle and deliberately failed fixtures. Deliver a trust policy through an independent administrative channel. Test verification from an account without vendor access and with the network disabled. Confirm the user can inspect every accessible source file without executing bundled software.

| Observation | File result | Package result | What the reviewer sees |
| --- | --- | --- | --- |
| All declared bytes and party statements match the independently witnessed cutoff | Verified | Verified within scope | Last witnessed sequence, verification time and scope |
| An original is properly withheld in an approved derivative | Not supplied by design | Limited scope | Withheld category and authorisation for omission |
| An expected original is absent | Missing required file | Incomplete | Missing logical ID, with no positive completeness claim |
| A referenced original has changed | Digest mismatch | Failed integrity | Affected artefact and dependent signed statements |
| Signer trust evidence cannot be established | Bytes match | Indeterminate trust | Missing authority, trust material or validation evidence |
| A trusted later checkpoint exists | Earlier sequence validates | Historical only | Earlier cutoff and known newer sequence |

Keep the verifier for each supported archive profile available through the longest binding retention period. Before retiring a profile, test verification against the preserved original and document any migration attestation. A re-export cannot replace the earlier party signatures.

## 17. Command and query contract

Version the interface under /v1. Use an authenticated session, explicit acting organisation, correlation ID and stable case identifiers. Require an idempotency key on writes and a version precondition on commands that change an existing reviewed record.

| Route and method | Request meaning | Success and failure |
| --- | --- | --- |
| `POST /cases` | Project, party map, authority profile and external reference. | 201 with case ID and version. Return conflict for mismatched duplicate keys. |
| `POST /cases/{id}/revisions` | Parent version, declaration, evidence IDs and change reason. | 201 immutable candidate. Reject incompatible evidence bindings. |
| `POST /revisions/{id}/checks` | Policy version and stage. Server resolves authoritative inputs. | 200 with per-rule reasons and input digest. Unresolved requirements stay visible. |
| `POST /signing/challenges` | Target digest, intent and role. No client-supplied signer identity. | 201 one-use challenge. Refuse an expired mandate. |
| `POST /signing/complete` | Challenge reference and provider proof. Recheck target version. | 201 signature or 412 stale state. A pending proof is never a decision. |
| `POST /cases/{id}/holds` | Observed direction or concern, source, scope and evidence if available. | 201 protective record. Accept without relying on a stale case precondition. |
| `POST /cases/{id}/actuals` | Observed facts, unit, timing and source reference. | 201 observation with any discrepancy. Preserve factual exceptions. |
| `GET /cases/{id}/status` | Read current state with current grants and covering holds. | 200 with source and as-of time. Use 503 if currency cannot be established. |
| `POST /cases/{id}/exports` | Cutoff, purpose and permitted audience. | 202 job ID. Recheck entitlement at assembly and download. |

### Query protection

Use opaque cursors scoped to organisation, filter and snapshot. Return a uniform missing-resource response for inaccessible identifiers. Sensitive status responses prohibit shared caching. Authoritative actions always re-read the source of truth.

> Issue stable machine codes and an actionable local message. Keep raw credentials, confidential file names and internal trace data out of responses.

### Stable error contract

Return a machine-readable code, error message, correlation identifier, retry policy and allowed next actions. When the caller lacks visibility, omit identifiers and internal reasons that could confirm another customer’s case exists.

```json
{
  "code": "REVISION_SUPERSEDED",
  "message": "Revision 1 was replaced. Review the changes before signing.",
  "correlation_id": "REQ-884",
  "retryable": false,
  "current_revision": 2,
  "next_actions": ["OPEN_DIFF", "REVIEW_CURRENT"]
}
```

| HTTP result | Machine code | Client action |
| --- | --- | --- |
| 401 | SESSION_EXPIRED | Reauthenticate. Re-read the current record before offering a new signing attempt. |
| 403 or concealed 404 | OUT_OF_SCOPE | Show a neutral access response. Never retry under another organisation automatically. |
| 409 | IDEMPOTENCY_CONFLICT | Compare the submitted operation with the original. Require a new key only for an intentionally different operation. |
| 409 | HOLD_ACTIVE | Display the applicable restriction. Keep concern reporting and factual observations available. |
| 412 | REVISION_SUPERSEDED | Discard the signing challenge, load the change comparison and ask for renewed review. |
| 422 | MISSING_BASIS | Name the exact unresolved field, policy clause and responsible owner. |
| 503 | STATUS_UNAVAILABLE | Suppress any positive current indicator, show the fallback path and preserve known restrictions. |

### Additional resources for the first release

Expose separately permissioned routes for artefact upload initiation and completion, custody offers and acceptances, decision verification, linked corrections, notification acknowledgements, hold resolutions, dispute statements and scoped retrieval. A generic update endpoint cannot modify a sealed record. Signatures and hold releases must name their own intent and target.

### Route assessment response for a Maharashtra site

The read model returns the reviewed legal basis separately from receiver evidence. A complete attachment list and a verified connection must not suppress an unresolved stream condition. The following fictional example shows the response to `GET /v1/cases/C-47/status` for an earlier revision.

```json
{
  "case_id": "C-47",
  "revision": 1,
  "programme": "IN-MH-TTC-DEMO",
  "display_zone": "Asia/Kolkata",
  "as_of": "2026-10-07T04:50:00Z",
  "route": "INDUSTRIAL_NETWORK",
  "status": "REVIEW_REQUIRED",
  "evidence_mode": "EXTERNALLY_EVIDENCED",
  "checks": [
    {"id": "NETWORK_POINT", "outcome": "SATISFIED", "source": "N-2"},
    {"id": "STREAM_SCOPE", "outcome": "UNKNOWN", "source": "O-1"},
    {"id": "RECEIVER_ACKNOWLEDGEMENT", "outcome": "SATISFIED", "source": "R-2"}
  ],
  "reasons": ["STREAM_SCOPE_UNRESOLVED"],
  "next_owner": "SITE_EHS",
  "action_available": "REQUEST_SCOPE_CONFIRMATION"
}
```

| Command | Required input | Failed assertion |
| --- | --- | --- |
| `POST /v1/proposals/{id}/scope-findings` | Current revision, issuer document, precise clause, actor grant, outcome and applicability | 422 SCOPE_BASIS_MISSING |
| `POST /v1/proposals/{id}/receiver-records` | Issuer, mode, evidence, covered point and effective conditions | 409 RECEIVER_SCOPE_MISMATCH |
| `POST /v1/cases/{id}/consignments` | Route reference, transporter, amount, unit, unique external dispatch reference | 409 ALLOCATION_CONFLICT for a conflicting plan. Permit exception reporting of an observed event. |
| `POST /v1/consignments/{id}/receipts` | Recipient, source, quantity, unit, accepted or rejected status, observed and recorded times | 409 DUPLICATE_RECEIPT_CONFLICT for the same external reference with different bytes |
| `POST /v1/incidents/{id}/notices` | Duty, recipient, communication event, time, issue status, evidence if available | Accept a reported failure as a fact. Never mark the underlying duty completed on failure. |

All writes inherit the identity, idempotency and concurrency rules above. An actuals observation must remain recordable even when a related planned movement fails validation. A correction of a duplicate or conflicted receipt is a new attributed event.

## 18. Concurrency and delivery semantics

A signer can finish while another person records a stop. A lab can correct a report while an export is being built. Design for both operations to leave an accurate history and for current status to reflect the more restrictive facts.

### The race to handle first

Lock or otherwise serialize the relevant programme, point and case versions in a stable order. Compare expected case revision and current scope epoch immediately before committing. The stop path advances its scope epoch even when a stale screen initiated the report. If signing committed first, the stop invalidates current reliance. If the hold committed first, reject conflicting positive confirmation.

```text
POST /v1/cases/C-47/holds
Idempotency-Key: hold-47-01
{"scope":"case","kind":"reported_direction","source":"call",
 "occurred_at":"2026-10-07T11:10:00Z","contact_ref":"duty-2"}
201  {"hold_id":"H-8","status":"HELD","scope_epoch":8}
```

| Failure | Required response | Invariant to test |
| --- | --- | --- |
| Lost response | Persist request fingerprint and result under organisation, actor, operation and key. Replay after access checks. Reject same key with another body. | One hold and one initial outbox item. Operation identity persists beyond retry-cache life. |
| Duplicate import | Deduplicate by source, event ID and digest. Quarantine a conflicting replay. | No silent mutation or duplicate quantity. |
| Out-of-order event | Store source sequence and receipt time. Detect gaps and fetch or request missing records. | A delayed historical event cannot silently clear a newer restriction. |
| Delivery outage | Retry with bounded backoff and jitter. Escalate urgent failures through direct channels immediately. Park exhausted messages for review. | Retries cannot create additional decisions or reset a duty timer. |

### Export consistency

Freeze an export cutoff at enqueue, mark it as historical and compare the current head again before delivery. If newer events exist, show a superseded warning and offer a new snapshot. Recheck disclosure scope at download even for a previously approved job.

> A successful command commits a durable fact. External delivery, human acknowledgement and verified resolution remain separate transitions.

### Concurrency test for a programme-wide stop

Use a barrier in the test environment to pause the signature flow after the proof returns and before the transaction commits. Record a programme-wide hold in a second session, then release the barrier. The pending signature must be rejected for current reliance. Reverse the order. The original signature may persist, but status must become held. Repeat across two cases in the same programme and one case at a different authority.

Prove that no client can resurrect the earlier status by replaying a cached response. A status response carries the case version, covering-scope epochs, as-of time and expiry. A receiving screen rejects a response older than a hold it has already received. If event delivery is lost entirely, the freshness timeout limits the display and the authoritative action check still controls state changes.

## 19. What users see under pressure

Every case view starts with the batch and revision, receiving point, current restriction, source, last confirmation and next responsible person. Display local time with a zone and make UTC available. Persistent text labels carry the meaning without relying on colour.

| Case C-47, B-047, revision 2 | Point P-2 |
| --- | --- |
| Hold recorded | Utility confirmation pending |
| Source | Verbal direction reported at 16:40 IST (11:10 UTC) |
| Next step | Use the approved direct contact procedure. |

| Screen | Primary interaction | Failure or empty state |
| --- | --- | --- |
| Field summary | Confirm identity of point and batch, read current external status, open the direct contact path or report a concern. | “Current status unavailable. Contact the duty team.” Show last known restrictions. Hide any indication of current authority. |
| Preparation | Save one section at a time, inspect required items and preview the exact version to sign. | Keep user input on validation failure. Link errors to the affected field and explain who can resolve them. |
| Utility queue | Filter by jurisdiction, due date, unresolved evidence and prior changes. Compare report versions side by side. | Distinguish no cases, insufficient rights and unavailable service. Avoid showing hidden case counts. |
| Signing review | Present purpose, parties, changed fields, attachment inventory, external decision and exact statement. | When state changes, invalidate the signing session and name the material difference. Never sign the replacement automatically. |
| Records workspace | Choose cutoff and audience. Preview omitted categories and download signed package. | Show pending preservation or incomplete verification. Always distinguish derivative copies. |

### Offline and mobile rules

P0 offers a printable fallback contact sheet with issue date and owner. Do not store confidential case details in browser caches for offline use. On reconnect, refresh authority status before any decision interaction. Late reports carry the actual observation time, later entry time and source.

> Avoid “safe,” “all clear” and “open valve.” When evidence checks pass, display “Ready for utility review.” Use “External authorisation on file” only with scope, conditions and current confirmation.

### Field copy for the Maharashtra pilot

Use Indian Standard Time, 24-hour display and unambiguous dates such as 07 Oct 2026. Retain UTC for ordering. Provide English and Marathi labels with Hindi assistance on request. These are draft interface strings for review by local users. They are not statutory translations.

| Purpose | English | Marathi | Hindi |
| --- | --- | --- | --- |
| Receipt | Received for review | तपासणीसाठी प्राप्त | समीक्षा के लिए प्राप्त |
| Hold | On hold. Contact the site lead. | प्रकरण प्रलंबित आहे. स्थळ प्रमुखांशी संपर्क साधा. | मामला रुका हुआ है। साइट प्रभारी से संपर्क करें। |
| No confirmation | Current status unavailable | सद्यस्थिती उपलब्ध नाही | वर्तमान स्थिति उपलब्ध नहीं है |
| Trip | Receipt pending | पोचपावती प्रलंबित | प्राप्ति रसीद लंबित |

Run comprehension tests with a contractor, a receiver and a shift operator. Ask each to identify the batch, read the amount aloud, distinguish acknowledgement from authority and find the approved contact route. Require correct responses on all safety-critical prompts before deploying a language. An unresolved translation defaults to the approved original text with a human assistance route.

## 20. Follow batch B-047 through a stop

The fictional site is a data-centre extension in Navi Mumbai. The quantities below test accounting only. All displayed times are IST (Asia/Kolkata, UTC+05:30) on 7 October 2026 unless indicated. The source order, external confirmations, scope and point are invented for this fixture.

| Time | Event and evidence | Expected product state |
| --- | --- | --- |
| 08:00 | Preparer opens case C-47, batch B-047, tank T-9, point P-2, 12,000 L (12 kL). The declared additive register links a supplier document. | Draft. No authorisation inferred. Batch and asset IDs appear on all review screens. |
| 09:10 | Two split records exist. One handoff lacks a receipt required by fictional policy v3. | Mandatory check unknown. List the unresolved transfer and responsible person. |
| 10:20 | Receipt is verified and the contractor signs revision 1. The receiver signs an external receipt only. Scope for the proposed stream remains unresolved. | Review pending. The contractor proof and outside receipt verify independently. No joint signature or applicable external permission is inferred. |
| 11:30 | Issuer amends the report. A corrected value appears in revision 2. Both parties review the difference. The contractor signs the successor before 13:15. | Revision 1 remains readable. Revision 2 requires its own attestation. The earlier signature stays with revision 1. |
| 12:45–13:00 | Site EHS confirms O-2 covers this phase and stream. The contractor seals revision 2. | Scope now verified. A receiver decision is still pending. |
| 13:15 | A receiving officer countersigns the reviewed revision and verifies letter A-6 for revision 2, point P-2 from 16:00 up to but excluding 18:00. All documented prerequisites are met. | Decision recorded. Window has yet to begin. Previous receipt remains a separate fact. |
| 16:40 | After a reported 4,500 L movement, a verbal stop reaches the site. User records H-8 immediately. Field cessation is confirmed separately. | Current status held. Preserve prior authorisation, report time, stop time, recipient and confirmation. |
| Next day | A separate D-7 route decision precedes dispatch. A verified off-site receipt covers 7,000 L. The site verifies 500 L retained. No new authority is issued. | 12,000 = 4,500 + 7,000 + 500. The history balances. The stop remains in the record. |

### Questions for the reviewer

Which revision did A-6 cover? Was there a separate field acknowledgement? What was known at 11:00? Is any remaining material authorised now? A correct replay identifies revision 2, checks the separate acknowledgement, returns the earlier evidence view and declines to infer current permission.

> Repeat with the stop received before the signature, with a missing disposal receipt and with the browser offline. Each variation must retain a coherent timeline.

### Expected event trace for the fixture

| Order | Event | Expected effect |
| ---: | --- | --- |
| 1 | BATCH_REGISTERED | Create physical identity B-047 and a 12,000 L opening record |
| 2 | CUSTODY_EXCEPTION_OPENED | Hold a required transfer check in the unknown state |
| 3 | CUSTODY_RECEIPT_VERIFIED | Close that exception and retain the original gap |
| 4 | SUBMISSION_ATTESTED | Seal revision 1 with contributor proof |
| 5 | RECEIPT_ACKNOWLEDGED | Confirm receipt only |
| 6 | REPORT_AMENDED | Reopen review, preserve the two report versions |
| 7 | SUCCESSOR_ATTESTED | Seal revision 2 after the O-2 scope finding |
| 8 | EXTERNAL_DECISION_VERIFIED | Bind A-6 to revision 2 and point P-2 |
| 9 | MOVEMENT_REPORTED | Account for 4,500 L of actual activity |
| 10 | CONCERN_RECORDED | Place H-8 and initiate urgent follow-up |
| 11 | FIELD_CONFIRMATION_RECORDED | Record the attributed report of cessation without lifting H-8 |
| 12 | ALTERNATIVE_ROUTE_VERIFIED | D-7 covers the distinct off-site route before movement |
| 13 | CONSIGNMENT_DISPATCHED | Transfer 7,000 L from on-site to in-transit custody |
| 14 | OFFSITE_RECEIPT_VERIFIED | Move 7,000 L from in transit to independently received |
| 15 | INVENTORY_RECONCILED | Account for 500 L retained and zero unexplained difference |

This list is the minimum business sequence. Technical audit events can occur between entries. The system should compare their relative order and identities, not assume that the business row numbers are journal sequence numbers. If the last receipt is removed, 7,000 L remain unsupported by that receipt. The application must show a documentation exception even when a person has typed all three quantities correctly.

### India-specific assertions for B-047

This case uses a fictional Maharashtra campus. The initial order O-1 documents domestic sewage but leaves the supplied commissioning scope unresolved. At 10:20 IST, N-2 verifies the network point and R-2 acknowledges receipt only. At 12:45 IST an independent reviewer verifies a separate operative instrument O-2 covering this building and stream. The contractor completes the revision 2 attestation at 13:00 IST. At 13:15 IST the network and receiver requirements are verified for the exact proposal using the external A-6 record. Without O-2 the case stays blocked regardless of A-6.

The 16:40 IST direction covers the network route. No subsequent network movement is inferred. The next-day off-site movement has its own prior route finding D-7, independently verified destination acceptance and dispatch and delivery evidence. If the direction also covered off-site movements or its scope were uncertain, D-7 would not override it. Record any reported movement as an exception while blocking positive reliance.

| Mutated fixture | Expected result |
| --- | --- |
| A-6 identifies the next building | PHASE_MISMATCH, no positive indication |
| O-2 is replaced with an application payment receipt | STREAM_SCOPE_UNRESOLVED, retain application evidence |
| Site rule restricts the proposed external route | ROUTE_PROHIBITED, no relaxation from a receiver letter |
| A tanker departs but only a gate pass is supplied | IN_TRANSIT, destination proof outstanding |
| Corrected report appears after closeout | New review linked to the historical outcome, both versions retained |

## 21. Make uncertainty a visible state

The rules engine is a small, versioned evaluator for reviewed predicates. Restrict it to declared operators such as present, equal, membership, interval containment, unit compatibility and signed-reference equality. Authoring arbitrary executable scripts is outside P0.

```text
rule_id = FICT-07                 version = 3
applies = route is SEWER and program is DEMO
requires = decision.point matches proposal.point
missing = UNKNOWN               mismatch = FAILED
severity = BLOCK                owner = UTILITY_REVIEWER
source = fictional instrument A-6, condition 2
```

| Fixture | Evaluation | UI and next action |
| --- | --- | --- |
| Both points are P-2 | Satisfied for this rule. | Continue evaluating the remaining rules. No overall authorisation follows. |
| Letter names P-3 | Failed mandatory match. | Block matching claim. Request authority review, retaining both originals. |
| Point unreadable | Unknown. | Request a legible source. A preparer’s guess cannot close the issue. |
| Declared route is off-site | Inapplicable after confirmed route review. | Evaluate the disposal evidence obligations instead. |
| Two covering instruments conflict | Unknown with conflict. | Escalate to the named authority. Preserve both references. |
| Letter matches but hold exists | Point satisfied, current reliance blocked. | Show the hold first and the successful point check in supporting detail. |

### Change and validation path

A policy editor proposes a revision with source text and reason. A second authorised reviewer approves fixtures at equality, immediately before and after the boundary, unknown input, wrong units and missing scope. Run a difference report over open cases. Activation advances the relevant epoch and queues affected reviews.

### Protect historical decisions

Never recalculate an earlier check run in place. For a retrospective correction, preserve the original policy version, record the corrected interpretation and identify every case needing notice. A rule rollback creates a new deployment event.

> Each blocker needs a stable code, reason, source, affected value, assigned resolver and evidence of resolution. A numeric score cannot compensate for a failed mandatory check.

## 22. Trust boundaries and failure controls

The contractor, utility, laboratory and service operator have different incentives. Begin with least privilege, separate signing duties and audit of elevated access. Include internal misuse, accidental disclosure, faulty imports and a compromised service account in the review.

| Threat | Control to implement | Release evidence |
| --- | --- | --- |
| Cross-party visibility | Enforce organisation and case grants in the application and database. Scope workers and links to approved audiences. Use short-lived download authorisation. | Negative tests for detail, search, counts, exports, notifications, guessed IDs and stale invitations. |
| Abuse of authority | Strong authentication, verified organisational enrolment, independent delegation, reauthentication at signing and immediate revocation. | Revoke a signer during the signing process and verify denial. Prove support cannot confer signing power. |
| Log alteration | Append-only application roles, immutable original versions, independent signed checkpoints and copies held by each party. | Restore from a prior snapshot. A missing witnessed tail is detected and flagged. |
| Sensitive files | Encrypt storage and transit. Quarantine uploads, restrict media types, disable active content, inspect derivatives and limit archive extraction size. | A disallowed file cannot render or satisfy required evidence. Logs and alerts contain only permitted metadata. |
| Privileged support | Require ticket, purpose, named approver, limited duration and a recorded access trail. Separate emergency read access from decision authority. | Expired access fails without session refresh. Records owner can review who saw what. |
| Credential incident | Freeze affected signing scope, preserve existing proofs, investigate the affected interval and obtain independent assurance before reopening. | Test key rotation, historical validation and indeterminate trust. Never silently re-sign prior records. |

### Deployment boundary

Use isolated development, test and production environments. Test data is fabricated or explicitly approved and minimised. Review infrastructure changes, database migrations, dependency inventory and rollback evidence before release. Keep any external sensor or control network outside the application’s access boundary.

> Security review must examine both parties’ exit paths. A paying administrator who cancels a subscription must be unable to erase evidence or silently block utility access.

## 23. Retention, rights and deletion

The records officer defines schedule rules by party, instrument, record class, trigger date, minimum period, extension, disclosure status and jurisdiction. If a retention obligation is unresolved, hold the record for review and escalate the decision.

### Indian privacy, retention and disclosure

Prepare a versioned register of applicable legal and contractual duties. The Digital Personal Data Protection (DPDP) Act and the 2025 Rules use phased commencement. As at 26 December 2026, the one-year milestone under the November 2025 notifications has passed. The eighteen-month group, including many substantive duties and Rules 3, 5–16, 22 and 23, is scheduled for May 2027 under those notifications. Recheck the Gazette, amendments and actual launch date. Implement the required controls early without treating every future duty as already operative. [E4](https://www.meity.gov.in/static/uploads/2025/11/c56ceae6c383460ca69577428d36828b.pdf#page=2) [E5](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf#page=24) [E8](https://www.meity.gov.in/static/uploads/2024/06/2bf1f0e9f04e6fb4f8fef35e82c42aa5.pdf#page=1)

| Record class | Proposed owner and purpose | Retention and access decision |
| --- | --- | --- |
| Signer identity and mandate | Each participating organisation, to establish accountability | Minimise personal contact fields. Retain the necessary proof under a documented basis and schedule. |
| Contractor evidence and receiver documents | Respective source owner and authorised shared reviewers | Map binding order, sector, contract, prescribed return and dispute obligations. No blanket three-year retention rule. |
| ICT and access logs | Security owner for operational assurance and applicable CERT-In duties | Maintain a rolling 180-day minimum for applicable ICT logs under the directions. Preserve longer where another duty requires it. This is not the retention period for every passport. [E6](https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf#page=3) [E7](https://www.cert-in.org.in/PDF/FAQs_on_CyberSecurityDirections_May2022.pdf#page=14) |
| Research extract | Separately authorised contributors and data steward | Record processing purpose, legal basis where applicable, rights, withdrawal handling and destruction schedule. Default off. |
| Public-authority disclosure | The responsible public information officer where the Right to Information Act applies | Support exemptions, severability and relevant third-party procedures under sections 8, 10 and 11. A private contractor’s confidentiality mark is not an automatic veto or release. [E3](https://www.indiacode.nic.in/bitstream/123456789/18971/1/rti_act%2C_2005_%28amended%29-english_version_22_pages.pdf#page=9) |

Document the Data Fiduciary and Data Processor roles by actual processing purpose. Identify the applicable lawful basis, notices, access restrictions, grievance contact, requests and erasure exceptions for each operation. The contractor’s commercial agreement alone does not authorise unrestricted research. Store an accountable person and review date for disputed retention. Do not erase proof covered by a valid preservation obligation solely because a contact changes employer.

### Security and personal-data incident clocks

The security lead records when a potentially reportable cyber incident was noticed or brought to the organisation’s notice. For covered entities and incidents listed in the CERT-In directions, calculate the six-hour report deadline from the applicable trigger and escalate immediately. The responsible party must not wait for an exhaustive investigation before initiating reporting. Maintain the designated contact, clock synchronisation and ability to produce required logs. Use an India-hosted log copy for the pilot. The CERT-In FAQ also addresses outside-India storage. Do not infer a universal data-localisation rule for all content. [E6](https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf#page=3) [E7](https://www.cert-in.org.in/PDF/FAQs_on_CyberSecurityDirections_May2022.pdf#page=14)

Create independent records for environmental notices, contractual notices, CERT-In and DPDP breach obligations. For the applicable DPDP Rules phase, support affected-person and Board notification without delay as required, and the separate detailed Board update within 72 hours or the permitted extension. Have the responsible privacy officer confirm the trigger, operative provisions and recipients. A six-hour security clock never delays an immediate environmental notice. [E5](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf#page=24)

### Record lifecycle

| Lifecycle event | System action | Required proof |
| --- | --- | --- |
| Ingestion | Assign controller, class, service purpose, access policy, schedule source and permitted secondary uses. | A missing classification appears in an exception queue. No default research grant. |
| Hold | Apply a hold to originals, derivatives, indexes, verification evidence and relevant backups under the approved plan. | A deletion task in flight rechecks active holds immediately before disposition. |
| Withdrawal of use | Block new analytical use, identify affected extracts, evaluate existing outputs under agreed terms and inform the responsible owner. | Trace affected dataset versions and decisions. Do not promise that withdrawal automatically removes learned effects. |
| Disposition | After all obligations expire and owners approve, retire copies according to policy, preserve permitted disposal evidence and account for backup expiry. | A restore applies the disposition ledger before records become searchable again. |
| Disclosure | Review each field and source file, remove unauthorised metadata, sign the derivative and preserve the scope decision. | Two-person check on sensitive releases. Original remains unchanged. |

### Conflicting instructions

If a contractor seeks deletion while a utility hold is active, log the request, preserve covered records, segregate access and refer the conflict to the responsible officers. Commercial cancellation is independent of disposition authority.

> The pilot contract must fund verification and retrieval after project closure. Define transfer, cost and successor responsibility before accepting the first live case.

## 24. Observable failure and recovery

Monitor both service health and record integrity. Use case pseudonyms, event IDs, reason codes and timing in telemetry. Restrict the audit store more tightly than normal service logs. Never log signed payloads, access tokens or raw laboratory reports.

| Signal | Proposed trigger | Response and owner |
| --- | --- | --- |
| Unreliable status | An authoritative current-status check fails, a covering hold cannot be resolved or an outdated view suggests current authority. | Fail the affected check closed. Duty engineer and utility owner reconcile the scope immediately. |
| Archive gap | Any witnessed sequence is missing or any required proof fails verification. | Freeze affected reliance and full-verification claims. Records lead preserves originals and independent copies. |
| Urgent delivery failure | A direct duty notification fails or acknowledgement passes the partner’s agreed escalation time. | Use the established backup contact path immediately. Track the human response separately. |
| Background backlog | Oldest normal task exceeds five minutes for two checks. Urgent tasks use their own escalation path. | Engineer inspects queue age, parked items and dependency health. Replay with original message IDs. |
| Unexpected export | Unusual download volume, cross-scope denial pattern or unexpected support grant. | Restrict the affected access, preserve logs and begin security review under the partner plan. |

### Restoration exercise

Start from an isolated backup. Rebuild state projections, restore immutable objects and replay the outbox with delivery suppressed. Compare per-case and scope heads against independent receipts. Reapply grants, revocations, holds and disposal records from trusted sources. Quarantine missing spans. Require engineering and utility review before restoring current status.

### Release rollback

Keep schema changes backward-compatible through the rollback window. Disable a newly deployed feature first. Revert application behaviour only if it can still read all newer evidence. Never undo signed facts with a database rollback. Apply correction events and compare pre- and post-recovery manifests.

> Run a full rehearsal before G4 and after material changes to identity, storage or the signer provider. Retain timings, evidence gaps, residual risks and the named approvers.

## 25. Decide what counts as an outcome

Each observation joins a case, a physical batch lineage, a proposed decision revision and an actual exposure or explicit absence of exposure. Record what was known when. The label owner must be independent of the team that built the prediction.

| Field group | Required content | Exclusion or caution |
| --- | --- | --- |
| Cohort identity | Site, project, system, batch lineage, authority profile, calendar interval and eligibility reason. | Keep related revisions and split batches in the same evaluation group. |
| Decision-time evidence | Snapshot digest, available_at timestamps, policy version, declared quantities, review context and approved scope. | Exclude post-decision corrections and unavailable information from prediction inputs. |
| Decision and intervention | Requested route, official disposition, conditions, revised plan, diversion, withdrawal and actual route. | Do not label a mitigated case as evidence for the original proposal. |
| Observation | Definition version, start and end, source, coverage, reported outcome, known service interruptions and other relevant events. | Missing coverage differs from an observed absence of a defined event. |
| Adjudication | Reviewer, time, outcome category, competing explanations, disagreement, evaluation eligibility and permissions. | Preserve contested records. Exclude unresolved labels from confirmatory scoring. |

### Allowed state vocabulary

Record one exposure state such as confirmed, partial, absent or unknown. Separately store follow-up as complete, incomplete, pending or unavailable. For a defined endpoint store observed, unobserved with adequate coverage, indeterminate or inapplicable. Store causal assessment only as an attributed external determination.

### Data release checklist

Freeze the cohort definition, feature availability rules, permitted uses, rights ledger, exclusion counts, group assignments, dictionary and dataset checksum. Require a reviewer to reconcile included rows to operational records. Store synthetic outputs in a separate namespace with an explicit source and no production permissions.

> Agreement with a historical decision measures imitation. Agreement with a simulator measures approximation. Neither measures the actual downstream consequences of a decision.

### India cohort constraints

Record state, operator, control instrument, phase, source class, receiving route and the time of verification. A later change to central or state conditions starts a new policy cohort where relevant. A network acceptance decision, an STP condition, an on-site reuse record and a tanker receipt are different outcomes. Never use a trip receipt as a downstream environmental label. Require a separate, attributable observation from the actual recipient for that endpoint.

### Funnel and bias audit

At each evaluation date, publish the count of eligible requests, decisions, actual movements by route, completed observation windows, sufficiently covered outcomes, independently reviewed outcomes and permitted research rows. Counts must be reproducible from a frozen extract. Present the breakdown by utility, calendar period and decision type where disclosure is allowed.

For example, a utility might have complete follow-up for 95% of accepted cases and none for denied cases. This dataset cannot answer what would have happened had every denied proposal been accepted. Do not fill those missing counterfactuals with simulated labels or treat rejected cases as observed harm. Preserve the distinction between assertions, interventions, outcomes and modeled alternatives.

| Data-quality failure | Automated check | Human resolution |
| --- | --- | --- |
| Decision leakage | Input availability exceeds the decision cutoff | Remove the field or move the prediction time and redefine the task |
| Duplicate event family | A project, lineage or amendment family appears in multiple evaluation partitions | Rebuild grouping and rerun every affected evaluation |
| Outcome window changed | Definition version differs from the frozen cohort plan | Separate the versions or secure a new independent protocol |
| Missing follow-up | The endpoint window ended without adequate source coverage | Mark unknown, record the cause and report missingness |
| Rights conflict | A required contributor’s permission is absent or expired | Exclude the row and record which dataset versions are affected |
| Synthetic contamination | Simulated source tag occurs in an operational outcome set | Quarantine the extract and rebuild from the source register |

## 26. A bounded decision-support contract

Keep deterministic checks, expert analysis and the authority’s decision in separate records. A recommendation may ask for review. It has no permission to change external status, waive evidence, alter operating conditions or clear a restriction.

| Research ID | Required capability | Minimum evidence before promotion |
| --- | --- | --- |
| **R2-01** / Reference | Accept versioned, expert-approved non-biological planning estimates from a licensed study. Record intended scope, assumptions, limitations, reviewer, version, cost and source rights. [M6](https://envirosim.com/files/downloads/BioWin40.pdf#page=1) [M7](https://www.hydromantis.com/GPSX.html) | Rights include the specific derived use. An independent reviewer confirms the target is meaningful and documents unsupported scenarios. |
| **R2-02** / Surrogate | Compare a fast approximation with the expert reference and a transparent baseline. Freeze project groups, hold out later periods and audit input availability. | Separate synthetic fidelity, real-world error, worst-group performance, latency, abstentions and review burden. |
| **R2-03** / Uncertainty | Attach target, units, horizon, interval, calibration population, date, sample count and unsupported-input reasons. Allow a full abstention. | No personal safety probability. Invalid scope, stale evidence, unsuitable calibration or model failure removes the advisory. |
| **R2-04** / Action | Recommend eligible for expert review, hold, or refer for authority-directed treatment and retest. Include abstain as a distinct evidence state. | Only the responsible authority can prescribe action or issue an operative decision. Rules and verified holds always take precedence. |

### How to use synthetic evidence

A partner may supply thousands of licensed simulated records, yet they remain outputs of the same assumptions. Measure how well the surrogate reproduces withheld reference outputs and benchmark runtime. Then conduct an independent field study for the actual endpoint. If field data are missing, keep the capability in research.

### Product value test

For a simple quantity, a direct calculation may be clearer, cheaper and more reliable. Require an explicit cost, latency or accuracy gain against that baseline. A model that cannot improve a real review task should remain disabled.

> The commercial shorthand “go” maps only to eligibility for human review. No research result can become permission to discharge.

### Plant-specific context without exposing operating details

The reviewing utility supplies a versioned profile reference, authorised scope, effective period, classification of the intended downstream use, current review restrictions and the relevant expert assessment if one is required. The contractor supplies a versioned composition declaration, amount, proposed interval, requested point and evidence references. An expert report must identify the exact combination of revisions it addressed. The application must refuse to reuse an assessment for another operating profile simply because the site name matches.

The long-term research question is whether a plant-specific assessment improves decisions about a proposed batch. The first defensible surrogate experiment should target a separately measurable planning quantity, for example the duration of a proposed transfer window reported by an independent engineering study. It demonstrates the evaluation pipeline. It does not validate a biological impact forecast.

### Proposed synthetic study design

| Stage | Engineering contract | Decision rule |
| --- | --- | --- |
| Define the target | Commit units, forecast time, horizon, reference provider, licensed use and what observations can validate the target later. | Reject a target whose real outcome cannot be independently observed. |
| Acquire reference outputs | Obtain an approved offline export with study ID, model version, scenario family, profile revision, input snapshot digest, reference estimate, validity flag and limitations. | Keep failed or invalid runs in the quality report, outside model fitting. |
| Partition by family | For an illustrative 5,000 approved reference rows, aim for a 60% training, 20% calibration and 20% untouched evaluation allocation by family. Preserve group integrity even when final counts differ. | A repeated scenario family in the test partition invalidates the comparison. |
| Compare simple alternatives | Compare an existing spreadsheet estimate, a transparent regression and a compact tree-based estimator. Use the same eligible records, target and scoring window. | Retain the simplest method satisfying the predeclared acceptance bounds. |
| Evaluate approximation | Report median absolute error, 95th percentile absolute error, mean signed error, supported share, wall-clock cost and time to review. | Reject a fast approximation whose worst supported group exceeds the agreed planning tolerance. |
| Test field validity | Freeze the model and collect genuinely later observations at approved sites. Calibrate and validate separately on eligible real cases before exposing any real-world interval. | Synthetic evaluation alone only measures agreement with the chosen reference. |

### Advisory output contract

```json
{
  "assessment_id": "ASSMT-114",
  "mode": "SHADOW",
  "case_id": "C-47",
  "revision": 2,
  "site_profile_revision": "SITE-2-R4",
  "policy_revision": "DEMO-3",
  "evidence_snapshot": "SNAP-47-2",
  "target": "planning_duration_hours",
  "reference_version": "STUDY-4",
  "model_version": "MODEL-2",
  "calibration_population": "SYNTHETIC_ONLY",
  "interval": null,
  "disposition": "ABSTAIN",
  "reasons": ["FIELD_VALIDATION_MISSING"],
  "can_issue_authorization": false
}
```

A missing interval has an explicit reason. Never display it as zero uncertainty. An authority request for treatment and retest must point to the actual instruction, required evidence, deadline if supplied and the successor review. The application cannot prescribe how to carry out the instruction.

## 27. Worked uncertainty and release gates

Use a low-risk demonstration endpoint first. Suppose the system estimates staff review time in hours. That exercises data separation, calibration and abstention without making a statement about water safety.

### A split-conformal example

Fit a predictor using a training set. On 99 separate, exchangeable calibration cases, sort the absolute prediction errors. For a nominal 90% interval, the finite-sample rank is ceil((99 + 1) × 0.90) = 90. If that residual is 3 hours and the predicted review takes 8 hours, the displayed interval is 5 to 11 hours. All values here are fictional. [D1](https://arxiv.org/abs/2107.07511)

Coverage is marginal under the stated assumptions. It does not promise 90% coverage for a new utility, every subgroup or a particular case. If the calculated rank exceeds the available calibration count, decline to show a finite interval under this procedure. Changing a model or selecting an easier subset requires renewed evaluation.

| Test | Proposed research protocol | Decision |
| --- | --- | --- |
| Population | Group by project and lineage, reserve later periods and separate utilities for an external check. Assess dependence and shift before interpreting coverage. | If exchangeability is implausible, withhold the nominal guarantee and seek statistical review. |
| Calibration | Report covered cases divided by evaluated cases with an uncertainty interval. Also report width, missing outcomes, abstention and coverage among displayed cases. | Predeclare acceptable width and minimum performance with users. Wide but useless intervals fail. |
| Sample size | For independent cases, 90% coverage with about ±5 percentage points at 95% confidence suggests roughly 139 observations using a normal planning approximation. | Increase for clustering and subgroup precision. This estimates coverage precision only. It does not validate rare-event protection. |
| Deployment | Freeze model, reference, policy, data, calibration, test report and named approvers. Run silently before limited display. | Any unsupported input displayed as reliable, rule bypass or unexplained drift disables the advisory and triggers review. |

> For a review deadline of ten hours the example interval crosses the target. The useful output is “Timing uncertain. Request a reviewer estimate.”

### What the review board must see

Treat model promotion as a separate signed release. The review packet includes an intended-use statement, training and calibration populations, coverage intervals, interval widths, unsupported-case rate, worst eligible group, protocol deviations, version hashes, name of the independent reviewer and a dated withdrawal procedure.

- Compare results against the current process on the same eligible cases. Calculate absolute error in real units and show both typical and tail errors.
- Report the denominator before abstention and after abstention. A model can look accurate by declining difficult cases. State how many cases still require the existing review path.
- Keep the first field study silent. Staff record their ordinary decisions before they see any research output. Document how post-decision changes affect outcomes.
- Test new operating profiles, stale source versions, wrong units and previously unseen categories. Suppress unsupported output with a specific reason.
- Publish the effective number of independent groups and the treatment of repeated observations. A thousand rows from one project cannot establish transferability across a thousand projects.

### Numerical check on rare outcomes

Even with zero observed failures in 30 independent, fully observed, comparable cases, a one-sided 95% binomial upper bound is roughly 9.5%, calculated as 1 minus 0.05 raised to the power of 1/30. This illustration assumes a stable rate and independent cases. Shared sites, incomplete reporting or selective follow-up can make it misleading. The result explains why dozens of recorded events can support usability learning long before they support rare-event assurances.

### Disagreement with a human reviewer

A discrepancy creates a review item with the model version, decision-time evidence, reviewer’s reason, actual decision and later adjudication. Preserve both views. A human override does not become automatic training truth. A confirmed rule violation, unsupported recommendation or unauthorised influence on a production decision disables the research display until independent review.

## 28. Route reviewed aggregate advisories

The utility may already have an approved monitoring programme. Receive only a reviewed aggregate advisory with an accountable source. The platform does not interpret raw biological measurements, perform source attribution or automate plant action.

| Research ID | Input or behaviour | Acceptance case |
| --- | --- | --- |
| **R3-01** / Ingest | Source organisation, authorised issuer, advisory ID, version, site scope, advisory class, issued time, availability time, review status, limitations and approved reference. | Reject unsupported senders and incomplete records. Replay a duplicate once. Preserve withdrawn or corrected advisories with linkage. |
| **R3-02** / Route | Assign the utility’s named duty group. Track dispatch, delivery, acknowledgement, resolution and repeat alerts. Show related cases as possible temporal overlaps only. | An unrelated project at the same site is never labeled responsible. One correction reaches every earlier recipient with current authority. |
| **R3-03** / Evaluate | Compare first actionable notice with the existing channel for matched episodes. Report missing matches, negative lead time, time to acknowledgement, actionability and workload. | An earlier observation issued later receives no artificial lead-time credit. No unattended alert is counted as handled. |

### Scope and privacy

Allow a role-limited utility reviewer to link an advisory to a case with a documented basis. Contractor visibility requires a separate sharing determination. An unlinked advisory is valid. Store only the minimum summary and source reference allowed under the agreement. Never infer source from temporal overlap.

### Promotion and withdrawal

Require operational ownership, named backups, a duplicate policy, agreed duty hours, a direct fallback, a prospective comparison window and a maximum review burden. The scientific literature on seasonal variation motivates caution and does not validate a particular lead-time gain. [D2](https://link.springer.com/article/10.1186/s40168-021-01038-5)

If the feed is missing or stale, show “Monitoring information unavailable.” Continue the utility’s established process. The absence of a warning can never satisfy a passport check or remove a hold.

> Early warning is a measurable hypothesis. The pilot product can deliver useful evidence even where a plant has no advisory feed.

### Alert timing and workload definitions

For a matched, independently reviewed episode, define lead time as the existing channel’s first actionable timestamp minus the new channel’s first actionable timestamp. Use the timestamp available to the recipient, including any delay between observation, approval and publication. Retain both source and receipt timestamps. Positive values indicate earlier availability through the new route.

| Measurement | Denominator or calculation | Interpretation |
| --- | --- | --- |
| Matched episodes | Episodes with both independently documented timestamps | Only these enter the direct lead-time comparison |
| New-channel-only and existing-channel-only episodes | Report each count separately against all reviewed episodes | Prevents an unmatched or missed event from disappearing |
| Actionability | Reviewed alerts judged to require a documented action divided by all completed reviews | Report open reviews separately |
| Workload | Staff minutes spent on review, acknowledgement, duplicate handling and correction per staffed period | Include on-call time and reassignment |
| Response | Time from actual receipt to human acknowledgement and, separately, to the first documented response | Technical delivery is distinct from an operational response |

The advisory provider retains responsibility for the underlying monitoring method. The product evaluates the reliability and usefulness of routing independently reviewed information. Faster routing alone cannot establish earlier scientific detection.

## 29. Acceptance suite for the pilot

Use the [B-047 fixture](#20-follow-batch-b-047-through-a-stop) and a second isolated organisation in a clean environment. Record the actor, starting version, expected events, visible result and export verdict. Each test below covers a distinct high-consequence path.

| Test and PR | Action | Pass criterion |
| --- | --- | --- |
| **A01** / 01-04 | Invite, forward, expire and revoke a signer. Try another organisation’s case through search and export. | No unauthorised content or counts. Outdated signing request rejected. Active roster matches the acting legal party. |
| **A02** / 05-08 | Reuse an asset name, omit a product and allocate the same residual twice concurrently. | Ambiguity and omissions block review. Only a consistent allocation commits. Factual excess is separately recordable. |
| **A03** / 09-10 | Create a split with a disputed receipt, a qualified result and a corrected source file. | No invented receipt or zero. Both source versions remain accessible and review reopens. |
| **A04** / 11-13 | Change policy with a draft open. Retry submission after losing the network response. | One submission. Missing checks named. Exact policy and signer evidence bound to the selected revision. |
| **A05** / 14-16 | Sign a receipt, swap an attachment in a later revision and submit the old proof. | Receipt carries no permission. Wrong proof fails. Reviewer can inspect both signed scopes. |
| **A06** / 17-19 | Race a programme-wide stop with a point-specific confirmation. Disconnect a second client and fail primary delivery. | After the next authoritative refresh, affected screens show the hold. Stale view is suppressed and backup assignment recorded. |
| **A07** / 20-23 | Report after expiry, divert a portion, omit the receipt, then challenge a completed record. | Observed activity persists. Exception remains visible. Closing data is versioned and unresolved follow-up is not treated as favourable. |

### Required automation

Run schema, policy, unit conversion, clock boundary and authorisation tests on every change. Run contention, replay, file-integrity and export tests against the release candidate. Keep an independently produced sample package as a compatibility fixture for every supported manifest version.

> A test passes only when the visible result, persisted events and independent export agree. A screenshot alone is insufficient test evidence.

## 30. Release and recovery tests

Treat proof validation, post-termination access, operational resilience and human comprehension as launch requirements. Use distinct test identities and independent verification equipment. Keep all exercises away from real operational controls.

| Test and PR | Action | Pass criterion |
| --- | --- | --- |
| **A08** / 24-25 | Verify a package offline. Remove a file, alter a byte, substitute a trust source and present an older valid snapshot. | Distinguish incomplete, failed, untrusted and historical. An intact prefix cannot be represented as the latest state. |
| **A09** / 26-28 | Apply two holds, release one, request deletion, terminate the payer and produce a limited disclosure. | Remaining hold persists. Authorized utility retrieval succeeds. Restricted fields and hidden metadata are absent from the derivative. |
| **A10** / 29-30 | Run the proposed load profile and restore from a backup predating a stop. Compare independent heads. | Meet documented targets or record an explicit failure. Missing history blocks reopening until the reconciliation is complete. |
| **A11** / 31-32 | Use keyboard and screen reader to locate a stop. Fail signing and notification dependencies during a drill. | Users find the direct contact route. No ambiguous positive result. Correct duty owner receives actionable failure information. |
| **A12** / R2 | Replay a new site, stale calibration, missing evidence and a deadline inside the interval. | The research component abstains where unsupported. No resulting command can change authority status. |
| **A13** / R3 | Replay a late, duplicated, then withdrawn aggregate advisory and one unlinked event. | One active version, preserved correction, updated recipients, no false source claim and no hidden negative lead time. |

### Negative tests that span releases

Exercise daylight-saving ambiguities, immediately adjacent intervals, revoked identities, untrusted clocks, sign-out during download, provider retries after cancellation and receipt outside the agreed period. Test that approved absence of one field cannot waive a different obligation.

> A01 through A11 and [A14 through A21](#32-india-release-requirements) are required by G4 for applicable pilot flows. A12 and A13 gate their respective research features. P0 tests also verify that disabled research functions cannot influence current status.

### Requirements traceability for the release meeting

| Pilot capabilities | Requirement IDs | Test evidence | Proposed signoff |
| --- | --- | --- | --- |
| Account and authority boundaries | PR-01 through PR-04 | A01, enrolment history and negative access tests | Identity owner and utility lead |
| Material and declarations | PR-05 through PR-08 | A02, stock reconciliation and revision comparison | Contractor signatory |
| Custody and source preservation | PR-09 and PR-10 | A03, disputed transfer and amended report | Records lead |
| Rules and submission | PR-11 through PR-13 | A04, policy fixtures and replay trace | Utility policy owner |
| Review and authority confirmation | PR-14 through PR-16 | A05, signed statements and official receipt | Delegated utility officer |
| Current status and urgent escalation | PR-17 through PR-19 | A06, concurrent stop and direct contact rehearsal | Both duty owners |
| Actuals, follow-up and challenge | PR-20 through PR-23 | A07, balanced and disputed closeout examples | Operations and records leads |
| Export, verification and retention | PR-24 through PR-28 | A08 and A09, clean-device verification after termination | Independent records reviewer |
| Reliability and accessibility | PR-29 through PR-32 | A10 and A11, measured load, restore and assistive technology checks | Engineering and user representatives |
| Maharashtra controls and field operation | PR-33 through PR-40 | A14–A21, including scope conflicts, custody, clocks and multilingual receipts | Site EHS, records, receiving and security owners |
| Optional planning studies | R2-01 through R2-04 | A12 and independent field evaluation | Utility expert and statistical reviewer |
| Optional advisory inbox | R3-01 through R3-03 | A13 and prospective workflow comparison | Utility monitoring owner |

A complete test record identifies the release, starting fixture, performer, timestamp, expected outcome, observed outcome, evidence reference, defect if any, retest and approving person. Keep incomplete and failed tests visible. A waiver must identify a noncritical item, compensating control, accountable owner and expiry. False authority, lost holds and uncontained disclosure cannot be waived into production.

## 31. Who signs off and what remains open

Treat this PRD as a proposed baseline. Record each local decision with accountable owner, evidence, effective date, affected requirements and the test that will change. Do not mark the pilot approved because this document exists.

| Decision owner | Artefact required before use | Unresolved default |
| --- | --- | --- |
| Site EHS owner and relevant network or receiving leads | Approved forms, programme scope, current instruments, delegation roster, checklist sources, exceptions and contact chain. | Historical replay only. No current decision display. |
| Records officer and counsel | Official filing route, record-copy status, retention and disclosure policy, legal holds, signature wording and exit terms. | No required filing through the product. No secondary use. |
| Contractor sponsor | Named legal entities, source-data owners, assignment of field responsibilities and economic baseline. | Preparation exercise only. No claim of buyer savings. |
| Engineering lead | Data flow, permission tests, release manifest, security findings, independent verifier and recovery drill. | Do not activate unresolved integrity or authorisation paths. |
| Operations owner | Staffed windows, escalation contacts, accessibility acceptance, failure messages, stop drill and incident rollback authority. | No live dependence. Keep existing direct procedure. |
| Research owner | Specific target, rights, licensed inputs, cohort audit, statistical review, workload limits and stop criteria. | Layer 2 and Layer 3 remain disabled independently. |

### Severity and release policy

Severity 0 covers false authority, lost stop information, exposed protected records or unrecoverable evidence. Isolate the affected path immediately, preserve records, engage the accountable owners and require independent revalidation. Severity 1 covers a blocked core workflow with a safe fallback. Resolve it before expansion. Lower-severity issues need an owner, due date and accepted workaround.

### Final acceptance record

Record build identifier, policy version, supported jurisdiction, named approvers, test artefacts, known limitations, date, fallback plan and next review. Both organisations receive the same signed release summary. Update the baseline when a role, reporting route, policy, retention obligation or external dependency changes.

> Both parties must be able to verify the available statements, explain gaps and retrieve retained evidence after exit. Where participation was unilateral, report only the reconstruction result. Do not claim independent adoption.

### Initial decision log

| Decision | Proposed default | Reopen when |
| --- | --- | --- |
| ADR-01. Product authority | Supporting record, with an official external channel | A specific programme obtains the necessary scope and approval for another route |
| ADR-02. Tenant model | Shared scoped cases with separate organisation-private workspaces | A partner requires dedicated hosting or a different collaboration boundary |
| ADR-03. Evidence | Original bytes, canonical manifest, party-specific proof and independent checkpoints | A signer, retention policy or supported verification profile changes |
| ADR-04. Offline behaviour | No current approval view or signing while offline | A utility accepts a separately reviewed continuity design |
| ADR-05. Integration | Reviewed file import and explicit receipt reference | Two paying projects justify the same maintained connector |
| ADR-06. Analytics | Separate domain with no direct paths to decisions or controls | A new advisory use has its own reviewed release and monitoring contract |

To move from this specification to implementation, establish the fictional two-organisation fixture, automate the A01 access tests and build the smallest end-to-end revision plus export. The [delivery schedule](BatchPassport-Delivery-Plan.md#11-a-gated-24-week-schedule) identifies the evidence required for subsequent funding decisions.

## 32. India release requirements

These are mandatory pilot behaviours. Inapplicable branches require an evidenced reason. Each requirement has a negative test. Tests A12 and A13 remain separate research gates.

| ID | Engineering requirement | Negative test and expected evidence |
| --- | --- | --- |
| **PR-33** | Scope the instrument to jurisdiction, holder, parcel, phase, point and stream. Distinguish fixed and continuing validity, supersession, cancellation, exemptions and unresolved transition. | **A14** — Supply an expired-looking historical order plus a generic continuing-validity rule. Require a documented scope determination. A blank expiry never passes. |
| **PR-34** | Evaluate independent site, network and destination obligations. Support a standing basis, event-specific decision and verified inapplicability separately. A no-discharge restriction outranks a positive reply. | **A15** — Supply membership, connection and a domestic STP document without industrial scope. Keep REVIEW_REQUIRED. Add a verified prohibition and preserve all reasons under HELD. |
| **PR-35** | Preserve original values and Indian number grouping, normalise kL, L and m³, distinguish rates and reporting windows, and render IST from UTC. | **A16** — Round-trip 1,20,000 L to 120 kL. Reject substitution of 120 KLD. Confirm 7 October 16:40 IST equals 11:10 UTC and a 00:10 IST receipt belongs to the intended local period. |
| **PR-36** | Track dispatch, custody, destination proof, partial acceptance, rejection, return and separately applicable waste documents without double-counting. | **A17** — Replay the 7 kL trip with 6.8 kL accepted and 0.2 kL returned. Confirm 0.7 kL site balance. Duplicate receipt adds nothing. Missing destination evidence leaves the trip open. |
| **PR-37** | Verify applicable lab scope, dates and recognition independently. Distinguish contractual custody from statutory records and preserve deficiencies. | **A18** — Present a valid certificate whose scope excludes the reported matrix. Preserve the report but fail the mandatory evidence test. An ordinary split record cannot satisfy a required official reference. |
| **PR-38** | Keep native signed evidence, provider proof, regulator-issued documents, recorder identity and party-specific attestations distinct. Produce the section 63 support inventory without claiming certification. | **A19** — Import an external order using a contractor account. Verify that the recorder cannot become the issuer. Re-export after key rotation. Missing source-device facts remain unknown. |
| **PR-39** | Enforce separated incident clocks, applicable log retention, role-based disclosure, DPDP commencement versions, data minimisation and preservation. | **A20** — Simulate a qualifying cyber incident noticed at 14:00 IST. The six-hour time is 20:00 IST. An environmental notice requiring immediate communication remains immediate. One workflow cannot close the other. |
| **PR-40** | Support local-language comprehension, low-connectivity fallback, official-channel references and performance reporting by participation mode. | **A21** — Disconnect after a Marathi receipt screen. Any indicator suggesting current permission must disappear. The user locates the duty contact. An uploaded receiver letter does not increase the jointly signed count. |

### Minimum production decision record

For each case, produce one row per required decision with the legal entity, acting role, decision type, verified source, controlling clause, physical scope, reporting basis, effective time, current validity, open conditions, receiver evidence mode, status reason and next reviewer. Require every row to reference the same current proposal or an explicitly applicable standing determination. A single mandatory row with unknown status prevents a positive external summary.

For example, a reviewer who sees a current site consent, a network agreement and a missing receiver obligation should see the approved site and network evidence beside the missing receiver record. The next task belongs to the reviewer who can verify receiver scope. Asking the contractor to upload the same site consent again does not resolve that gap.

### Gate evidence by owner

| Before release | Accountable reviewer | Required record |
| --- | --- | --- |
| G1, discovery | Site EHS lead and authorised legal reviewer | Current holding entity, phase, operative instruments or exemption basis, receiver mode and accepted reporting route |
| G2, core workflow | Product and engineering leads | A14–A18 results, field mappings, effective-date tests and double-entry reconciliation |
| G3, signed history | Independent records reviewer | A19 with a verified native document, a deliberately incomplete evidence package and a proof history that survives withdrawal |
| G4, shadow observation | Security, privacy and duty owners | A20–A21, contact drill, applicable notification clocks, language comprehension, availability fallback and unresolved issues register |
| G5, next project | Buyer and receiving reviewer | Exact case counts by participation mode, measured burden, price realised and the next project’s new policy approval |

Run A14–A21 with every affected release and before activating a new state or materially different receiver. A new project may reuse data structures and fixture logic. It may not inherit a prior site’s discharge permissions.

## Linked sources

Public materials support the distinctions in this document. Retrieve the operative instrument and current amendment history before a real decision. Committee minutes, public forms and vendor descriptions cannot establish rights for a particular project. The commercial figures are working assumptions. Links were reviewed on 26 December 2026.

### Indian market and operating records

- [IN2 — MPCB, sixth Consent Appraisal Committee minutes, item 45, Rabale MUM-3](https://www.mpcb.gov.in/sites/default/files/inline-files/Webhost_Minutes_6th_CAC_Booklet_no_6_2024-25.pdf#page=47)
- [IN3 — MPCB, second Consent Appraisal Committee minutes, item 83, NAV2 Airoli](https://mpcb.gov.in/sites/default/files/inline-files/Webhost_of_Minutes_of_2nd_CAC_Meeting.pdf#page=74)
- [IN4 — MIDC Single Window, application for permission for drainage connection](https://services.midcindia.org/services/FillFormAnon.aspx?AMId=36)
- [IN7 — MPCB, published consent procedure](https://mpcb.gov.in/index.php/en/consentmgt/water-and-air-act/procedure)

### Water, waste and laboratory requirements

- [W1 — India Code, Water (Prevention and Control of Pollution) Act 1974, sections 2(k), 21–22, 25–27 and 31](https://www.indiacode.nic.in/bitstream/123456789/21436/1/the_water_%28prevention_and_control_of_pollution%29_act%2C_1974.pdf#page=20)
- [W2 — Gazette of India, Water Amendment Act 2024, section 1, territorial application](https://egazette.gov.in/WriteReadData/2024/252144.pdf#page=1)
- [W4 — Gazette of India, G.S.R. 63(E), 2026 amendment to water consent guidelines, validity and portal transition](https://egazette.gov.in/WriteReadData/2026/269603.pdf#page=5)
- [W5 — Ministry of Environment, Forest and Climate Change, exemptions and overlap of EC and CTE](https://www.pib.gov.in/Pressreleaseshare.aspx?PRID=2073234&lang=2&reg=48)
- [W6 — CPCB, Environment (Protection) Rules, Schedule VI, Part A and sewer applicability note](https://www.cpcb.nic.in/GeneralStandards.pdf#page=1)
- [W7 — India Code, Environment (Protection) Act 1986, sections 7 and 9](https://upload.indiacode.nic.in/showfile?actid=AC_CEN_16_18_00011_198629_1517807327582&filename=a1986-29.pdf&type=actfile#page=6)
- [W8 — MPCB, Hazardous and Other Wastes Rules 2016, rules 2 and 19, base text](https://mpcb.gov.in/sites/default/files/hazardous-waste/rules/HWMRules2016_English.pdf#page=1)
- [W9 — NABL 100B, scope of testing accreditation](https://nabl-india.org/nabl/file_download1.php?filename=202508280508-NABL-100B-doc.pdf#page=20)
- [W10 — MPCB, laboratory recognition list with dated entries](https://mpcb.gov.in/en/about-us/list-of-laboratory)
- [W11 — MPCB, published description of consent stages](https://mpcb.gov.in/en/consentmgt/water-and-air-act)
- [W12 — MPCB, 16 June 2025 circular on White category self-declaration](https://www.mpcb.gov.in/sites/default/files/standing_orders/Circular_White_Category_MPCB_16062025.pdf#page=1)

### Indian evidence, privacy and security

- [E1 — India Code, Bharatiya Sakshya Adhiniyam 2023, section 63 and Schedule](https://www.indiacode.nic.in/indiacode/bitstream/123456789/20063/1/aa202347.pdf#page=30)
- [E2 — Controller of Certifying Authorities, eSign and subscriber consent](https://cca.gov.in/eSign.html)
- [E3 — India Code, Right to Information Act 2005, sections 8, 10 and 11](https://www.indiacode.nic.in/bitstream/123456789/18971/1/rti_act%2C_2005_%28amended%29-english_version_22_pages.pdf#page=9)
- [E4 — MeitY, G.S.R. 843(E), commencement of the Digital Personal Data Protection Act](https://www.meity.gov.in/static/uploads/2025/11/c56ceae6c383460ca69577428d36828b.pdf#page=2)
- [E5 — MeitY, Digital Personal Data Protection Rules 2025, commencement and rules 6–7](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf#page=24)
- [E6 — CERT-In directions of 28 April 2022, clauses (i)–(iv) and Annexure I](https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf#page=3)
- [E7 — CERT-In, frequently asked questions on the cyber security directions](https://www.cert-in.org.in/PDF/FAQs_on_CyberSecurityDirections_May2022.pdf#page=14)
- [E8 — MeitY, Digital Personal Data Protection Act 2023](https://www.meity.gov.in/static/uploads/2024/06/2bf1f0e9f04e6fb4f8fef35e82c42aa5.pdf#page=1)

### International reference cases and products

- [M6 — EnviroSim, BioWin](https://envirosim.com/files/downloads/BioWin40.pdf#page=1)
- [M7 — Hydromantis, GPS-X](https://www.hydromantis.com/GPSX.html)

### Technical standards and research

- [D1 — Angelopoulos & Bates, conformal prediction](https://arxiv.org/abs/2107.07511)
- [D2 — Microbiome, 2021, seasonal patterns](https://link.springer.com/article/10.1186/s40168-021-01038-5)
- [T1 — IETF, RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html)
- [T2 — IETF, RFC 3161](https://www.rfc-editor.org/rfc/rfc3161.html)
- [T3 — NIST, FIPS 180-4](https://csrc.nist.gov/pubs/fips/180-4/upd1/final)
- [T4 — NIST, FIPS 186-5](https://csrc.nist.gov/pubs/fips/186-5/final)
- [T5 — IETF, RFC 7515](https://www.rfc-editor.org/rfc/rfc7515.html)
- [T8 — W3C, WCAG 2.2](https://www.w3.org/TR/WCAG22/)
