#!/usr/bin/env python3
"""Daemon that owns the Matrix session of the matrix-hook skill.

Only one process may use the encryption keys, so notify.py and listen.py do not talk to
the server themselves:
- they send through the unix socket SOCK: {"send": text}, {"file": path}, {"react": event id} or {"ping": 1},
  one JSON line each way
- the daemon appends each message from the target user to INBOX, one JSON line each

notify.py starts the daemon when it is needed. Needs matrix-nio with e2e support.
"""
import asyncio
import fcntl
import hashlib
import json
import mimetypes
import os
import socket
import sys
import time
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import notify as n

STORE_DIR = os.path.expanduser("~/.local/share/claude-matrix-hook")
SESSION_FILE = STORE_DIR + "/session.json"
LOCK = n.RUN_DIR + "/lock"
USER = os.environ.get("MATRIX_USER") or socket.gethostname().split(".")[0]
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


def session():
    """Access token to use. The token file holds the account password or an access token.

    With a password the daemon logs in once and keeps the token of its own device.
    An access token copied from Element also works, but without encryption.
    """
    with open(n.TOKEN_FILE) as f:
        secret = f.read().strip()
    digest = hashlib.sha256(secret.encode()).hexdigest()
    try:
        with open(SESSION_FILE) as f:
            saved = json.load(f)
        if saved["secret"] == digest:
            return saved["token"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        r = n.api(None, "POST", "/login", {
            "type": "m.login.password",
            "identifier": {"type": "m.id.user", "user": USER},
            "password": secret,
            "initial_device_display_name": "claude-matrix-hook @ " + socket.gethostname().split(".")[0],
        })
    except urllib.error.HTTPError as e:
        if e.code not in (400, 401, 403):
            raise
        return secret  # not a password, so it is an access token
    fd = os.open(SESSION_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"secret": digest, "token": r["access_token"]}, f)
    log("logged in as %s, new device %s" % (r["user_id"], r["device_id"]))
    return r["access_token"]


async def run():
    from nio import AsyncClient, AsyncClientConfig, MegolmEvent, RoomMessageText, RoomSendResponse, SyncError, UploadResponse

    os.makedirs(STORE_DIR, mode=0o700, exist_ok=True)
    token = session()
    who = n.api(token, "GET", "/account/whoami")
    user, device = who["user_id"], who["device_id"]
    room = n.dm_room(token)
    target = n.target_mxid(token)[0]
    e2ee = own_keys(token, user, device)
    if not e2ee:
        log("device %s has keys of another client - encryption is off, see SKILL.md, Encryption" % device)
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

    async def send_file(path):
        """Upload a file (encrypted when the room is) and send it; media are shown inline."""
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        encrypt = e2ee and client.rooms[room].encrypted
        with open(path, "rb") as f:
            up, keys = await client.upload(f, content_type=mime, filename=os.path.basename(path),
                                           encrypt=encrypt, filesize=os.path.getsize(path))
        if not isinstance(up, UploadResponse):
            raise RuntimeError(str(up))
        kind = mime.split("/")[0]
        content = {"msgtype": "m." + kind if kind in ("image", "audio", "video") else "m.file",
                   "body": os.path.basename(path),
                   "info": {"mimetype": mime, "size": os.path.getsize(path)}}
        if encrypt:
            content["file"] = {"url": up.content_uri, **keys}
        else:
            content["url"] = up.content_uri
        r = await client.room_send(room, "m.room.message", content, ignore_unverified_devices=True)
        if not isinstance(r, RoomSendResponse):
            raise RuntimeError(str(r))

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
            if "file" in req:
                await send_file(req["file"])
            if "react" in req:
                await client.room_send(room, "m.reaction", {"m.relates_to": {
                    "rel_type": "m.annotation", "event_id": req["react"], "key": "👀"}},
                    ignore_unverified_devices=True)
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


def main():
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
