# Reconciling the fork with `Sehaan-1/batch-passport-india`

This repository is a fork of [`Sehaan-1/batch-passport-india`](https://github.com/Sehaan-1/batch-passport-india).
The fork carries the work through **PR-40/A21**; upstream's `main` was pushed
again on 2026-12-27 with a single commit, `b588fa4` ("2nd"), which re-uploads the
same application in an **earlier form**. Merging upstream into the fork without a
decision produced **37 conflicted files** and would have deleted 55 files that
only the fork has.

## What the two histories look like

| | Value |
| --- | --- |
| Last shared commit (merge base) | `be9e648` — "Merge pull request #2 from Areej//ffdd4744…" |
| Fork `main` | `674583f` — 55 commits ahead of the base (PR-24 … PR-40) |
| Upstream `main` | `b588fa4` — 1 commit ahead of the base, 133 files, +28,741 / −928 |
| Files changed on both sides | 133 |
| Conflicted files in a plain merge | **37** |

## The evidence that upstream is the earlier snapshot

Read from the fork's tree to upstream's (`git diff --numstat 674583f b588fa4`):

* **no file exists only upstream** (`git diff --name-status … | grep '^A'` is
  empty), while **55 files exist only in the fork** — including every PR-33 …
  PR-40 module, test and ADR;
* every shared file is **smaller** upstream: 18,007 lines would be removed and
  345 added, and the added lines are neighbouring context inside hunks, not new
  content (the largest is 83 lines, in `app/transport.py`, which loses 907);
* `BatchPassport-PRD.md` — the requirements document both sides implement — is
  **byte-identical**;
* upstream's `README.md` still reports `816 automated tests` and `168/168 checks
  over 6 pages`; the fork reports `1220` and `196/196 over 7 pages`;
* upstream's `field_channels`/roster-era modules are the same shapes the fork
  has already extended (PR-32 → PR-40), so "accepting upstream" is a downgrade
  dressed as a merge.

Nothing that exists only upstream could be lost by not taking its content.

## The decision

**The fork keeps its content; upstream's commits become ancestors.**

```
git merge -s ours --no-ff b588fa4 -m "Merge upstream …"
```

`-s ours` records `b588fa4` as a parent and takes **no** content from it. After
the merge, `git merge-base --is-ancestor b588fa4 HEAD` holds and the branch is
**0 commits behind** upstream, so every later sync — GitHub's "Sync fork",
`git merge upstream/main`, a pull request opened upstream — starts from a shared
history instead of a divergence.

This is deliberately not `git merge -X ours`: `-X ours` resolves only the
*conflicting* hunks in the fork's favour and still applies upstream's
non-conflicting hunks, which would silently downgrade files nobody thought to
check. "No content from the older snapshot" is a decision that can be stated,
reviewed and reversed; a half-applied merge of 133 files cannot.

A merge commit is required — squashing this PR would drop the second parent and
the divergence would come straight back.

## Repeating the check

```bash
git fetch https://github.com/Sehaan-1/batch-passport-india.git main
base=$(git merge-base HEAD FETCH_HEAD)
echo "base: $base"; git log --oneline -1 "$base"

# 1. is anything only upstream?  (empty = nothing to adopt)
git diff --name-status HEAD FETCH_HEAD | grep '^A'

# 2. how much would a plain merge cost?
git diff --numstat HEAD FETCH_HEAD | awk '$1>0' | wc -l     # modified files
git diff --name-status HEAD FETCH_HEAD | grep -c '^D'       # files only here

# 3. count the conflicts without touching the branch
git worktree add -q --detach /tmp/trial HEAD
git -C /tmp/trial merge FETCH_HEAD || true
git -C /tmp/trial diff --name-only --diff-filter=U | wc -l
git worktree remove --force /tmp/trial
```

If step 1 ever prints a file, that is the one case where this reconciliation is
wrong: adopt that file explicitly on a normal branch, with its own PR, before
re-running the sync.

## Verification after the merge

The merged tree is **byte-identical** to the pre-merge tree
(`git diff --stat 674583f HEAD` is empty), so the merge changes history and not
behaviour:

```bash
python3 -m unittest discover -s tests -t .   # 1220 tests, OK
python3 -m app.accessibility report          # 196/196 over 7 pages, RESULT PASS
python3 -m app.field a21                     # 15 named checks, all PASS
```
