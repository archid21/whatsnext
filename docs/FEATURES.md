# Features

Every whatsnext feature: what it is, how it works and what it gives you.

Current release: 0.8.1

**Since** is the release that added the feature. `Unreleased` means it is on `main` but not in a release yet.

## Update this file at each release

1. Add a row for each new feature, with **Since** set to `Unreleased`, when the feature lands.
2. At release, change every `Unreleased` to the new version (for example `0.3`), and set `Current release:` above to the version in `.claude-plugin/plugin.json`.
3. Run `python3 -m unittest tests.test_features`. It fails when `Current release:` is not the plugin version, or when no row has that version's **Since**.

## Plan

| Feature | How it works | Value | Since |
|---|---|---|---|
| Plan checklist | `PLAN.md` in the repository is a checklist of items with ids such as `P-13`. "what's next?" (`plan next`) shows the first open item that is not blocked. | Every agent and every session reads one list of work, so nobody has to re-explain what is left. | 0.1 |
| Start an item | "start P-13" (`plan start`) asks about takeover, done means, uncommitted changes, work in progress and the branch, then claims the item. | Work starts with the goal and the finish line written down. | 0.1 |
| Claims | `plan start` writes a claim file. It is created with O_EXCL and a per-item lock, so of two agents asking at once only one gets the item. A released claim stays released. | Two agents never take the same item on one machine. | 0.3 |
| Edit the plan | "add an item", "drop P-16", "move P-14 to Later" (`plan add`, `plan drop`, `plan move`). | Change the plan by asking, without hand-editing Markdown. | 0.2 |
| Import a plan | Reads any spec or task file and writes its steps as `PLAN.md` items. | Start from the plan you already have. | 0.2 |
| Permanent ids | `plan drop` records the id as retired in `PLAN.md`; `plan add` never reuses it. | An id in a commit, note or journal always means one item. | 0.3 |
| Plan check | `plan check` finds items ticked without evidence, verified items with newer commits, and blocked-by cycles. `plan next` says why nothing is ready. | Problems in the plan show up before they waste a session. | 0.1 (cycles: 0.3) |
| Status in one call | `whatsnext status` (`--json`) returns the current item, the handoff and whether to read it first, the ready items and every warning. | "What's next?" and "where did we leave off?" take one command, and the answer is the same for every agent. | 0.3 |
| Parallel sessions in one folder | When another session has an item in progress in this checkout, Start asks: new worktree (recommended) or stay with a warning. Claims and the active task belong to a session. `plan.concurrentStart` saves the answer; "always worktree" is offered after two equal answers. | Two chats in one folder no longer take over each other's item or mix commits by accident. | 0.3 |
| Run all steps | At start, choose to run every step of the item, then verify and mark it done. "run the ready plan items" approves a named set of items. | Hand over a whole item or batch and come back to a result. | 0.2 |
| Edit and reopen an item | `plan edit` changes an item's text and keeps its id. `plan reopen` unticks a done item and keeps the old evidence in the progress file; if "done means" changed, a fresh check is required. | You can fix a plan item or redo finished work without losing its history. | 0.4 |
| Done, not merged | `plan check` prints `done, not merged` for a ticked item whose branch is not merged into `main` (`git branch --merged`). | A ticked item whose code never reached `main` does not go unnoticed. | 0.4 |
| Tracker sync | `plan import --from beads` or `--from github` reads ready items with your own `bd` or `gh` and adds them after your OK, keeping the tracker id. When such an item is done, `plan close-tracker` closes it there after you say yes. | Beads or GitHub Issues keep working; whatsnext adds the proven check-off and the handoff. | 0.5 |
| Plan from a goal | "plan this: <goal>" drafts items with a done means each, reuses open items that overlap, shows the list and asks Next, Now or Later before `plan add`. | An idea becomes checkable work without editing the plan by hand. | 0.5 |
| Item overview | When items are offered, each gets a short overview: what it is, how it will work, impact and importance. | You can pick without asking what an item is. | 0.5 |
| Checkpoints and rollback | `plan start` saves the start commit; `plan rollback <id>` resets or reverts after asking and never drops uncommitted work. | An item that went wrong is undone exactly and safely, in any agent. | 0.5 |
| Run ready items in parallel | One session per ready item, each claimed first and in its own worktree, up to `plan.fanOutCap` (default 4). Codex gets a numbered list of commands instead. See ADR-0032. | Several ready items move at once without two agents taking one item. | 0.7 |
| Plan side panel | Claude Code only. A pane beside the chat shows open items, the active item and claims; `status --json` adds `open` and `claims`. See ADR-0033. | Who has what is always visible. | 0.7 |
| Plan pane actions | Claude Code only. The pane shows the active item with a step progress bar and its next step, groups the rest as Ready, To review, Blocked and Later, and has buttons for Verify and mark done, Start and Wrap up. A button submits the same words you would type. See ADR-0039. | See what to do next and do it with one press. | Unreleased |

