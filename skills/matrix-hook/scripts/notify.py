#!/usr/bin/env python3
"""Claude Code hook: send a Matrix DM when Claude is blocked or done.

For PermissionRequest and Stop it then waits for the target's reply and answers the hook
with it. Reads the hook JSON from stdin. Never fails the hook - errors go to stderr, exit 0.
`notify.py --send <text>` sends the text only, `notify.py --file <path>` sends a file or image.

Messages go through the daemon (matrixd.py), which holds the encryption keys. This file
needs only the standard library.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HOMESERVER = os.environ.get("MATRIX_HOMESERVER", "https://matrix.jhak.cz")
TOKEN_FILE = os.path.expanduser(os.environ.get("MATRIX_TOKEN_FILE", "~/.config/matrix-token"))
TO_LOCALPART = os.environ.get("MATRIX_TO", "admin")
CACHE_FILE = os.path.expanduser("~/.cache/claude-matrix-hook.json")
WAIT_FILE = os.path.expanduser("~/.cache/claude-matrix-hook.wait")
SENT_FILE = os.path.expanduser("~/.cache/claude-matrix-hook.sent")
LISTEN_STATE = os.path.expanduser("~/.cache/claude-matrix-listen.json")
RUN_DIR = os.path.expanduser("~/.cache/claude-matrix-hook")
SOCK = RUN_DIR + "/sock"
INBOX = RUN_DIR + "/inbox.jsonl"
LOG = RUN_DIR + "/daemon.log"
MAX_LEN = 600
WAIT = int(os.environ.get("MATRIX_WAIT", "180"))
ALLOW = {"y", "yes", "a", "ano", "ok"}
DENY = {"n", "no", "ne"}


def api(token, method, path, body=None, timeout=5):
    req = urllib.request.Request(
        HOMESERVER + "/_matrix/client/v3" + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def q(s):
    return urllib.parse.quote(s, safe="")


def target_mxid(token):
    me = api(token, "GET", "/account/whoami")["user_id"]
    if TO_LOCALPART.startswith("@"):
        return TO_LOCALPART, me
    # server name may differ from the homeserver host (well-known delegation)
    return "@%s:%s" % (TO_LOCALPART, me.split(":", 1)[1]), me


def dm_room(token):
    try:
        with open(CACHE_FILE) as f:
            cache = json.load(f)
        if cache.get("to") == TO_LOCALPART and cache.get("hs") == HOMESERVER:
            return cache["room_id"]
    except (OSError, ValueError, KeyError):
        pass

    to, me = target_mxid(token)
    direct = {}
    try:
        direct = api(token, "GET", "/user/%s/account_data/m.direct" % q(me))
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    joined = set(api(token, "GET", "/joined_rooms")["joined_rooms"])
    room_id = next((r for r in direct.get(to, []) if r in joined), None)
    if not room_id:
        room_id = api(token, "POST", "/createRoom", {
            "is_direct": True,
            "invite": [to],
            "preset": "trusted_private_chat",
            "initial_state": [{"type": "m.room.encryption",
                               "content": {"algorithm": "m.megolm.v1.aes-sha2"}}],
        })["room_id"]
        direct.setdefault(to, []).append(room_id)
        api(token, "PUT", "/user/%s/account_data/m.direct" % q(me), direct)

    os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
    with open(CACHE_FILE, "w") as f:
        json.dump({"to": TO_LOCALPART, "hs": HOMESERVER, "room_id": room_id}, f)
    return room_id


def build_message(ev):
    name = ev.get("hook_event_name", "")
    project = os.path.basename(ev.get("cwd") or os.getcwd())
    where = "[%s @ %s]" % (project, socket.gethostname().split(".")[0])
    if name == "PermissionRequest":
        inp = ev.get("tool_input") or {}
        detail = inp.get("command") or inp.get("file_path") or inp.get("url") or json.dumps(inp)
        text = "🔐 %s %s: %s" % (where, ev.get("tool_name", "tool"), detail)
    elif name == "Notification":
        kind = ev.get("notification_type", "")
        icon = "🔐" if kind == "permission_prompt" else "⏸️"
        text = "%s %s %s" % (icon, where, ev.get("message", "Claude needs your attention"))
    elif name == "Stop":
        last = (ev.get("last_assistant_message") or "").strip()
        text = "✅ %s Task done" % where
        if last:
            text += "\n\n" + last
    else:
        text = "ℹ️ %s %s" % (where, name or "event")
    return text if len(text) <= MAX_LEN else text[:MAX_LEN - 1] + "…"


def daemon(req, timeout=60):
    """Send one request to the daemon and return its answer. Starts the daemon when needed."""
    deadline = time.time() + 12
    started = False
    while True:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(timeout)
        try:
            s.connect(SOCK)
            break
        except OSError:
            s.close()
            if time.time() > deadline:
                raise RuntimeError("daemon does not start, see " + LOG)
            if not started:
                os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
                with open(LOG, "a") as log:
                    subprocess.Popen(
                        [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "matrixd.py")],
                        stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
                started = True
            time.sleep(0.3)
    with s:
        s.sendall(json.dumps(req).encode() + b"\n")
        r = json.loads(s.makefile().readline() or '{"error": "daemon closed the connection, see %s"}' % LOG)
    if "error" in r:
        raise RuntimeError(r["error"])
    return r


def send(text):
    daemon({"send": text})


def react(event_id):
    """Mark a message with 👀 so the user sees that Claude got it."""
    try:
        daemon({"react": event_id})
    except Exception as e:
        print("matrix-hook: %s" % e, file=sys.stderr)


def listener_runs():
    """listen.py writes its state file at least once a minute."""
    try:
        return time.time() - os.path.getmtime(LISTEN_STATE) < 180
    except OSError:
        return False


def inbox_pos():
    try:
        return os.path.getsize(INBOX)
    except OSError:
        return 0


def read_inbox(pos):
    """Messages the daemon received after byte position pos: ([{id, body}], new pos)."""
    msgs = []
    try:
        with open(INBOX, "rb") as f:
            f.seek(pos)
            for line in f:
                if not line.endswith(b"\n"):
                    break
                pos += len(line)
                msgs.append(json.loads(line))
    except OSError:
        pass
    return msgs, pos


def wait_reply(pos):
    """First message after inbox position pos, or None after WAIT seconds."""
    deadline = time.time() + WAIT
    while time.time() < deadline:
        msgs, pos = read_inbox(pos)
        if msgs:
            return msgs[0]
        time.sleep(0.5)
    return None


def set_wait(state):
    os.makedirs(os.path.dirname(WAIT_FILE), exist_ok=True)
    with open(WAIT_FILE, "w") as f:
        json.dump(state, f)


def consumed_reply():
    """Block while a hook waits for a reply, then return the event id it took.

    listen.py calls this so a reply read by the hook is not reported twice.
    """
    while True:
        try:
            with open(WAIT_FILE) as f:
                state = json.load(f)
            fresh = time.time() - os.path.getmtime(WAIT_FILE) < WAIT + 30
        except (OSError, ValueError):
            return None
        if not (state.get("waiting") and fresh):
            return state.get("consumed")
        time.sleep(0.5)


def decide(name, reply):
    if name == "Stop":
        return {"decision": "block", "reason": "Reply from the user via Matrix: %s\n"
                "Your answer is sent to Matrix and cut at %d characters: keep it shorter." % (reply, MAX_LEN)}
    word, _, rest = reply.partition(" ")
    word = word.lower().rstrip(".!,")
    if word in ALLOW:
        decision = {"behavior": "allow"}
    else:
        # anything that is not a plain yes is a deny; free text is passed to Claude as the reason
        msg = rest.strip() if word in DENY else reply
        decision = {"behavior": "deny", "message": msg or "Denied by the user via Matrix"}
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}


def main():
    if not os.path.exists(TOKEN_FILE):
        return
    if sys.argv[1:2] == ["--file"]:
        daemon({"file": os.path.abspath(sys.argv[2])})
        return
    if sys.argv[1:2] == ["--send"]:
        send(" ".join(sys.argv[2:]))
        open(SENT_FILE, "w").close()
        return
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    ev = json.loads(raw) if raw.strip() else {"hook_event_name": "Test", "cwd": os.getcwd()}
    name = ev.get("hook_event_name")
    if name == "Stop" and os.path.exists(SENT_FILE):
        # Claude already answered on Matrix in this turn, do not send it twice
        os.remove(SENT_FILE)
        return
    text = build_message(ev)
    # with a listener the user can answer at any time, so Stop does not wait
    if name not in ("PermissionRequest", "Stop") or (name == "Stop" and listener_runs()):
        send(text)
        return
    hint = "y / n [reason]" if name == "PermissionRequest" else "a reply continues the session"
    # ❓ up front marks messages that wait for an answer; the rest are info only
    text = "❓ %s\n\n↩️ Reply: %s (%d min)" % (text, hint, WAIT // 60)
    reply = None
    set_wait({"waiting": True})
    try:
        # take the inbox position before sending so older messages are never read as the answer
        pos = inbox_pos()
        send(text)
        reply = wait_reply(pos)
    finally:
        set_wait({"consumed": reply["id"] if reply else None})
    if reply:
        react(reply["id"])
        print(json.dumps(decide(name, reply["body"])))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("matrix-hook: %s" % e, file=sys.stderr)
    sys.exit(0)
