"""PR-68: the README states the present once, and the build keeps it true.

The README grew one section per PR, and each section quoted the suite size as it stood on the day
that PR merged. Faithful, individually correct, and collectively misleading: a reader arriving at
the top of the file met "322 automated tests" in the second paragraph of a repository that runs
2,500, and the file read as though it were several facts out of date rather than one history.

The fix is a single **Current state** block near the top and a convention the file states about
itself — everything under *Implementation* is history — plus these tests, which fail when a later
PR moves the release marker in the code and forgets the block. A live line that nobody checks is
just another stale paragraph waiting to happen.

What is *not* asserted here is that the historical sections agree with each other: they are not
supposed to. They are asserted only to be honest about their own PR — each section has a document,
and the live block is the only live figure.
"""
import os
import re
import unittest

from app import RELEASE
from tests.test_http_api import HttpFixture

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(ROOT, "README.md")
DOCS = os.path.join(ROOT, "docs")


def readme() -> str:
    with open(README, encoding="utf-8") as handle:
        return handle.read()


def current_state_block() -> str:
    """The text of the `## Current state` section, up to the next `## ` heading."""
    text = readme()
    start = text.index("## Current state")
    rest = text[start + len("## Current state"):]
    end = rest.find("\n## ")
    return rest[:end if end != -1 else len(rest)]


def implementation_sections() -> list:
    """`(first_pr, last_pr, heading)` for every `## Implementation — PR N[: …]` heading."""
    out = []
    for match in re.finditer(r"^## Implementation — PR (\d+)(?:–(\d+))?:", readme(), re.M):
        first = int(match.group(1))
        last = int(match.group(2)) if match.group(2) else first
        out.append((first, last, match.group(0)))
    return out


class TestTheLiveBlock(unittest.TestCase):
    def test_the_readme_states_the_release_the_code_reports(self):
        self.assertIn(f"`{RELEASE}`", current_state_block(),
                      "the README's Current state block does not name app.RELEASE")

    def test_the_release_marker_is_a_marker(self):
        self.assertRegex(RELEASE, r"^pr-\d+$")
        self.assertTrue(RELEASE.startswith("pr-"))

    def test_the_block_is_the_only_place_that_states_the_present(self):
        block = current_state_block()
        self.assertIn("Live figure.", block)
        self.assertIn("**history**", block)

    def test_the_block_sits_above_every_implementation_section(self):
        text = readme()
        first_section = text.index("## Implementation — PR")
        self.assertLess(text.index("## Current state"), first_section)

    def test_the_block_states_the_runtime_and_the_fixture(self):
        block = current_state_block()
        self.assertIn("standard library only", block)
        self.assertIn("IN-MH-TTC-DEMO", block)
        self.assertIn("fictional", block)

    def test_the_block_and_the_current_pr_document_agree_on_the_suite_size(self):
        # PR-68 wrote this against docs/pr-68.md; from PR-69 on the document that has to
        # agree with the live block is the one belonging to the release the code reports, so
        # a later PR cannot leave the block quoting a previous PR's run.
        block = current_state_block()
        row = re.search(r"Full suite at the last merge \| ([\d,]+) tests", block)
        self.assertIsNotNone(row, "the block does not state a suite size")
        stated = int(row.group(1).replace(",", ""))
        with open(os.path.join(DOCS, f"{RELEASE}.md"), encoding="utf-8") as handle:
            document = handle.read()
        recorded = re.search(r"Ran (\d+) tests", document)
        self.assertIsNotNone(recorded, f"docs/{RELEASE}.md does not record the suite it ran")
        self.assertEqual(stated, int(recorded.group(1)),
                         f"the README's live suite size and docs/{RELEASE}.md disagree")

    def test_the_reading_order_points_at_documents_that_exist(self):
        block = current_state_block()
        links = re.findall(r"\((docs/pr-\d+\.md)\)", block)
        self.assertGreaterEqual(len(links), 5)
        for link in links:
            self.assertTrue(os.path.exists(os.path.join(ROOT, link)), link)


class TestTheHistorySections(unittest.TestCase):
    def test_every_implementation_section_has_its_document(self):
        sections = implementation_sections()
        self.assertGreater(len(sections), 50)
        for first, last, heading in sections:
            for number in range(first, last + 1):
                path = os.path.join(DOCS, f"pr-{number}.md")
                self.assertTrue(os.path.exists(path),
                                f"{heading} has no docs/pr-{number}.md")

    def test_the_newest_sections_sit_above_the_ones_they_follow(self):
        # The history was written forward and each new slice was inserted above the previous
        # one, so the recent run (PR 63 onward) reads newest-first even though PR 1..53 read
        # oldest-first.  Both are history; this asserts the recent end stays consistent.
        numbers = [first for first, _, _ in implementation_sections()]
        recent = [number for number in numbers if number >= 63]
        self.assertGreaterEqual(len(recent), 5)
        self.assertEqual(recent, sorted(recent, reverse=True),
                         "the newest implementation sections are not stacked newest-first")

    def test_the_history_says_it_quotes_a_count_from_its_own_pr(self):
        text = " ".join(readme().split())
        self.assertIn("quotes the suite size as it stood when that PR merged", text)


class TestTheMarkerOnTheWire(HttpFixture):
    def test_health_serves_the_constant_the_readme_names(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, RELEASE))
        self.assertIn(f"`{body['release']}`", current_state_block())


if __name__ == "__main__":
    unittest.main()
