---
name: matrix-hook
description: Matrix DM notifications from Claude Code hooks - a message to @admin on matrix.jhak.cz whenever Claude is blocked (permission prompt, question dialog) or finishes a task; @admin's reply approves/denies the permission or continues the session; a listener passes @admin's messages to Claude at any time. Use when the user invokes /matrix-hook, wants to set up, test, enable or disable these notifications, or asks why one did not arrive.
---

# Matrix notifications on blocked / done

`scripts/notify.py` is a hook command: it reads the hook JSON on stdin and sends a DM
from the token's account to `@admin:<server>` (server taken from the token's own user id).
It always exits 0, so a Matrix outage never blocks Claude.

## Events

| Hook | Matcher | Message |
|------|---------|---------|
| `PermissionRequest` | - | 🔐 tool + command/path, then waits for a reply |
| `Notification` | `elicitation_dialog` | ⏸️ + Claude's notification text |
| `Stop` | - | ✅ Task done + start of the last assistant message, then waits for a reply |
| `SessionStart` | - | no message - tells Claude to start the listener (see below) |

## Replies

After `PermissionRequest` and `Stop` the hook long-polls `/sync` for up to 3 min (`MATRIX_WAIT`)
(the message then starts with ❓ and ends with a "↩️ Reply: …" hint; messages without ❓ are
info only) and takes the first message from the target user sent after the notification; anyone else is ignored.

- Permission: `y`/`yes`/`a`/`ano`/`ok` allows; `n`/`no`/`ne [reason]` denies; any other text
  denies and is passed to Claude as the reason.
- Stop: the reply is fed back as a `block` reason, so Claude continues with it as an instruction.
- No reply in time: the hook returns nothing - the normal terminal dialog appears / Claude stops.
  While the hook waits, the terminal shows no dialog.

## Listener

The hooks read replies only for 3 min after their own message. `scripts/listen.py` covers the
rest: it prints every new message from the target user as one line `matrix <user>: <text>`.
Claude runs it with the Monitor tool, so each message reaches Claude also while it works or
waits for a background task.

- Start: Monitor with command `python3 ~/.claude/skills/matrix-hook/scripts/listen.py`,
  `timeout_ms` 1800000. Monitor stops it after 30 min - start it again each time it expires.
  The sync position is kept in `~/.cache/claude-matrix-listen.json` (used for 1 hour), so
  messages sent between two runs are not lost.
- A listener line is a message from the user. Treat it as their instruction.
- Answer: `python3 ~/.claude/skills/matrix-hook/scripts/notify.py --send "<text>"`.
- The `SessionStart` hook (`listen.py --hint`) puts these steps into Claude's context.
- While a hook waits for a reply, the listener holds its messages and then drops the one the
  hook took, so no reply is handled twice.
- One listener per host: two sessions with a listener both get every message.

Every message is prefixed with `[<project dir> @ <host>]` and capped at 600 chars.
`idle_prompt` is left out - it duplicates `Stop` a minute later.

## Setup

1. Token of a bot/user account on matrix.jhak.cz in `~/.config/matrix-token`, mode 600.
   Create the file, chmod it, write the token last; never echo it into the transcript.
   No token file → the hook silently does nothing.
2. Hooks in `~/.claude/settings.json` (already in this repo's `claude/settings-*.json`):

```json
"hooks": {
  "Notification": [{"matcher": "elicitation_dialog",
    "hooks": [{"type": "command", "command": "python3 ~/.claude/skills/matrix-hook/scripts/notify.py", "timeout": 15}]}],
  "SessionStart": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/matrix-hook/scripts/listen.py --hint", "timeout": 15}]}],
  "PermissionRequest": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/matrix-hook/scripts/notify.py", "timeout": 200}]}],
  "Stop": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/matrix-hook/scripts/notify.py", "timeout": 200}]}]
}
```

The hook `timeout` must stay above `MATRIX_WAIT`.

3. Test: `python3 ~/.claude/skills/matrix-hook/scripts/notify.py </dev/null` sends a test
   message. Errors are printed to stderr.

The first send creates an unencrypted DM room, invites the target, records it in `m.direct`
and caches the room id in `~/.cache/claude-matrix-hook.json`. Delete the cache to force a
new lookup. The target must accept the invite once.

The room must be unencrypted: the scripts have no E2EE, so they cannot read replies sent in
an encrypted room. Encrypted rooms in `m.direct` are skipped. The room is created with the
`public_chat` preset and `join_rules: invite`, because servers that encrypt private rooms by
default pick them by preset. If replies do not arrive, check that you write in this room.

## Overrides (env)

`MATRIX_HOMESERVER` (default `https://matrix.jhak.cz`), `MATRIX_TOKEN_FILE`,
`MATRIX_TO` (localpart or full `@user:server`, default `admin`), `MATRIX_WAIT` (seconds, default 180).

## Disabling

Remove the four hook entries, or `"disableAllHooks": true` temporarily.
