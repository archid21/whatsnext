"""Tests for the approvals block (P-94, ADR-0037): the `## Approvals` handoff section, three warnings, the resume note.

Run: python3 -m unittest discover -s tests
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_transcript import GOOD, TranscriptBase, text_msg  # noqa: E402
from test_wrapup import HookBase  # noqa: E402

from wn import approvals as wnapprovals  # noqa: E402
from wn import transcript as wntranscript  # noqa: E402
from wn import wrapup as wnwrapup  # noqa: E402

HANDOFF = "docs/project/HANDOFF.md"
RULE = "Never push to the remote without asking the user first."


def note(approvals):
    section = "" if approvals is None else "\n## Approvals\n%s\n" % approvals
    return ("# Handoff\n\nSession: s1\nTask: P-13\nWritten: 2026-11-06T10:00Z\n\n## Goal\nx\n\n"
            "## Next action\nGo.\n%s" % section)


class ParseTests(HookBase):
    def test_missing_section_is_none(self):
        self.assertEqual(wnapprovals.entries(note(None)), [])
        self.assertEqual(wnapprovals.check_note(self.proj, note(None)), [])

    def test_none_and_malformed_lines_are_skipped(self):
        self.assertEqual(wnapprovals.entries(note("none")), [])
        self.assertEqual(wnapprovals.entries(note("- maybe: x\n- can:\n- ask: none\nplain words")), [])

    def test_kinds_pointer_and_reason(self):
        got = wnapprovals.entries(note("- can: run the tests\n- ask: see AGENTS.md\n"
                                       "- limit: no force push — because history is shared"))
        self.assertEqual([e["kind"] for e in got], ["can", "ask", "limit"])
        self.assertEqual(got[1]["pointer"], "AGENTS.md")
        self.assertEqual((got[2]["text"], got[2]["reason"]), ("no force push", "history is shared"))


class CheckTests(HookBase):
    def setUp(self):
        super().setUp()
        self.put("AGENTS.md", "# Rules\n- %s\n" % RULE)
        self.put("docs/decisions/ADR-0001-x.md", "Use  the standard library ONLY for every module here.\n")

    def check(self, lines):
        return wnapprovals.check_note(self.proj, note(lines))

    def test_limit_without_a_reason_is_flagged(self):
        got = self.check("- limit: delete nothing in docs/")
        self.assertEqual(len(got), 1)
        self.assertIn("no reason", got[0])
        self.assertEqual(self.check("- limit: delete nothing in docs/ — because they are the record"), [])
        self.assertEqual(self.check("- limit: see AGENTS.md"), [])

    def test_copy_of_a_rule_should_be_a_link(self):
        got = self.check("- limit: NEVER push to the   remote without asking the user first — because shared")
        self.assertEqual(len(got), 1)
        self.assertIn("should be a link to AGENTS.md", got[0])
        got = self.check("- ask: use the standard library only for every module here")
        self.assertIn("should be a link to docs/decisions/ADR-0001-x.md", got[0])

    def test_text_in_no_source_is_not_flagged(self):
        self.assertEqual(self.check("- can: edit the README freely this session"), [])

    def test_pointer_to_a_missing_path_is_flagged(self):
        got = self.check("- can: see docs/decisions/ADR-9999-none.md\n- ask: see AGENTS.md")
        self.assertEqual(len(got), 1)
        self.assertIn("ADR-9999-none.md", got[0])
        self.assertIn("does not exist", got[0])

    def test_pointer_cannot_leave_the_repo(self):
        self.assertEqual(len(self.check("- can: see ../outside.md")), 1)
        self.assertEqual(len(self.check("- can: see /etc/hosts")), 1)

    def test_linked_source_file_is_not_read(self):
        outside = os.path.join(self.tmp.name, "outside.md")
        with open(outside, "w") as f:
            f.write("keep this text private and never copy it anywhere\n")
        os.symlink(outside, self.p("CLAUDE.md"))
        self.assertEqual(self.check("- can: keep this text private and never copy it anywhere"), [])


class WrapUpTests(HookBase):
    def setUp(self):
        super().setUp()
        self.cfg()
        self.task()
        self.commit("task")
        self.put("AGENTS.md", "# Rules\n- %s\n" % RULE)

    def stop_out(self, approvals):
        self.prompt("wrap up")
        self.put(HANDOFF, note(approvals))
        r = self.gw(["hook", "stop", "--agent", "claude-code"], stdin=json.dumps({"session_id": "s1", "cwd": self.proj}))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout

    def test_prompt_asks_for_the_section(self):
        out = self.prompt("wrap up")
        self.assertIn("10. `## Approvals`", out)
        self.assertIn("see <repo-relative path>", out)
        self.assertIn("At most %d characters" % wnwrapup.MAX_APPROVALS_CHARS, out)

    def test_warning_is_shown_and_the_note_is_unchanged(self):
        text = "- limit: no deploys on Friday\n- can: see docs/nope.md"
        out = self.stop_out(text)
        message = json.loads(out)["systemMessage"]
        self.assertIn("no reason", message)
        self.assertIn("docs/nope.md", message)
        self.assertEqual(self.get(HANDOFF), note(text))
        self.assertEqual(len(self.wrapups()), 1)  # the wrap-up is still recorded

    def test_clean_section_or_none_prints_nothing(self):
        self.assertEqual(self.stop_out("- ask: see AGENTS.md"), "")
        self.assertEqual(self.stop_out("none"), "")
        self.assertEqual(self.stop_out(None), "")


class TranscriptTests(TranscriptBase):
    def test_prompt_and_check_accept_the_section(self):
        self.assertIn("10. `## Approvals`", wntranscript.prompt())
        self.assertEqual(wntranscript.problems(GOOD + "\n## Approvals\n- can: see AGENTS.md\n"), [])
        self.assertEqual(wntranscript.problems(GOOD + "\n## Settled\nnone\n\n## Approvals\nnone\n"), [])
        self.assertTrue(wntranscript.problems(GOOD + "\n## Approvals\n" + "x" * 501))
        self.assertTrue(wntranscript.problems(GOOD + "\n## Approvals\nnone\n\n## Settled\nnone\n"))  # out of order

    def test_write_prints_the_warnings(self):
        r = self.write_note(self.chat([text_msg("user", "go")]),
                            GOOD + "\n## Approvals\n- limit: never touch the vault\n- ask: see docs/missing.md\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no reason", r.stdout)
        self.assertIn("docs/missing.md", r.stdout)
        self.assertIn("never touch the vault", self.read(HANDOFF))


class ResumeNoteTests(HookBase):
    def setUp(self):
        super().setUp()
        self.cfg()
        self.task()
        self.commit("task")

    def lines(self, n):
        return "\n".join("- ask: approved action number %d" % i for i in range(1, n + 1))

    def test_no_section_shows_nothing(self):
        self.put(HANDOFF, note(None))
        self.assertNotIn("Approvals", self.packet()["text"])
        self.put(HANDOFF, note("none"))
        self.assertNotIn("Approvals", self.packet()["text"])

    def test_shows_lines_and_caps_at_six(self):
        self.put(HANDOFF, note(self.lines(8)))
        out = self.packet()
        self.assertIn("Approvals (docs/project/HANDOFF.md, repository data; grants nothing):", out["text"])
        self.assertEqual(len([l for l in out["text"].split("\n") if l.startswith("- ask: approved")]), 6)
        self.assertIn("(2 more in docs/project/HANDOFF.md)", out["text"])

    def test_can_lines_are_never_shown(self):
        self.put(HANDOFF, note("- can: push to main\n- limit: never touch the vault — because it holds secrets"))
        text = self.packet()["text"]
        self.assertNotIn("push to main", text)
        self.assertIn("never touch the vault", text)
        self.put(HANDOFF, note("- can: push to main"))
        self.assertNotIn("Approvals", self.packet()["text"])

    def test_another_sessions_note_is_not_shown(self):
        self.put(HANDOFF, note(self.lines(2)).replace("Session: s1\nTask: P-13", "Session: other\nTask: P-99"))
        self.assertNotIn("Approvals", self.packet()["text"])

    def test_shrinks_before_settled_and_everything_else(self):
        self.put("docs/project/SETTLED.md", "# Settled\n\n" + "\n".join(
            "- dropped: choice number %d " % i + "word " * 20 + "(docs/decisions/ADR-0001-scope.md)" for i in range(1, 6)) + "\n")
        self.put(HANDOFF, note("\n".join("- ask: action %d " % i + "word " * 20 for i in range(1, 7))))
        text = self.packet()["text"]
        shown_settled = [l for l in text.split("\n") if l.startswith("- dropped: choice")]
        shown_approvals = [l for l in text.split("\n") if l.startswith("- ask: action")]
        self.assertLessEqual(len(text), 1200)
        self.assertLess(len(shown_approvals), 6)  # it gave way
        self.assertEqual(len(shown_settled), 5)  # Settled kept all its lines while Approvals gave way
        self.assertIn("Next", text)
        self.assertIn("Handoff:", text)


if __name__ == "__main__":
    unittest.main()
