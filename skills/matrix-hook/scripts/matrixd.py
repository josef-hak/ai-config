#!/usr/bin/env python3
"""Daemon that owns the Matrix session of the matrix-hook skill.

Only one process may use the encryption keys, so notify.py and listen.py do not talk to
the server themselves:
- they send through the unix socket SOCK: {"send": text} or {"ping": 1}, one JSON line each way
- the daemon appends each message from the target user to INBOX, one JSON line each

notify.py starts the daemon when it is needed. Needs matrix-nio with e2e support.
`matrixd.py --login` creates the daemon's own device and stores its token.
"""
import asyncio
import fcntl
import getpass
import json
import os
import signal
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import notify as n

STORE_DIR = os.path.expanduser("~/.local/share/claude-matrix-hook")
LOCK = n.RUN_DIR + "/lock"
# after a restart the server sends again what came while the daemon was down; skip old ones
MAX_AGE = 600
UNREADABLE = "[encrypted message that could not be read - see SKILL.md, Encryption]"


def log(msg):
    print(time.strftime("%F %T"), msg, flush=True)


def own_keys(token, user, device):
    """False when the device already has keys of another client (token copied from Element)."""
    if os.path.exists(os.path.join(STORE_DIR, "%s_%s.db" % (user, device))):
        return True
    keys = n.api(token, "POST", "/keys/query", {"device_keys": {user: [device]}})
    return device not in keys["device_keys"].get(user, {})


async def run():
    from nio import AsyncClient, AsyncClientConfig, MegolmEvent, RoomMessageText, RoomSendResponse, SyncError

    with open(n.TOKEN_FILE) as f:
        token = f.read().strip()
    who = n.api(token, "GET", "/account/whoami")
    user, device = who["user_id"], who["device_id"]
    room = n.dm_room(token)
    target = n.target_mxid(token)[0]
    e2ee = own_keys(token, user, device)
    if not e2ee:
        log("device %s has keys of another client - encryption is off, run matrixd.py --login" % device)
    os.makedirs(STORE_DIR, mode=0o700, exist_ok=True)
    client = AsyncClient(n.HOMESERVER, user, device_id=device, store_path=STORE_DIR,
                         config=AsyncClientConfig(encryption_enabled=e2ee, store_sync_tokens=e2ee))
    client.restore_login(user, device, token)
    if e2ee and client.should_upload_keys:
        await client.keys_upload()
    # without a saved position the first sync returns old messages
    min_ts = time.time() - MAX_AGE if client.next_batch else time.time()
    ready = asyncio.Event()

    async def on_message(mroom, event):
        if mroom.room_id != room or event.sender != target:
            return
        if event.server_timestamp / 1000 < min_ts:
            return
        body = event.body.strip() if isinstance(event, RoomMessageText) else UNREADABLE
        if body:
            with open(n.INBOX, "a") as f:
                f.write(json.dumps({"id": event.event_id, "body": body}) + "\n")

    async def handle(reader, writer):
        try:
            req = json.loads(await reader.readline())
            await ready.wait()
            if "send" in req:
                r = await client.room_send(room, "m.room.message",
                                           {"msgtype": "m.text", "body": req["send"]},
                                           ignore_unverified_devices=True)
                if not isinstance(r, RoomSendResponse):
                    raise RuntimeError(str(r))
            resp = {"ok": True, "target": target, "e2ee": e2ee}
        except Exception as e:
            log("request failed: %r" % e)
            resp = {"error": str(e) or repr(e)}
        writer.write(json.dumps(resp).encode() + b"\n")
        await writer.drain()
        writer.close()

    client.add_event_callback(on_message, (RoomMessageText, MegolmEvent))
    if os.path.exists(n.SOCK):
        os.remove(n.SOCK)
    await asyncio.start_unix_server(handle, path=n.SOCK)
    os.chmod(n.SOCK, 0o600)
    # full state: the room members are needed to encrypt
    r = await client.sync(timeout=0, full_state=True)
    if isinstance(r, SyncError):
        raise RuntimeError("first sync failed: %s" % r)
    log("ready: %s %s room %s e2ee=%s" % (user, device, room, e2ee))
    ready.set()
    while True:
        try:
            await client.sync_forever(timeout=30000)
        except Exception as e:
            log("sync failed: %r" % e)
            await asyncio.sleep(10)


def login():
    """Create an own device for the daemon. An access token copied from Element will not do:
    its keys stay in the browser."""
    default = ""
    try:
        with open(n.TOKEN_FILE) as f:
            default = n.api(f.read().strip(), "GET", "/account/whoami")["user_id"]
    except Exception:
        pass
    user = input("Matrix user id [%s]: " % default).strip() or default
    r = n.api(None, "POST", "/login", {
        "type": "m.login.password",
        "identifier": {"type": "m.id.user", "user": user},
        "password": getpass.getpass("Password: "),
        "initial_device_display_name": "claude-matrix-hook @ " + socket.gethostname().split(".")[0],
    })
    fd = os.open(n.TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(r["access_token"] + "\n")
    try:
        with open(LOCK) as f:
            os.kill(int(f.read()), signal.SIGTERM)
    except (OSError, ValueError):
        pass
    print("Logged in as %s, device %s. Token saved to %s." % (r["user_id"], r["device_id"], n.TOKEN_FILE))


def main():
    if sys.argv[1:2] == ["--login"]:
        return login()
    os.makedirs(n.RUN_DIR, mode=0o700, exist_ok=True)
    lock = open(LOCK, "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # another daemon runs
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()
    try:
        asyncio.run(run())
    except Exception as e:
        log("fatal: %r" % e)
        sys.exit(1)


if __name__ == "__main__":
    main()
