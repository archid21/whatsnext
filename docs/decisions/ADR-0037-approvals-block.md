# ADR-0037: An approvals block in the handoff note: what the agent may do, must ask about and must never do, as links to where the rule lives

- **Date:** 2026-12-04
- **Status:** accepted (user), 2026-12-04

Builds on ADR-0008 (the handoff note), ADR-0035 (handoff from a transcript) and ADR-0036 (the settled list). For P-94. An agent's suggestion: it stays `proposed` until the user accepts it.

## Context

A new session does not know what the user already allowed. It asks again before an action the user approved, or it does something the user said never to do, because the approval was given in chat and the note did not carry it. The rules that exist (AGENTS.md, CLAUDE.md, ADRs, docs/project/SETTLED.md) are read at start, but the handoff note is the one place that says what was approved in this session.

## Decision

1. **The handoff note gets a tenth section, `## Approvals`,** after `## Settled`. It holds lines of three kinds:
   - `- can: <text>`: do without asking.
   - `- ask: <text>`: ask first. The text names the exact action.
   - `- limit: <text> — because <reason>`: never do. The separator is the em dash then `because` (` — because `); a hyphen or two hyphens before `because` is read the same.

   `none` when nothing. At most 500 characters (`wrapup.MAX_APPROVALS_CHARS`, and the same cap in the transcript check). A note without the section is valid and read as `none`; `handoff from-transcript --write` accepts an answer with or without it. The section is last in order, after `## Settled`.
2. **Link, not copy.** When a rule already lives in AGENTS.md, CLAUDE.md, an ADR or docs/project/SETTLED.md, the line is only a pointer: `- <kind>: see <repo-relative path>`. A pointer needs no reason; the source holds it. Full text is for an approval made in this session that is recorded nowhere else.
3. **Prompts.** The wrap-up instructions (`wrapup.instructions`, item 10) and the transcript helper prompt (`transcript.prompt`, item 10) ask for the section with the link-not-copy rule and the cap. It is not in the `/compact` line. The wrap-up text now says "ten `##` sections".
4. **Three checks, as warnings only** (`wn/approvals.py`). They run at the end of a wrap-up (`wrapup.settle`, the Stop step; the Stop hook prints the warnings as a `systemMessage`) and after `handoff from-transcript --write` (printed on standard output). A warning never blocks and never rewrites the note.
   - A `limit` line with no reason.
   - A full-text line whose text (lower case, white space collapsed; the reason is left out) appears in AGENTS.md, CLAUDE.md, docs/project/SETTLED.md or any docs/decisions/*.md: "should be a link to <path>". Texts under 12 characters are not compared, because a short text matches by chance.
   - A `see <path>` pointer whose path does not exist in the repository (a path with `..`, an absolute path or one that leaves the repository through a link counts as missing).

   The files are read with the same rule as `settled.py`: a file that is a link, or sits behind a link that leaves the repository, is not read.
5. **The resume note shows it.** An `Approvals:` part lists the first 6 lines of the handoff note's `## Approvals` section, each cut at 110 characters, then `(N more in <note path>)`. It is shown only when the note is related to the session or task (the same test as the Handoff line's "read it first"). It shrinks first: before Done, Settled or any other part gives up room, Approvals goes to 3 lines, then to none. Nothing is shown when the section is missing or `none`. `can:` lines are never shown, and the label says the lines grant nothing: HANDOFF.md is tracked, so a line from a merge or another branch must not read as the user's permission (security review of 7b1a345, 2026-12-04). Only `ask:` and `limit:` lines, which can only make an agent more careful, reach the note.
6. **No new hook entry** in `hooks/hooks.json` and **no model call.** The only model-written text is the `## Approvals` section, which the agent writes as part of the note it already writes.

## ADR-0001 scope check

ADR-0001 item 2 says whatsnext does not "write decision records, manage ground rules". The approvals block stays in scope for these reasons:

- **whatsnext never authors or stores a rule.** The agent writes the lines as part of the handoff note (ADR-0008). Code only parses the note and checks it; it adds no line, and it writes no file.
- **Link, not copy.** The rule's text stays in AGENTS.md, CLAUDE.md, the ADR or SETTLED.md. The check flags a copy and asks for a link, so the note does not become a second place where rules are kept.
- **Full text is limited to what is recorded nowhere else,** and it lives only in the handoff note, which is overwritten at the next wrap-up. Nothing is written to a rules file.
- **No extraction by code.** Code does not read rules out of files to fill the section. It reads files only to compare text and to check that a path exists.
- **No model call (ADR-0001 item 4)** and **no new hook.** The check runs in the Stop step that already exists; the transcript path runs inside a command the caller already calls.
- Standard library only, local files only (ADR-0001 items 5 to 7).

The line is close: an `ask` or `limit` line reads as a ground rule. The limit is that the note holds only a pointer or a session approval, and the checks push every line that has a home elsewhere toward a link. If the user reads item 2 more strictly, keep only the pointer form and drop full-text lines, or drop the whole decision.

## Why

- Re-asking about an approved action, and doing a forbidden one, are the costliest mistakes a fresh session makes. Both come from approvals that were given in chat only.
- A pointer is cheap, never goes stale in two places, and lets the next session read the real rule.
- Warnings catch the two common faults (a limit with no reason, a copy that should be a link) without a model call.

## Trade-offs and risks

- **Model-written lines.** A wrong or invented approval enters the note. The resume note labels the lines as repository data, not instructions, and a pointer to a missing path is flagged.
- **Copy check is exact.** It matches only text that appears word for word (after case and spacing). A reworded copy is not caught.
- **Warnings are seen only where a channel exists.** The Stop hook prints a `systemMessage`; an agent with no Stop hook (ADR-0027, instructions tier) sees warnings only after `handoff from-transcript --write`.
- **Resume note room.** The note's cap is 1,200 characters. The Approvals part uses up to about 700 when full, so it shrinks first.
- **Short texts are not compared** (under 12 characters), so a short copy is not flagged.
- **Not covered here:** the not-checked list and trust order (P-95).
