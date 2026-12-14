# PC fallback reader

Reads the WaterH bottle over Bluetooth from a Windows PC and uploads the sips to the server's
`POST /bottle`, the same way the phone widget does (protocol: [../docs/BLE_PROTOCOL.md](../docs/BLE_PROTOCOL.md)).
Use it when the phone is away, flat, or not reading the bottle.

Each run: connect → bottle info → read sips → **save them in `data/pending.json`** → ack (the bottle
deletes them) → fix the bottle clock if it is >60 s off → upload → show Garmin's total on the bottle.
Anything that fails to upload waits in `data/pending.json` and goes up next run.

**Running next to the phone is safe.** The bottle takes one connection at a time: while the phone has it,
this run finds nothing and tries again later. Each reader acks only sips it has already saved, and the
server ignores sips it has seen. The WaterH app must still stay uninstalled (it acks without our server knowing).

Needs: a BLE-capable Bluetooth adapter, the bottle within ~10 m, Python 3.13.

## Set up

```powershell
cd D:\PROJECTS\SOFTWARE\waterh_to_garmin\pc_reader
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy reader.env.example reader.env     # then set SYNC_KEY (same as the server's .env)
.venv\Scripts\python.exe reader.py --read-only   # look only: acks and changes nothing
.venv\Scripts\python.exe reader.py               # one real sync
powershell -ExecutionPolicy Bypass -File install-task.ps1   # every 15 min while logged in
```

Remove the task: `powershell -ExecutionPolicy Bypass -File install-task.ps1 -Remove`.

## Files

| File | What |
|---|---|
| `reader.py` | one sync; `--read-only`, `--upload` (retry the queue only), `-v` (log every packet) |
| `protocol.py` | packets and parsing, no Bluetooth (port of the phone's `BottleProtocol.kt`) |
| `pending.py` | the on-disk queue of sips not yet confirmed by the server |
| `reader.env` | `SERVER_URL`, `SYNC_KEY`, `BOTTLE_MAC` — not in git |
| `data/reader.log` | one line per run (rotates at 0.5 MB); `data/pending.json` the queue |

Tests: `.venv\Scripts\python.exe -m pytest tests` (real captured bottle bytes).