## Check off

| Feature | How it works | Value | Since |
|---|---|---|---|
| Mark done with proof | `plan done P-13 --verify` runs the item's saved test command from the project root. Exit 0 ticks the item; any other result leaves it open and journals the last 20 output lines. | "Done" means a command passed, not that an agent said so. | 0.1 |
| Stricter verify | A command other than the saved one needs an approved `--override-reason`, recorded with the evidence. Matching keeps shell semantics. | An agent cannot swap in an easier test. | 0.2 |
| Manual check-off | `--evidence "<text>"` ticks an item no command can check. It shows as `done*`. | Manual checks are allowed but never look like verified ones. | 0.1 |
| Code state on verify | The evidence records the commit; `plan check` flags the item after new commits. | You know when a check-off is stale. | 0.1 |
| Human review | An item with `review: required` in `PLAN.md` is not ticked when its check passes. The run is recorded, `plan list` shows `awaiting review`, and `plan review <id>` ticks it (or `--reject "<reason>"` reopens it). See ADR-0022. | Work a person must look at (a UI, copy, a design) is not ticked on a passing test alone. | 0.4 |
| Reuse a passing run | `plan test <id>` runs the saved check without ticking. `plan done --verify` reuses a passing run of the same command on the same code (newer than `plan.reuseRunMax`, default 60 minutes); `--fresh` always runs it. See ADR-0023. | A 6 to 8 minute suite runs once, not twice, on the same code. | 0.4 |
| Drift note | At turn end, files changed outside the claimed item's scope give one note (band in Claude Code, hook message in Codex and Gemini CLI, `status` everywhere). Never a block. | The record stays about the claimed item, or you know when it is not. | 0.5 |
| Broken is not failed | A verify that could not run (exit 126 or 127, or a timeout) is journaled as `verify broken`, apart from `verify failed`; `plan report` counts them apart. | A missing tool is not mistaken for failing code. | 0.6 |

## Save and resume

