# 77 — A live line beats a stale paragraph

Sixty-odd `## Implementation — PR N` sections, each written on the day its slice merged, each
quoting the suite size of that day. Every one of those numbers was true when it was typed and
none of them is true now: the file's second paragraph offered "322 automated tests" for a
repository that runs 2,594. Nothing in it was wrong, exactly, and the whole of it was misleading,
because a reader has no way to know which of sixty figures is current.

The tempting fix is to sweep them. Rewrite every paragraph to today's number and the file is
briefly accurate — and then it is wrong again on the next merge, having cost an afternoon and
lost the only useful thing those numbers had, which was a record of how large the suite was when
each slice landed. A document that edits its own history to stay current will edit it again
tomorrow, and nobody will be able to tell which parts were ever observed.

So the file says what it is instead. One **Current state** block near the top states the present:
the release marker, the suite size, the runtime, the fixture, the entry points, where the
delivery plan has reached. A sentence beside it says plainly that everything under *Implementation*
is history and quotes a count from its own merge, which is why the numbers disagree and were
never meant to agree. The history stays readable *as* history, and a new reader is not left to
infer which paragraph is today.

Then one line of code, because a convention nobody checks is a convention that decays:

```
app.RELEASE = "pr-68"          # the only place the release is spelled
/health -> {"release": RELEASE}
tests/test_pr68_readme.py      # fails if the README names a different release
```

The marker moved out of the literal inside `health()` for the same reason. A release number
written in three places — the code, the health response, the README — is three facts that will
eventually disagree, and the disagreement will be discovered by a customer rather than a test.
One constant, one served value, one block held to it by the build. The test also checks that the
block sits above the history, that every implementation section still has its `docs/pr-N.md`,
that the reading order links only documents that exist, and that the block and `docs/pr-68.md`
agree on how many tests the suite ran.

The limit is worth stating, because it is the same limit as everywhere else in this repository:
the block is *checked*, not *computed*. A person still updates the number after a merge. The test
can prove the two documents agree and that the marker matches the code; it cannot know the last
run was green — the run's own output does that, which is why the count in the block is the count
the run printed.

A live line that a test holds in place is worth more than sixty paragraphs of accurate history,
because the one thing a reader needs first is to know which sentence is about now.
