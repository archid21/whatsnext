# Set up and change whatsnext

| The user says, or you see | Run |
|---|---|
| "set up whatsnext in this repo" (git only) | `init --dry-run`, show the plan, then `init` on the user's OK. `init --undo` removes only the `AGENTS.md` block |
| "set up the hooks for Codex, Gemini CLI or Cursor" | `install-hooks [--agent codex\|gemini\|cursor] --dry-run`, show the diff, then run it without `--dry-run` on the user's OK; `--undo` removes only whatsnext's entries; tell the user to trust Codex hooks in `/hooks` |
| "show my settings" | `config show` |
| "turn on / change a whatsnext setting for me" | `config set --user <key> <value>` (for example `plan.staleAfter 2h`). It refuses an unknown key or a bad value (exit 2) and prints the effective value. Never edit the user file by hand |

## MCP tools (no shell)

An agent with no shell can use `whatsnext mcp`, a stdio MCP server, instead of the `wn` commands. Its tools `status`, `next`, `start`, `done` and `wrap_up` take typed arguments (`start` takes the answer flags as fields: `branch`, `dirty`, `current`, ...) and return the same JSON as `status --json`, `plan next --json`, `plan start --json`, `plan done --json` and `wrap-up-instructions`. Follow the same flows: a result with `ask` is a question to put to the user before calling again. `done` with `verify: true` (or `verify_part`, exact text) runs only the item's own done-means command. `start` cannot set a done means: when the item has none, ask the user to set it with the CLI.

## Hooks and the journal (Claude Code)

`hooks/hooks.json` runs these events:

- Session start, after `/clear` and after compaction: prints the resume note.
- Plan shown and approved, and the next prompt's mode: plan capture.
- The exact prompt `wrap up`: prints the instructions that write the handoff note (ADR-0008). The Stop hook then records the `session.wrapup` event and a `wrap-up` journal line.
- At Stop after a `wrap up`: also writes `.whatsnext/sessions/<session>.handoff.json` (the note's SHA-256). The resume note's `Handoff:` line says "read it first" only for a note this session or the active task wrote, and its `Next` line shows the newer of the confirmed Next and the handoff's Next (`Next (confirmed <UTC>)` or `Next (handoff <UTC>)`).
- Stop, PreCompact and SessionEnd: add one line to `docs/project/progress/journal/<task-id>.md` (time, event, commit, branch, dirty file count, files changed). No model call.

## Codex support

The same `wrap up`, plan and progress commands work in Codex. Run `install-hooks --user` for the checkout install, then review changed hooks in Codex Settings > Hooks (desktop) or `/hooks` (CLI). Session start includes forked chats; Stop, PreCompact, SessionEnd and Interrupt record facts. Compaction saves the latest request and reloads it through the resume note; Codex ignores PreCompact text. `doctor` separates installed hooks from per-agent runtime observations. Unverified means no evidence has been observed, not success. Claude-only features are the tip band, idle wrap-up and compact-summary comparison.
