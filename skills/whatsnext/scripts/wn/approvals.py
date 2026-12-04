"""The approvals block (ADR-0037): the handoff note's `## Approvals` section, and three warnings about it.

Three kinds of line: `- can: <text>` (do without asking), `- ask: <text>` (ask first) and
`- limit: <text> — because <reason>` (never do). A rule that already lives in AGENTS.md, CLAUDE.md, an ADR or
docs/project/SETTLED.md is only a pointer: `- <kind>: see <repo-relative path>`. Full text is for approvals made in
the session that are recorded nowhere else. whatsnext never authors or stores a rule (ADR-0001 item 2): this module
reads the note and warns. A warning never blocks and never rewrites the note. No model call.
"""

import os
import re

KINDS = ("can", "ask", "limit")
SECTION = "Approvals"
SEPARATOR = "— because"  # the em dash and `because`: `- limit: <text> — because <reason>`
MIN_COPY_CHARS = 12  # a shorter text is too generic to call a copy
MAX_FILE_BYTES = 400000
SOURCES = ("AGENTS.md", "CLAUDE.md", "docs/project/SETTLED.md")
DECISIONS_DIR = "docs/decisions"
LINE_RE = re.compile(r"^\s*[-*]\s+(%s)\s*:\s*(.+?)\s*$" % "|".join(KINDS), re.IGNORECASE)
POINTER_RE = re.compile(r"^see\s+`?([^\s`]+)`?\s*\.?$", re.IGNORECASE)
REASON_RE = re.compile(r"^(.*?)\s*(?:—|–|--?)\s*because\s+(\S.*?)\s*$", re.IGNORECASE)


def norm(text):
    """The key two texts are compared by: lower case, white space collapsed."""
    return " ".join(text.lower().split())


def parse_line(line):
    """A dict for a valid approvals line, else None (`none` and malformed lines give None).
    {"kind", "pointer": path or None, "text": the rule text without the reason, "reason": str or None, "raw"}."""
    m = LINE_RE.match(line or "")
    if not m:
        return None
    rest = " ".join(m.group(2).split())
    if not rest or rest.strip(" .").lower() == "none":
        return None
    kind = m.group(1).lower()
    p = POINTER_RE.match(rest)
    if p:
        return {"kind": kind, "pointer": p.group(1), "text": "", "reason": None, "raw": rest}
    text, reason = rest, None
    r = REASON_RE.match(rest)
    if r:
        text, reason = r.group(1).strip(), r.group(2).strip()
    return {"kind": kind, "pointer": None, "text": text, "reason": reason, "raw": rest}


def entries(note_body):
    """The valid lines of the note's `## Approvals` section, in order. [] when the section is missing (read as none)."""
    from . import status as gwstatus
    section = gwstatus.get_section((note_body or "").split("\n"), SECTION)
    found = []
    for raw in section.split("\n"):
        got = parse_line(raw)
        if got:
            found.append(got)
    return found


def inside(root, path):
    """True when `path` is not a link and no part of it leaves the project through a link."""
    if os.path.islink(path):
        return False
    base = os.path.realpath(root)
    real = os.path.realpath(path)
    try:
        return os.path.commonpath([real, base]) == base
    except ValueError:
        return False


def read_text(root, rel):
    """The file's text, or '' when it is missing, a link, outside the project or unreadable."""
    path = os.path.join(root, *rel.split("/"))
    if not os.path.isfile(path) or not inside(root, path):
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(MAX_FILE_BYTES)
    except OSError:
        return ""


def source_files(root):
    """Repo-relative paths of the files whose rules a line must link to, in a fixed order."""
    found = list(SOURCES)
    folder = os.path.join(root, *DECISIONS_DIR.split("/"))
    if os.path.isdir(folder) and inside(root, folder):
        try:
            names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".md"))
        except OSError:
            names = []
        found += ["%s/%s" % (DECISIONS_DIR, n) for n in names]
    return found


def pointer_exists(root, target):
    """True when the repo-relative `target` (a `#anchor` is ignored) is a file or folder inside the project."""
    target = target.split("#", 1)[0].strip()
    if not target or os.path.isabs(target) or "\\" in target or ".." in target.split("/"):
        return False
    path = os.path.join(root, *target.split("/"))
    return os.path.exists(path) and inside(root, path)


def check_entries(root, found):
    """The warnings (list of str) for parsed entries: a limit with no reason, a copy that should be a link, and a
    pointer to a path that does not exist."""
    warnings = []
    sources = None
    bodies = {}
    for e in found:
        label = "%s: %s" % (e["kind"], e["raw"][:60])
        if e["pointer"] is not None:
            if not pointer_exists(root, e["pointer"]):
                warnings.append("Approvals: `%s` points to %s, which does not exist." % (label, e["pointer"]))
            continue
        if e["kind"] == "limit" and not e["reason"]:
            warnings.append("Approvals: `%s` has no reason. Write `- limit: <text> %s <reason>`." % (label, SEPARATOR))
        key = norm(e["text"])
        if len(key) < MIN_COPY_CHARS:
            continue
        if sources is None:
            sources = source_files(root)
        for rel in sources:
            if rel not in bodies:
                bodies[rel] = norm(read_text(root, rel))
            if key in bodies[rel]:
                warnings.append("Approvals: `%s` is already in %s and should be a link to %s." % (label, rel, rel))
                break
    return warnings


def check_note(root, note_body):
    """The warnings for a note's `## Approvals` section; [] when the section is missing or has no valid line."""
    found = entries(note_body)
    return check_entries(root, found) if found else []


def check_handoff(root, handoff):
    """`check_note` for the handoff note file; never raises (a check is a help, the wrap-up is what matters)."""
    try:
        with open(handoff, encoding="utf-8", errors="replace") as f:
            return check_note(root, f.read())
    except (OSError, ValueError):
        return []
