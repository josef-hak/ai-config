# Matrix kanál k trvale běžícímu Claude Code agentovi

Kontext přenesený z konverzace na Macu (2026-12-11). Pokračuje se na Ubuntu stroji, kde má agent běžet.

## Cíl

Spolehlivý a úsporný kanál přes Matrix (matrix.jhak.cz, DM s `@admin`) k agentovi Claude Code,
který běží pořád. Když je nečinný, čeká na zprávu a nespotřebovává tokeny.

## Výchozí stav repa

- `skills/matrix-hook/scripts/notify.py` - hook pro `PermissionRequest`, `Notification` (`elicitation_dialog`) a `Stop`.
  Pošle DM a u `PermissionRequest` a `Stop` čeká long-pollem `/sync` na odpověď (`MATRIX_WAIT`, default 180 s).
- Odpověď na `Stop` se vrací jako `block` reason, takže Claude pokračuje.
- Hooky jsou zapojené v `claude/settings-agent.json` i `claude/settings-local.json`, timeout 200 s.
- Token v `~/.config/matrix-token` (mode 600), cache místnosti v `~/.cache/claude-matrix-hook.json`.
- Čekání v hooku tokeny nestojí (model neběží), ale po 3 minutách hook skončí a session už nic nevzbudí.

## Rozhodnutí

Zvolená varianta: **daemon jako systemd user služba**, který poslouchá Matrix a na každou zprávu
spustí `claude -p` (s `--resume` pro navázání). Důvody: žádný visící hook, restart řeší systemd,
kontext se řídí explicitně.

Zamítnutá / odložená varianta: prodloužit `MATRIX_WAIT` jen pro `Stop` hook
(`MATRIX_WAIT=604800 python3 .../notify.py`, `timeout` nad tím) a nechat `claude` běžet v tmuxu.
Funguje bez změny kódu, ale závisí na visícím hooku a neověřeném stropu `timeout`.

## Náčrt daemona (nespuštěno, neotestováno)

`skills/matrix-hook/scripts/daemon.py`:

```python
#!/usr/bin/env python3
import json, os, subprocess, time
import notify as n

STATE = os.path.expanduser("~/.cache/claude-matrix-daemon.json")
WORKDIR = os.path.expanduser(os.environ.get("AGENT_DIR", "~/agent"))
# hooky v podřízeném claude nesmí samy čekat na Matrix
ENV = dict(os.environ, MATRIX_TOKEN_FILE="/nonexistent")

token = open(n.TOKEN_FILE).read().strip()
room, sender = n.dm_room(token), n.target_mxid(token)[0]
try:
    st = json.load(open(STATE))
except (OSError, ValueError):
    st = {"since": n.sync(token, room)["next_batch"], "session": None}

while True:
    try:
        r = n.sync(token, room, st["since"], 30000)
    except Exception:
        time.sleep(10)
        continue
    st["since"] = r["next_batch"]
    events = r.get("rooms", {}).get("join", {}).get(room, {}).get("timeline", {}).get("events", [])
    for e in events:
        body = (e.get("content") or {}).get("body", "").strip()
        if e.get("type") != "m.room.message" or e.get("sender") != sender or not body:
            continue
        if body == "/new":
            st["session"] = None
            n.send(token, "🆕 nová session")
            continue
        cmd = ["claude", "-p", body, "--output-format", "json"]
        if st["session"]:
            cmd += ["--resume", st["session"]]
        out = subprocess.run(cmd, cwd=WORKDIR, env=ENV, capture_output=True, text=True)
        try:
            res = json.loads(out.stdout)
            st["session"], text = res["session_id"], res["result"]
        except (ValueError, KeyError):
            text = "❌ " + (out.stderr or out.stdout)[-1000:]
        for i in range(0, len(text), 4000):
            n.send(token, text[i:i + 4000])
    json.dump(st, open(STATE, "w"))
```

`~/.config/systemd/user/claude-matrix.service`:

```ini
[Unit]
Description=Claude Code Matrix agent
After=network-online.target

[Service]
Environment=PATH=%h/.local/bin:/usr/bin:/bin
ExecStart=/usr/bin/python3 %h/.claude/skills/matrix-hook/scripts/daemon.py
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
```

Zapnutí:

```bash
mkdir -p ~/agent
systemctl --user daemon-reload
systemctl --user enable --now claude-matrix
sudo loginctl enable-linger $USER
journalctl --user -u claude-matrix -f
```

## Otevřené body

- **Ověřit náčrt**: tvar výstupu `claude -p --output-format json` (`session_id`, `result`) a chování `--resume` v `-p` režimu.
- **Přihlášení na serveru**: `claude setup-token` a `CLAUDE_CODE_OAUTH_TOKEN` v unitě, pokud tam není prohlížeč.
- **Oprávnění**: v `-p` režimu se nikdo neptá, nepovolený nástroj se zamítne. Rozhodnout, zda stačí allow list
  ze `settings-agent.json`, nebo přidat `--permission-mode`.
- **Více strojů**: pod jedním Claude účtem běží agenti na více strojích. Jedna sdílená DM místnost by znamenala,
  že si daemony (a hooky z interaktivních session) berou zprávy navzájem. Řešení: vlastní místnost na stroj,
  nejlépe i vlastní bot účet (`MATRIX_TOKEN_FILE`, `MATRIX_TO`).
- **Kontext a cena**: session roste s každou zprávou a po vypršení prompt cache (max. 1 h) se platí celá znovu.
  Proto příkaz `/new`; zvážit menší model než `opus[1m]`.
- **Sériové zpracování**: dlouhá úloha blokuje další zprávy a průběh není vidět, jen výsledek.
  Případně poslat potvrzení přijetí zprávy před spuštěním `claude`.
- **Dokumentace**: doplnit sekci do `skills/matrix-hook/SKILL.md` a unit soubor do repa.

## Slabiny `notify.py` (týkají se hookové varianty)

- `wait_reply` nemá retry; síťová chyba ukončí čekání.
- `since` se bere až při `Stop`, zprávy poslané během práce agenta se zahodí.
- Limit 600 znaků uřízne delší odpovědi.
- Nápověda `(%d min)` nedává smysl při dlouhém čekání.

## Preference uživatele

- Odpovídat česky, co nejstručněji, odrážky místo odstavců.
- Minimální změny kódu, krátké komentáře vysvětlující proč.
- Commit zprávy krátké, ve stylu historie repa, bez "Co-Authored-By: Claude".
- Názvy git větví bez lomítka (`/`), dělá to potíže v CI; použít pomlčku (`fix-foo`, ne `fix/foo`).
- Jednat až na pokyn; na otázku jen odpovědět.
