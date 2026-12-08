# Seeds a throwaway repo for the demo tapes: a small app with a plan,
# two items done, one in progress, and yesterday's handoff note.
# Usage: source docs/media/demo-setup.sh   (prints nothing; leaves you in the repo)
W="$PWD/skills/whatsnext/scripts/whatsnext.py"
D="${DEMO_DIR:-/tmp/whatsnext-demo/todo-api}"; rm -rf "$D"; mkdir -p "$D"; cd "$D"
git init -q -b main
mkdir -p app tests
printf 'TODOS = []\n\n\ndef list_todos():\n    return list(TODOS)\n\n\ndef create_todo(title):\n    TODOS.append(title)\n    return title\n' > app/todos.py
printf 'import unittest\nfrom app.todos import list_todos\n\nclass T(unittest.TestCase):\n    def test_list(self):\n        self.assertEqual(list_todos(), [])\n' > tests/test_todos.py
touch app/__init__.py tests/__init__.py
python3 "$W" init >/dev/null
T='`python3 -m unittest discover -s tests`'
python3 "$W" plan add "List todos endpoint" --section Now --done-means "$T" >/dev/null
python3 "$W" plan add "Create todo endpoint" --section Now --done-means "$T" >/dev/null
python3 "$W" plan add "Login page" --done-means "$T" >/dev/null
python3 "$W" plan add "Rate-limit the API" --done-means "$T" >/dev/null
git add -A && git commit -qm "Start todo-api"
python3 "$W" plan start P-1 --branch stay >/dev/null
python3 "$W" plan done P-1 --verify >/dev/null
python3 "$W" plan start P-2 --branch stay >/dev/null
python3 "$W" plan done P-2 --verify >/dev/null
git add -A && git commit -qm "P-1, P-2 done"
python3 "$W" plan start P-3 --branch stay >/dev/null
printf '<form id="login"></form>\n' > app/login.html
python3 "$W" progress next P-3 "Wire the login form to POST /login, then add a login test" >/dev/null
mkdir -p .claude
cat > .claude/settings.json <<'JSON'
{
 "permissions": {
  "allow": [
   "Bash(python3:*)",
   "Bash(wn:*)",
   "Bash(git:*)",
   "Edit",
   "Write"
  ]
 },
 "enabledPlugins": {
  "typescript-lsp@claude-plugins-official": false,
  "frontend-design@claude-plugins-official": false,
  "security-guidance@claude-plugins-official": false,
  "commit-commands@claude-plugins-official": false,
  "claude-code-setup@claude-plugins-official": false,
  "claude-md-management@claude-plugins-official": false,
  "claude-security@claude-plugins-official": false,
  "code-simplifier@claude-plugins-official": false,
  "vercel@claude-plugins-official": false,
  "mattpocock-skills@mattpocock": false,
  "mods@benai-mods": false,
  "rightsize@archid21": false,
  "trim@trim": false,
  "whatsnext@whatsnext": false
 },
 "statusLine": {
  "type": "command",
  "command": "true"
 },
 "effortLevel": "high",
 "remoteControlAtStartup": false,
 "spinnerTipsEnabled": false
}
JSON
cat > docs/project/HANDOFF.md <<'NOTE'
# Handoff
Task: P-3
Written: 2026-12-07T23:58Z
Branch: main
Agent: claude-code

## Goal
Ship the todo-api MVP: list and create endpoints, then login.

## Next action
Wire the login form in app/login.html to POST /login, then add tests/test_login.py.
Verify: `python3 -m unittest discover -s tests`

## State
P-1 (list todos) and P-2 (create todo) done and verified. P-3 started: form markup only.

## Decisions
Store users in a stub list for now; real storage is a later item.
NOTE
git add -A && git commit -qm "P-3: login form markup"
# Load whatsnext from this checkout, not the installed copy, so the GIFs show the current code.
alias claude="command claude --plugin-dir ${W%/skills/*}"
export PS1='$ '
