# Hand-over

Full setup (token capture, Garmin bootstrap, endpoints): [README.md](../README.md).

## Architecture

```mermaid
flowchart LR
  BOT["WaterH bottle"] -->|BLE| APP["WaterH app"] --> WC["WaterH cloud<br/>api.waterh.com (private API)"]
  subgraph bbox[Home server  - Docker, container waterh-garmin]
    SVC["app.py: hourly scheduler + HTTP :8000<br/>/sync /status /add /set_manual /last_manual"]
    TOK[("data/garmin_tokens.json<br/>self-refreshing")]
    LED[("manual-intake ledger")]
  end
  GC["Garmin Connect<br/>hydration log"]
  WID["waterh-widget (Android)"]
  HB["health-brief nap.py<br/>(/last_manual: last coffee)"]
  WC -->|today's total| SVC
  SVC -->|write the difference only| GC
  SVC <--> TOK
  SVC <--> LED
  WID -->|SYNC_KEY| SVC
  HB --> SVC
```

## Runbook

| Task | Who | Command |
|---|---|---|
| Dry run | anyone | `python3 waterh_to_garmin.py --dry-run` |
| Tests | anyone | `.venv/bin/python -m pytest -q` (Windows: `.venv\Scripts\python`); Garmin and WaterH are faked |
| Switch to the bottle as the source | user, any time | uninstall the WaterH app; `/sync` once; `.env`: `WATER_SOURCE=bottle`; `docker compose up -d --build` |
| Update | user, on the server | `cd <clone> && git pull && docker compose up -d --build` |
| Logs | user | `docker compose logs -f` |
| Manual sync | phone | `http://<server>:8000/sync?key=<SYNC_KEY>` |
| Garmin token lost/expired | user | redo README Part B (browser ticket → `garmin_bootstrap.py`), copy token into `data/` |

| Symptom | Cause | Fix |
|---|---|---|
| Garmin 429 for days | password login used | Never use it; bootstrap from a browser ticket |
| Garmin lags actual sips | bottle hasn't synced to the phone app | sync the app |
| Token refresh fails | refresh token unused for >30 days | re-bootstrap |

## Decisions

- **2026-12-13** Bottle mode keeps its own "already pushed" baseline per day (`bottle:<date>` in `sync_state.json`).
  On a day the cloud already synced, bottle sips are added on top (the sources hold different sips), so switching
  mid-day loses nothing. With no state at all it stays conservative (never assumes Garmin lacks the water).
  Supersedes the "switch at midnight" rule from earlier the same day.

- **2026-12-14** PC fallback reader (`pc_reader/`, Python + bleak, Windows scheduled task every 15 min) on the
  desktop: same cycle and endpoint as the phone. bbox has no Bluetooth adapter, so it can't be the fallback.
  Both readers may run: one connection at a time, ack only after saving, server dedupes on (ts, ml).

- **2026-12-13** Read the bottle directly over BLE (protocol: [BLE_PROTOCOL.md](BLE_PROTOCOL.md)); the phone reader
  posts sips to `POST /bottle`, stored in `bottle_sips.db` next to the token, keyed on (timestamp, ml).
  `WATER_SOURCE=bottle|cloud` picks the daily-total source for the unchanged delta sync. Cloud stays the default
  until the phone reader is proven.

- **2026-08-20** Widget goal = Garmin's `goalInML` (it already includes sweat loss).
- **2026-08-19** Delta-based sync with a server-side manual-intake ledger, so manual adds (coffee) are never absorbed
  into the bottle total; reconcile yesterday each run.
- **2026-08-19** Never Garmin's password login; durable token from a one-time browser service ticket; `curl_cffi` to pass
  Cloudflare TLS fingerprinting.

## Assumptions

| Assumption | If it breaks |
|---|---|
| WaterH private endpoints and OAuth client id/secret stay valid | recapture (Part A) |
| Garmin's hydration endpoints and the mobile SSO ticket flow keep working | re-research |
| The service runs at least monthly so the refresh token rolls | re-bootstrap |
| `SYNC_KEY` is shared with the widget and health-brief (`waterh_key`) | 401 |
