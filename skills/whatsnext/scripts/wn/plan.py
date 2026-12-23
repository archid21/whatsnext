"""The plan checklist, Start, and items in progress (ADR-0002).

`PLAN.md` (paths.plan) is the single source. Scripts do the structure and the
git work; the agent asks the user. A command that needs an answer prints the
question and exits 4 (see `ask`); the agent asks, then runs the same command
again with the answer flag. Exit codes: 0 done, 1 error, 3 module off,
4 needs an answer.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

from . import backend as gwbackend
from . import capture as gwcapture
from . import claims as gwclaims
from . import concurrent as gwconcurrent
from . import config as gwconfig
from . import journal as gwjournal
from . import redact as gwredact
from . import status as gwstatus
from . import tracker as gwtracker
from . import wrapup as gwwrapup
from .ask import NEEDS_ANSWER, ask, option
from .util import now_utc, write_atomic

SECTIONS = ("Now", "Next", "Later")
OTHER = "Other"
ID_PATTERN = r"[A-Z][A-Z0-9]*-\d+"
ITEM_RE = re.compile(r"^(\s*[-*]\s+)\[([ xX])\](\s+)(%s)\b(.*)$" % ID_PATTERN)
HEADING_RE = re.compile(r"^(#{1,2})\s+(.*?)\s*#*\s*$")
FIELD_SPLIT_RE = re.compile(r"\s+·\s+|\s+-\s+(?=done means:)", re.I)
FIELD_RE = re.compile(r"^(done means|evidence)\s*:\s*(.*)$", re.I)
UNVERIFIED = "checked by a person, not verified"
UNVERIFIED_MARK = "*"  # `plan list` shows "done*" and one footnote instead of UNVERIFIED on each row
VERIFIED_PREFIX = "verified:"  # evidence that `plan done --verify` wrote after a passing command (ADR-0003)
VERIFY_TIMEOUT_RE = re.compile(r"^([1-9][0-9]*)([smh])$")
STATE_RE = re.compile(r"\) at ([0-9a-f]{7,40}) t:([0-9a-f]{8})\s*$")  # the code state `plan done --verify` appends (P-8)
VERIFY_TIMEOUT_DEFAULT = 30 * 60  # seconds, when plan.verifyTimeout cannot be read
VERIFY_TAIL_LINES = 20  # output lines kept in the journal after a failed verify
VERIFY_LINE_MAX = 200
VERIFY_CMD_MAX = 120  # characters of the command shown in PLAN.md and messages
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
FIRST_STEP = "Restate the goal and done means, list 3 to 5 steps, and wait for the user's OK."
NEXT_STEP = FIRST_STEP[:-1] + " before changing files."
# P-64: steps approved in a question (not plan mode) reach the progress file only this way, and the resume note
# after a compact can then say how many of them the summary kept
SAVE_STEPS = ("On the OK, save the steps: `progress capture %s --status shown` with them on stdin, "
              "then `progress capture %s --status approved`.")


def next_step(item_id):
    return NEXT_STEP + " " + SAVE_STEPS % (item_id, item_id)
BRANCH_CHOICES = ("branch", "stay", "worktree")
MAX_SLUG = 40


# ---- parsing ---------------------------------------------------------------


class Item(object):
    """One checklist line."""

    def __init__(self, item_id, title, checked, done_means, evidence, section, index):
        self.id = item_id
        self.title = title
        self.checked = checked
        self.done_means = done_means
        self.evidence = evidence
        self.section = section
        self.index = index  # line number (0-based) in the file
        self.blocked_by = []  # ids named by a `blocked by: P-3, P-5` field (P-13)
        self.suggest = ""  # the `suggest: <model>/<effort>` hint as written (ADR-0012)
        self.review = False  # a `review: required` field: a person reviews it after its check passes (ADR-0022)


def strip_comments(line, in_comment):
    """(`line` without HTML comments, still inside a comment at the line end)."""
    out = []
    i = 0
    while i < len(line):
        if in_comment:
            j = line.find("-->", i)
            if j < 0:
                return "".join(out), True
            i, in_comment = j + 3, False
        else:
            j = line.find("<!--", i)
            if j < 0:
                out.append(line[i:])
                break
            out.append(line[i:j])
            i, in_comment = j + 4, True
    return "".join(out), in_comment


def parse_rest(rest):
    """(title, done means, evidence) from the text after the item id."""
    rest = rest.strip()
    if rest.startswith(":"):
        rest = rest[1:].strip()
    title, done_means, evidence = None, "", ""
    for part in FIELD_SPLIT_RE.split(rest):
        part = part.strip()
        m = FIELD_RE.match(part)
        if m:
            if m.group(1).lower() == "evidence":
                evidence = evidence or m.group(2).strip()
            else:
                done_means = done_means or m.group(2).strip()
        elif title is None:
            title = part
    return title or "", done_means, evidence


BLOCKED_RE = re.compile(r"^blocked by\s*:\s*(.*)$", re.I)
SUGGEST_RE = re.compile(r"^suggest\s*:\s*(.*)$", re.I)
REVIEW_RE = re.compile(r"^review\s*:\s*required\b", re.I)
REJECTED_PREFIX = "rejected:"  # evidence `plan review --reject` writes in front of the old run (ADR-0022)
AWAITING = "awaiting review"
SUGGEST_MAX = 60
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def parse_suggest(rest):
    """The `suggest:` hint of the text after the item id, as written (white space and control characters tidied,
    clipped to SUGGEST_MAX), or "". whatsnext never checks it against a list of models (ADR-0012)."""
    for part in FIELD_SPLIT_RE.split(rest.strip()):
        m = SUGGEST_RE.match(part.strip())
        if m:
            return CONTROL_RE.sub("", " ".join(m.group(1).split()))[:SUGGEST_MAX]
    return ""


def parse_review(rest):
    """True when the text after the item id has a `review: required` field (ADR-0022)."""
    return any(REVIEW_RE.match(part.strip()) for part in FIELD_SPLIT_RE.split(rest.strip()))


def parse_blocked_by(rest):
    """The item ids on a `blocked by:` field of the text after the item id, in order, without repeats."""
    found = []
    for part in FIELD_SPLIT_RE.split(rest.strip()):
        m = BLOCKED_RE.match(part.strip())
        if m:
            for item_id in re.findall(ID_PATTERN, m.group(1)):
                if item_id not in found:
                    found.append(item_id)
    return found


def parse_text(text):
    """(lines, items). Lines keep their line ends; items are in file order."""
    lines = text.split("\n")
    items = []
    section = OTHER
    in_comment = False
    for i, raw in enumerate(lines):
        visible, in_comment = strip_comments(raw.rstrip("\r"), in_comment)
        h = HEADING_RE.match(visible)
        if h:
            name = h.group(2).strip()
            section = next((s for s in SECTIONS if s.lower() == name.lower()), OTHER) if h.group(1) == "##" else OTHER
            continue
        m = ITEM_RE.match(visible)
        if m:
            title, done_means, evidence = parse_rest(m.group(5))
            item = Item(m.group(4), title, m.group(2) in "xX", done_means, evidence, section, i)
            item.blocked_by = parse_blocked_by(m.group(5))
            item.suggest = parse_suggest(m.group(5))
            item.review = parse_review(m.group(5))
            items.append(item)
    return lines, items


def read_plan(path):
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def rewrite_item(path, item_id, transform):
    """Re-read the file, change only the first line of item `item_id`, write it back.

    `transform` gets the line without its line end and returns the new line.
    Returns False when the item is not in the file.
    """
    lines, items = parse_text(read_plan(path))
    item = next((it for it in items if it.id == item_id), None)
    if item is None:
        return False
    raw = lines[item.index]
    tail = "\r" if raw.endswith("\r") else ""
    lines[item.index] = transform(raw[:len(raw) - len(tail)]) + tail
    write_atomic(path, "\n".join(lines))
    return True


FIELD_WORD_RE = re.compile(r"\b(done means|evidence|blocked by|suggest|review|reviewed|tracker)(\s*):", re.I)


def clean(text):
    """One line of plain text for a title or field: no `·` separator, and no `<field>:` a parser could read as a
    field (P-79: an imported title must never add a done means that `plan done --verify` would run)."""
    text = " ".join((text or "").replace("·", "-").replace("<!--", "<! --").replace("-->", "- ->").split())
    return FIELD_WORD_RE.sub(lambda m: m.group(1) + m.group(2) + " -", text)


def is_verified(evidence):
    """True when a command proved the item (`plan done --verify`). Any other evidence is a person's word."""
    return (evidence or "").lower().startswith(VERIFIED_PREFIX)


def with_field(line, field):
    """`line` with ` · <field>` added before an evidence field, else at the end."""
    m = re.search(r"\s+·\s+evidence\s*:", line, re.I)
    if m:
        return line[:m.start()] + " · " + field + line[m.start():]
    return line.rstrip() + " · " + field


# ---- context and views -----------------------------------------------------


class Ctx(object):
    def __init__(self, root, effective):
        self.root = root
        self.effective = effective
        self.plan_rel = effective.get("paths.plan")
        self.plan_path = os.path.join(root, self.plan_rel)
        self.folder = gwstatus.status_folder(root, effective)
        self.stale_after = effective.get("plan.staleAfter")
        self.now = now_utc()
        self._bookkeeping = None
        self._commits_since = {}  # verified commit -> code commits after it, or None

    @classmethod
    def load(cls, cwd=None):
        root = gwconfig.find_root(cwd)
        return cls(root, gwconfig.load(root))

    def bookkeeping(self):
        """Paths whatsnext itself writes (the plan, the progress folder, `.whatsnext/`, the handoff note and its
        `handoffs/` archive), as git prints them. A wrap-up between `plan test` and `plan done` keeps the run reusable.
        Worked out once per Ctx: every done item needs it."""
        if self._bookkeeping is not None:
            return self._bookkeeping
        code, out = gwstatus.git(self.root, "rev-parse", "--show-prefix")
        prefix = out.strip() if code == 0 else ""
        handoff = gwwrapup.handoff_path(self.root, self.effective)
        self._bookkeeping = (gwjournal.rel_path(self.root, prefix, self.plan_path),
                             gwjournal.rel_path(self.root, prefix, handoff),
                             gwjournal.rel_path(self.root, prefix, os.path.join(os.path.dirname(handoff), gwwrapup.ARCHIVE_DIR)) + "/",
                             gwjournal.rel_path(self.root, prefix, self.folder) + "/",
                             gwjournal.rel_path(self.root, prefix, os.path.join(self.root, gwjournal.SESSIONS_DIR)) + "/")
        return self._bookkeeping

    def code_state(self):
        """(short commit, 8-character hash of the code) now, or None outside git. The hash covers the content of
        every tracked and untracked file except the bookkeeping ones, so a verify followed by a commit of
        the same content keeps the same hash."""
        if getattr(self, "_state", False) is not False:
            return self._state
        self._state = None
        commit = gwstatus.current_commit(self.root)
        if commit is not None:
            skip = self.bookkeeping()
            code, out = gwstatus.git(self.root, "-c", "core.quotepath=off", "ls-files", "-s", "-z")
            files = {}
            for entry in out.split("\0") if code == 0 else []:
                meta, _tab, name = entry.partition("\t")
                if name and not gwjournal.is_bookkeeping(name, skip):
                    files[name] = meta.split()[1]
            code, out = gwstatus.git(self.root, "-c", "core.quotepath=off", "ls-files", "-m", "-o",
                                     "--exclude-standard", "-z")
            for name in out.split("\0") if code == 0 else []:
                if not name or gwjournal.is_bookkeeping(name, skip):
                    continue
                try:
                    with open(os.path.join(self.root, name), "rb") as f:
                        data = f.read()
                    # git's own blob hash, so the file hashes the same before and after it is committed (ADR-0023)
                    files[name] = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
                except OSError:
                    files.pop(name, None)  # deleted
            digest = hashlib.sha1("".join("%s\0%s\n" % (n, files[n]) for n in sorted(files)).encode("utf-8", "replace"))
            self._state = (commit, digest.hexdigest()[:8])
            self._fingerprint = digest.hexdigest()
        return self._state

    def fingerprint(self):
        """The full hash behind `code_state` (ADR-0023), or None outside git."""
        self.code_state()
        return getattr(self, "_fingerprint", None)

    def fresh_fingerprint(self):
        """The fingerprint computed again, not cached: the code may have changed during a run."""
        self._state = False
        self._fingerprint = None
        return self.fingerprint()

    def commits_since(self, commit):
        """How many commits after `commit` changed the code, or None. One git call per commit, kept for this Ctx."""
        if commit not in self._commits_since:
            code, out = gwstatus.git(self.root, "rev-list", "--count", "--end-of-options", commit + "..HEAD", "--", ".",
                                     *[":(exclude)" + s.rstrip("/") for s in self.bookkeeping()])
            self._commits_since[commit] = int(out.strip()) if code == 0 and out.strip().isdigit() else None
        return self._commits_since[commit]

    def verify_drift(self, evidence, count_commits=True):
        """A short phrase when the code has changed since `plan done --verify` proved an item, else None.
        Evidence with no recorded state (an older item, or one verified outside git) is never flagged.
        `count_commits=False` leaves out the number, so no git call is made per item."""
        m = STATE_RE.search(evidence or "")
        now = self.code_state() if m and is_verified(evidence) else None
        if not m or now is None or now[1] == m.group(2):
            return None
        n = self.commits_since(m.group(1)) if count_commits else None
        since = " (%d commit%s)" % (n, "" if n == 1 else "s") if n else ""
        return "verified at %s, and the code has changed since%s" % (m.group(1), since)

    def has_plan(self):
        return os.path.isfile(self.plan_path)

    def items(self):
        return parse_text(read_plan(self.plan_path))[1] if self.has_plan() else []

    def tasks(self):
        return {t.id: t for t in gwstatus.load_tasks(self.root, self.folder)}

    def views(self, items=None, count_commits=True):
        """One view per item. `count_commits=False` skips the counts in `verified_stale` (see verify_drift)."""
        items = self.items() if items is None else items
        tasks, claim_map = self.tasks(), gwclaims.read_all(self.root, siblings=True)
        open_ids = {it.id for it in self.items() if not it.checked}
        out = [self.view(it, tasks.get(it.id), claim_map.get(it.id), count_commits) for it in items]
        for view, it in zip(out, items):  # P-13: the ids this item waits for that are still open
            view["suggest"] = it.suggest
            view["review"] = it.review
            view["blocked_by"] = list(it.blocked_by)
            view["blocked_on"] = [i for i in it.blocked_by if i in open_ids and i != it.id]
        return out

    def view(self, item, task, claim, count_commits=True):
        stale, idle = False, None
        if item.checked:
            status = "done"
        elif task is not None and task.state == "blocked":
            status = "blocked"
        elif item.review and not claim and is_verified(item.evidence):
            status = AWAITING  # ADR-0022: the check passed; a person has not reviewed it yet
        elif claim:
            status = "in progress"
            updated = task.field("updated") if task is not None else None
            stale = gwclaims.is_stale(claim, updated, self.stale_after, self.now)
            idle = gwclaims.idle_since(claim, updated)
        else:
            status = "open"
        info = None
        if claim:
            since = gwclaims.to_dt(claim.get("since"))
            info = {"agent": claim.get("agent"), "branch": claim.get("branch"), "session": claim.get("session"),
                    "worktree": claim.get("worktree"), "since": claim.get("since"),
                    "sibling_worktree": claim.get("sibling_worktree"),
                    "since_short": gwclaims.short_time(since, self.now) if since else "unknown",
                    "idle_since": gwclaims.stamp(idle) if idle else None,
                    "idle_short": gwclaims.short_time(idle, self.now) if idle else "unknown", "stale": stale}
        return {"id": item.id, "title": item.title, "section": item.section, "status": status,
                "done_means": item.done_means, "evidence": item.evidence,
                "verified": is_verified(item.evidence) if item.checked else None,
                "verified_stale": self.verify_drift(item.evidence, count_commits) if item.checked else None,
                "stale": stale, "claim": info}

    def emit(self, event, payload):
        try:
            gwbackend.get_backend(self.effective).emit(event, payload)
        except (gwbackend.BackendError, ValueError, OSError) as e:
            print("warning: backend event %s not delivered: %s" % (event, e), file=sys.stderr)


