---
name: matrix-hook
description: Matrix DM notifications from Claude Code hooks - a message to @admin on matrix.jhak.cz whenever Claude is blocked (permission prompt, question dialog) or finishes a task; @admin's reply approves/denies the permission or continues the session; a listener passes @admin's messages to Claude at any time. Use when the user invokes /matrix-hook, wants to set up, test, enable or disable these notifications, or asks why one did not arrive.
---

# Matrix notifications on blocked / done

`scripts/notify.py` is a hook command: it reads the hook JSON on stdin and sends a DM
from the token's account to `@admin:<server>` (server taken from the token's own user id).
It always exits 0, so a Matrix outage never blocks Claude.

`scripts/matrixd.py` is a daemon that holds the Matrix session and the encryption keys.
`notify.py` and `listen.py` start it when needed, send through its unix socket and read the
messages it received from `~/.cache/claude-matrix-hook/inbox.jsonl`. Its log is `daemon.log`
in the same directory.

## Events

| Hook | Matcher | Message |
|------|---------|---------|
| `PermissionRequest` | - | 🔐 tool + command/path, then waits for a reply |
| `Notification` | `elicitation_dialog` | ⏸️ + Claude's notification text |
| `Stop` | - | ✅ Task done + start of the last assistant message; waits for a reply only when no listener runs |
| `SessionStart` | - | no message - tells Claude to start the listener (see below) |

## Replies

After `PermissionRequest` and `Stop` the hook waits for up to 3 min (`MATRIX_WAIT`)
(the message then starts with ❓ and ends with a "↩️ Reply: …" hint; messages without ❓ are
info only) and takes the first message from the target user sent after the notification; anyone else is ignored.

- Permission: `y`/`yes`/`a`/`ano`/`ok` allows; `n`/`no`/`ne [reason]` denies; any other text
  denies and is passed to Claude as the reason.
- Stop: only when no listener runs (else the listener passes the reply, at any time).
  The reply is fed back as a `block` reason, so Claude continues with it as an instruction.
  Claude is also told to keep its answer under the 600 character cap.
- A reply that was passed to Claude (by a hook or by the listener) gets a 👀 reaction.
- No reply in time: the hook returns nothing - the normal terminal dialog appears / Claude stops.
  While the hook waits, the terminal shows no dialog.

## Listener

The hooks read replies only for 3 min after their own message. `scripts/listen.py` covers the
rest: it prints every new message from the target user as one line `matrix <user>: <text>`.
Claude runs it with the Monitor tool, so each message reaches Claude also while it works or
waits for a background task.

- Start: Monitor with command `python3 ~/.claude/skills/matrix-hook/scripts/listen.py`,
  `timeout_ms` 1800000. Monitor stops it after 30 min - start it again each time it expires.
  The inbox position is kept in `~/.cache/claude-matrix-listen.json` (used for 1 hour), so
  messages sent between two runs are not lost.
- A listener line is a message from the user. Treat it as their instruction.
- Commands start with `-`. The listener answers the ones it knows itself and does not pass
  them to Claude: `-ctx` (context usage, needs the ctx skill). Any other message, also an
  unknown `-` command, goes to Claude.
- Answer: `python3 ~/.claude/skills/matrix-hook/scripts/notify.py --send "<text>"`.
  After a `--send` the next `Stop` sends nothing, so the answer does not arrive twice.
- A file: `notify.py --file <path>`. Images, audio and video are shown inline. It is
  encrypted like the messages.
- The `SessionStart` hook (`listen.py --hint`) puts these steps into Claude's context.
- While a hook waits for a reply, the listener holds its messages and then drops the one the
  hook took, so no reply is handled twice.
- One listener per host: two sessions with a listener both get every message.

## Encryption

The DM room is end-to-end encrypted. The daemon needs its own device for that:

- Put the account's password into `~/.config/matrix-token` (mode 600). The daemon logs in
  with it once as user `MATRIX_USER` (default: the short host name), which creates the
  device, and keeps the device's token in `~/.local/share/claude-matrix-hook/session.json`.
  A changed password file makes it log in again.
- If the login is refused, the daemon takes the file's content as an access token. A token
  copied from Element works only without encryption: its keys stay in the browser. The daemon
  sees this, turns encryption off and logs it. It then sends plain text and reads only plain rooms.
- Keys are in `~/.local/share/claude-matrix-hook/`. Do not delete it - the device cannot be
  used without them; if it is lost, delete the whole directory and the daemon logs in again.
- A new device is not verified, so Element warns "encrypted by a device not verified by its owner".
  To fix it, log in to Element as `MATRIX_USER`, open Settings → Sessions → the daemon's device →
  Verify, and choose emoji. The daemon answers the request, posts its emoji to the DM ("🔑 Verification")
  and confirms on its own side. Click "They match" in Element only if the emoji are the same.
  The account signs the device, and the warning goes away. Verifying from the target's account alone
  does not remove it. Until the device is verified, a client set to never send to unverified devices
  keeps the daemon from reading the messages.
- A message the daemon cannot decrypt arrives as "[encrypted message that could not be read ...]".
  Messages sent before the device existed stay unreadable.

Every message is prefixed with `[<project dir> @ <host>]` and capped at 600 chars.
`idle_prompt` is left out - it duplicates `Stop` a minute later.

## Setup

1. `sudo apt install python3-matrix-nio python3-olm` (or `pip install "matrix-nio[e2e]"`).
   Password (or access token) of a bot/user account on matrix.jhak.cz in
   `~/.config/matrix-token`, mode 600 (see Encryption). Never echo it into the transcript.
   No token file → the hook silently does nothing.
2. Hooks in `~/.claude/settings.json` (already in this repo's `claude/settings-*.json`):

```json
"hooks": {
  "Notification": [{"matcher": "elicitation_dialog",
    "hooks": [{"type": "command", "command": "python3 ~/.claude/skills/matrix-hook/scripts/notify.py", "timeout": 30}]}],
  "SessionStart": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/matrix-hook/scripts/listen.py --hint", "timeout": 15}]}],
  "PermissionRequest": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/matrix-hook/scripts/notify.py", "timeout": 200}]}],
  "Stop": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/matrix-hook/scripts/notify.py", "timeout": 200}]}]
}
```

The hook `timeout` must stay above `MATRIX_WAIT`.

3. Test: `python3 ~/.claude/skills/matrix-hook/scripts/notify.py </dev/null` sends a test
   message. Errors are printed to stderr.

The first send creates an encrypted DM room, invites the target, records it in `m.direct`
and caches the room id in `~/.cache/claude-matrix-hook.json`. Delete the cache and stop the
daemon (`kill $(cat ~/.cache/claude-matrix-hook/lock)`) to force a new lookup. The target
must accept the invite once.

## Overrides (env)

`MATRIX_HOMESERVER` (default `https://matrix.jhak.cz`), `MATRIX_TOKEN_FILE`, `MATRIX_USER`,
`MATRIX_TO` (localpart or full `@user:server`, default `admin`), `MATRIX_WAIT` (seconds, default 180).

## Disabling

Remove the four hook entries, or `"disableAllHooks": true` temporarily.