| Feature | How it works | Value | Since |
|---|---|---|---|
| Wrap up | The prompt `wrap up` makes the agent write goal, next action, decisions, constraints and blockers to `docs/project/HANDOFF.md`. In Claude Code the reply ends with one line saying to choose above the prompt: Compact and continue here, or Copy for new session. | One prompt saves where you are before you step away. | 0.1 (ending: 0.3) |
| Resume note | At session start, after `/clear` and after a compact, a note of at most 1,200 characters gives done, next, a test command and what changed since. It warns when the note is over 7 days old. | A new session starts where the last one stopped. | 0.1 |
| Session-aware handoff | A handoff is used only by the session that wrote it or the task it names; any other note is marked as another session's. | Two agents in one repository do not read each other's notes as their own. | 0.1 |
| Recent handoff steers a new session | With no active task, a handoff from the last 24 hours with `Task: none` adds its goal and next action to the resume note. | A fresh session picks up loose work, not only plan items. | 0.3 |
| Own handoff after /clear | The handoff note has a `Branch:` line. A `Task: none` note from this branch, written within `plan.staleAfter`, says "read it first" even after `/clear` gives a new session id. | After `/clear` you get your own last note back, not a "another session's note" pointer. | 0.3 |
| Repeat the latest request | After a compact, the resume note repeats your latest request; `plan next` puts work in progress in this checkout first. | The agent keeps doing what you asked, not what the summary guessed. | 0.2 |
| Smart compact | `compact-instructions` builds the `/compact` text from the handoff; `--json` gives a one-line `compact_line` for other plugins. | The compact keeps your goal and decisions. | 0.1 |
| Auto wrap-up | Opt-in. After 45 idle minutes, the handoff is saved before Claude Code's own idle compact. | No lost context when you forget to wrap up. | 0.2 |
| Resume one task | `progress resume <id>` prints the resume note for one task from its newest handoff: branch, unfinished step and changes since. | Pick up a named task, not only the active one. | 0.4 |
| Start fresh after wrap-up | After `wrap up`, the band above the prompt offers **Compact and continue here**, **Copy for new session** and **Not now**. Copy puts a continue prompt on your clipboard to paste into a new session in this project. See ADR-0026. | Start a clean session in one click without losing where you were. | 0.4 |
| Fresh-start hand-off | `fresh-instructions --session <id> --json` prints the handoff state and the texts to start fresh, read-only. Other plugins (rightsize) call it. See ADR-0025. | Another plugin can offer "wrap up and start fresh" without duplicating whatsnext's rules. | 0.4 |
| Compact keeps the summary | The PostCompact hook saves the compact summary. Plan steps approved in a question are saved too, so the resume note can say `summary kept N of M steps`. | You can see how much of the plan survived a compact. | 0.4 |
| Richer handoff | `HANDOFF.md` gains Files, Links and Skills sections filled from the session's tool calls, with no model call. | The next session sees what was read, created and used. | 0.4 |
| Takeover is not plan approval | When a plan was only shown, `status` and the resume note say to ask before running its steps. | A new agent does not run a plan you never approved. | 0.5 |
| Handoff checks | Wrap-up ends State with `Check:` lines (HEAD, branch, clean, or `run` a command). `status` re-checks the git facts: VERIFIED, STALE or BROKEN. `run` checks need `handoff verify --run-checks`. | A resume shows at once when the note is out of date. | 0.6 |
| Settled list | Wrap-up adds a `## Settled` section; new lines (dropped, use, expected) go to `docs/project/SETTLED.md` without duplicates, each with its source. The resume note shows them. See ADR-0036. | Later sessions do not retry a dropped approach or chase expected behavior. | 0.7 |
| Approvals block | Wrap-up adds a `## Approvals` section of `can`, `ask` and `limit` lines; a rule kept elsewhere is a link. Warnings for a limit with no reason, a copied rule and a broken link. The resume note shows only `ask` and `limit` lines. See ADR-0037. | The next agent knows what needs your OK without a stale copy of your rules. | 0.8 |
| Not checked and trust order | `## State` may end with `Not checked:` lines and a `Trust order:` line; a warning when a claim is both checked and not checked; the resume note shows up to 3. See ADR-0038. | The next agent does not treat a guess as a fact. | 0.8 |
| Late plan approval | `progress capture --status approved` replaces a "used without approval" mark and records `Approved after use:`. See ADR-0006. | Your OK is recorded even when the hook marked the plan first. | 0.8 |
| Handoff from a transcript | `handoff from-transcript <file.jsonl> --prepare` prints a helper prompt with the trimmed chat and repo facts; `--write` checks the note and saves it as the handoff. No model call inside whatsnext. See ADR-0035. | A handoff for a session that ended without a wrap-up. | 0.7 |

## Progress and history