def fail(message):
    print(message, file=sys.stderr)
    return 1


def no_plan(ctx):
    return "No plan file at %s." % ctx.plan_rel


def agent_name(args):
    return " ".join((getattr(args, "agent", None) or os.environ.get("WHATSNEXT_AGENT") or os.environ.get("GROUNDWORK_AGENT") or "").split()) or "unknown"


def describe_claim(info):
    text = "in progress (%s" % info["agent"]
    if info["branch"]:
        text += " · %s" % info["branch"]
    text += " · since %s" % info["since_short"]
    if info.get("sibling_worktree"):  # a claim another worktree keeps: shown as such, never taken as ours (P-10)
        text += " · in worktree %s" % info["sibling_worktree"]
    if info["stale"]:
        text += " · stale, idle since %s" % info["idle_short"]
    return text + ")"


def status_text(view):
    if view["status"] == "done":
        return "done" if view["verified"] else "done" + UNVERIFIED_MARK
    if view["status"] == "in progress" and view["claim"]:
        return describe_claim(view["claim"])
    return view["status"]


# ---- list, next, check -----------------------------------------------------


def cmd_list(ctx, args):
    if not ctx.has_plan():
        if args.json:
            print(json.dumps({"items": [], "message": no_plan(ctx)}, indent=2))
        else:
            print(no_plan(ctx))
        return 0
    views = ctx.views(count_commits=args.json)  # only the JSON shows `verified_stale`
    if args.json:
        print(json.dumps({"items": views}, indent=2))
        return 0
    if not views:
        print("No items in %s." % ctx.plan_rel)
        return 0
    width = max(len(v["id"]) for v in views)
    for section in SECTIONS + (OTHER,):
        rows = [v for v in views if v["section"] == section]
        if not rows:
            continue
        print(section)
        for v in rows:
            print("  %s  %s  %s" % (v["id"].ljust(width), v["title"], "[%s]" % status_text(v)))
    if any(v["status"] == "done" and not v["verified"] for v in views):
        print("%s %s" % (UNVERIFIED_MARK, UNVERIFIED))
    return 0


def candidates(views, limit):
    """Open unclaimed items in Now, then stale ones in Now, else open items in Next. An item that waits for an open
    item (`blocked by:`) is left out (P-13)."""
    views = [v for v in views if not v.get("blocked_on")]
    out = [dict(v, source="Now") for v in views if v["section"] == "Now" and v["status"] == "open"]
    out += [dict(v, source="Now") for v in views if v["section"] == "Now" and v["status"] == "in progress" and v["stale"]]
    if not out:
        out = [dict(v, source="Next") for v in views if v["section"] == "Next" and v["status"] == "open"]
    return out[:max(limit, 0)]


def blocked_cycles(items):
    """P-51: cycles among open items' `blocked by:` fields, each as a list of ids starting at its smallest id,
    for example ["P-1", "P-3"] when P-1 waits for P-3 and P-3 waits for P-1. A done item blocks nothing."""
    open_ids = {it.id for it in items if not it.checked}
    graph = {it.id: [b for b in it.blocked_by if b in open_ids and b != it.id] for it in items if not it.checked}
    found, seen = [], set()
    for start in sorted(graph, key=id_key):
        stack = [(start, [start])]
        while stack:
            node, path = stack.pop()
            for nxt in graph.get(node, []):
                if nxt == start:
                    cycle = tuple(sorted(path, key=id_key))
                    if cycle not in seen and min(path, key=id_key) == start:
                        seen.add(cycle)
                        found.append(path)
                elif nxt not in path and id_key(nxt) > id_key(start):
                    stack.append((nxt, path + [nxt]))
    return found


def id_key(item_id):
    m = re.match(r"^([A-Za-z]+)-(\d+)$", item_id)
    return (m.group(1), int(m.group(2))) if m else (item_id, 0)


def cycle_text(cycle):
    return " -> ".join(cycle + [cycle[0]])


def and_list(ids):
    return ids[0] if len(ids) == 1 else ", ".join(ids[:-1]) + (", and " if len(ids) > 2 else " and ") + ids[-1]


def waiting_text(views, items):
    """P-51: why nothing is ready: each waiting item and what it waits for, then any cycle and how to break it."""
    waiting = [v for v in views if v.get("blocked_on") and v["status"] == "open" and v["section"] in ("Now", "Next")]
    if not waiting:
        return "Nothing open in Now or Next."
    parts = ["%s waits for %s" % (v["id"], ", ".join(v["blocked_on"])) for v in waiting]
    text = "Nothing ready in Now or Next: %s (`blocked by:`)." % "; ".join(parts)
    cycles = blocked_cycles(items)
    if cycles:
        text += " %s block each other (%s): remove one `blocked by:` to continue." % (
            "; ".join(and_list(c) for c in cycles), "; ".join(cycle_text(c) for c in cycles))
    return text


def handoff_task_status(task, views, recommended):
    """P-51: one phrase on how the handoff's task relates to what `plan next` shows, or None for `Task: none`."""
    if not task:
        return None
    if task == recommended:
        return "recommended"
    view = next((v for v in views if v["id"] == task), None)
    if view is None:
        return "not in the plan"
    if view["status"] == "done":
        return "done"
    if view.get("blocked_on"):
        return "blocked by " + ", ".join(view["blocked_on"])
    if view["section"] not in ("Now", "Next"):
        return "in " + view["section"]
    if view["status"] == "in progress":
        return "in progress (%s)" % describe_claim(view["claim"])
    return "open, not recommended"


def handoff_block(ctx, views=None, recommended=None):
    """P-32: the handoff note's Next action and open questions, for `plan next`, or None when there is no note or
    it has neither. It is shown whoever wrote it: after `/clear` the session id is new and never matches.
    P-51: `task` names the note's task and `task_status` says how it relates to the recommended item."""
    path = gwwrapup.handoff_path(ctx.root, ctx.effective)
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            body = f.read()
    except OSError:
        return None
    questions = gwwrapup.section_text(body, ("Open questions and blockers", "Open questions"))
    if questions.lower().rstrip(".") == "none":
        questions = ""
    next_action = gwwrapup.section_text(body, ("Next action",))
    if not (questions or next_action):
        return None
    when = gwclaims.to_dt(gwwrapup.read_header(path)["written"])
    mentioned = set(re.findall(r"\b" + ID_PATTERN + r"\b", next_action))
    header_task = gwwrapup.read_header(path).get("task")
    if header_task:
        mentioned.add(header_task)
    completed = [it.id for it in ctx.items() if it.checked and it.id in mentioned] if ctx.has_plan() else []
    task = header_task if header_task and header_task.lower() != "none" else None
    status = handoff_task_status(task, views, recommended) if views is not None else None
    return {"path": gwconfig.display_path(path, ctx.root),
            "written": when.strftime("%Y-%m-%dT%H:%MZ") if when else None,
            "written_pacific": gwwrapup.pacific_now(when)[0] if when else None,
            "task": task, "task_status": status,
            "next_action": next_action, "open_questions": questions,
            "warnings": ["Handoff references completed work: %s. Use current plan/progress before resuming." %
                         ", ".join(completed)] if completed else []}


def print_handoff(block):
    if not block:
        return
    when = " (%s)" % block["written_pacific"] if block["written_pacific"] else ""
    about = ""
    if block.get("task"):
        about = ", for %s" % block["task"]
        if block.get("task_status"):
            about += " (%s)" % block["task_status"]
    elif block.get("task_status") is None and "task" in block:
        about = ", for no plan item"
    print("Handoff: %s, written %s%s%s" % (block["path"], block["written"] or "at an unknown time", when, about))
    for warning in block.get("warnings", []):
        print("  Warning: " + warning)
    if block["next_action"]:
        print("  Next action: %s" % block["next_action"])
    if block["open_questions"]:
        print("  Open questions and blockers: %s" % block["open_questions"])


def current_work(ctx, views):
    """Current checkout work comes before the ready queue, even when another agent must hand it over."""
    branch = gwstatus.current_branch(ctx.root)
    tasks = [t for t in gwstatus.load_tasks(ctx.root, ctx.folder)
             if t.state in ("active", "blocked") and t.field("branch") == branch and branch]
    by_id = {v["id"]: v for v in views}
    mine = gwclaims.worktree_root(ctx.root)
    for task in sorted(tasks, key=lambda t: (t.field("updated"), t.id), reverse=True):
        view = by_id.get(task.id)
        if not view or view["status"] == "done":
            continue
        claim = view.get("claim") or {}
        if claim.get("worktree") and os.path.realpath(claim["worktree"]) != mine:
            continue
        number, step, total = gwcapture.read_steps(task)
        return dict(view, source="Current", action="resolve-blocker" if task.state == "blocked" else "resume",
                    next_action=task.section("Next action").strip(), step=step, step_number=number,
                    total_steps=total, blockers=task.section("Open questions").strip(), progress_file=task.rel)
    return None


def cmd_next(ctx, args):
    if not ctx.has_plan():
        if args.json:
            print(json.dumps({"candidates": [], "recommended": None, "message": no_plan(ctx),
                              "handoff": handoff_block(ctx)}, indent=2))
        else:
            print(no_plan(ctx))
            print_handoff(handoff_block(ctx))
        return 0
    views = ctx.views(count_commits=False)  # done items are not shown
    active = current_work(ctx, views)
    found = candidates([v for v in views if not active or v["id"] != active["id"]], args.limit)
    if active:
        found = ([active] + found)[:max(args.limit, 0)]
    empty = waiting_text(views, ctx.items())
    recommended = found[0]["id"] if found else None
    handoff = handoff_block(ctx, views, recommended)
    if args.json:
        print(json.dumps({"candidates": found, "current": active, "recommended": recommended,
                          "message": "" if found else empty, "handoff": handoff}, indent=2))
        return 0
    if not found:
        print(empty)
        print_handoff(handoff)
        return 0
    print("Next up:")
    for n, v in enumerate(found, 1):
        notes = []
        if v["stale"]:
            notes.append("stale: %s" % describe_claim(v["claim"]))
        if v["source"] == "Next":
            notes.append("from Next")
        if v["source"] == "Current":
            notes.append(v["action"])
        if n == 1:
            notes.append("recommended")
        line = "%d. %s %s" % (n, v["id"], v["title"])
        if v["done_means"]:
            line += " · done means: " + v["done_means"]
        print(line + ("  [%s]" % "; ".join(notes) if notes else ""))
        if v["source"] == "Current":
            print("   Next: " + (v.get("step") or v.get("next_action") or "Review the progress file."))
            if v.get("blockers"):
                print("   Blockers: " + v["blockers"])
    print_handoff(handoff)
    return 0


def check(ctx, count_commits=True):
    """(errors, warnings) for the plan file. `count_commits=False` leaves the counts out of the drift warnings."""
    items = ctx.items()
    errors, warnings = [], []
    seen = {}
    for it in items:
        seen[it.id] = seen.get(it.id, 0) + 1
    for item_id, count in sorted(seen.items()):
        if count > 1:
            errors.append("%s appears %d times." % (item_id, count))
    for it in items:
        if it.checked and not it.evidence:
            warnings.append("%s is checked without evidence (%s)." % (it.id, UNVERIFIED))
        drift = ctx.verify_drift(it.evidence, count_commits) if it.checked else None
        if drift:
            warnings.append("%s was %s. Run its verify again." % (it.id, drift))
        if not it.checked and not it.done_means:
            warnings.append("%s has no \"done means\"." % it.id)
        elif not it.checked and not re.search(r"`[^`\n]+`", it.done_means):  # P-31
            warnings.append("%s: done means has no command in backticks, so `plan done %s --verify` has nothing to run." % (it.id, it.id))
    known = {it.id for it in items}
    for it in items:
        for other in it.blocked_by:
            if other == it.id:
                warnings.append("%s is blocked by itself." % it.id)
            elif other not in known:
                warnings.append("%s is blocked by %s, which is not in the plan." % (it.id, other))
    for cycle in blocked_cycles(items):  # P-51
        warnings.append("%s block each other (%s), so none of them can start. Remove one `blocked by:`." % (
            and_list(cycle), cycle_text(cycle)))
    warnings.extend(drift_warnings(ctx, items))
    warnings.extend("%s is done, not merged: branch %s is not in %s." % (item_id, branch, main)
                    for item_id, branch, main in unmerged_done(ctx, items))
    return errors, warnings


def unmerged_done(ctx, items):
    """P-60: (id, branch, main) for each done item whose progress file names a local branch that is not merged into
    the main branch (`git branch --merged`). A branch whose every commit is already in main by content (`git cherry`
    shows no `+`, as after a cherry-pick) counts as merged. Items without a progress file or branch, on main itself,
    or on a deleted branch are skipped. Git runs once per branch, not once per item."""
    if not gwstatus.in_git(ctx.root):
        return []
    tasks = ctx.tasks()
    wanted = []
    for it in items:
        task = tasks.get(it.id)
        branch = (task.field("branch") if task is not None else "") or ""
        if it.checked and branch and branch.lower() not in (gwstatus.NONE, "unknown", "(detached)"):
            wanted.append((it.id, branch))
    if not wanted:
        return []
    main = default_branch(ctx.root)
    if main == "HEAD":
        return []
    code, out, _err = run_git(ctx.root, "branch", "--merged", main, "--format=%(refname:short)")
    if code != 0:
        return []
    merged = set(out.split())
    verdict = {}
    found = []
    for item_id, branch in wanted:
        if branch not in verdict:
            local = main.split("/", 1)[1] if main.startswith("origin/") else main
            if branch in (main, local) or branch in merged or not branch_exists(ctx.root, branch):
                verdict[branch] = True
            else:
                code, out, _err = run_git(ctx.root, "cherry", main, branch)
                verdict[branch] = code == 0 and not any(l.startswith("+") for l in out.splitlines())
        if not verdict[branch]:
            found.append((item_id, branch, main))
    return found


def drift_warnings(ctx, items):
    """P-27: what the claims and progress files say against what PLAN.md says now."""
    by_id = {it.id: it for it in items}
    tasks = ctx.tasks()
    out = []
    for item_id, claim in sorted(gwclaims.read_all(ctx.root).items()):
        item = by_id.get(item_id)
        if item is None:
            out.append("claim for %s, not in plan (%s). Run `plan put-back %s` or restore the item." % (item_id, ctx.plan_rel, item_id))
        elif item.checked and getattr(tasks.get(item_id), "state", None) == "done":
            out.append("%s is done but still claimed. Run `plan put-back %s` to remove the claim; the item stays done."
                       % (item_id, item_id))
        elif item.checked:
            out.append("%s ticked by hand but still claimed. Run `plan done %s --verify \"<cmd>\"` or `plan put-back %s`."
                       % (item_id, item_id, item_id))
    for task_id, task in sorted(tasks.items()):
        item = by_id.get(task_id)
        if task.state == "done":
            continue
        if item is None:
            out.append("progress file for %s, not in plan (%s)." % (task_id, ctx.plan_rel))
        elif clean(task.title) != clean(item.title):
            out.append("%s title changed since start: plan says \"%s\", progress file says \"%s\"."
                       % (task_id, clean(item.title), clean(task.title)))
    return out


