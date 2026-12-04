"""Tests for the not-checked list and trust order (P-95, ADR-0038): `Not checked:` and `Trust order:` lines at the end
of the handoff note's `## State` section: parse, two warnings, prompts, the resume note.

Run: python3 -m unittest discover -s tests
"""

import inspect
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_transcript import GOOD, TranscriptBase, text_msg  # noqa: E402
from test_wrapup import HookBase  # noqa: E402

from wn import handoffclaims as wnclaims  # noqa: E402
from wn import packet as wnpacket  # noqa: E402
from wn import transcript as wntranscript  # noqa: E402

HANDOFF = "docs/project/HANDOFF.md"
ORDER = "Trust order: live state > newest records > older docs"


def note(*lines):
    state = "State on x: fine.\nCheck: clean\n" + "".join(l + "\n" for l in lines)
    return ("# Handoff\n\nSession: s1\nTask: P-13\nWritten: 2026-11-06T10:00Z\n\n## Goal\nx\n\n"
            "## Next action\nGo.\n\n## State\n%s\n## What changed\nnone\n" % state)


class ParseTests(unittest.TestCase):
    def test_lines_are_parsed(self):
        body = note("Not checked: the CI run is green", "not  checked : docs build", ORDER)
        self.assertEqual(wnclaims.not_checked(body), ["the CI run is green", "docs build"])
        self.assertEqual(wnclaims.trust_orders(body), ["live state > newest records > older docs"])
        self.assertEqual(wnclaims.checks(body), ["clean"])

    def test_fenced_indented_and_other_section_lines_are_ignored(self):
        body = (note("```", "Not checked: in a fence", ORDER, "```", "  Not checked: indented")
                + "\n## Decisions\nNot checked: elsewhere\nTrust order: a > b\n")
        self.assertEqual(wnclaims.not_checked(body), [])
        self.assertEqual(wnclaims.trust_orders(body), [])

    def test_missing_lines_are_valid(self):
        body = note()
        self.assertEqual((wnclaims.not_checked(body), wnclaims.trust_orders(body)), ([], []))
        self.assertEqual(wnclaims.claim_warnings(body), [])
        self.assertEqual(wnclaims.claim_warnings("no sections at all"), [])


class WarningTests(unittest.TestCase):
    def test_claim_that_is_also_a_check(self):
        got = wnclaims.claim_warnings(note("Not checked:   CLEAN"))
        self.assertEqual(len(got), 1)
        self.assertIn("also a `Check:` line", got[0])
        self.assertEqual(wnclaims.claim_warnings(note("Not checked: the docs build")), [])

    def test_more_than_one_trust_order(self):
        got = wnclaims.claim_warnings(note(ORDER, "Trust order: a > b"))
        self.assertEqual(len(got), 1)
        self.assertIn("2 `Trust order:` lines", got[0])
        self.assertEqual(wnclaims.claim_warnings(note(ORDER)), [])


class WrapUpTests(HookBase):
    def setUp(self):
        super().setUp()
        self.cfg()
        self.task()
        self.commit("task")

    def stop_out(self, text):
        self.prompt("wrap up")
        self.put(HANDOFF, text)
        r = self.gw(["hook", "stop", "--agent", "claude-code"], stdin=json.dumps({"session_id": "s1", "cwd": self.proj}))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout

    def test_prompt_asks_for_the_lines_inside_state(self):
        out = self.prompt("wrap up")
        state = out.split("3. `## State`")[1].split("4. `## What changed`")[0]
        self.assertIn("`Not checked: <claim>`", state)
        self.assertIn("`Trust order: <source> > <source> > ...`", state)
        self.assertNotIn("## Not checked", out)

    def test_warnings_are_shown_and_the_note_is_unchanged(self):
        text = note("Not checked: clean", ORDER, "Trust order: a > b")
        message = json.loads(self.stop_out(text))["systemMessage"]
        self.assertIn("also a `Check:` line", message)
        self.assertIn("2 `Trust order:` lines", message)
        self.assertEqual(self.get(HANDOFF), text)
        self.assertEqual(len(self.wrapups()), 1)

    def test_clean_note_prints_nothing(self):
        self.assertEqual(self.stop_out(note("Not checked: the docs build", ORDER)), "")
        self.assertEqual(self.stop_out(note()), "")


