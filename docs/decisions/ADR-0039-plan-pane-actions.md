# ADR-0039: The plan pane shows what can be done next, and its buttons say the words for the person

- **Date:** 2026-12-23T07:58Z
- **Status:** accepted (user), 2026-12-23

Amends ADR-0033 (what the pane shows, the fallback line and the refresh at session start).

## Context

The pane of ADR-0033 listed every open item as text. Three problems came up in use:

- `status --json` sends `blocked_on: []` for an item that waits for nothing. The pane read an empty list as "blocked", so it marked every open item `x` and drew it dim.
- Plan titles are full sentences. In a 40-column pane they pushed the branch and the stale mark of a claim out of view.
- Claude Code draws a plugin's status text as a warning (yellow, with a warning sign). The fallback line put a normal state there, such as `P-3 active · 2 open`.

The refresh was also slow: `status` made two or more git calls for every done item, so a plan with 93 done items took longer than the pane's 10-second limit on a busy computer.

## Decision

1. **The active item comes first,** with who holds it, a progress bar over its Plan steps, its next step and its blocker.
2. **The other items are grouped by what can be done with them:** Ready, To review, Blocked (with the ids each waits for) and Later. Other claims show above them, stale ones first. A title is cut at its first `: ` or ` (`.
3. **Buttons say the words for the person:** Verify and mark done (`mark P-12 done`), Start (`start P-13`, only when no item is active) and Wrap up (`wrap up`). Each submits that prompt, so the agent runs its normal flow and asks what it always asks. A button never runs a whatsnext command or ticks an item itself.
4. **The fallback line is split.** In the terminal the active item is one dim row in the status line, under the output of the person's own status line command. The plugin status text carries only what needs a person: a stale claim or an open message. Outside the terminal, which has no status line, the status text carries both.
5. **`status` makes no git call per done item.** It reports drift without the number of commits. `plan check` and `plan list --json` still count them, once per verified commit.
6. **The session start does not wait for the first refresh.**

## Why

- A prompt keeps one path for each action. A button that ran `plan done` itself would skip the questions of ADR-0003 and ADR-0022.
- A warning color for a normal state teaches people to ignore it.

## Trade-offs and risks

- A button press starts a model turn, so it costs tokens. A direct command would not.
- `$.prompt.submit` with `consent` needs a recent Claude Code. When it fails, a toast names the words to type.
- One more row can show in the person's status line. It goes away when the pane is open or no item is active.
