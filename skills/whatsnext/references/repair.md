# Correct, undo or review an item

| The user says, or you see | Run |
|---|---|
| "reopen P-13" | `plan reopen P-13 --reason "<the user's reason>"` (optional `--done-means '<new check>'`): unchecks it, moves its evidence to `## History`, and a fresh `plan done` is needed. Ask for the reason if the user gave none |
| "roll back P-12", "undo P-12" | `plan rollback P-12`. It exits 4 up to twice: put the `dirty` question first (`--dirty stash\|commit\|cancel`, stash recommended), then the `rollback` question (`--yes`); run the same command again with each answer. Never run `git reset`, `git checkout .` or `git clean` by hand for this: rollback keeps uncommitted work and picks reset or revert itself ([ADR-0029](../../../docs/decisions/ADR-0029-checkpoints-and-rollback.md)) |
| "approve P-13", "P-13 looks good" | `plan review P-13`: only for an item `awaiting review`, and only after the person approves in chat. "reject P-13 because …" → `plan review P-13 --reject "<their reason>"`; the item is open again and needs a fresh `--verify` |
| "keep working on P-12" (a stale item) | `plan keep P-12` |
| "put P-12 back" (a stale item) | Update its progress file first, then `plan put-back P-12 --saved` |
| `plan check` says "P-12 is done but still claimed" | `plan put-back P-12` (removes only the claim; the item and its progress file stay done) |
| a drift note shows (a `Warning:` in `status`, a line on the Claude Code band, or hook output: "N files changed outside P-12 (…). Add them to P-12 …, or plan them as new work?") | Ask the user once which answer fits, then run it. Add the files to the item: `progress stamp <id> --files a,b` (it replaces the `Files:` line and clears the note). Plan them as new work: use plan from a goal, then `progress drift-dismiss`. Ignore it: `progress drift-dismiss`. The note never blocks and is not shown again for the same files (ADR-0028). `plan.driftNote off` turns it off |
| "how long did P-12 take?", "plan report" | `plan report [P-12 ...]` (`--json` for data): one line per item with a journal: elapsed time, turns, sessions, compacts, commits and verify attempts, from journal facts only. Sessions counts ended sessions, so say it is an estimate |
