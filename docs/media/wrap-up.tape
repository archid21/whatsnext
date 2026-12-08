# Records a real Claude Code session: after some work, the user says "wrap up".
# Run from the repo root: vhs docs/media/wrap-up.tape  (first trust /tmp/whatsnext-demo/todo-api once: see docs/media/README.md; about 3 minutes; uses your Claude account)
Output docs/media/wrap-up.gif
Set Shell bash
Set FontSize 16
Set Width 1200
Set Height 700
Set Padding 20
Set Theme "Catppuccin Mocha"
Set TypingSpeed 60ms

Hide
Type "source docs/media/demo-setup.sh"
Enter
Sleep 3s
Type "claude -p 'Do the handoff next action for P-3 and run the tests. Do not mark it done.' >/dev/null && clear"
Enter
Wait+Line@300s /^\$/
Show

Type "claude --continue"
Enter
Sleep 6s
Type "wrap up"
Sleep 500ms
Enter
Wait+Screen@240s /HANDOFF|[Hh]andoff/
Sleep 40s
