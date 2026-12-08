# Demo media

- `whats-next.gif`: a new Claude Code session asks "what's next?".
- `wrap-up.gif`: after some work, the user says "wrap up".
- `social-preview.png`: GitHub social preview (1280x640), from `social-preview.html`.

Both GIFs are real Claude Code sessions in a throwaway repo that `demo-setup.sh` seeds at `/tmp/whatsnext-demo/todo-api`.

## Record again

1. Once per machine, trust the demo folder (it pre-approves python3, wn, git and edits there):
   `bash -c 'source docs/media/demo-setup.sh && claude'`, choose "Yes, I trust this folder", then exit.
2. From the repo root: `vhs docs/media/whats-next.tape` and `vhs docs/media/wrap-up.tape` (about 5 minutes; uses your Claude account).
