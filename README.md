# Batch Passport India

A software and data product concept for documenting, reviewing, and learning from one-off industrial water discharge events in India. The initial use case is commissioning and flushing water from data-centre cooling systems before any proposed discharge to a sewer or treatment facility.

## Documents

- [Product requirements document](BatchPassport-PRD.md) — product scope, actors, workflows, requirements, safety boundaries, and acceptance criteria.
- [Delivery plan](BatchPassport-Delivery-Plan.md) — phased build strategy, India pilot framing, operating model, risks, and validation plan.

## Product thesis

Start with a shared, tamper-evident batch record and two-party review workflow. Treat every decision as attributable to named people, evidence, time, and site-specific authority. Add decision support only after utilities, contractors, domain experts, and regulators have validated the data model and the operating workflow. Any model output must remain an advisory input to the responsible utility and competent authorities.

## India focus

The documents frame an initial Maharashtra pilot and discuss Indian utility, industrial-estate, and regulatory contexts, including state pollution control boards, industrial development authorities, CETPs, municipal sewer operators, and applicable consent conditions. Site permissions and legal requirements vary; the documents are product planning material, not legal, engineering, or discharge authorization.

## Status

Planning drafts for discovery and pilot design, plus the first engineering slice (PR 1, below). They do not establish that any site may discharge, replace laboratory analysis, or grant regulatory approval. Verify current law, permits, local bylaws, and utility requirements with qualified Indian counsel and the relevant authority before implementation.

## Implementation — PR 1: Identity & authority

[docs/pr-1.md](docs/pr-1.md) describes the first build iteration: organisations, invitations, MFA-gated sensitive roles, scoped grants with commit-time rechecks, project party maps, immutable site/authority profiles, and the instrument-scope / route-obligation evaluator (PR-01–PR-04, PR-33, PR-34; acceptance A01/A14/A15). It runs on the Python 3.11 standard library only (SQLite + `http.server`, no dependencies to install):

```bash
python3 -m unittest discover -s tests -v          # 31 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

All seeded data is the fictional `IN-MH-TTC-DEMO` Maharashtra fixture. Later iterations (cases/revisions, evidence, signing, stops, exports) are sequenced in the delivery plan §12 and are not part of PR 1.

## Repository contents

Markdown planning documents, the PR 1 Python implementation under `app/` with tests under `tests/`, and PR documentation under `docs/`. No open-source license is granted by this repository at this time.