def cmd_check(ctx, args):
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    errors, warnings = check(ctx)
    if args.json:
        print(json.dumps({"errors": errors, "warnings": warnings}, indent=2))
    else:
        for line in errors:
            print("error: " + line)
        for line in warnings:
            print("warning: " + line)
        if not errors and not warnings:
            print("%s is fine." % ctx.plan_rel)
    return 1 if errors else 0


# ---- done, keep, release ---------------------------------------------------


def evidence_text(evidence, unverified, stamp=None):
    stamp = stamp or gwstatus.stamp_time()
    return "%s (%s)" % (clean(evidence) if evidence else UNVERIFIED, stamp)


def ask_evidence(as_json, item_id, title):
    return ask(as_json, "evidence", "What is the evidence that %s (%s) is done? One line, or mark it unverified." % (item_id, title),
               options=[option("--unverified", "Mark it unverified", "Mark it \"%s\"." % UNVERIFIED)],
               recommended=None, context={"id": item_id, "title": title},
               answer='--evidence "<text>" or --unverified', free_text=True)


def mark_done(ctx, item_id, evidence, unverified, strict=True, stamp=None, suffix=""):
    """Check the item off with evidence, set its progress file to done, release its claim.

    Returns (ok, message). With strict False an item that is already checked is not an error.
    `stamp` is the time written after the evidence (default: now). `suffix` is written after the stamp
    (the code state of a verified item).
    """
    if not ctx.has_plan():
        return False, no_plan(ctx)
    item = next((it for it in ctx.items() if it.id == item_id), None)
    if item is None:
        return False, "No item %s in %s." % (item_id, ctx.plan_rel)
    if item.checked and strict:
        return False, "%s is already done." % item_id
    if not item.checked:
        text = evidence_text(evidence, unverified, stamp) + suffix

        def change(line):
            line = re.sub(r"\[ \]", "[x]", line, count=1)
            return with_field(line, "evidence: " + text)

        if not rewrite_item(ctx.plan_path, item_id, change):
            return False, "No item %s in %s." % (item_id, ctx.plan_rel)
    holder = gwclaims.read(ctx.root, item_id)
    if os.path.isfile(gwstatus.task_path(ctx.folder, item_id)):
        rel = gwstatus.stamp_file(ctx.root, ctx.folder, ctx.effective, item_id, state="done")
        gwstatus.emit(ctx.effective, item_id, rel, "stamp")
    gwclaims.release(ctx.root, item_id)
    ctx.emit("task.done", {"id": item_id, "agent": holder.get("agent") if holder else None,
                           "evidence": clean(evidence) if evidence else UNVERIFIED})
    message = "Marked %s done." % item_id
    if holder and gwclaims.read(ctx.root, item_id):  # the claim file could not be removed (a read-only .git, say)
        message += (" Warning: its claim is still in %s, so it still shows as in progress. Remove that file "
                    "or run `plan put-back %s` from a shell that can write there." % (gwclaims.claim_path(ctx.root, item_id), item_id))
    return True, message


def keep_claim(ctx, item_id):
    if gwclaims.touch(ctx.root, item_id) is None:
        return False, "%s is not in progress." % item_id
    return True, "Kept %s in progress." % item_id


def main_root(root):
    """The repository's main working folder (where a plain clone's files are), or `root` without git."""
    code, out, _err = run_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    common = out.strip()
    if code != 0 or not common:
        return os.path.realpath(root)
    return os.path.realpath(os.path.dirname(common) if os.path.basename(common) == ".git" else common)


def left_at(ctx, holder):
    """(one line saying where the work stands, the folder it ran in): branch, commit, uncommitted files, worktree."""
    root = ctx.root
    where = (holder or {}).get("worktree") or root
    if not os.path.isdir(where):
        where = root
    parts = ["branch %s at %s" % (gwstatus.current_branch(where) or "none", gwstatus.current_commit(where) or "no commit")]
    files = dirty_paths(ctx, where) if gwstatus.in_git(where) else []
    if files:
        shown = ", ".join(files[:3]) + (" and %d more" % (len(files) - 3) if len(files) > 3 else "")
        parts.append("%d uncommitted file%s (%s)" % (len(files), "" if len(files) == 1 else "s", shown))
    else:
        parts.append("nothing uncommitted")
    if os.path.realpath(where) != main_root(root):
        parts.append("in worktree %s" % os.path.realpath(where))
    return "%s (put back %s)" % ("; ".join(parts), gwstatus.stamp_time()), where


def record_left_at(ctx, item_id, holder):
    """Write `Left at` and State parked into the progress file where the work ran; copy it to the main folder.

    Returns the line, or None when the item has no progress file.
    """
    line, where = left_at(ctx, holder)
    rel = os.path.relpath(gwstatus.task_path(ctx.folder, item_id), ctx.root)
    src = os.path.join(where, rel)
    if not os.path.isfile(src):
        src = os.path.join(ctx.root, rel)
    if not os.path.isfile(src):
        return None
    with open(src, encoding="utf-8", newline="") as f:
        lines = f.read().split("\n")
    gwstatus.set_field(lines, "State", "parked")
    gwstatus.set_field(lines, "Left at", line)
    text = "\n".join(lines)
    gwstatus.write_text(src, text)
    home = os.path.join(main_root(ctx.root), rel)
    if os.path.realpath(home) != os.path.realpath(src):
        gwstatus.write_text(home, text)  # an agent starting from the main folder finds it
    return line


def is_checked(ctx, item_id):
    return any(it.id == item_id and it.checked for it in ctx.items())


def release_claim(ctx, item_id):
    holder = gwclaims.read(ctx.root, item_id)
    if holder is None:
        return False, "%s is not in progress." % item_id
    if is_checked(ctx, item_id):  # a done item keeps its progress file as it is: only the leftover claim goes
        gwclaims.release(ctx.root, item_id)
        ctx.emit("task.release", {"id": item_id, "agent": holder.get("agent")})
        return True, "Removed the leftover claim on %s; it stays done." % item_id
    line = record_left_at(ctx, item_id, holder)
    gwclaims.release(ctx.root, item_id)
    ctx.emit("task.release", {"id": item_id, "agent": holder.get("agent")})
    where = (" Left at: %s." % line) if line else ""
    return True, "Put %s back: any agent can start it; its progress file keeps what was done.%s" % (item_id, where)


def status_rel(ctx, item_id):
    return gwconfig.display_path(gwstatus.task_path(ctx.folder, item_id), ctx.root)


def ask_save_first(as_json, ctx, item_id, flag):
    """The agent's step before a put-back: bring the progress file up to date."""
    return ask(as_json, "save_first",
               "Before putting %s back, update %s: Done (with evidence), In progress, Open questions and Next action, "
               "so the next agent can continue. Then run the same command again with %s." % (item_id, status_rel(ctx, item_id), flag),
               context={"id": item_id, "progress_file": status_rel(ctx, item_id)}, answer=flag)


def apply_claim_answer(ctx, item_id, answer, evidence, unverified):
    """done | keep | put-back for one item (shared by plan done/keep/put-back, Start and wrap-up)."""
    if answer == "done":
        return mark_done(ctx, item_id, evidence, unverified, strict=False)
    if answer == "keep":
        return keep_claim(ctx, item_id)
    return release_claim(ctx, item_id)


# ---- done --verify ---------------------------------------------------------


def verify_timeout(ctx):
    """`plan.verifyTimeout` ("90s", "30m", "1h") in seconds; 30 minutes when it cannot be read."""
    m = VERIFY_TIMEOUT_RE.match(ctx.effective.get("plan.verifyTimeout") or "")
    if not m:
        return VERIFY_TIMEOUT_DEFAULT
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


