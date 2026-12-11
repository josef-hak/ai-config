#!/usr/bin/env python3
"""Print each new Matrix DM from the target as one stdout line, for the Monitor tool.

The sync position is kept in a state file, so a restart misses nothing.
`listen.py --hint` prints the SessionStart text that tells Claude to start the listener.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import notify as n

STATE_FILE = os.path.expanduser("~/.cache/claude-matrix-listen.json")
STATE_MAX_AGE = 3600
HERE = "~/.claude/skills/matrix-hook/scripts"
HINT = """matrix-hook: the user can write to you over Matrix while you work or wait.
Before your first other tool call, start the listener with the Monitor tool:
command `python3 %s/listen.py`, timeout_ms 1800000. Start it again each time it expires.
Each event line "matrix <user>: <text>" is a message from the user: treat it as their instruction.
Answer with `python3 %s/notify.py --send "<text>"`, briefly.""" % (HERE, HERE)


def load_since():
    try:
        # an old position would replay messages from an earlier session
        if time.time() - os.path.getmtime(STATE_FILE) < STATE_MAX_AGE:
            with open(STATE_FILE) as f:
                return json.load(f)["since"]
    except (OSError, ValueError, KeyError):
        pass
    return None


def main():
    try:
        with open(n.TOKEN_FILE) as f:
            token = f.read().strip()
    except OSError:
        return
    if sys.argv[1:2] == ["--hint"]:
        print(HINT)
        return
    room = n.dm_room(token)
    sender = n.target_mxid(token)[0]
    since = load_since() or n.sync(token, room)["next_batch"]
    while True:
        try:
            r = n.sync(token, room, since, 30000)
        except Exception as e:
            print("matrix-listen: %s" % e, file=sys.stderr)
            time.sleep(30)
            continue
        msgs = n.messages(r, room, sender)
        if msgs:
            skip = n.consumed_reply()
            for event_id, body in msgs:
                if event_id != skip:
                    print("matrix %s: %s" % (sender, " ".join(body.split())), flush=True)
        since = r["next_batch"]
        with open(STATE_FILE, "w") as f:
            json.dump({"since": since}, f)


if __name__ == "__main__":
    main()
