"""Read the WaterH bottle over Bluetooth from this PC and upload the sips to the server.

Fallback for the phone reader (waterh-widget): same steps, same server endpoint.
connect -> bottle info -> read sips -> save them in data/pending.json -> ack (the bottle deletes them)
-> fix the bottle clock if it drifted -> upload to POST /bottle -> show Garmin's total on the bottle.

The bottle takes one connection at a time, so when the phone is connected this run just finds
nothing and tries again next time. Both readers ack only what they saved, so no sip is lost,
and the server ignores replays.

    python reader.py              one sync (what the scheduled task runs)
    python reader.py --read-only  connect and print what is on the bottle; changes nothing
    python reader.py --upload     only retry uploading sips waiting in data/pending.json
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import msvcrt
import os
import sys
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

import requests

import pending
import protocol as p

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
QUEUE = DATA / "pending.json"
CONFIG = HERE / "reader.env"

SCAN_TIMEOUT_S = 15
CONNECT_TIMEOUT_S = 20
SIP_TIMEOUT_S = 20
MAX_DRIFT = timedelta(seconds=60)    # the WaterH app leaves the clock alone; we reset it past this
HTTP_TIMEOUT_S = 20

log = logging.getLogger("bottle")


class BottleError(Exception):
    pass


def load_config(need_server: bool = True) -> dict:
    cfg = {}
    if CONFIG.exists():
        for line in CONFIG.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    for k in ("SERVER_URL", "SYNC_KEY", "BOTTLE_MAC"):
        cfg[k] = os.environ.get(k, cfg.get(k, ""))
    needed = ("SERVER_URL", "SYNC_KEY", "BOTTLE_MAC") if need_server else ("BOTTLE_MAC",)
    missing = [k for k in needed if not cfg[k]]
    if missing:
        log.error("missing %s in %s (copy reader.env.example)", ", ".join(missing), CONFIG)
        sys.exit(2)
    cfg["SERVER_URL"] = cfg["SERVER_URL"].rstrip("/")
    return cfg


# --- server ---------------------------------------------------------------------

def upload(cfg: dict) -> str:
    """Uploads every queued sip; returns a short note for the result line."""
    queued = pending.load(QUEUE)
    if not queued:
        return ""
    try:
        r = requests.post(f"{cfg['SERVER_URL']}/bottle", params={"key": cfg["SYNC_KEY"]},
                          json=pending.body(queued), timeout=HTTP_TIMEOUT_S)
        if r.status_code != 200:
            return f" · {len(queued)} waiting (server {r.status_code}: {r.text[:120].strip()})"
        resp = r.json()
    except (requests.RequestException, ValueError) as e:
        return f" · {len(queued)} waiting ({type(e).__name__})"
    pending.remove(QUEUE, queued)
    note = f" · uploaded {len(queued)} ({resp.get('new')} new)"
    if (resp.get("sync") or {}).get("ok") is False:
        note += ", Garmin sync failed"
    return note


def garmin_today_ml(cfg: dict) -> int | None:
    try:
        r = requests.get(f"{cfg['SERVER_URL']}/status", params={"key": cfg["SYNC_KEY"]}, timeout=HTTP_TIMEOUT_S)
        ml = r.json().get("intake_ml") if r.status_code == 200 else None
        return ml if isinstance(ml, int) and 0 <= ml <= 0xFFFF else None
    except (requests.RequestException, ValueError):
        return None


def fmt_drift(d: timedelta) -> str:
    s = int(d.total_seconds())
    return f"bottle {abs(s)} s {'fast' if s >= 0 else 'slow'}"


# --- bottle ---------------------------------------------------------------------

async def session(cfg: dict, read_only: bool) -> str:
    from bleak import BleakClient, BleakScanner   # imported here so the tests need no Bluetooth

    mac = cfg["BOTTLE_MAC"].upper()
    device = await BleakScanner.find_device_by_address(mac, timeout=SCAN_TIMEOUT_S)
    if device is None:
        raise BottleError("bottle not reachable (out of range, asleep, or the phone is connected)")

    packets: asyncio.Queue[bytes] = asyncio.Queue()

    def on_notify(_char, data: bytearray) -> None:
        log.debug("<< %s", bytes(data).hex(" "))
        packets.put_nowait(bytes(data))

    async def send(cmd: bytes) -> None:
        log.debug(">> %s", cmd.hex(" "))
        await client.write_gatt_char(p.CHAR_WRITE, cmd, response=False)

    async def next_packet(timeout: float) -> bytes | None:
        try:
            return await asyncio.wait_for(packets.get(), timeout)
        except asyncio.TimeoutError:
            return None

    async with BleakClient(device, timeout=CONNECT_TIMEOUT_S) as client:
        log.debug("connected, mtu %s", client.mtu_size)
        await client.start_notify(p.CHAR_NOTIFY, on_notify)
        # The bottle ignores a command sent right as notifications go on (seen on the phone).
        await asyncio.sleep(0.5)

        # 1. bottle info (battery, clock, today counter)
        info = None
        for attempt in (1, 2):
            await send(p.cmd_bottle_info())
            deadline = asyncio.get_running_loop().time() + 2
            while info is None and (left := deadline - asyncio.get_running_loop().time()) > 0:
                pkt = await next_packet(left)
                if pkt is None:
                    break
                info = p.parse_info(pkt)
            if info:
                break
            log.debug("no bottle-info reply (try %d)", attempt)
        now = datetime.now().replace(microsecond=0)
        clock_drift = p.drift(info.clock, now) if info and info.clock else timedelta(0)
        log.debug("info %s, %s", info, fmt_drift(clock_drift))

        # 2. sips
        await send(p.cmd_request_sips())
        asm = p.SipAssembler()
        available = None
        try:
            async with asyncio.timeout(SIP_TIMEOUT_S):
                while not asm.complete:
                    # Stop after a quiet spell once the dump has started (or "no data" came).
                    pkt = await next_packet(1.5 if asm.started else 4)
                    if pkt is None:
                        break
                    if available is None:
                        available = p.parse_sips_available(pkt)
                    if available is False:
                        break
                    asm.offer(pkt)
        except TimeoutError:
            pass
        raw = asm.sips()
        log.debug("sips: available=%s started=%s complete=%s records=%d",
                  available, asm.started, asm.complete, len(raw))
        sips = [p.correct(s, clock_drift, now) for s in raw]

        if read_only:
            lines = [f"bottle: battery {info.battery_pct}% · clock {info.clock} ({fmt_drift(clock_drift)}) · "
                     f"counter {info.today_ml} ml · goal {info.goal_ml} ml" if info else "bottle: no info reply"]
            lines += [f"  {s.time:%Y-%m-%d %H:%M:%S}  {s.ml:4d} ml   (bottle time {r.time})"
                      for s, r in zip(sips, raw)]
            lines.append(f"{len(sips)} sip(s) on the bottle; nothing acked, nothing changed")
            return "\n".join(lines)

        # 3. save, then ack exactly what was parsed
        if raw:
            pending.add(QUEUE, sips)
            await send(p.cmd_ack_sips(asm.record_bytes))
            await asyncio.sleep(0.3)

        # 4. clock: records are corrected already; fix the bottle for next time
        clock_fixed = info is None or info.clock is None or abs(clock_drift) > MAX_DRIFT
        if clock_fixed:
            await send(p.cmd_set_clock(datetime.now()))
            await asyncio.sleep(0.3)

        # 5. upload while still connected, then show Garmin's total (bottle + coffee) on the bottle
        note = await asyncio.to_thread(upload, cfg)
        show = await asyncio.to_thread(garmin_today_ml, cfg)
        if show is not None:
            await send(p.cmd_display_today(show))
            await asyncio.sleep(0.3)

    line = f"{len(raw)} new sip{'' if len(raw) == 1 else 's'}"
    if info is None:
        line += " · ⚠ bottle didn't answer"
    else:
        line += f" · battery {info.battery_pct}%"
    if clock_fixed:
        line += " · clock set"
    return line + note


# --- main -----------------------------------------------------------------------

def setup_logging(verbose: bool) -> None:
    DATA.mkdir(exist_ok=True)
    fh = RotatingFileHandler(DATA / "reader.log", maxBytes=512_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    fh.setLevel(logging.DEBUG if verbose else logging.INFO)
    sh = logging.StreamHandler()
    sh.setLevel(logging.DEBUG if verbose else logging.INFO)
    log.setLevel(logging.DEBUG)
    log.addHandler(fh)
    if sys.stderr is not None:          # pythonw has no console
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        log.addHandler(sh)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--read-only", action="store_true", help="print what is on the bottle; ack and change nothing")
    ap.add_argument("--upload", action="store_true", help="only upload sips waiting in data/pending.json")
    ap.add_argument("-v", "--verbose", action="store_true", help="log every Bluetooth packet")
    args = ap.parse_args()
    setup_logging(args.verbose)
    cfg = load_config(need_server=not args.read_only)

    # One run at a time: they share the queue and the bottle takes one connection.
    lock = open(DATA / "reader.lock", "a+")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        log.info("another run is busy; skipped")
        return 0

    if args.upload:
        log.info("upload only%s", upload(cfg) or " · nothing waiting")
        return 0
    try:
        log.info(asyncio.run(session(cfg, args.read_only)))
        return 0
    except BottleError as e:
        # Not reachable is normal (bottle elsewhere, or the phone has it); still try leftovers.
        log.info("%s%s", e, "" if args.read_only else upload(cfg))
        return 0 if not args.read_only else 1
    except Exception as e:
        log.exception("failed: %s: %s%s", type(e).__name__, e, "" if args.read_only else upload(cfg))
        return 2


if __name__ == "__main__":
    sys.exit(main())
