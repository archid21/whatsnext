# Decisions index

Dates are UTC. This list is the current set of decisions for whatsnext. Earlier drafts, including the Groundwork-era ones, are in git history; an ADR number cited in a commit before 2026-11-05 means the earlier list.

| # | Date | Title | Status | File |
|---|---|---|---|---|
| 0001 | 2026-11-05T18:40Z | whatsnext keeps a plan, a resume note and a handoff, and nothing else | accepted (user) | [ADR-0001](ADR-0001-scope.md) |
| 0002 | 2026-11-05T18:40Z | The plan and progress files, with trust marks and soft claims | accepted (user) | [ADR-0002](ADR-0002-plan-and-progress-files.md) |
| 0003 | 2026-11-05T18:40Z | Done means a command passed, or the person said so | accepted (user) | [ADR-0003](ADR-0003-done-is-proven.md) |
| 0004 | 2026-11-05T18:40Z | The resume note is one short block the agent can continue from | accepted (user) | [ADR-0004](ADR-0004-resume-note.md) |
| 0005 | 2026-11-05T18:40Z | Hooks do the bookkeeping, record facts only, and never break a session | accepted (user) | [ADR-0005](ADR-0005-hooks-and-journal.md) |
| 0006 | 2026-11-05T18:40Z | A plan-mode plan is stored word for word and attached to its task | accepted (user) | [ADR-0006](ADR-0006-plan-capture.md) |
| 0007 | 2026-11-05T18:40Z | `init` is additive and reversible | accepted (user) | [ADR-0007](ADR-0007-init.md) |
| 0008 | 2026-11-05T18:40Z | `wrap up` writes a structured handoff note that belongs to the session that wrote it | accepted (user) | [ADR-0008](ADR-0008-wrap-up-and-handoff.md) |
| 0009 | 2026-11-05T18:40Z | A compact keeps what the handoff note says; closed-session compacting is not in the public release | accepted (user) | [ADR-0009](ADR-0009-compact.md) |
| 0010 | 2026-11-05T18:40Z | With rightsize, rightsize decides when and whatsnext decides what | accepted (user) | [ADR-0010](ADR-0010-working-with-rightsize.md) |
| 0011 | 2026-11-06T18:41Z | PreCompact reads the end of the transcript to keep the user's latest request | accepted (user) | [ADR-0011](ADR-0011-precompact-reads-the-last-request.md) |
| 0012 | 2026-11-06T19:04Z | A plan item may carry a `suggest:` hint that whatsnext stores and never uses | accepted (user) | [ADR-0012](ADR-0012-suggest-field.md) |
| 0013 | 2026-11-06T20:02Z | The handoff note has a Dead ends section, and the compact text keeps it | accepted (user) | [ADR-0013](ADR-0013-dead-ends-in-the-handoff.md) |
| 0014 | 2026-11-06T22:12Z | A plan item may say which open items it waits for, and `plan next` skips it | accepted (user) | [ADR-0014](ADR-0014-blocked-by.md) |
| 0015 | 2026-11-07T06:20Z | The resume note after a compact repeats the user's latest request and the open work | accepted (user) | [ADR-0015](ADR-0015-carry-after-compact.md) |
| 0016 | 2026-11-07T07:52Z | An opt-in idle timer submits `wrap up` before Claude Code's idle compact | accepted (user) | [ADR-0016](ADR-0016-idle-wrap-up.md) |
| 0017 | 2026-11-08T17:15Z | One execution contract for Codex and Claude Code | accepted (user) | [ADR-0017](ADR-0017-cross-agent-execution-contract.md) |
| 0018 | 2026-11-09T06:53Z | SessionStart removes the state files of sessions idle for 14 days | accepted (user) | [ADR-0018](ADR-0018-prune-session-files.md) |
| 0019 | 2026-11-09T18:30Z | Claude Code wrap-up ends without a /compact template; a recent unrelated handoff steers a new session | accepted (user) | [ADR-0019](ADR-0019-wrap-up-ending-and-recent-handoff.md) |
| 0020 | 2026-11-09T20:11Z | Parallel sessions in one checkout: session-aware claims, a worktree by default, an "always" offer after two equal answers | accepted (user) | [ADR-0020](ADR-0020-parallel-sessions-in-one-checkout.md) |
| 0021 | 2026-11-10T06:45Z | Ask once for a GitHub star in the tips band, shared with rightsize | accepted (user) | [ADR-0021](ADR-0021-github-star-ask.md) |
| 0022 | 2026-11-10T18:26Z | An item can need a person's review after its check passes | accepted (user) | [ADR-0022](ADR-0022-human-review.md) |
| 0023 | 2026-11-10T20:46Z | Mark done can reuse a recent passing run of the same check | accepted (user) | [ADR-0023](ADR-0023-reuse-a-passing-run.md) |
| 0024 | 2026-11-11T02:40Z | After a wrap-up, offer a new session or a cleared one, seeded with the handoff | accepted (user) | [ADR-0024](ADR-0024-start-fresh-after-wrap-up.md) |
| 0025 | 2026-11-11T03:40Z | One command lets rightsize offer wrap up and start fresh | accepted (user) | [ADR-0025](ADR-0025-start-fresh-from-rightsize.md) |
| 0026 | 2026-11-11T15:09Z | After a wrap-up, the band offers Compact here or a paste-in new session | accepted (user) | [ADR-0026](ADR-0026-wrap-up-band-compact-or-paste.md) |
| 0027 | 2026-11-15T22:52Z | whatsnext works in any coding agent, in three support tiers; tracker sync, cross-machine claims and an MCP server are allowed | accepted (user) | [ADR-0027](ADR-0027-any-agent-support.md) |
| 0028 | 2026-11-16T22:35Z | A drift note when work moves off the claimed item: learned folder scope, one note per new file set, never a block | accepted (user) | [ADR-0028](ADR-0028-drift-warning.md) |
| 0029 | 2026-11-16T23:03Z | A git checkpoint at each item start; plan rollback resets or reverts after asking and never drops uncommitted work | accepted (user) | [ADR-0029](ADR-0029-checkpoints-and-rollback.md) |
| 0030 | 2026-11-18T21:50Z | Re-check the handoff's claims at resume | accepted (user) | [ADR-0030](ADR-0030-handoff-claim-checks.md) |
| 0031 | 2026-11-18T23:00Z | One `rules` setting for light, standard or strict rules | accepted (user) | [ADR-0031](ADR-0031-rules-preset.md) |
| 0032 | 2026-11-20T18:06Z | Fan out ready items: one separate session per item in its own worktree, capped by `plan.fanOutCap` | accepted (user) | [ADR-0032](ADR-0032-fan-out-ready-items.md) |
| 0033 | 2026-11-20T19:29Z | Plan side panel: a Claude Code pane fed by `status --json` (adds `open` and `claims`) | accepted (user) | [ADR-0033](ADR-0033-plan-side-panel.md) |
| 0034 | 2026-11-20T21:06Z | Agent-to-agent messages: one file per message in the shared git folder, addressed to an item, an agent or the user | accepted (user) | [ADR-0034](ADR-0034-agent-messages.md) |
| 0035 | 2026-11-20T23:43Z | Handoff from a saved transcript: whatsnext prepares the input and writes the note, the caller's own model reads it | accepted (user) | [ADR-0035](ADR-0035-handoff-from-transcript.md) |
| 0036 | 2026-11-21 | A settled list: choices already made, copied from the handoff by code, so later sessions do not reopen them | accepted | [ADR-0036](ADR-0036-settled-list.md) |
| 0037 | 2026-12-04 | An approvals block in the handoff note: what the agent may do, must ask about and must never do, as links to where the rule lives | accepted | [ADR-0037](ADR-0037-approvals-block.md) |
| 0038 | 2026-12-04 | A not-checked list and a trust order at the end of the handoff note's State section | accepted | [ADR-0038](ADR-0038-not-checked-and-trust-order.md) |
| 0039 | 2026-12-23T07:58Z | The plan pane groups items by what can be done next, and its buttons say the words for the person | accepted (user) | [ADR-0039](ADR-0039-plan-pane-actions.md) |
| 0040 | 2026-12-23T08:21Z | The skill is one short file with the guardrails first, and reference files read on demand | accepted (user) | [ADR-0040](ADR-0040-short-skill-file.md) |
