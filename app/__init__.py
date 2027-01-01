"""Batch Passport India - PR-1 slice: identity & authority (PR-01..PR-04,
PR-33, PR-34).  See docs/pr-1.md for scope and traceability."""
__version__ = "pr-1.0"

#: The live release marker.  ``/health`` serves this value, and the README's current-state
#: block is checked against it by tests/test_pr68_readme.py — so the two can never drift apart
#: the way the per-PR suite counts in the README's history sections do.
RELEASE = "pr-72"