| Feature | How it works | Value | Since |
|---|---|---|---|
| Task progress files | One file per task in `docs/project/progress/`: goal, what is done, the exact next step, with a trust mark (`confirmed`, `auto`, `facts`). | Each task carries its own state; a guess never replaces a confirmed next step. | 0.1 |
| Facts journal | Stop, PreCompact and SessionEnd hooks add one line per event: time, commit, branch, dirty files, files changed. No model call. | A free, exact record of what happened in each session. | 0.1 |
| Plan capture | A plan-mode plan is stored word for word in `docs/project/plans/`, with up to 20 steps in the progress file. | The approved plan survives the session. | 0.1 |
| Session file pruning | SessionStart removes a session's state files once none has changed for 14 days. | `.whatsnext/sessions/` does not grow forever. | 0.3 |
| PR description | `progress pr-body <id>` prints a PR description from the progress file: goal, done steps, decisions and verify evidence. No model call. | A PR body from recorded facts, not from memory. | 0.4 |
| Plan report | `plan report` prints one line per item from its journal: time, turns, sessions, compacts, commits and verify attempts. | See what each item cost. | 0.5 |
| Who wrote it | Journal lines carry `agent=<name>` and handoffs an `Agent:` header; `status` and `plan report` show it. | See which agent did the work. | 0.6 |

## Setup and agents

| Feature | How it works | Value | Since |
|---|---|---|---|
| Init | `whatsnext init` creates `PLAN.md`, `.whatsnext/`, one `.gitignore` line and one marked `AGENTS.md` block. `--dry-run` and `--undo` are available. | Set up in one command, with a small, reversible footprint. | 0.1 |
| Settings | `config show` and `config set --user`, checked against a schema. | Change behavior safely; unknown keys are refused. | 0.1 |
| Codex hooks | `install-hooks` adds the hooks to Codex and links the skill. | The same plan and notes work in Codex. | 0.1 |
| Codex continuity | `wrap up`, forked chats, interruptions and session end work in Codex. | Switch agents without losing the thread. | 0.2 |
| Doctor | `doctor` shows which hooks each agent has configured and which it has actually run. | Find a broken setup in one command. | 0.2 |
| Welcome table | The first session after install shows what whatsnext does; `/whatsnext-welcome` shows it again. | New users learn the three phrases at once. | 0.2 |
| Tips | Claude Code only. A band above the prompt teaches `wrap up`, `what's next?` and `mark P-13 done`, one tip at a time. | Users learn by doing, without reading docs. | 0.2 |
| Star ask | Claude Code only. Once, at a turn end after the first verified `mark done`, the tip band asks for a GitHub star if `gh` says you have not starred whatsnext. **Star on GitHub** stars it with your `gh` sign-in, or opens the page; **No thanks** hides it for good. It is also the last tip **Next tip** reaches. With rightsize installed, one ask covers both (`~/.config/archid21/stars.json`, ADR-0021). | Asks once, at a calm moment, and never nags. | 0.3.1 |
| Any agent, three tiers | Files for every agent, instructions through `AGENTS.md` and `SKILL.md`, hooks where the agent has them. Hook-free agents run `wn status` at start and `wn wrap-up-instructions` on wrap up. | whatsnext works in agents with no hooks. | 0.5 |
| `wn` command | `install-hooks --wn link` puts `wn` on the PATH. | One short command in every agent. | 0.5 |
| Gemini CLI and Cursor hooks | `install-hooks --agent gemini` or `--agent cursor` maps each agent's events to whatsnext's. Cursor is not live-checked yet. | The resume note and journal in more agents. | 0.5 |
| Doctor per agent | `doctor` prints one line per agent with its hooks and what was observed. | See at a glance which agents are set up. | 0.5 |
| Install backups | `install-hooks` copies each file to `~/.config/whatsnext/backups/` before it changes it; `--undo` restores the exact bytes when the file is unchanged since. | Undo never damages your settings. | 0.6 |
| Rules preset | `rules` = light, standard or strict sets the rule switches at once (ADR-0031); a key you set yourself wins; `config show` names the preset. | Fewer rules, or more, with one setting. | 0.6 |
| Agent messages | `message send`, `list`, `answer` and `close` keep one file per message in the shared git folder; `status --json` lists open ones. A message is data, never permission. See ADR-0034. | Agents ask each other, or you, without a chat between them. | 0.7 |
| MCP server | `whatsnext mcp` serves `status`, `next`, `start`, `done` and `wrap_up` over stdio. Add it to your agent's MCP config. | Agents with no shell can use whatsnext. | 0.7 |
