---
name: ctx
description: Report exactly how full the context window of the current Claude Code session is, in tokens and percent. Use when the user invokes /ctx, asks how full the context is, or sends the Matrix command -ctx.
---

# Context usage

`python3 ~/.claude/skills/ctx/scripts/ctx.py` prints one line, for example:

    ctx: 214 424 tokens, 21 % of 1 000 000 (claude-fable-5-2, agent-workspace)

Run it and give the user that line. Do not estimate the number yourself.

- The number is the input of the last assistant message in the session transcript
  (`~/.claude/projects/<project>/<session>.jsonl`): new, cached and cache-written tokens.
  It is what the context held at that message; the current turn adds a little.
- Without an argument the script takes the transcript that changed last. With several
  sessions running at once pass the right transcript path as the argument.
- The transcript does not say how big the window is. The percent uses `CTX_WINDOW`
  (default 1000000) - set it to the real window of the model.

## From Matrix

With the matrix-hook listener running, the message `-ctx` is answered by the listener
itself with this line. Claude is not woken up and uses no tokens for it.