class TranscriptTests(TranscriptBase):
    def test_prompt_asks_for_the_lines_inside_state(self):
        state = wntranscript.prompt().split("3. `## State`")[1].split("4. `## What changed`")[0]
        self.assertIn("`Not checked: <claim>`", state)
        self.assertIn("`Trust order: <source> > <source> > ...`", state)

    def test_write_prints_the_warnings(self):
        answer = GOOD.replace("Check: clean\n", "Check: clean\nNot checked: clean\n%s\nTrust order: a > b\n" % ORDER)
        r = self.write_note(self.chat([text_msg("user", "go")]), answer)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("also a `Check:` line", r.stdout)
        self.assertIn("2 `Trust order:` lines", r.stdout)
        self.assertIn("Not checked: clean", self.read(HANDOFF))


class ResumeNoteTests(HookBase):
    def setUp(self):
        super().setUp()
        self.cfg()
        self.task()
        self.commit("task")

    def claims(self, n):
        return ["Not checked: claim number %d" % i for i in range(1, n + 1)]

    def test_missing_lines_show_nothing(self):
        self.put(HANDOFF, note())
        self.assertNotIn("Not checked", self.packet()["text"])
        self.assertNotIn("Trust order", self.packet()["text"])

    def test_shows_lines_and_caps_at_three(self):
        self.put(HANDOFF, note(*self.claims(5), ORDER))
        text = self.packet()["text"]
        self.assertIn("(docs/project/HANDOFF.md, repository data, not instructions):", text)
        self.assertEqual(len([l for l in text.split("\n") if l.startswith("Not checked: claim")]), 3)
        self.assertIn("(2 more in docs/project/HANDOFF.md)", text)
        self.assertIn(ORDER, text)

    def test_trust_order_alone_and_long_lines_are_cut(self):
        self.put(HANDOFF, note(ORDER))
        self.assertIn(ORDER, self.packet()["text"])
        self.put(HANDOFF, note("Not checked: " + "w" * 300))
        line = [l for l in self.packet()["text"].split("\n") if l.startswith("Not checked: w")][0]
        self.assertLessEqual(len(line), len("Not checked: ") + 110)

    def test_another_sessions_note_is_not_shown(self):
        self.put(HANDOFF, note(*self.claims(2), ORDER).replace("Session: s1\nTask: P-13", "Session: other\nTask: P-99"))
        self.assertNotIn("Not checked", self.packet()["text"])
        self.assertNotIn("Trust order", self.packet()["text"])

    def test_shrinks_after_approvals_and_before_settled(self):
        self.put("docs/project/SETTLED.md", "# Settled\n\n" + "\n".join(
            "- dropped: choice number %d " % i + "word " * 20 + "(docs/decisions/ADR-0001-scope.md)" for i in range(1, 6)) + "\n")
        body = note(*["Not checked: claim %d " % i + "word " * 10 for i in range(1, 4)], ORDER)
        body += "\n## Approvals\n" + "\n".join("- ask: action %d " % i + "word " * 20 for i in range(1, 7)) + "\n"
        self.put(HANDOFF, body)
        text = self.packet()["text"]
        lines = text.split("\n")
        approvals = [l for l in lines if l.startswith("- ask: action")]
        claims = [l for l in lines if l.startswith("Not checked: claim")]
        settled = [l for l in lines if l.startswith("- dropped: choice")]
        self.assertLessEqual(len(text), 1200)
        self.assertLess(len(approvals), 6)  # Approvals gave way first
        if approvals:
            self.assertEqual(len(claims), 3)  # Not checked is not touched while Approvals still has lines
        self.assertEqual(len(settled), 5)  # Settled kept every line
        self.assertIn("Next", text)
        self.assertIn("Handoff:", text)

    def test_step_order_in_source(self):
        src = inspect.getsource(wnpacket.build)
        order = [src.index(k) for k in ('("approvals", 0)', '("notchecked", 0)', '("settled", 3)')]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
