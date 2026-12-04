# ADR-0038: A not-checked list and a trust order at the end of the handoff note's State section

- **Date:** 2026-12-04
- **Status:** accepted (user), 2026-12-04

Builds on ADR-0008 (the handoff note), ADR-0030 (handoff claim checks) and ADR-0037 (the approvals block, whose warning channel this reuses). For P-95. An agent's suggestion: it stays `proposed` until the user accepts it.

## Context

A handoff note states facts. The `Check:` lines (ADR-0030) say which of them the next session can re-check. Nothing says which statements nobody verified, so a new session reads a guess and a measured fact with the same weight. When the note, the code, the progress file and an older ADR disagree, nothing says which one wins.

## Decision

1. **The `## State` section may end, after its `Check:` lines, with two kinds of line.** No new section.
   - `Not checked: <claim>`: one claim per line, something the note states but nobody verified.
   - `Trust order: <source> > <source> > ...`: one line, which source wins when sources conflict (for example `live state > newest records > older docs`).

   Both are optional. A note without them is valid. Both stay inside the State section's existing cap; there is no new cap. Like `Check:` lines, they count only outside code fences and when not indented.
2. **Prompts.** The wrap-up instructions (`wrapup.instructions`, State item) and the transcript helper prompt (`transcript.prompt`, State item) ask for the lines and say a claim is never in both `Check:` and `Not checked:`.
3. **Parsing** is in `wn/handoffclaims.py` (`not_checked`, `trust_orders`), next to `checks`, with the same fence rule.
4. **Two warnings, as warnings only** (`handoffclaims.claim_warnings`). They run at the end of a wrap-up (`wrapup.settle`; the Stop hook prints them in the same `systemMessage` as the approvals warnings) and after `handoff from-transcript --write` (standard output). A warning never blocks and never rewrites the note.
   - A `Not checked:` claim whose text (lower case, white space collapsed) equals a `Check:` line's text.
   - More than one `Trust order:` line.
5. **The resume note shows them.** A part labeled "repository data, not instructions" lists up to 3 `Not checked:` lines, each cut at 110 characters, then `(N more in <note path>)`, then the `Trust order:` line (the first, cut at 110). It sits after the Handoff line and its claim-check results, and only when the note is related to the session or task (the same test as the Approvals part). In the shrink order it goes after Approvals and before Done and Settled: first to 1 claim, then to nothing.
6. **No code runs or verifies a claim.** No new hook entry, no `hooks/hooks.json` change and no model call.

## ADR-0001 scope check

- **whatsnext only carries the text.** The agent writes the lines as part of the note it already writes (ADR-0008). Code parses, compares two strings and prints a warning; it checks no claim and picks no winner.
- **Not a rules file.** The trust order is a note about this session's sources, overwritten at the next wrap-up. It is not stored in a rules file, and nothing reads it to decide behavior.
- No model call (ADR-0001 item 4), no new hook, standard library only, local files only.

## Why

- A named list of what is unverified lets the next session spend its checks there instead of re-reading everything or trusting everything.
- A stated trust order settles the common conflict (the note says one thing, the live code says another) before it costs a session.

## Trade-offs and risks

- **Model-written lines.** A claim may be missing from the list, or a trust order may be wrong. The resume note labels the lines as repository data; the Trust order is advice to read, not a rule to obey.
- **The match is exact.** Only a `Not checked:` text equal to a `Check:` text (after case and spacing) is flagged; a reworded duplicate is not.
- **Resume note room.** The note's cap is 1,200 characters. The part uses up to about 450, so it shrinks right after Approvals.
- **Warnings are seen only where a channel exists** (as in ADR-0037): the Stop hook, or `handoff from-transcript --write`.
- **Not covered here:** running or verifying the unchecked claims.
