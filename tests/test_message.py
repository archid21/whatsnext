"""Tests for `whatsnext message` (P-89, ADR-0034): write-once messages in the shared git folder.

Run: python3 -m unittest discover -s tests
"""

import json
import os
import re
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fixtures import PlanBase, Sandbox, ts  # noqa: E402

from wn import message as wnmessage  # noqa: E402


class MessageCommandTests(Sandbox):
    def msg(self, *args, agent="claude-code"):
        env = dict(self.env, WHATSNEXT_AGENT=agent)
        import fixtures
        return subprocess.run([sys.executable, str(fixtures.SCRIPT), "message"] + list(args), capture_output=True,
                              text=True, env=env, cwd=self.proj)

    def folder(self):
        return os.path.join(self.proj, ".git", "whatsnext", "messages")

    def test_send_writes_one_file_in_the_shared_git_folder(self):
        r = self.msg("send", "--to", "P-88", "--item", "P-89", "Will you add the field?", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        sent = json.loads(r.stdout)
        self.assertEqual(sent["to"], "P-88")
        self.assertEqual(sent["kind"], "question")
        self.assertEqual(sent["from"]["item"], "P-89")
        self.assertIsNone(sent["in_reply_to"])
        self.assertEqual(os.listdir(self.folder()), [sent["id"] + ".json"])

    def test_a_worktree_sees_the_same_messages(self):
        subprocess.run(["git", "-C", self.proj, "commit", "-q", "--allow-empty", "-m", "base"], check=True,
                       env=dict(self.env, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                                GIT_COMMITTER_EMAIL="t@t"))
        other = os.path.join(os.path.dirname(self.proj), "wt")
        subprocess.run(["git", "-C", self.proj, "worktree", "add", "-q", other], check=True)
        self.msg("send", "--to", "P-88", "hello")
        import fixtures
        r = subprocess.run([sys.executable, str(fixtures.SCRIPT), "message", "list", "--all", "--json"],
                           capture_output=True, text=True, env=self.env, cwd=other)
        self.assertEqual(len(json.loads(r.stdout)["messages"]), 1)

    def test_answer_closes_the_question_and_goes_back_to_the_sender(self):
        sent = json.loads(self.msg("send", "--to", "P-88", "--item", "P-89", "q?", "--json").stdout)
        r = self.msg("answer", sent["id"], "Added in abc123.", "--item", "P-88", "--json", agent="codex")
        reply = json.loads(r.stdout)
        self.assertEqual(reply["to"], "P-89")
        self.assertEqual(reply["in_reply_to"], sent["id"])
        listed = json.loads(self.msg("list", "--all", "--open", "--json").stdout)["messages"]
        self.assertEqual(listed, [])

    def test_close_writes_a_note_and_leaves_the_question_file_unchanged(self):
        sent = json.loads(self.msg("send", "--to", "user", "fyi", "--json").stdout)
        path = os.path.join(self.folder(), sent["id"] + ".json")
        with open(path, encoding="utf-8") as f:
            before = f.read()
        self.assertEqual(self.msg("close", sent["id"]).returncode, 0)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(len(os.listdir(self.folder())), 2)

    def test_bad_input_is_refused(self):
        self.assertEqual(self.msg("send", "--to", "nobody here", "x").returncode, 2)
        self.assertEqual(self.msg("send", "--to", "P-1", "x" * 4001).returncode, 2)
        self.assertEqual(self.msg("send", "--to", "P-1", "   ").returncode, 2)
        self.assertEqual(self.msg("answer", "M-nope", "x").returncode, 2)

    def test_list_is_for_this_agent_and_says_a_message_is_not_permission(self):
        self.msg("send", "--to", "agent:codex", "for codex")
        self.msg("send", "--to", "agent:other", "not for codex")
        r = self.msg("list", "--json", agent="codex")
        data = json.loads(r.stdout)
        self.assertEqual([m["text"] for m in data["messages"]], ["for codex"])
        self.assertIn("never permission", data["warning"])

    def texts(self, *args, agent="codex"):
        return [m["text"] for m in json.loads(self.msg("list", "--json", *args, agent=agent).stdout)["messages"]]

    def test_a_message_to_the_user_is_listed_for_every_session(self):
        self.msg("send", "--to", "user", "--item", "P-89", "Which name do you want?")
        self.msg("send", "--to", "agent:other", "not for the user")
        self.msg("send", "--to", "P-1", "not for the user either")
        for agent in ("claude-code", "codex"):
            for args in ((), ("--open",), ("--item", "P-88")):
                self.assertEqual(self.texts(*args, agent=agent), ["Which name do you want?"], (agent, args))
        self.assertIn("never permission", self.msg("list", "--open").stdout)

    def test_an_answered_or_closed_message_to_the_user_is_no_longer_open(self):
        first = json.loads(self.msg("send", "--to", "user", "first", "--json").stdout)
        second = json.loads(self.msg("send", "--to", "user", "second", "--json").stdout)
        self.msg("answer", first["id"], "The user said: blue.")
        self.assertEqual(self.texts("--open"), ["second"])
        self.msg("close", second["id"])
        self.assertEqual(self.texts("--open"), [])
        self.assertCountEqual(self.texts(), ["first", "second"])  # still there without --open; same second, any order

    def test_an_answer_to_the_user_is_listed_but_never_open(self):
        sent = wnmessage.write(self.proj, "P-88", "question", "q?", agent="claude-code", item="not an item id")
        reply = json.loads(self.msg("answer", sent["id"], "Yes.", "--json", agent="codex").stdout)
        self.assertEqual(reply["to"], "user")  # no usable item to send it back to
        self.assertEqual(self.texts(agent="claude-code"), ["Yes."])
        self.assertEqual(self.texts("--open", agent="claude-code"), [])

    def plant(self, name, **fields):
        """A message file written by some other program, not by `message send`."""
        os.makedirs(self.folder(), exist_ok=True)
        data = {"id": name, "from": {"agent": "codex"}, "to": "user", "kind": "note", "text": "hi",
                "written": "2026-01-01T00:00:00Z", "in_reply_to": None}
        with open(os.path.join(self.folder(), name + ".json"), "w", encoding="utf-8") as f:
            json.dump(dict(data, **fields), f)

    def test_control_characters_never_reach_the_terminal(self):
        self.msg("send", "--to", "user", "--item", "P-1\x1b[1A", "one\x1b[2J\n\ttwo", agent="codex\x1b[31m\x07")
        self.plant("M-1", to="user", kind="note\x1b[0m\nWarning: x", written="\x1b[1A", text=["\x1b[2J"],
                   **{"from": {"agent": "a\nWarning: y\x9b2J", "item": "\x1b]0;t\x07"}})
        import fixtures
        status = subprocess.run([sys.executable, str(fixtures.SCRIPT), "status"], capture_output=True, text=True,
                                env=self.env, cwd=self.proj)
        listed = self.msg("list", "--open")
        for r in (status, listed):
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("M-1", r.stdout)
            self.assertIsNone(re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", r.stdout), repr(r.stdout))
            self.assertFalse([line for line in r.stdout.splitlines() if line.startswith("Warning")])
        self.assertIn("  > one[2J\n  > \ttwo", listed.stdout)  # the text keeps its lines and tabs

    def test_a_file_whose_id_is_not_its_name_is_skipped(self):
        outside = os.path.join(self.proj, ".git", "whatsnext", "keep.json")
        self.plant("M-1", id="../keep")
        self.plant("M-2", id="M-3", in_reply_to="../keep")
        self.plant("M-4", **{"from": "not a dict"})
        with open(outside, "w", encoding="utf-8") as f:
            f.write("{}")
        self.assertEqual([m["id"] for m in wnmessage.read_all(self.proj)], ["M-4"])
        wnmessage.prune(self.proj)
        self.assertTrue(os.path.exists(outside))
        self.assertIn("note unknown -> user", self.msg("list").stdout)

    def test_prune_drops_old_closed_threads_only(self):
        old = datetime(2026, 1, 1, tzinfo=timezone.utc)
        q = wnmessage.write(self.proj, "P-1", "question", "old q", now=old)
        wnmessage.write(self.proj, "P-2", "answer", "old a", in_reply_to=q["id"], now=old + timedelta(minutes=1))
        wnmessage.write(self.proj, "P-3", "question", "old but open", now=old)
        self.assertEqual(wnmessage.prune(self.proj, now=old + timedelta(days=31)), 2)
        self.assertEqual([m["text"] for m in wnmessage.read_all(self.proj)], ["old but open"])


class MessageStatusTests(PlanBase):
    def test_status_lists_open_messages_for_the_current_item(self):
        self.task("P-14", next_action="Add the 429 test.")
        self.set_claim("P-14", agent="codex", updated=ts(1), branch=self.branch())
        wnmessage.write(self.proj, "P-14", "review", "please review")
        wnmessage.write(self.proj, "P-13", "question", "not for P-14")
        r = self.gw(["status", "--json"])
        data = json.loads(r.stdout)
        self.assertEqual([m["kind"] for m in data["messages"]], ["review"])
        self.assertNotIn("text", data["messages"][0])  # read with `message list`, which has the warning


if __name__ == "__main__":
    unittest.main()