def output_tail(raw, count=VERIFY_TAIL_LINES):
    """The last `count` non-blank-ended lines of command output: colors removed, each line clipped."""
    text = ANSI_RE.sub("", raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw)
    lines = [ln.rstrip() for ln in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return [ln if len(ln) <= VERIFY_LINE_MAX else ln[:VERIFY_LINE_MAX - 3] + "..." for ln in lines[-count:]]


def stop_group(proc):
    """Kill the command's whole process group (the shell and what it started)."""
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (OSError, ProcessLookupError):
        pass


# ---- saved runs (ADR-0023) --------------------------------------------------

RUNS_KEEP = 20
RUN_NAME_RE = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{8}(-\d+)?\.json$")
REUSE_DEFAULT = 60 * 60


def runs_dir(root):
    """`<git common dir>/whatsnext/runs`, next to the claims; None outside git."""
    code, out = gwstatus.git(root, "rev-parse", "--git-common-dir")
    if code != 0 or not out.strip():
        return None
    return os.path.join(os.path.abspath(os.path.join(root, out.strip())), "whatsnext", "runs")


def save_run(ctx, command, result, fingerprint, stamp):
    """Save one run; keep the newest RUNS_KEEP. A run without a fingerprint (outside git) is not saved."""
    folder = runs_dir(ctx.root)
    if folder is None or not fingerprint:
        return None
    try:
        os.makedirs(folder, exist_ok=True)
        when = now_utc()
        base = "%s-%s" % (when.strftime("%Y%m%dT%H%M%SZ"), hashlib.sha1(command.encode("utf-8", "replace")).hexdigest()[:8])
        path, n = os.path.join(folder, base + ".json"), 1
        while os.path.lexists(path):
            n += 1
            path = os.path.join(folder, "%s-%d.json" % (base, n))
        write_atomic(path, json.dumps({"command": command, "passed": bool(result["passed"]),
                                       "seconds": round(result["seconds"], 1), "time": stamp,
                                       "epoch": when.timestamp(), "fingerprint": fingerprint}) + "\n")
        names = sorted(n for n in os.listdir(folder) if RUN_NAME_RE.match(n))
        for old in names[:max(len(names) - RUNS_KEEP, 0)]:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
        return path
    except OSError:
        return None


def reuse_limit(ctx):
    """`plan.reuseRunMax` in seconds; 60 minutes when it cannot be read."""
    m = VERIFY_TIMEOUT_RE.match(ctx.effective.get("plan.reuseRunMax") or "")
    if not m:
        return REUSE_DEFAULT
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


def find_run(ctx, command, fingerprint):
    """The newest saved pass of exactly `command` on code with `fingerprint`, newer than `plan.reuseRunMax`,
    as a dict, else None (ADR-0023). A newer failure of the same command on the same code wins: nothing is reused."""
    folder = runs_dir(ctx.root)
    if folder is None or not fingerprint or not os.path.isdir(folder) or os.path.islink(folder):
        return None
    oldest = now_utc().timestamp() - reuse_limit(ctx)
    for name in sorted((n for n in os.listdir(folder) if RUN_NAME_RE.match(n)), reverse=True):
        path = os.path.join(folder, name)
        if os.path.islink(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                run = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(run, dict) or run.get("command") != command or run.get("fingerprint") != fingerprint:
            continue
        epoch = run.get("epoch")
        if not isinstance(epoch, (int, float)) or epoch < oldest or epoch > now_utc().timestamp() + 60:
            continue
        return run if run.get("passed") is True else None
    return None


def run_and_save(ctx, command, timeout):
    """Run `command`, then save it when the code was the same before and after the run. Returns (result, stamp)."""
    before = ctx.fresh_fingerprint()
    result = run_verify(ctx.root, command, timeout)
    stamp = gwstatus.stamp_time()
    after = ctx.fresh_fingerprint()
    if before and before == after:
        save_run(ctx, command, result, before, stamp)
    return result, stamp


def run_verify(root, command, timeout):
    """Run `command` in a shell from `root`, stdout and stderr together. The command text comes only
    from the caller. Returns a dict: passed, exit_code (None when none), seconds, timed_out, error, output (bytes)."""
    result = {"passed": False, "exit_code": None, "seconds": 0.0, "timed_out": False, "error": None, "output": b""}
    started = time.monotonic()
    try:
        proc = subprocess.Popen(command, shell=True, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, start_new_session=(os.name == "posix"))
    except OSError as e:
        result["error"] = "could not start: %s" % e
        return result
    try:
        result["output"], _ = proc.communicate(timeout=timeout)
        result["exit_code"] = proc.returncode
        result["passed"] = proc.returncode == 0
    except subprocess.TimeoutExpired as e:
        result["timed_out"] = True
        stop_group(proc)
        try:
            result["output"], _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            result["output"] = e.output or b""
        proc.poll()
    result["seconds"] = time.monotonic() - started
    return result


def format_seconds(seconds):
    return "%.1f s" % seconds if seconds < 10 else "%d s" % round(seconds)


def short_command(command):
    text = clean(command)
    return text if len(text) <= VERIFY_CMD_MAX else text[:VERIFY_CMD_MAX - 3] + "..."


BROKEN_EXIT_CODES = (126, 127)  # not runnable, not found (ADR-0030)


def is_broken(result):
    """True when the check could not tell: it did not start, was not runnable or not found, or timed out."""
    return bool(result["error"] or result["timed_out"] or result["exit_code"] in BROKEN_EXIT_CODES)


def failure_reason(result, timeout):
    if result["error"]:
        return result["error"]
    if result["timed_out"]:
        return "timed out after %s" % format_seconds(timeout)
    return "exit %s" % result["exit_code"]


def journal_failure(ctx, item_id, command, result, reason, stamp, tail):
    """Append the failed verify to the item's journal: one line, then the output tail indented 4 spaces.
    The first line has no commit word, so journal.last_commit never reads it as a facts line."""
    path = os.path.join(ctx.folder, "journal", item_id + ".md")
    word = "broken" if is_broken(result) else "failed"  # ADR-0030: could not tell, apart from a real failure
    head = "- %s verify %s (%s, %s): %s" % (stamp, word, reason, format_seconds(result["seconds"]), short_command(command))
    body = ["    " + ln for ln in tail] if tail else ["    (no output)"]
    entry = gwredact.clean("\n".join([head] + body), os.path.basename(path))
    try:
        gwjournal.append_line(path, item_id, entry)
    except OSError as e:
        print("warning: could not write %s: %s" % (gwconfig.display_path(path, ctx.root), e), file=sys.stderr)
        return None
    return gwconfig.display_path(path, ctx.root)


QUOTED_RE = re.compile("'[^']*'|\"(?:\\\\.|[^\"\\\\])*\"")  # a single- or double-quoted string


def pipe_without_pipefail(command):
    """True when the shell command pipes (`|`, outside quotes, not `||`) and never says `pipefail`: the exit code is
    then the last command's, so a failing test piped to `tail` still exits 0 (P-9)."""
    bare = QUOTED_RE.sub("''", command or "")
    return "pipefail" not in bare and re.search(r"(?<!\|)\|(?!\|)", bare) is not None


PIPE_WARNING = ("warning: the verify command has a pipe and no `pipefail`, so it may pass when the first command fails. "
                "Use `set -o pipefail; <command>` (bash) or run the test command alone.")


def done_verified(ctx, args):
    """`plan done <id> --verify "<cmd>"`: run the command; a pass ticks the item as confirmed,
    a fail leaves PLAN.md alone and records the output tail in the journal."""
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    item = next((it for it in ctx.items() if it.id == args.id), None)
    if item is None:
        return fail("No item %s in %s." % (args.id, ctx.plan_rel))
    if item.checked:
        return fail("%s is already done." % args.id)
    parts = [p for p in re.findall(r"`([^`\n]+)`", item.done_means) if p.strip()]
    saved = parts[0] if len(parts) == 1 else None
    typed = args.verify
    command = typed if typed.strip() else saved
    reason = clean(args.override_reason) if getattr(args, "override_reason", None) else None
    if not command:
        if parts:
            listing = "; ".join("`%s`" % p for p in parts)
            return fail("%s has %d backticked commands in done means: %s. Pass one with --verify CMD, "
                        "or use --evidence for a manual check." % (item.id, len(parts), listing))
        return fail("%s has no backticked command in done means. Supply --verify CMD and an approved --override-reason, "
                    "or use --evidence for a manual check." % item.id)
    matched = next((part for part in parts if command == part), None)
    if matched is None and getattr(args, "test_only", False):
        return fail("`plan test` runs only a check saved in %s's done means: %s." % (
            item.id, "; ".join("`%s`" % p for p in parts) or "none"))
    if matched is None and not reason:
        return ask(args.json, "verify_override", "The proposed command matches none of %s's saved completion checks. "
                   "Approve this replacement?" % item.id,
                   context={"id": item.id, "saved_command": saved, "saved_commands": parts, "proposed_command": command},
                   answer='--override-reason "<user-approved reason>"', free_text=True)
    if matched is not None:
        command = matched  # Execute exactly the saved check whose approval is being reused.
    if getattr(args, "test_only", False):
        return test_run(ctx, args, item, command)
    if pipe_without_pipefail(command):
        print(PIPE_WARNING, file=sys.stderr)
    timeout = verify_timeout(ctx)
    reused = None if getattr(args, "fresh", False) else find_run(ctx, command, ctx.fresh_fingerprint())
    if reused:
        result = {"passed": True, "exit_code": 0, "seconds": float(reused.get("seconds") or 0), "timed_out": False,
                  "error": None, "output": b""}
        stamp = gwstatus.stamp_time()
    else:
        result, stamp = run_and_save(ctx, command, timeout)
    info = {"command": command, "passed": result["passed"], "exit_code": result["exit_code"],
            "seconds": round(result["seconds"], 1), "timed_out": result["timed_out"], "time": stamp,
            "reused": reused.get("time") if reused else None}
    if result["passed"]:
        evidence = "%s %s passed in %s" % (VERIFIED_PREFIX, short_command(command), format_seconds(result["seconds"]))
        if reused:
            evidence += " (reused run of %s)" % reused.get("time")
        if reason:
            evidence += "; override: " + reason
        state = ctx.code_state()  # taken before mark_done writes the plan and progress files
        suffix = " at %s t:%s" % state if state else ""
        if item.review:  # ADR-0022: the run is recorded; the box waits for a person's review
            ok, message = mark_for_review(ctx, args.id, evidence_text(evidence, False, stamp) + suffix)
            if ok:
                gwstatus.set_note(ctx.folder, args.id, "confirmed", stamp)
                message = "%s %s" % (verified_text(command, result, reused), message)
            return report(args, ok, message, {"id": args.id, "done": False, "awaiting_review": ok, "verify": info})
        ok, message = mark_done(ctx, args.id, evidence, False, stamp=stamp, suffix=suffix)
        if ok:
            gwstatus.set_note(ctx.folder, args.id, "confirmed", stamp)
            message = "%s %s" % (message, verified_text(command, result, reused))
        return report(args, ok, message, {"id": args.id, "done": ok, "verify": info})
    reason = failure_reason(result, timeout)
    tail = output_tail(result["output"])
    info.update(error=result["error"], output_tail=tail, broken=is_broken(result))
    journal = journal_failure(ctx, args.id, command, result, reason, stamp, tail)
    message = "Verify %s (%s, %s): %s. %s stays open." % ("broken" if info["broken"] else "failed", reason, format_seconds(result["seconds"]), short_command(command), args.id)
    if journal:
        message += " Output (last %d lines at most) is in %s." % (VERIFY_TAIL_LINES, journal)
    if args.json:
        print(json.dumps({"id": args.id, "done": False, "verify": dict(info, journal=journal), "message": message}, indent=2))
    else:
        print(message, file=sys.stderr)
        for line in tail:
            print("    " + line, file=sys.stderr)
    return 1


def verified_text(command, result, reused):
    if reused:
        return "Verified: reused the passing run of %s (%s, %s); the code is unchanged since. Use --fresh to run it again." % (
            reused.get("time"), short_command(command), format_seconds(result["seconds"]))
    return "Verified: %s passed in %s." % (short_command(command), format_seconds(result["seconds"]))


def test_run(ctx, args, item, command):
    """`plan test <id>`: run the item's saved check and save the run (ADR-0023); never tick the item."""
    if pipe_without_pipefail(command):
        print(PIPE_WARNING, file=sys.stderr)
    timeout = verify_timeout(ctx)
    result, stamp = run_and_save(ctx, command, timeout)
    tail = output_tail(result["output"])
    if result["passed"]:
        message = ("Passed: %s in %s. `plan done %s --verify` reuses this run while the code is unchanged."
                   % (short_command(command), format_seconds(result["seconds"]), item.id))
    else:
        message = "Failed (%s, %s): %s." % (failure_reason(result, timeout), format_seconds(result["seconds"]),
                                            short_command(command))
    if args.json:
        print(json.dumps({"id": item.id, "command": command, "passed": result["passed"], "time": stamp,
                          "seconds": round(result["seconds"], 1), "output_tail": tail, "message": message}, indent=2))
    else:
        for line in tail:
            print("    " + line)
        print(message)
    return 0 if result["passed"] else 1


def cmd_test(ctx, args):
    args.test_only = True
    args.verify = args.command or ""
    args.override_reason = None
    return done_verified(ctx, args)


def cmd_done(ctx, args):
    tid = item_tracker(ctx, args.id)
    if tid:
        # P-79: after the item is done, offer to close it in its tracker. Only the user's yes closes it.
        args.tracker_offer = {"tracker": tid, "question": "%s is %s in %s. Close it there too?" % (
            args.id, tid, gwtracker.tracker_name(tid)), "answer": "plan close-tracker %s" % args.id}
    if args.verify is not None:
        if args.evidence or args.unverified:
            return fail("--verify cannot be combined with --evidence or --unverified. "
                        "Use --verify when a command can prove %s is done; use --evidence for what no command can check." % args.id)
        return done_verified(ctx, args)
    if args.override_reason:
        return fail("--override-reason requires --verify.")
    item = next((it for it in ctx.items() if it.id == args.id), None)
    if item is not None and item.review and not item.checked:
        return fail("%s needs a person's review (ADR-0022). Run `plan done %s --verify`, then `plan review %s` "
                    "after the person approves." % (args.id, args.id, args.id))
    if not (args.evidence or args.unverified):
        if item is None:
            return fail("No item %s in %s." % (args.id, ctx.plan_rel))
        return ask_evidence(args.json, args.id, item.title)
    ok, message = mark_done(ctx, args.id, args.evidence, args.unverified)
    return report(args, ok, message, {"id": args.id, "done": ok})


def mark_for_review(ctx, item_id, text):
    """ADR-0022: write the passing run as the item's evidence, leave the box unchecked, set the progress file's
    State to review and release the claim. Returns (ok, message)."""
    if not rewrite_item(ctx.plan_path, item_id, lambda line: with_field(line, "evidence: " + text)):
        return False, "No item %s in %s." % (item_id, ctx.plan_rel)
    holder = gwclaims.read(ctx.root, item_id)
    if os.path.isfile(gwstatus.task_path(ctx.folder, item_id)):
        rel = gwstatus.stamp_file(ctx.root, ctx.folder, ctx.effective, item_id, state="review")
        gwstatus.emit(ctx.effective, item_id, rel, "stamp")
    gwclaims.release(ctx.root, item_id)
    ctx.emit("task.review", {"id": item_id, "agent": holder.get("agent") if holder else None, "evidence": text})
    return True, ("%s is %s. Ask the person to review it, then run `plan review %s` (or `--reject \"<reason>\"`)."
                  % (item_id, AWAITING, item_id))


def cmd_review(ctx, args):
    """`plan review <id>`: a person approved the item after its check passed; `--reject "<reason>"` sends it back
    to open (ADR-0022). Run it only after the person said so in chat."""
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    views = {v["id"]: v for v in ctx.views(count_commits=False)}
    view = views.get(args.id)
    if view is None:
        return fail("No item %s in %s." % (args.id, ctx.plan_rel))
    if view["status"] != AWAITING:
        why = "it has no `review: required` field" if not view.get("review") else "it is %s" % view["status"]
        return fail("%s is not awaiting review: %s. Only an item whose check passed with `plan done --verify` "
                    "can be reviewed." % (args.id, why))
    stamp = gwstatus.stamp_time()
    if args.reject is not None:
        reason = clean(args.reject)
        if not reason:
            return fail("--reject needs the person's reason.")
        ok = rewrite_item(ctx.plan_path, args.id,
                          lambda line: with_field(line, "evidence: %s %s (%s)" % (REJECTED_PREFIX, reason, stamp)))
        if ok and os.path.isfile(gwstatus.task_path(ctx.folder, args.id)):
            rel = gwstatus.stamp_file(ctx.root, ctx.folder, ctx.effective, args.id, state="parked")
            gwstatus.emit(ctx.effective, args.id, rel, "stamp")
        ctx.emit("task.review_rejected", {"id": args.id, "reason": reason})
        message = "Rejected %s: %s. It is open again; a fresh `plan done %s --verify` is needed." % (args.id, reason, args.id)
        return report(args, ok, message, {"id": args.id, "done": False, "rejected": ok})

    def change(line):
        line = re.sub(r"\[ \]", "[x]", line, count=1)
        return line.rstrip() + " · reviewed: " + stamp

    if not rewrite_item(ctx.plan_path, args.id, change):
        return fail("No item %s in %s." % (args.id, ctx.plan_rel))
    if os.path.isfile(gwstatus.task_path(ctx.folder, args.id)):
        rel = gwstatus.stamp_file(ctx.root, ctx.folder, ctx.effective, args.id, state="done")
        gwstatus.emit(ctx.effective, args.id, rel, "stamp")
    ctx.emit("task.done", {"id": args.id, "agent": None, "evidence": view["evidence"], "reviewed": stamp})
    return report(args, True, "Marked %s done. Reviewed %s." % (args.id, stamp), {"id": args.id, "done": True})


def cmd_keep(ctx, args):
    ok, message = keep_claim(ctx, args.id)
    return report(args, ok, message, {"id": args.id, "kept": ok})


def cmd_release(ctx, args):
    if not args.saved and gwclaims.read(ctx.root, args.id) is not None and \
            os.path.isfile(gwstatus.task_path(ctx.folder, args.id)) and not is_checked(ctx, args.id):
        return ask_save_first(args.json, ctx, args.id, "--saved")
    ok, message = release_claim(ctx, args.id)
    return report(args, ok, message, {"id": args.id, "put_back": ok})


def report(args, ok, message, data):
    if not ok:
        return fail(message)
    offer = getattr(args, "tracker_offer", None) if data.get("done") else None
    if getattr(args, "json", False):
        extra = {"tracker_offer": offer} if offer else {}
        print(json.dumps(dict(data, message=message, **extra), indent=2))
    else:
        print(message)
        if offer:
            print("Offer: " + offer["question"] + " On a yes, run: " + offer["answer"])
    return 0


# ---- editing the plan (P-45) -----------------------------------------------

ID_RE = re.compile(r"\A%s\Z" % ID_PATTERN)
PREFIX_RE = re.compile(r"\A[A-Z][A-Z0-9]*\Z")
DEFAULT_PREFIX = "P"


def section_name(text):
    """The section a person named (any case), else None."""
    return next((s for s in SECTIONS if s.lower() == (text or "").strip().lower()), None)


def heading_index(lines, name):
    """Line index of the `## <name>` heading, else None. Headings inside HTML comments do not count."""
    in_comment = False
    for i, raw in enumerate(lines):
        visible, in_comment = strip_comments(raw.rstrip("\r"), in_comment)
        h = HEADING_RE.match(visible)
        if h and h.group(1) == "##" and h.group(2).strip().lower() == name.lower():
            return i
    return None


def end_of_section(lines, items, name):
    """Index at which a new item goes to be last in section `name`; adds the heading when the plan has none."""
    mine = [it for it in items if it.section == name]
    if mine:
        return mine[-1].index + 1
    at = heading_index(lines, name)
    if at is None:
        if lines and lines[-1] != "":
            lines.append("")
        lines.extend(["## " + name, ""])
        return len(lines) - 1
    i = at + 1
    if i >= len(lines) or lines[i].strip() != "":
        lines.insert(i, "")
    return i + 1


RETIRED_LABEL = "Retired ids (never reuse):"
RETIRED_RE = re.compile(r"^\s*Retired ids \(never reuse\):(.*)$")


def retired_ids(lines):
    """Ids that `plan drop` retired (P-52): (line index or None, ids in order)."""
    for i, raw in enumerate(lines):
        m = RETIRED_RE.match(raw.rstrip("\r"))
        if m:
            return i, [x for x in m.group(1).replace(",", " ").split() if ID_RE.match(x)]
    return None, []


def retire_id(lines, item_id):
    """Add `item_id` to the retired-ids line, creating it before the first `## ` heading."""
    at, ids = retired_ids(lines)
    if item_id not in ids:
        ids.append(item_id)
    line = RETIRED_LABEL + " " + ", ".join(ids)
    if at is not None:
        lines[at] = line
        return
    first = next((i for i, raw in enumerate(lines) if raw.startswith("## ")), None)
    if first is None:
        lines.extend(["", line])
    else:
        lines[first:first] = [line, ""]


def next_free_id(items, prefix, retired=()):
    numbers = [int(m.group(1)) for x in [it.id for it in items] + list(retired)
               for m in [re.match(r"^%s-(\d+)$" % re.escape(prefix), x)] if m]
    return "%s-%d" % (prefix, max(numbers or [0]) + 1)


def item_line(item_id, title, done_means, blocked_by):
    if any(c in text for text in (item_id, title, done_means) for c in "\r\n"):
        raise ValueError("an item is one line")
    line = "- [ ] %s %s · done means: %s" % (item_id, title, done_means)
    if blocked_by:
        line += " · blocked by: " + ", ".join(blocked_by)
    return line


def cmd_add(ctx, args):
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    title = clean(args.title)
    if not title:
        return fail("plan add needs a title.")
    section = section_name(args.section)
    if section is None:
        return fail("--section is one of: %s." % ", ".join(SECTIONS))
    done_means = clean(args.done_means)
    if not done_means:
        return ask(args.json, "done_means", "What does done mean for the new item (%s)? One line, ideally a command." % title,
                   context={"title": title}, answer='--done-means "<text>"', free_text=True)
    lines, items = parse_text(read_plan(ctx.plan_path))
    ids = {it.id for it in items}
    _at, retired = retired_ids(lines)
    if args.prefix and not PREFIX_RE.match(args.prefix):
        return fail("--prefix is capital letters and digits, for example SK.")
    if args.id:
        if not ID_RE.match(args.id):
            return fail("%s is not an item id. Use letters, a dash and a number, for example P-12." % args.id)
        if args.id in ids:
            return fail("%s is already in %s. Pick another id, or leave --id out for the next free one." % (args.id, ctx.plan_rel))
        if args.id in retired:
            return fail("%s was dropped and is retired: ids are never reused. Pick another id, or leave --id out for the next free one." % args.id)
        item_id = args.id
    else:
        item_id = next_free_id(items, args.prefix or DEFAULT_PREFIX, retired)
    blocked = []
    for raw in (args.blocked_by or "").replace(",", " ").split():
        if raw not in ids:
            return fail("--blocked-by names %s, which is not in %s." % (raw, ctx.plan_rel))
        if raw not in blocked:
            blocked.append(raw)
    at = end_of_section(lines, items, section)
    lines.insert(at, item_line(item_id, title, done_means, blocked))
    write_atomic(ctx.plan_path, "\n".join(lines))
    return report(args, True, "Added %s to %s: %s" % (item_id, section, title), {"id": item_id, "section": section})


# ---- report (P-62) ----------------------------------------------------------

JOURNAL_LINE_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z) (\S+) (\S+)")


def journal_facts(path):
    """Counts from one item's journal: facts only, no model call (P-62)."""
    facts = {"turns": 0, "sessions": 0, "compacts": 0, "failed_verifies": 0, "broken_verifies": 0, "commits": 0, "first": None, "last": None,
             "agents": []}
    commits = set()
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in lines:
        m = JOURNAL_LINE_RE.match(line)
        if not m:
            continue
        when, event, commit = m.groups()
        facts["first"] = facts["first"] or when
        facts["last"] = when
        key = {"stop": "turns", "session-end": "sessions", "pre-compact": "compacts", "verify": "failed_verifies"}.get(event)
        if key:
            facts[key] += 1
        if event == "verify" and commit == "broken":  # ADR-0030: counted apart from failed
            facts["failed_verifies"] -= 1
            facts["broken_verifies"] += 1
        if re.match(r"^[0-9a-f]{7,40}$", commit):
            commits.add(commit)
        agent = gwjournal.AGENT_RE.search(line.split(" files:", 1)[0])
        if agent and agent.group("agent") not in facts["agents"]:
            facts["agents"].append(agent.group("agent"))  # P-91: first-seen order
    facts["commits"] = len(commits)
    return facts


def elapsed_text(first, last):
    if not first or not last:
        return "-"
    fmt = "%Y-%m-%dT%H:%MZ"
    try:
        mins = int((time.mktime(time.strptime(last, fmt)) - time.mktime(time.strptime(first, fmt))) // 60)
    except ValueError:
        return "-"
    if mins < 60:
        return "%dm" % mins
    if mins < 48 * 60:
        return "%dh %02dm" % (mins // 60, mins % 60)
    return "%dd %dh" % (mins // 1440, (mins % 1440) // 60)


def cmd_report(ctx, args):
    """`plan report [ids]`: one line per item from its journal (P-62). Writes nothing."""
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    items = ctx.items()
    if args.ids:
        known = {it.id for it in items}
        missing = [i for i in args.ids if i not in known]
        if missing:
            return fail("No item %s in %s." % (", ".join(missing), ctx.plan_rel))
        items = [it for it in items if it.id in args.ids]
    rows = []
    for it in items:
        facts = journal_facts(os.path.join(ctx.folder, "journal", it.id + ".md"))
        if facts is None and not args.ids:
            continue
        row = {"id": it.id, "title": it.title, "done": it.checked, "journal": facts is not None}
        if facts is not None:
            verified = 1 if it.evidence.lower().startswith("verified") else 0
            row.update(facts, verify_attempts=facts["failed_verifies"] + facts["broken_verifies"] + verified,
                       elapsed=elapsed_text(facts["first"], facts["last"]))
        rows.append(row)
    if args.json:
        print(json.dumps({"items": rows, "note": "sessions counts ended sessions; it is an estimate"}, indent=2))
        return 0
    if not rows:
        print("No item has a journal yet.")
        return 0
    for r in rows:
        mark = "x" if r["done"] else " "
        if not r["journal"]:
            print("[%s] %s no journal" % (mark, r["id"]))
            continue
        print("[%s] %s %s, %d turns, %d sessions, %d compacts, %d commits, %d verify attempt%s (%d failed)" % (
            mark, r["id"], r["elapsed"], r["turns"], r["sessions"], r["compacts"], r["commits"],
            r["verify_attempts"], "" if r["verify_attempts"] == 1 else "s", r["failed_verifies"])
              + (", %d broken" % r["broken_verifies"] if r["broken_verifies"] else "")
              + (", by " + ", ".join(r["agents"]) if r["agents"] else ""))
    print("From the journal only. Sessions counts ended sessions, so it is an estimate.")
    return 0


# ---- tracker sync (P-79) ----------------------------------------------------


def item_tracker(ctx, item_id):
    """The `tracker:` field of `item_id` (`gh#12` or `bd:<id>`), or ""."""
    if not ctx.has_plan():
        return ""
    for tid, iid in plan_trackers(read_plan(ctx.plan_path)):
        if iid == item_id:
            return tid
    return ""


def plan_trackers(text):
    """[(tracker id, item id)] for every item with a `tracker:` field."""
    found = []
    for line in text.splitlines():
        split = split_item(line)
        if split is None:
            continue
        item_id = ITEM_RE.match(line).group(4)
        parts = split[2]
        at = title_index(parts)
        ids = [m.group(1) for i, m in ((i, gwtracker.TRACKER_RE.match(p)) for i, p in enumerate(parts))
               if m and i != at]
        if len(ids) == 1:  # more than one tracker field is ambiguous: treat the item as having none
            found.append((ids[0], item_id))
    return found


def cmd_import(ctx, args):
    """`plan import --from beads|github`: show the tracker's ready items not in the plan yet, then add them
    through the same writer as `plan add`, each with a `tracker:` field (ADR-0027 rule 5)."""
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    source = args.source
    section = section_name(args.section)
    if section is None:
        return fail("--section is one of: %s." % ", ".join(SECTIONS))
    try:
        rows = gwtracker.fetch(ctx.root, source)
    except gwtracker.TrackerError as exc:
        return fail(str(exc))
    known = {tid for tid, _iid in plan_trackers(read_plan(ctx.plan_path))}
    new = [r for r in rows if r["tracker"] not in known]
    skipped = len(rows) - len(new)
    name = gwtracker.NAME[source]
    if not new:
        return report(args, True, "Nothing new to import from %s (%d ready, %d already in %s)."
                      % (name, len(rows), skipped, ctx.plan_rel), {"added": [], "skipped": skipped})
    listing = "; ".join("%s %s" % (r["tracker"], clean(r["title"])) for r in new)
    context = {"source": source, "items": new, "skipped": skipped}
    done_means = clean(args.done_means)
    if not done_means:
        return ask(args.json, "done_means", "What proves these %d %s items done? One answer for all, ideally a "
                   "command in backticks: %s" % (len(new), name, listing), context=context,
                   answer='--done-means "<text>"', free_text=True)
    if not args.yes:
        return ask(args.json, "import", "Add these %d items from %s to %s %s, each with done means: %s? %s"
                   % (len(new), name, ctx.plan_rel, section, done_means, listing),
                   options=[option("yes", "Add them"), option("no", "Do not add them")], recommended="yes",
                   context=context, answer="--yes")
    lines, items = parse_text(read_plan(ctx.plan_path))
    _at, retired = retired_ids(lines)
    added = []
    for r in new:
        item_id = next_free_id(items, DEFAULT_PREFIX, retired)
        at = end_of_section(lines, items, section)
        line = item_line(item_id, clean(r["title"]), done_means, []) + " · tracker: " + r["tracker"]
        _l, parsed = parse_text(line)
        if (len(parsed) != 1 or parsed[0].id != item_id or parsed[0].done_means != done_means
                or plan_trackers(line) != [(r["tracker"], item_id)]):
            return fail("%s's title would change the item's fields; nothing was added. Add it with `plan add` "
                        "and a title of your own." % r["tracker"])
        lines.insert(at, line)
        _lines, items = parse_text("\n".join(lines))
        added.append({"id": item_id, "tracker": r["tracker"], "title": clean(r["title"])})
    write_atomic(ctx.plan_path, "\n".join(lines))
    message = "Added %d from %s to %s: %s" % (len(added), name, section,
                                              ", ".join("%s (%s)" % (a["id"], a["tracker"]) for a in added))
    if skipped:
        message += ". Skipped %d already in %s." % (skipped, ctx.plan_rel)
    return report(args, True, message, {"added": added, "skipped": skipped})


def cmd_close_tracker(ctx, args):
    """`plan close-tracker <id>`: close a done item in its tracker with the user's `gh` or `bd`. Run it only after
    the user said yes."""
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    item = next((it for it in ctx.items() if it.id == args.id), None)
    if item is None:
        return fail("No item %s in %s." % (args.id, ctx.plan_rel))
    tid = item_tracker(ctx, args.id)
    if not tid:
        return fail("%s has no tracker field." % args.id)
    if not item.checked:
        return fail("%s is not done. Mark it done first; PLAN.md is the source of truth for check-offs." % args.id)
    argv = gwtracker.close_argv(tid)
    if argv is None:
        return fail("%s names %s, which whatsnext cannot close. Close it in the tracker yourself." % (args.id, tid))
    try:
        gwtracker.run_tool(ctx.root, argv)
    except gwtracker.TrackerError as exc:
        return fail("%s is still done in %s, but closing %s failed: %s" % (args.id, ctx.plan_rel, tid, exc))
    return report(args, True, "Closed %s in %s (%s)." % (tid, gwtracker.tracker_name(tid), args.id),
                  {"id": args.id, "tracker": tid, "closed": True})


# ---- edit and reopen (P-59) -------------------------------------------------

REVIEWED_RE = re.compile(r"^reviewed\s*:", re.I)


def split_item(line):
    """(head, colon, parts) of an item line: `head` is `- [ ] P-13`, `colon` whether a `:` followed the id, `parts`
    the title and fields as written. None for a line that is not an item."""
    m = ITEM_RE.match(line)
    if m is None:
        return None
    rest = m.group(5).strip()
    colon = rest.startswith(":")
    if colon:
        rest = rest[1:].strip()
    parts = [p.strip() for p in FIELD_SPLIT_RE.split(rest) if p.strip()]
    return m.group(1) + "[" + m.group(2) + "]" + m.group(3) + m.group(4), colon, parts


def join_item(head, colon, parts):
    return head + (":" if colon else "") + " " + " · ".join(parts)


def title_index(parts):
    """Index of the title part, as `parse_rest` reads it: the first part that is not done means or evidence."""
    return next((i for i, p in enumerate(parts) if not FIELD_RE.match(p)), None)


def done_means_index(parts):
    return next((i for i, p in enumerate(parts) if (FIELD_RE.match(p) or [None, ""])[1].lower() == "done means"), None)


def is_evidence_part(part):
    m = FIELD_RE.match(part)
    return bool((m and m.group(1).lower() == "evidence") or REVIEWED_RE.match(part))


def edit_parts(parts, title=None, done_means=None):
    """`parts` with a new title and/or done means; (parts, old title, old done means)."""
    parts = list(parts)
    old_title = old_means = ""
    if title is not None:
        i = title_index(parts)
        if i is None:
            parts.insert(0, title)
        else:
            old_title, parts[i] = parts[i], title
    if done_means is not None:
        i = done_means_index(parts)
        field = "done means: " + done_means
        if i is None:
            t = title_index(parts)
            parts.insert(0 if t is None else t + 1, field)
        else:
            old_means, parts[i] = FIELD_RE.match(parts[i]).group(2).strip(), field
    return parts, old_title, old_means


def editable_line(ctx, item_id):
    """(lines, item, split) for an item whose line whatsnext can rewrite, or (None, None, message)."""
    lines, items = parse_text(read_plan(ctx.plan_path))
    item = next((it for it in items if it.id == item_id), None)
    if item is None:
        return None, None, "No item %s in %s." % (item_id, ctx.plan_rel)
    raw = lines[item.index].rstrip("\r")
    if "<!--" in raw or "-->" in raw:
        return None, None, "%s's line has an HTML comment; edit it by hand in %s." % (item_id, ctx.plan_rel)
    found = split_item(raw)
    if found is None:
        return None, None, "No item %s in %s." % (item_id, ctx.plan_rel)
    return lines, item, found


def write_item(ctx, lines, item, text):
    tail = "\r" if lines[item.index].endswith("\r") else ""
    lines[item.index] = text + tail
    write_atomic(ctx.plan_path, "\n".join(lines))


def one_line(value, name):
    """`value` tidied for a PLAN.md field, or raises ValueError with the message to show."""
    text = clean(value)
    if not text:
        raise ValueError("%s must not be empty." % name)
    return text


def cmd_edit(ctx, args):
    """`plan edit <id> --title ... --done-means ...`: change the title or done means; the id and every other field
    stay. The old text goes to the progress file's History (P-59)."""
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    if args.title is None and args.done_means is None:
        return fail("plan edit needs --title, --done-means or both.")
    try:
        title = one_line(args.title, "--title") if args.title is not None else None
        means = one_line(args.done_means, "--done-means") if args.done_means is not None else None
    except ValueError as e:
        return fail(str(e))
    lines, item, found = editable_line(ctx, args.id)
    if lines is None:
        return fail(found)
    if means is not None and item.checked:
        return fail("%s is done, so its done means is what it was checked against. Reopen it with the new check: "
                    "`plan reopen %s --reason \"<why>\" --done-means \"<text>\"`." % (args.id, args.id))
    head, colon, parts = found
    if title is not None and title == item.title:
        title = None
    if means is not None and means == item.done_means:
        means = None
    if title is None and means is None:
        return report(args, True, "%s is unchanged." % args.id, {"id": args.id, "changed": False})
    parts, old_title, old_means = edit_parts(parts, title, means)
    history = []
    if title is not None:
        history.append("edited title: %s -> %s" % (old_title or "(none)", title))
    if means is not None:
        history.append("edited done means: %s -> %s" % (old_means or "(none)", means))
        old_evidence = [p for p in parts if is_evidence_part(p)]
        if old_evidence:  # the run proved the old check: it no longer counts (ADR-0022 items awaiting review)
            parts = [p for p in parts if not is_evidence_part(p)]
            history.append("cleared for the new check: " + "; ".join(old_evidence))
    write_item(ctx, lines, item, join_item(head, colon, parts))
    shown = title or item.title
    for entry in history:
        rel = gwstatus.add_history(ctx.root, ctx.folder, args.id, shown, entry)
    gwstatus.emit(ctx.effective, args.id, rel, "stamp")
    ctx.emit("task.edited", {"id": args.id, "title": title, "done_means": means})
    message = "Edited %s. The old text is in %s under History." % (args.id, rel)
    return report(args, True, message, {"id": args.id, "changed": True, "history": history})


def cmd_reopen(ctx, args):
    """`plan reopen <id> --reason ...`: uncheck a done item; its evidence moves to the progress file's History and
    a fresh `plan done` is needed (P-59). `--done-means` changes the check in the same step."""
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    try:
        reason = one_line(args.reason, "--reason")
        means = one_line(args.done_means, "--done-means") if args.done_means is not None else None
    except ValueError as e:
        return fail(str(e))
    ok, message, data = reopen_item(ctx, args.id, reason, means)
    return report(args, ok, message, data)


def reopen_item(ctx, item_id, reason, means=None):
    """Uncheck a done item (shared by `plan reopen` and `plan rollback`). Returns (ok, message, data)."""
    lines, item, found = editable_line(ctx, item_id)
    if lines is None:
        return False, found, {}
    if not item.checked:
        return False, "%s is not done, so there is nothing to reopen. Use `plan edit %s` to change it." % (item_id, item_id), {}
    head, colon, parts = found
    old = [p for p in parts if is_evidence_part(p)]
    parts = [p for p in parts if not is_evidence_part(p)]
    history = ["reopened: %s; was: %s" % (reason, "; ".join(old) or "no evidence")]
    if means is not None and means != item.done_means:
        parts, _t, old_means = edit_parts(parts, None, means)
        history.append("edited done means: %s -> %s" % (old_means or "(none)", means))
    head = re.sub(r"\[[xX]\]", "[ ]", head, count=1)
    write_item(ctx, lines, item, join_item(head, colon, parts))
    for i, entry in enumerate(history):
        rel = gwstatus.add_history(ctx.root, ctx.folder, item_id, item.title, entry, state="parked" if i == 0 else None)
    gwstatus.emit(ctx.effective, item_id, rel, "stamp")
    ctx.emit("task.reopened", {"id": item_id, "reason": reason, "evidence": old})
    message = ("Reopened %s: %s. Its old evidence is in %s under History; a fresh `plan done %s` is needed."
               % (item_id, reason, rel, item_id))
    return True, message, {"id": item_id, "reopened": True, "history": history}


def cmd_drop(ctx, args):
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    lines, items = parse_text(read_plan(ctx.plan_path))
    item = next((it for it in items if it.id == args.id), None)
    if item is None:
        return fail("No item %s in %s." % (args.id, ctx.plan_rel))
    held = gwclaims.read_all(ctx.root, siblings=True).get(args.id)
    if held is not None:
        return fail("%s is in progress (%s). Put it back first: plan put-back %s." % (args.id, held.get("agent") or "unknown agent", args.id))
    waiting = [it.id for it in items if not it.checked and args.id in it.blocked_by and it.id != args.id]
    if waiting:
        return fail("%s is named in `blocked by:` on %s. Move or edit those first." % (args.id, ", ".join(waiting)))
    del lines[item.index]
    retire_id(lines, args.id)
    write_atomic(ctx.plan_path, "\n".join(lines))
    return report(args, True, "Dropped %s: %s. Its id is retired and will not be reused." % (args.id, item.title), {"id": args.id, "retired": True})


def cmd_move(ctx, args):
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    given = [x for x in (args.to, args.before, args.after) if x]
    if len(given) != 1:
        return fail("Give exactly one of --to, --before or --after.")
    lines, items = parse_text(read_plan(ctx.plan_path))
    item = next((it for it in items if it.id == args.id), None)
    if item is None:
        return fail("No item %s in %s." % (args.id, ctx.plan_rel))
    moved = lines[item.index]
    if args.to:
        section = section_name(args.to)
        if section is None:
            return fail("--to is one of: %s." % ", ".join(SECTIONS))
        rest = [it for it in items if it is not item]
        del lines[item.index]
        for it in rest:  # indexes after the removed line move up by one
            if it.index > item.index:
                it.index -= 1
        at = end_of_section(lines, rest, section)
        lines.insert(at, moved)
        where = "the end of " + section
    else:
        other_id = args.before or args.after
        if other_id == args.id:
            return fail("An item cannot move relative to itself.")
        other = next((it for it in items if it.id == other_id), None)
        if other is None:
            return fail("No item %s in %s." % (other_id, ctx.plan_rel))
        del lines[item.index]
        at = other.index - (1 if other.index > item.index else 0)
        lines.insert(at if args.before else at + 1, moved)
        where = ("before " if args.before else "after ") + other_id
    write_atomic(ctx.plan_path, "\n".join(lines))
    return report(args, True, "Moved %s to %s." % (args.id, where), {"id": args.id})


# ---- git helpers for Start -------------------------------------------------


def run_git(root, *args):
    """(return code, stdout, stderr)."""
    try:
        out = subprocess.run(["git"] + list(args), cwd=root, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, "", str(e)
    return out.returncode, out.stdout, out.stderr.strip()


def is_worktree(root, path):
    """True when `path` is one of this repository's git worktrees."""
    code, out, _err = run_git(root, "worktree", "list", "--porcelain")
    target = os.path.realpath(path)
    return code == 0 and any(os.path.realpath(l[len("worktree "):]) == target
                             for l in out.splitlines() if l.startswith("worktree "))


def branch_exists(root, name):
    return run_git(root, "show-ref", "--verify", "--quiet", "refs/heads/" + name)[0] == 0


def default_branch(root):
    """origin's default branch, else main, else master, else "HEAD"."""
    code, out, _err = run_git(root, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    if code == 0 and out.strip():
        name = out.strip()
        local = name.split("/", 1)[1] if "/" in name else name
        return local if branch_exists(root, local) else name
    for name in ("main", "master"):
        if branch_exists(root, name):
            return name
    return "HEAD"


def item_branch(item_id, title):
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:MAX_SLUG].strip("-")
    return item_id.lower() + ("-" + slug if slug else "")


def dirty_paths(ctx, folder=None):
    """Changed or new paths that are not whatsnext's own files (the progress folder, the plan, .whatsnext/)."""
    code, out, _err = run_git(folder or ctx.root, "status", "--porcelain", "-z", "-uall")
    if code != 0:
        return []
    ignore = [ctx.effective.get("paths.progress").rstrip("/") + "/", ".whatsnext/"]
    entries = out.split("\0")
    paths, i = [], 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        if entry[0] in "RC":
            i += 1  # the old name follows
        path = entry[3:]
        if path == ctx.plan_rel or any(path.startswith(p) for p in ignore):
            continue
        paths.append(path)
    return paths


def save_always(ctx, choice, key="branchOnStart"):
    """Save plan.<key> (default branchOnStart) in .whatsnext/config.local.json, keeping the other keys."""
    path = os.path.join(ctx.root, ".whatsnext", "config.local.json")
    data = {}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except (OSError, ValueError) as e:
            print("warning: not saving plan.%s: cannot read %s: %s" % (key, gwconfig.display_path(path, ctx.root), e),
                  file=sys.stderr)
            return False
    plan = data.get("plan")
    if not isinstance(plan, dict):
        plan = data["plan"] = {}
    plan[key] = choice
    write_atomic(path, json.dumps(data, indent=2) + "\n", newline=None)
    return True


# ---- Start (ADR-0002) ------------------------------------------------------


def cmd_start(ctx, args):
    as_json = args.json
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    item = next((it for it in ctx.items() if it.id == args.id), None)
    if item is None:
        return fail("No item %s in %s." % (args.id, ctx.plan_rel))
    tasks = ctx.tasks()
    existing = gwclaims.read(ctx.root, item.id)
    view = ctx.view(item, tasks.get(item.id), existing)
    # 1. The item is open, not blocked and not done.
    if view["status"] == "done":
        return fail("%s is already done." % item.id)
    if view["status"] == "blocked":
        return fail("%s is blocked. The blocker is in %s." % (
            item.id, gwconfig.display_path(gwstatus.task_path(ctx.folder, item.id), ctx.root)))
    agent = agent_name(args)
    session = args.session = clean(args.session) or gwstatus.env_session()
    task_now = tasks.get(item.id)
    updated_now = task_now.field("updated") if task_now is not None else None
    ours = gwclaims.is_ours(existing, agent, ctx.root, session, ctx.stale_after, updated_now)
    if args.always and args.concurrent and existing and session and existing.get("session") == session and not args.takeover:
        # "Always", said after the offer: this session already started the item (possibly in a new worktree).
        if not save_always(ctx, args.concurrent, "concurrentStart"):
            return 1
        print("Saved plan.concurrentStart = %s in %s." % (args.concurrent, gwconfig.display_path(
            os.path.join(ctx.root, ".whatsnext", "config.local.json"), ctx.root)))
        return 0
    # 2. In progress with someone else.
    if existing and not ours and not args.takeover:
        info = view["claim"]
        idle = " (idle since %s)" % info["idle_short"] if info["idle_short"] != "unknown" else ""
        return ask(as_json, "takeover", "%s has had %s in progress since %s%s. Take it over?" % (
            info["agent"], item.id, info["since_short"], idle),
            options=[option("yes", "Take it over", "Take it over from %s." % info["agent"]),
                     option("no", "Leave it", "Leave it with %s and pick another item." % info["agent"])],
            recommended="yes" if info["stale"] else "no",
            context={"id": item.id, "title": item.title, "claim": info}, answer="--takeover (for yes)")
    # 3. No "done means".
    done_means = clean(args.done_means) or item.done_means
    if not done_means:
        return ask(as_json, "done_means", "What does done mean for %s (%s)? One line." % (item.id, item.title),
                   context={"id": item.id, "title": item.title}, answer='--done-means "<text>"', free_text=True)
    # 4 and 5 apply to a new Start; an item this agent already holds is being resumed.
    dirty, current = [], None
    concurrent, concurrent_asked, other_item = None, False, None
    if not ours:
        mine = gwclaims.worktree_root(ctx.root)
        done = {it.id for it in ctx.items() if it.checked}  # a leftover claim on a done item is not work in progress
        held = [c for i, c in sorted(gwclaims.read_all(ctx.root).items())
                if i != item.id and i not in done and c.get("worktree") == mine]
        # ADR-0020: a live claim of another session is not this session's to mark done or put back.
        # 4a (ADR-0020). Another live session holds an item in this checkout: a new worktree or stay.
        rivals = [c for c in held if gwclaims.is_rival(c, ctx.root, session, ctx.stale_after,
                                                       _task_updated(tasks, c["id"]), ctx.now)]
        others = [c for c in held if c not in rivals]
        if rivals:
            rival = rivals[0]
            if not gwstatus.in_git(ctx.root):
                concurrent, concurrent_asked = "stay", False  # no worktree without git: only the warning
            else:
                setting = ctx.effective.get("plan.concurrentStart")
                concurrent = args.concurrent or (setting if setting != "ask" else None)
                concurrent_asked = bool(args.concurrent)
                if not concurrent:
                    return ask_concurrent(as_json, ctx, item, rival, tasks)
            other_item = rival["id"]
        # 4. Uncommitted changes from other work. With another live session here they are its work, not ours to
        # commit or stash.
        dirty = dirty_paths(ctx) if gwstatus.in_git(ctx.root) and not rivals else []
        if dirty and not args.dirty:
            shown = ", ".join(dirty[:5]) + (" and %d more" % (len(dirty) - 5) if len(dirty) > 5 else "")
            return ask(as_json, "uncommitted", "There are %d uncommitted change%s from other work (%s). What should happen to %s before %s starts?" % (
                len(dirty), "" if len(dirty) == 1 else "s", shown, "it" if len(dirty) == 1 else "them", item.id),
                options=[option("commit", "Commit them first", "Commit them first (this script never commits; the agent does)."),
                         option("stash", "Stash them", "Stash them, new files included, and bring them back later with git stash pop."),
                         option("carry-on", "Carry on", "Leave them in place and start anyway.")],
                recommended="commit", context={"id": item.id, "files": dirty}, answer="--dirty commit|stash|carry-on")
        if dirty and args.dirty == "commit":
            return ask(as_json, "commit_first", "Commit the uncommitted changes first (%d file%s), then run the same command again." % (
                len(dirty), "" if len(dirty) == 1 else "s"), context={"id": item.id, "files": dirty})
        # 5. Another item in progress from this worktree (not one a live session holds).
        if others:
            current = others[0]
            cur_item = next((it for it in ctx.items() if it.id == current["id"]), None)
            cur_title = cur_item.title if cur_item else ""
            task = tasks.get(current["id"])
            unfinished = bool(task is not None and task.section("In progress"))
            if not args.current:
                info = ctx.view(cur_item, task, current)["claim"] if cur_item else {"agent": current.get("agent")}
                return ask(as_json, "current_item", "%s is still in progress from this folder. Mark it done, keep working on it, or put it back?" % current["id"],
                           options=[option("done", "Mark it done", "Mark %s done (with one line of evidence)." % current["id"]),
                                    option("keep", "Keep working on it", "Keep %s in progress; its progress file stays as it is." % current["id"]),
                                    option("put-back", "Put it back", "Put %s back for any agent to start; its progress file keeps what was done." % current["id"])],
                           recommended="keep" if unfinished else "done",
                           context={"id": current["id"], "title": cur_title, "claim": info, "has_unfinished_work": unfinished},
                           answer="--current done|keep|put-back (done also needs --evidence \"<text>\" or --unverified)")
            if args.current == "done" and not (args.evidence or args.unverified):
                return ask_evidence(as_json, current["id"], cur_title)
            if args.current == "put-back" and not args.saved and task is not None:
                return ask_save_first(as_json, ctx, current["id"], "--saved")
    # Every check passed. Side effects start here.
    if dirty and args.dirty == "stash":
        code, _out, err = run_git(ctx.root, "stash", "push", "-u", "-m", "whatsnext: before " + item.id, "--", *dirty)
        if code != 0:
            return fail("Could not stash the changes: %s" % err)
    if current is not None:
        ok, message = apply_claim_answer(ctx, current["id"], args.current, args.evidence, args.unverified)
        if not ok:
            return fail(message)
    if args.done_means and not item.done_means:
        text = done_means
        rewrite_item(ctx.plan_path, item.id, lambda line: with_field(line, "done means: " + text))
    mine_claim, other = gwclaims.claim(ctx.root, item.id, agent, session=session,
                                       branch=gwstatus.current_branch(ctx.root), takeover=bool(existing and not ours),
                                       stale_after=ctx.stale_after)
    if mine_claim is None:
        return fail("%s was just taken by %s. Pick another item, or ask the user to take it over." % (
            item.id, (other or {}).get("agent") or "someone else"))
    if not ours:
        ctx.emit("task.start", {"id": item.id, "agent": agent, "branch": gwstatus.current_branch(ctx.root)})
    earlier = earlier_work(ctx, item.id)
    status_rel = start_status_file(ctx, item, done_means, agent, keep_parked=bool(earlier))
    if not ours:
        record_checkpoint(ctx, item.id)  # before start_branch can switch away from the start commit
    # ADR-0020: "always" saves the setting; an answer to the question is counted, and two equal worktree answers
    # in a row bring the offer. Config-driven choices are not answers.
    offer = None
    if concurrent and args.always and args.concurrent:
        save_always(ctx, concurrent, "concurrentStart")
        args.always = False  # not also plan.branchOnStart
    elif concurrent and concurrent_asked and gwconcurrent.record_answer(ctx.root, concurrent):
        offer = gwconcurrent.offer_info(item.id)
    # Branch.
    result = start_branch(ctx, args, item, agent, status_rel, earlier, concurrent=concurrent)
    if isinstance(result, int):
        return result
    if earlier and result["action"] != "worktree":
        gwstatus.stamp_file(ctx.root, ctx.folder, ctx.effective, item.id, state="active")
    overlaps = file_overlaps(ctx, item.id)
    info = {"started": True, "id": item.id, "title": item.title, "done_means": done_means, "agent": agent,
            "file_overlap": [{"id": o, "files": f} for o, f in overlaps], "suggest": item.suggest,
            "progress_file": result["progress_file"], "branch": result["branch"], "branch_action": result["action"],
            "worktree": result["worktree"], "earlier_work": earlier, "next_step": next_step(item.id)}
    warning = None
    if concurrent == "stay":
        warning = CONCURRENT_WARNING % other_item
    if concurrent:
        info["concurrent"] = {"answer": concurrent, "other_item": other_item, "warning": warning}
    if offer:
        info["always_offer"] = offer
    if as_json:
        print(json.dumps(info, indent=2))
        return 0
    print("Started %s: %s" % (item.id, item.title))
    print("Done means: " + done_means)
    if item.suggest:
        print("Suggest: " + item.suggest)
    print("Progress file: " + info["progress_file"])
    if earlier:
        print("Earlier work: %s. Read the progress file before changing anything." % earlier)
    if info["worktree"]:
        print("Worktree: %s (branch %s). Tell the user to open this folder and continue there." % (info["worktree"], info["branch"]))
    elif info["branch"]:
        print("Branch: %s%s" % (info["branch"], " (new)" if info["branch_action"] == "branch" else ""))
    if overlaps:
        print("warning: " + overlap_text(item.id, overlaps) + " Two agents may edit the same files; ask the user, or pick other files.",
              file=sys.stderr)
    if warning:
        print("warning: " + warning, file=sys.stderr)
    print("Next: " + info["next_step"])
    if offer:
        print(offer["line"])
    return 0


CONCURRENT_WARNING = "%s is in progress in another session in this folder. Edits and commits will mix."


def _task_updated(tasks, item_id):
    task = tasks.get(item_id)
    return task.field("updated") if task is not None else None


def ask_concurrent(as_json, ctx, item, rival, tasks):
    """ADR-0020: the question when another live session holds an item here."""
    name = item_branch(item.id, item.title)
    wt = worktree_path(ctx.root, item.id)
    current = gwstatus.current_branch(ctx.root)
    other = rival["id"]
    return ask(as_json, "concurrent", "%s is in progress in another session here. Where should %s go?" % (other, item.id),
               options=[option("worktree", "New worktree (recommended)",
                               "New worktree at %s on branch %s. Files, commits and test runs stay apart; open that folder in this chat." % (wt, name)),
                        option("stay", "Stay on this branch",
                               "Stay on %s. Edits and commits of the two sessions will mix." % (current or "this branch"))],
               recommended="worktree",
               context={"id": item.id, "title": item.title, "other_item": other, "other_session": rival.get("session"),
                        "other_agent": rival.get("agent"), "branch_name": name, "current": current, "worktree_path": wt,
                        "setting": "plan.concurrentStart"},
               answer="--concurrent worktree|stay [--always: worktree only, saves plan.concurrentStart]")


def file_overlaps(ctx, item_id):
    """P-11: [(other item id, shared files)] where another in-progress (claimed) item's progress file lists a file
    that `item_id`'s progress file lists too. Advice only; there is no lock."""
    tasks = ctx.tasks()
    mine = tasks.get(item_id)
    if mine is None:
        return []
    names = set(mine.file_list())
    out = []
    for other_id in sorted(gwclaims.read_all(ctx.root)):
        task = tasks.get(other_id)
        if other_id == item_id or task is None:
            continue
        shared = sorted(names & set(task.file_list()))
        if shared:
            out.append((other_id, shared))
    return out


def overlap_text(item_id, overlaps):
    return "%s lists files that %s." % (item_id, "; ".join(
        "%s (in progress) also lists: %s" % (other, ", ".join(shared[:5]) + (", +%d more" % (len(shared) - 5) if len(shared) > 5 else ""))
        for other, shared in overlaps))


def earlier_work(ctx, item_id):
    """The `Left at` line of an item that was put back (State parked), else None."""
    path = gwstatus.task_path(ctx.folder, item_id)
    if not os.path.isfile(path):
        return None
    fields = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f.read().split("\n"):
            if raw.startswith("## "):
                break
            m = gwstatus.FIELD_RE.match(raw.rstrip("\r"))
            if m:
                fields[m.group(1).strip().lower()] = m.group(2)
    return fields.get("left at") if fields.get("state", "").split(" ")[0] == "parked" else None


def start_status_file(ctx, item, done_means, agent, keep_parked=False):
    """Create the item's progress file, or set it active again (a put-back one only once Start is done)."""
    path = gwstatus.task_path(ctx.folder, item.id)
    if os.path.isfile(path):
        rel = gwstatus.stamp_file(ctx.root, ctx.folder, ctx.effective, item.id, state=None if keep_parked else "active",
                                  agent=agent)
        gwstatus.emit(ctx.effective, item.id, rel, "stamp")
        return rel
    text = gwstatus.TEMPLATE % {
        "id": item.id, "title": item.title, "agent": agent, "branch": gwstatus.current_branch(ctx.root) or gwstatus.NONE,
        "commit": gwstatus.current_commit(ctx.root) or gwstatus.NONE, "updated": gwstatus.stamp_time(),
        "placeholder": FIRST_STEP}
    text = text.replace("## Goal\n\n## Done", "## Goal\n\n%s\nDone means: %s\n\n## Done" % (item.title, done_means), 1)
    gwstatus.write_text(path, text)
    rel = gwconfig.display_path(path, ctx.root)
    gwstatus.emit(ctx.effective, item.id, rel, "new")
    return rel


def start_branch(ctx, args, item, agent, status_rel, earlier=None, concurrent=None):
    """Step 9. Returns a result dict, or an exit code (4 when the user must choose). `concurrent` (ADR-0020,
    `worktree` or `stay`) decides the choice instead of `--branch` and plan.branchOnStart."""
    root = ctx.root
    result = {"progress_file": status_rel, "branch": gwstatus.current_branch(root), "action": "skipped", "worktree": None}
    if not gwstatus.in_git(root):
        return result
    name = item_branch(item.id, item.title)
    current = gwstatus.current_branch(root)
    if current == name:
        if args.always and args.branch:
            save_always(ctx, args.branch)
        return result
    choice = concurrent or args.branch or (ctx.effective.get("plan.branchOnStart") if ctx.effective.get("plan.branchOnStart") != "ask" else None)
    base = default_branch(root)
    if not choice:
        others = [c for i, c in gwclaims.read_all(root).items()
                  if i != item.id and c.get("worktree") == gwclaims.worktree_root(root) and c.get("agent") != agent]
        recommended = "branch" if current == base else "worktree" if others else "stay"
        wt = worktree_path(root, item.id)
        has_branch, has_wt = branch_exists(root, name), is_worktree(root, wt)
        if earlier and has_wt:
            recommended = "worktree"
        elif earlier and has_branch:
            recommended = "branch"
        branch_text = ("Branch %s, where the earlier work is." % name) if has_branch else "New branch %s from %s." % (name, base)
        wt_text = ("The existing worktree at %s, where the earlier work is." % wt) if has_wt else (
            "New worktree at %s on branch %s." % (wt, name))
        return ask(args.json, "branch", "Where should %s work happen? It is already in progress for you." % item.id,
                   options=[option("branch", ("Branch %s" if has_branch else "New branch %s") % name, branch_text),
                            option("stay", "Stay on %s" % current, "Stay on the current branch, %s." % current),
                            option("worktree", "Existing worktree" if has_wt else "New worktree", wt_text)],
                   recommended=recommended, context={"id": item.id, "branch_name": name, "current": current, "default": base,
                                                     "worktree_path": wt, "claimed": True, "earlier_work": earlier},
                   answer="--branch branch|stay|worktree [--always]")
    if args.always and args.branch:
        save_always(ctx, args.branch)
    if choice == "stay":
        result["action"] = "stay"
        gwstatus.stamp_file(root, ctx.folder, ctx.effective, item.id)
        return result
    has_commit = gwstatus.current_commit(root) is not None
    if choice == "branch":
        if branch_exists(root, name):
            code, _o, err = run_git(root, "switch", name)
        elif has_commit:
            code, _o, err = run_git(root, "switch", "-c", name, base)
        else:
            code, _o, err = run_git(root, "switch", "-c", name)
        if code != 0:
            return fail("Could not switch to branch %s: %s" % (name, err))
        result.update(action="branch", branch=name)
        gwstatus.stamp_file(root, ctx.folder, ctx.effective, item.id)
        gwclaims.update(root, item.id, branch=name)
        return result
    path = worktree_path(root, item.id)  # worktree
    if is_worktree(root, path):  # the earlier work's worktree: continue there
        new_root = os.path.realpath(path)
        new_ctx = Ctx(new_root, gwconfig.load(new_root))
        home = gwstatus.task_path(ctx.folder, item.id)
        there = gwstatus.task_path(new_ctx.folder, item.id)
        if os.path.isfile(home) and os.path.realpath(home) != os.path.realpath(there):
            shutil.copyfile(home, there)  # the copy put-back left in the main folder is the newer one
        gwstatus.stamp_file(new_root, new_ctx.folder, new_ctx.effective, item.id, state="active", agent=agent)
        gwclaims.update(root, item.id, branch=gwstatus.current_branch(new_root) or name, worktree=new_root)
        result.update(action="worktree", branch=gwstatus.current_branch(new_root) or name, worktree=new_root)
        result["progress_file"] = gwconfig.display_path(there, new_root)
        return result
    if os.path.exists(path):
        return fail("Cannot create the worktree: %s already exists." % path)
    if branch_exists(root, name):
        code, _o, err = run_git(root, "worktree", "add", path, name)
    else:
        code, _o, err = run_git(root, "worktree", "add", path, "-b", name, base)
    if code != 0:
        return fail("Could not create the worktree: %s" % err)
    new_root = os.path.realpath(path)
    move_status_file(ctx, new_root, item.id)
    new_ctx = Ctx(new_root, gwconfig.load(new_root))
    gwstatus.stamp_file(new_root, new_ctx.folder, new_ctx.effective, item.id)
    gwclaims.update(root, item.id, branch=name, worktree=new_root)
    result.update(action="worktree", branch=name, worktree=new_root)
    result["progress_file"] = gwconfig.display_path(gwstatus.task_path(new_ctx.folder, item.id), new_root)
    return result


def worktree_path(root, item_id):
    return os.path.join(os.path.dirname(root), "%s-%s" % (os.path.basename(root), item_id.lower()))


def move_status_file(ctx, new_root, item_id):
    """Give a new worktree the progress file. The copy in the old folder goes when this Start created it (untracked)."""
    src = gwstatus.task_path(ctx.folder, item_id)
    rel = os.path.relpath(src, ctx.root)
    dst = os.path.join(new_root, rel)
    if os.path.isfile(dst) or not os.path.isfile(src):
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    tracked = run_git(ctx.root, "ls-files", "--error-unmatch", "--", rel)[0] == 0
    if not tracked:
        os.remove(src)


# ---- checkpoints and rollback (ADR-0029) ------------------------------------

CHECKPOINT_REF = "refs/whatsnext/checkpoints/%s"
CHECKPOINT_RE = re.compile(r"^(?P<sha>[0-9a-f]{4,40}) on (?P<branch>.+), (?P<when>[^,]+)$")


def record_checkpoint(ctx, item_id):
    """ADR-0029: keep the commit a Start began from as a local ref, once per item. A repository with no commit
    is skipped; the ref is never pushed. Returns the short sha when a ref was created."""
    root = ctx.root
    if not gwstatus.in_git(root):
        return None
    ref = CHECKPOINT_REF % item_id
    if run_git(root, "show-ref", "--verify", "--quiet", ref)[0] == 0:
        return None  # a restart keeps the first checkpoint
    code, out, _err = run_git(root, "rev-parse", "--verify", "-q", "HEAD^{commit}")
    sha = out.strip()
    if code != 0 or not sha:
        return None
    if run_git(root, "update-ref", ref, sha)[0] != 0:
        return None
    path = gwstatus.task_path(ctx.folder, item_id)
    if os.path.isfile(path):
        with open(path, encoding="utf-8", newline="") as f:
            lines = f.read().split("\n")
        short = gwstatus.current_commit(root) or sha[:7]
        gwstatus.set_field(lines, "Checkpoint", "%s on %s, %s" % (short, gwstatus.current_branch(root) or gwstatus.NONE,
                                                                  now_utc().strftime("%Y-%m-%dT%H:%MZ")))
        gwstatus.write_text(path, "\n".join(lines))
    return sha[:7]


def git_path_exists(root, name):
    code, out, _err = run_git(root, "rev-parse", "--git-path", name)
    if code != 0 or not out.strip():
        return False
    return os.path.exists(os.path.join(root, out.strip()))


def operation_in_progress(root):
    names = (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
             ("REVERT_HEAD", "revert"), ("CHERRY_PICK_HEAD", "cherry-pick"))
    for name, label in names:
        if git_path_exists(root, name):
            return label
    return None


def branch_worktrees(root):
    """{branch name: worktree path} for every checked-out branch."""
    code, out, _err = run_git(root, "worktree", "list", "--porcelain")
    found, path = {}, None
    for line in out.splitlines() if code == 0 else []:
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line.startswith("branch refs/heads/") and path:
            found[line[len("branch refs/heads/"):]] = path
    return found


def rollback_refuse(as_json, item_id, why, steps):
    print("Cannot roll back %s: %s" % (item_id, why), file=sys.stderr)
    print("To do it by hand:", file=sys.stderr)
    for i, step in enumerate(steps, 1):
        print("  %d. %s" % (i, step), file=sys.stderr)
    if as_json:
        print(json.dumps({"ok": False, "id": item_id, "error": why, "steps": steps}, indent=2))
    return 1


MANUAL_STEPS = [
    "Find the commit just before the item's first change: `git log --oneline`.",
    "Save uncommitted work first: `git stash push --include-untracked -m \"before rollback\"`.",
    "Own unmerged branch: `git reset --hard <that commit>` on it. Shared or merged branch: `git revert --no-edit <that commit>..HEAD`.",
]


def item_work_branch(ctx, item_id, task, start_branch):
    """The branch the item's commits are on: the claim's, else the one Start names, else the progress file's."""
    root = ctx.root
    claim = gwclaims.read(root, item_id)
    title = next((it.title for it in ctx.items() if it.id == item_id), "")
    candidates = [(claim or {}).get("branch")]
    candidates.append(item_branch(item_id, title))
    candidates.append(task.field("branch") if task is not None else None)
    candidates.append(start_branch)
    for name in candidates:
        if name and name not in ("(detached)", gwstatus.NONE) and branch_exists(root, name):
            return name
    return None


def cmd_rollback(ctx, args):
    as_json = args.json
    item_id = args.id
    if not ctx.has_plan():
        return fail(no_plan(ctx))
    if not any(it.id == item_id for it in ctx.items()):
        return fail("No item %s in %s." % (item_id, ctx.plan_rel))
    root = ctx.root
    if not gwstatus.in_git(root):
        return fail("%s is not in a git repository, so there is nothing to roll back." % root)
    ref = CHECKPOINT_REF % item_id
    code, out, _err = run_git(root, "rev-parse", "--verify", "-q", ref)
    checkpoint = out.strip()
    if code != 0 or not checkpoint:
        return rollback_refuse(as_json, item_id, "%s has no checkpoint (it was started before checkpoints existed)." % item_id,
                               MANUAL_STEPS)
    if run_git(root, "cat-file", "-e", checkpoint + "^{commit}")[0] != 0:
        return rollback_refuse(as_json, item_id, "the checkpoint commit %s is missing from this repository." % checkpoint[:7],
                               MANUAL_STEPS)
    busy = operation_in_progress(root)
    if busy:
        return rollback_refuse(as_json, item_id, "a %s is in progress." % busy,
                               ["Finish or abort it first: `git %s --continue` or `git %s --abort`." % (busy, busy),
                                "Then run `plan rollback %s` again." % item_id])
    task = ctx.tasks().get(item_id)
    start_branch = None
    note = task.field("checkpoint") if task is not None else None
    m = CHECKPOINT_RE.match(note or "")
    if m:
        start_branch = m.group("branch")
    branch = item_work_branch(ctx, item_id, task, start_branch)
    if branch is None:
        return rollback_refuse(as_json, item_id, "the branch with the item's commits cannot be found.", MANUAL_STEPS)
    short = checkpoint[:7]
    if run_git(root, "merge-base", "--is-ancestor", checkpoint, branch)[0] != 0:
        return rollback_refuse(as_json, item_id, "the checkpoint %s is not in the history of %s." % (short, branch), MANUAL_STEPS)
    code, out, _err = run_git(root, "log", "--format=%h %s", "--end-of-options", "%s..%s" % (checkpoint, branch))
    shown = [ln for ln in out.splitlines() if ln.strip()] if code == 0 else []
    if not shown:
        msg = "Nothing to undo for %s: %s has no commits after the checkpoint %s." % (item_id, branch, short)
        if as_json:
            print(json.dumps({"ok": True, "id": item_id, "changed": False, "message": msg}, indent=2))
        else:
            print(msg)
        return 0
    _c, out, _e = run_git(root, "rev-list", "--end-of-options", "%s..%s" % (checkpoint, branch))
    commits = out.split()  # newest first
    _c, out, _e = run_git(root, "-c", "core.quotepath=off", "diff", "--name-only", checkpoint, branch)
    files = [ln for ln in out.splitlines() if ln.strip()]
    # Method (ADR-0029 rule 2).
    base = default_branch(root)
    on_base = branch in ("main", "master", base) or branch == start_branch
    merged = base != "HEAD" and branch != base and branch_exists(root, base) and \
        run_git(root, "merge-base", "--is-ancestor", branch, base)[0] == 0
    if on_base:
        why_not_reset = "%s is not a branch of its own for %s" % (branch, item_id)
    elif merged:
        why_not_reset = "%s is already merged into %s" % (branch, base)
    else:
        why_not_reset = None
    reset_ok = why_not_reset is None
    if args.method == "reset" and not reset_ok:
        return rollback_refuse(as_json, item_id, "reset is unsafe here: %s, so history would be rewritten." % why_not_reset,
                               ["Use `plan rollback %s --method revert`, which adds new commits instead." % item_id])
    method = args.method or ("reset" if reset_ok else "revert")
    why = ("%s is its own branch and not merged, so it moves back to the checkpoint %s." % (branch, short)
           if method == "reset" and reset_ok else
           "%s; history is kept and new commits undo the item's commits." % (why_not_reset or "you asked for revert"))
    current = gwstatus.current_branch(root)
    if method == "reset":
        elsewhere = branch_worktrees(root).get(branch)
        if current != branch and elsewhere and os.path.realpath(elsewhere) != os.path.realpath(root):
            return rollback_refuse(as_json, item_id, "%s is checked out in another worktree (%s)." % (branch, elsewhere),
                                   ["Run `plan rollback %s` from %s." % (item_id, elsewhere)])
    else:
        commits = [c for c in run_git(root, "rev-list", "--no-merges", "--end-of-options",
                                       "%s..%s" % (checkpoint, branch))[1].split()]
        if any(run_git(root, "merge-base", "--is-ancestor", c, "HEAD")[0] != 0 for c in commits):
            return rollback_refuse(as_json, item_id, "the current branch (%s) does not contain the item's commits; they are on %s." % (
                current, branch),
                ["Switch to the branch that has them: `git switch %s` (after saving uncommitted work)." % branch,
                 "Run `plan rollback %s` again." % item_id])
        if not commits:
            msg = "Nothing to undo for %s: only merge commits follow the checkpoint." % item_id
            print(msg)
            return 0
    # Uncommitted work (ADR-0029 rule 3): ask before the confirm.
    # whatsnext's own files (plan, progress, handoffs, session state) are not the user's work: they stay in place,
    # and the reset below uses --keep, so git refuses rather than overwrite one of them.
    code, out, _err = run_git(root, "status", "--porcelain", "-uall")
    try:
        from . import drift as gwdrift
        own = tuple(gwdrift.ignored_prefixes(root, ctx.effective))
    except Exception:
        own = ()
    dirty = [ln for ln in out.splitlines() if ln.strip()
             and not any(ln[3:].split(" -> ")[-1].strip('"').startswith(p) for p in own)] if code == 0 else []
    # A save commit on the branch being reset would be dropped by the reset, so commit is offered only for a revert.
    choices = ("stash", "commit", "cancel") if method == "revert" else ("stash", "cancel")
    if dirty and args.dirty == "commit" and "commit" not in choices:
        return fail("--dirty commit cannot be used with a reset: the reset would drop that commit. Use --dirty stash or cancel.")
    if dirty and not args.dirty:
        opts = [option("stash", "Stash them (recommended)", "Stash them, new files included, and bring them back with `git stash pop`.")]
        if "commit" in choices:
            opts.append(option("commit", "Commit them", "Commit them first on the current branch."))
        opts.append(option("cancel", "Cancel", "Change nothing."))
        return ask(as_json, "dirty", "There are %d uncommitted change%s. Before rolling back %s, what should happen to them?" % (
            len(dirty), "" if len(dirty) == 1 else "s", item_id),
            options=opts, recommended="stash", context={"id": item_id, "files": [ln[3:] for ln in dirty]},
            answer="--dirty " + "|".join(choices))
    if dirty and args.dirty == "cancel":
        print("Cancelled. Nothing changed.")
        return 0
    listing = "; ".join(shown[:10]) + ("; and %d more" % (len(shown) - 10) if len(shown) > 10 else "")
    fshown = ", ".join(files[:10]) + (", and %d more" % (len(files) - 10) if len(files) > 10 else "")
    if not args.yes:
        return ask(as_json, "rollback", "Roll back %s by %s? %s Commits to undo (%d): %s. Files they change (%d): %s.%s" % (
            item_id, method, why, len(commits) if method == "revert" else len(shown), listing, len(files), fshown or "none",
            " Work outside git (databases, deployed services) is not rolled back."),
            options=[option("yes", "Roll back", "Undo these commits by %s." % method), option("no", "Leave it", "Change nothing.")],
            recommended="yes", why=why,
            context={"id": item_id, "method": method, "why": why, "branch": branch, "checkpoint": short,
                     "commits": shown, "files": files, "dirty": args.dirty if dirty else None},
            answer="--yes")
    # Act.
    stamp = now_utc().strftime("%Y-%m-%dT%H:%MZ")
    notes = []
    if dirty and args.dirty == "stash":
        code, _o, err = run_git(root, "stash", "push", "--include-untracked", "-m", "whatsnext rollback %s %s" % (item_id, stamp))
        if code != 0:
            return fail("Could not stash the changes: %s. Nothing was rolled back." % err)
        notes.append("Your uncommitted work is in the stash \"whatsnext rollback %s %s\". Bring it back with `git stash pop`." % (item_id, stamp))
    elif dirty and args.dirty == "commit":
        code, _o, err = run_git(root, "add", "-A")
        if code == 0:
            code, _o, err = run_git(root, "commit", "-m", "whatsnext: save work before rollback of %s" % item_id)
        if code != 0:
            return fail("Could not commit the changes: %s. Nothing was rolled back." % err)
        saved = gwstatus.current_commit(root)
        notes.append("Your uncommitted work is saved as commit %s%s." % (
            saved, "; a reset leaves it out of %s, so bring it back with `git cherry-pick %s`" % (branch, saved)
            if method == "reset" and current == branch else ""))
    undone = [c[:7] for c in commits] if method == "revert" else [ln.split(" ", 1)[0] for ln in shown]
    if method == "reset":
        if current == branch:
            code, _o, err = run_git(root, "reset", "--keep", checkpoint)
        else:
            code, _o, err = run_git(root, "branch", "-f", branch, checkpoint)
        if code != 0:
            return fail("Could not move %s back to %s: %s" % (branch, short, err))
        result = "Moved %s back to the checkpoint %s, undoing %d commit%s." % (branch, short, len(undone), "" if len(undone) == 1 else "s")
    else:
        code, _o, err = run_git(root, "revert", "--no-edit", *commits)
        if code != 0:
            print("Revert stopped: %s" % err, file=sys.stderr)
            print("Git is in the middle of the revert. Fix the conflicts, then run `git revert --continue`, or run `git revert --abort` "
                  "to undo the attempt. The item is not reopened and its claim is kept.", file=sys.stderr)
            for n in notes:
                print(n, file=sys.stderr)
            return 1
        result = "Reverted %d commit%s on %s; history is kept." % (len(undone), "" if len(undone) == 1 else "s", current)
    # After a rollback (rule 4).
    reopened = False
    if is_checked(ctx, item_id):
        ok, _msg, _data = reopen_item(ctx, item_id, "rolled back")
        reopened = ok
    released = gwclaims.read(root, item_id) is not None
    if released:
        release_claim(ctx, item_id)
    journal = os.path.join(ctx.folder, "journal", item_id + ".md")
    try:
        gwjournal.append_line(journal, item_id, "- %s rollback %s undone: %s" % (stamp, method, ", ".join(undone)))
    except OSError as e:
        print("warning: could not write %s: %s" % (gwconfig.display_path(journal, root), e), file=sys.stderr)
    notes.append("%s is open again%s; its claim is released. The checkpoint ref %s stays." % (
        item_id, " (reopened: rolled back)" if reopened else "", ref))
    notes.append("Work outside git (databases, deployed services) is not rolled back.")
    data = {"ok": True, "id": item_id, "method": method, "branch": branch, "checkpoint": short, "undone": undone,
            "reopened": reopened, "claim_released": released, "notes": notes}
    if as_json:
        print(json.dumps(dict(data, message=result), indent=2))
    else:
        print(result)
        for n in notes:
            print(n)
    return 0


# ---- command line ----------------------------------------------------------


def build_parser():
    parser = argparse.ArgumentParser(prog="whatsnext plan", description="The plan checklist, Start, and items in progress.")
    sub = parser.add_subparsers(dest="action")
    p = sub.add_parser("list", help="all items with their status and who has them in progress")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("next", help="what to work on next")
    p.add_argument("--json", action="store_true")
    p.add_argument("--limit", type=int, default=3)
    p = sub.add_parser("check", help="find items without evidence or done means, and duplicate ids")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("start", help="mark an item in progress and start work (exit 4: the agent must ask the user)")
    p.add_argument("id")
    p.add_argument("--agent", help="default: $WHATSNEXT_AGENT, then $GROUNDWORK_AGENT, else unknown")
    p.add_argument("--session")
    p.add_argument("--takeover", action="store_true", help="take over an item someone else has in progress")
    p.add_argument("--done-means", help="done means, when the item has none")
    p.add_argument("--dirty", choices=("commit", "stash", "carry-on"), help="what to do with uncommitted changes")
    p.add_argument("--current", choices=("done", "keep", "put-back"), help="what to do with the item already in progress here")
    p.add_argument("--evidence", help="evidence for --current done")
    p.add_argument("--saved", action="store_true", help="with --current put-back: its progress file is up to date")
    p.add_argument("--unverified", action="store_true", help="mark --current done as checked by a person, not verified")
    p.add_argument("--branch", choices=BRANCH_CHOICES, help="where the work runs")
    p.add_argument("--concurrent", choices=("worktree", "stay"), help="where the work runs when another session is live in this checkout (ADR-0020)")
    p.add_argument("--always", action="store_true", help="with --branch: save the choice as plan.branchOnStart; with --concurrent: as plan.concurrentStart")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("done", help="mark an item done with a passing command (--verify) or a person's evidence")
    p.add_argument("id")
    p.add_argument("--evidence", help="one line of evidence no command can check; the item shows as done* (not verified)")
    p.add_argument("--unverified", action="store_true")
    p.add_argument("--verify", nargs="?", const="", metavar="CMD", help="run the backticked command in done means (bare --verify, when there is exactly one), or CMD when it matches one of them (exact text); any other command needs --override-reason")
    p.add_argument("--override-reason", help="user-approved reason for replacing the saved command; recorded with the evidence")
    p.add_argument("--fresh", action="store_true", help="run the command even when a recent passing run on the same code is saved (ADR-0023)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("test", help="run an item's saved check and save the run for --verify to reuse; never ticks it (ADR-0023)")
    p.add_argument("id")
    p.add_argument("command", nargs="?", help="one of the backticked commands in done means (default: the only one)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("review", help="a person approved an item awaiting review (ADR-0022); --reject sends it back")
    p.add_argument("id")
    p.add_argument("--reject", metavar="REASON", help="the person's reason; the item is open again and needs a fresh --verify")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("edit", help="change an item's title or done means; the id and other fields stay (P-59)")
    p.add_argument("id")
    p.add_argument("--title")
    p.add_argument("--done-means")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("reopen", help="uncheck a done item; its evidence moves to the progress file's History (P-59)")
    p.add_argument("id")
    p.add_argument("--reason", required=True, help="why it is reopened")
    p.add_argument("--done-means", help="a new done means, set in the same step")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("rollback", help="undo an item's commits back to its start checkpoint (ADR-0029; exit 4: the agent must ask the user)")
    p.add_argument("id")
    p.add_argument("--yes", action="store_true", help="the user approved the rollback (asked for when left out)")
    p.add_argument("--method", choices=("reset", "revert"), help="override the method; reset only where it is safe")
    p.add_argument("--dirty", choices=("stash", "commit", "cancel"), help="what to do with uncommitted changes")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("add", help="add an item to the plan (the next free id, in the plan's format)")
    p.add_argument("title")
    p.add_argument("--done-means", help="how we know it is done, ideally a command (asked for when left out)")
    p.add_argument("--section", default="Next", help="Now, Next or Later (default Next)")
    p.add_argument("--blocked-by", help="ids this item waits for, comma separated")
    p.add_argument("--id", help="use this id instead of the next free one")
    p.add_argument("--prefix", help="id prefix for the next free id (default P)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("report", help="one line per item from its journal: turns, sessions, commits, time, verify attempts (P-62)")
    p.add_argument("ids", nargs="*")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("import", help="add ready items from Beads or GitHub Issues, keeping the tracker id (P-79)")
    p.add_argument("--from", dest="source", required=True, choices=gwtracker.SOURCES)
    p.add_argument("--done-means", help="done means for every imported item (asked for when left out)")
    p.add_argument("--section", default="Next", help="Now, Next or Later (default Next)")
    p.add_argument("--yes", action="store_true", help="the user approved the list (asked for when left out)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("close-tracker", help="close a done item in its tracker, after the user says yes (P-79)")
    p.add_argument("id")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("drop", help="remove an item that no agent has in progress")
    p.add_argument("id")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("move", help="move an item to a section, or before or after another item")
    p.add_argument("id")
    p.add_argument("--to", help="Now, Next or Later: the end of that section")
    p.add_argument("--before", metavar="ID")
    p.add_argument("--after", metavar="ID")
    p.add_argument("--json", action="store_true")
    for name, text in (("keep", "keep an item in progress (resets its idle time)"), ("put-back", "put an item back for any agent to start")):
        p = sub.add_parser(name, help=text)
        p.add_argument("id")
        p.add_argument("--json", action="store_true")
        if name == "put-back":
            p.add_argument("--saved", action="store_true", help="its progress file is up to date (asked for first)")
    return parser


def run(argv, cwd=None):
    args = build_parser().parse_args(argv)
    ctx = Ctx.load(cwd)
    if args.action is None:
        args.action, args.json = "list", False
    handler = {"list": cmd_list, "next": cmd_next, "check": cmd_check, "start": cmd_start, "done": cmd_done, "review": cmd_review, "test": cmd_test, "edit": cmd_edit, "reopen": cmd_reopen, "rollback": cmd_rollback,
               "keep": cmd_keep, "put-back": cmd_release, "add": cmd_add, "drop": cmd_drop, "move": cmd_move,
               "import": cmd_import, "report": cmd_report, "close-tracker": cmd_close_tracker}[args.action]
    return handler(ctx, args)
