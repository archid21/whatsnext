# Records a real Claude Code session: a new chat asks "what's next?".
# Run from the repo root: vhs docs/media/whats-next.tape  (first trust /tmp/whatsnext-demo/todo-api once: see docs/media/README.md; about 2 minutes; uses your Claude account)
Output docs/media/whats-next.gif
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
Type "clear"
Enter
Sleep 1s
Show

Type "claude"
Enter
Sleep 6s
Type "what's next?"
Sleep 500ms
Enter
Wait+Screen@180s /POST|login/
Sleep 25s
