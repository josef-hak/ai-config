#!/usr/bin/env python3
"""Print each new Matrix DM from the target as one stdout line, for the Monitor tool.

The daemon (matrixd.py) receives the messages; this script follows its inbox file.
The inbox position is kept in a state file, so a restart misses nothing.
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
Answer with `python3 %s/notify.py --send "<text>"`, in at most %d characters.""" % (HERE, HERE, n.MAX_LEN)


def load_pos():
    try:
        # an old position would replay messages from an earlier session
        if time.time() - os.path.getmtime(STATE_FILE) < STATE_MAX_AGE:
            with open(STATE_FILE) as f:
                pos = json.load(f)["pos"]
            if pos <= n.inbox_pos():
                return pos
    except (OSError, ValueError, KeyError):
        pass
    return n.inbox_pos()


def main():
    if not os.path.exists(n.TOKEN_FILE):
        return
    if sys.argv[1:2] == ["--hint"]:
        print(HINT)
        return
    sender = n.daemon({"ping": 1})["target"]
    pos = load_pos()
    checked = 0
    while True:
        msgs, pos = n.read_inbox(pos)
        if msgs:
            skip = n.consumed_reply()
            for m in msgs:
                if m["id"] != skip:
                    print("matrix %s: %s" % (sender, " ".join(m["body"].split())), flush=True)
                    n.react(m["id"])
        if msgs or time.time() - checked > 60:
            checked = time.time()
            with open(STATE_FILE, "w") as f:
                json.dump({"pos": pos}, f)
            try:
                n.daemon({"ping": 1})  # starts the daemon again if it died
            except Exception as e:
                print("matrix-listen: %s" % e, file=sys.stderr)
        time.sleep(1)


if __name__ == "__main__":
    main()
