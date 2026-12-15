# WaterH bottle — Bluetooth LE protocol notes

Goal: read sips straight from the bottle over BLE, so the WaterH app and cloud are no longer in the path
(see the plan in [HANDOVER.md](HANDOVER.md)).

## Source and confidence

- **Primary source:** [jacek-marchwicki/water](https://github.com/jacek-marchwicki/water) — `protocol.md` and
  `collector/collector.py` (read 2026-12-12, last push 2026-11-01). Recovered by decompiling `com.waterh`
  with jadx and confirmed against a WaterH-Boost-24oz with a working Python/bleak collector.
  Its README says MIT, but the repo has no LICENSE file. We use the facts only and copy no code.
- **Our own inference** is marked *(inferred)*: the packet framing below, derived by checking every
  known command against it.
- **Not yet checked on our bottle.** See [Verification](#verification-on-our-bottle).

| Fact | Confidence |
|---|---|
| UUIDs, commands, sip-record layout | High (APK + live hardware in the source project) |
| Ack semantics (which records an ack deletes) | Medium: the source acks the full count and never a partial one |
| Framing (TLV) | Inferred, consistent with every known command |
| Our model / firmware | Unknown until the first capture |

## Hardware and connection

- TI CC2541 BLE SoC acting as a BLE↔UART bridge (FCC ID `2A8K8WHB001`).
- **Open GATT:** no pairing, bonding or PIN. Advertised name starts with `WaterH`.
- **One central at a time** (typical for CC2541). While the WaterH app is connected, the bottle does not
  advertise and we can't connect, and the reverse is also true. So the WaterH app must be stopped or uninstalled.

| Service | Characteristic | Properties | Use |
|---|---|---|---|
| `0000ffe0-0000-1000-8000-00805f9b34fb` | `0000ffe4-…` | notify | bottle → us |
| `0000ffe5-0000-1000-8000-00805f9b34fb` | `0000ffe9-…` | write without response | us → bottle |
| `00010203-0405-0607-0809-0a0b0c0d1912` | `…2b12` | write | OTA firmware — **never touch** |

## Framing *(inferred)*

Every packet, in both directions:

```
[magic: 2 ASCII bytes] [length: uint16 BE = bytes that follow] [TLV]...
TLV = [len: 1 byte = tag + value] [tag: 1 byte] [value: len-1 bytes]
```

| Magic | Hex | Meaning *(inferred)* | Direction |
|---|---|---|---|
| `GT` | `47 54` | get: the body is a bare tag being requested | us → bottle |
| `PT` | `50 54` | put: set a value / sip-log data | both |
| `RP` | `52 50` | reply / ack | both |
| `RT` | `52 54` | unsolicited report (sensor change) | bottle → us |

Check: `50 54 00 14 | 03 05 gggg | 07 03 YYMMDDhhmmss | 07 26 rrrrrrrrrrrr`: length `0x14` = 20 = 4 + 8 + 8. ✓
This also explains the source's "model byte". The `00 27` / `00 31` in the bottle-data reply is the **payload
length** (Boost 39 bytes, Vita 49 bytes, because Vita has more sensors), so byte 4 is the TLV length and byte 5 is the tag.
Multi-byte numbers are big-endian. Times are local wall-clock bytes `YY(+2000) MM DD hh mm ss`, with no time zone.

## Tags

| Tag | Name | Value |
|---|---|---|
| `ff` | bottle info | (request only) |
| `06` | sip log | records (see below); in an `RP` from us, value = bytes acknowledged (uint16) |
| `03` | clock | `YY MM DD hh mm ss` |
| `04` | today's total for the display | ml, uint16 |
| `05` | daily goal | ml, uint16 |
| `26` | reminder schedule | `type wakeH wakeM sleepH sleepM intervalMin` (type 00 off / 01 periodic / 02 smart) |
| `1c` | registration / storage | `01` register, `05` wipe all offline data |
| `1d` | flash LED | `01` |
| `fb` | reminder LED | `mode R G B` |
| `a1` / `a6` | recalibrate full / empty | `01` |
| `01` `02` `08` `17` `28` | (RT) temperature °C / battery % / water volume / charging / TDS | 1–2 bytes |

## Commands we need

Only these. Everything else (LED, recalibrate, register, wipe, OTA) stays out of our code.

| Step | Hex written to `ffe9` | Effect | Destructive? |
|---|---|---|---|
| Bottle info | `47 54 00 01 ff` | `RP` reply: battery (byte 6), bottle clock (bytes 9–14), firmware (25–26), charging (31) | no |
| Set clock + goal + reminder | `50 54 00 14 03 05 {goal} 07 03 {time} 07 26 {reminder}` | `RP` echoing goal + reminder, clock status `00` = OK (confirmed 2026-12-15); blue LED blink | no (overwrites reminder: send back the bytes read from bottle info) |
| Set clock only | `50 54 00 08 07 03 {time}` | no blink expected; check this on our bottle | no |
| Request sip log | `47 54 00 01 06` | `RP … 06 01` (has data) or `… 06 00` (empty), then `PT` packets | no (replays until acked) |
| **Ack sip log** | `52 50 00 04 03 06 {bytes:uint16}` | deletes acknowledged records from the bottle | **yes** |
| Display total | `50 54 00 04 03 04 {ml:uint16}` | the bottle screen shows % of goal | no |

`{goal}` example: 2500 ml → `09 c4`.

## Sip log

The `PT` reply is split over as many notifications as the MTU needs. With a large MTU all records can
arrive in one (confirmed: 6 records in one 86-byte notification). With the default 23-byte MTU expect one
record per notification *(inferred)*:

```
first:         50 54 [total payload len u16] [len = 1 + 13·n] 06 [13-byte record]...
continuation:  [len] 06 [13-byte record]...
```

The total length in bytes 2–3 tells us when the dump is complete. **Use it, not a fixed timeout**
(the source waits a fixed 2 + 4 s, which can cut off a large backlog).

Record, 13 bytes:

| Offset | Size | Field |
|---|---|---|
| 0–5 | 6 | local time `YY MM DD hh mm ss` |
| 6 | 2 | **intake ml (this sip)**, uint16 BE |
| 8 | 2 | TDS (`00 00` on Boost) |
| 10 | 1 | status, seen as `01` |
| 11 | 1 | battery % at sip time |
| 12 | 1 | padding `00` |

Storage: 48 records seen in one dump; capacity ~500 is a guess. Unacked records are replayed on every sync.
Once full, the oldest are lost.

## Sync cycle for our reader

1. Scan for name `WaterH*` (or the saved MAC), connect, enable notifications on `ffe4`.
2. **Bottle info.** Battery state; compare the bottle clock with the phone clock.
3. If the clock is off by more than ~2 min, or invalid (after a dead battery), **set the clock** (and goal).
4. **Request sip log.** Collect `PT` until the declared length has arrived.
5. **Save every record locally first** (key: timestamp + ml, so replays are skipped as duplicates).
6. **Ack** exactly the bytes that are saved. Only after step 5 has committed.
7. Upload to the server; keep a local queue until the server confirms, so nothing is lost when offline.
8. Push **today's Garmin total (bottle + coffee)** with the display command, so the bottle screen matches Garmin.
9. Disconnect (so the bottle advertises again), sleep, repeat. *Or stay connected for live `RT` updates. Decide when building.*

## Gotchas

- **Losing data on ack.** Ack only what is stored. If the ack covers more than was received, those sips are gone
  for good. Unknown: whether a partial ack deletes the oldest N bytes. Avoid partial acks until we check.
- **Fighting over the connection with the WaterH app.** The app also syncs and acks in the background. Whoever acks first
  gets the sips and the other never sees them. Run only one of the two.
- **Switch-over day.** The cloud has the sips the WaterH app took off the bottle; the bottle keeps the rest, which our
  reader gets. They don't overlap, so on the switch day the server adds the bottle sips on top of the cloud amount
  (separate `bottle:<date>` baseline in `sync_state.json`). Steps: uninstall the WaterH app, run one last cloud
  `/sync` (catches what the app uploaded since the last hourly run), then set `WATER_SOURCE=bottle`. Any time of day.
- **Bottle clock.** Records use the bottle's clock, not ours. After a battery drain the clock can reset (year `00`).
  Reject records with an impossible date, or place them at the time received.
- **Sip size is the bottle's estimate** from the water-level sensor. Refills are not sips. This matches what the app shows.
- **Settings write blinks the LED.** Send it only when something changed, not every cycle.
- **BlueZ (Linux / Pi only).** A stale connection stops the bottle from advertising. `bluetoothctl remove <MAC>` before
  reconnecting. Not an issue on Android, but there call `gatt.close()` after every session.

## How this plugs into waterh_to_garmin

The existing logic already handles "daily total in → write only the increase to Garmin" (`sync_day`, `sync_state.json`).
So the bottle path only swaps the *source*:

- New `POST /bottle` (SYNC_KEY) takes sip records and stores them, skipping duplicates by (timestamp, ml).
- `bottle_daily_ml()` = sum of stored sips per local day → feeds `sync_day()` instead of `waterh_daily_ml()`.
- Run a sync right after each upload (not just hourly), so Garmin is up to date within seconds of the bottle syncing.
- `/status` already returns the Garmin intake and goal → the reader uses them for the bottle display/goal.

## Verification on our bottle

Read-only first. Nothing below deletes data. Phone: **nRF Connect for Mobile** (Nordic).

1. Force-stop the WaterH app (Settings → Apps → WaterH → Force stop) so it isn't holding the connection.
2. nRF Connect → Scan → filter `WaterH` → **note the MAC** → Connect.
3. Check that services `FFE0` (char `FFE4` notify) and `FFE5` (char `FFE9` write) are present.
4. On `FFE4` tap the notify (triple-arrow) icon.
5. On `FFE9` tap the up-arrow, choose **Byte array**, write type **Without response**:
   - `47540001FF` → expect a notification starting `52 50 00 27` (Boost) or `52 50 00 31` (Vita).
     Write down the whole hex: battery = byte 6, clock = bytes 9–14, firmware = bytes 25–26.
   - Take a sip, then `4754000106` → expect `52 50 … 06 01` followed by `50 54 …` packets; check that the
     newest record's time and ml match the sip.
   - **Do not** send the ack (`525000…`). Without it the WaterH app still gets those sips later.
6. nRF Connect menu → **Save log** / share, and keep the hex for reference.

Optional, to confirm the app's own command order on our firmware: Developer options → **Enable Bluetooth HCI snoop log**,
toggle Bluetooth, sync with the WaterH app, `adb bugreport`, open `btsnoop_hci.log` in Wireshark with the filter `btatt`.

Answers to record here after the check:

- [x] Device: name `WATERH-…OST-32OZ` (Boost 32 oz), MAC `A4:C1:38:3A:4A:D7`. Services `ffe0`/`ffe5`/OTA as
  listed; `ffe4` is **notify + read**. Version field (tag `10`) = `0071 000d`.
- [x] Sip records decode as in the table (2026-12-13 capture, see below).
- [x] Bottle clock is **~9 min fast** (bottle-info reply below).

### Bottle info 2026-12-13 (reply to `47 54 00 01 ff`)

Decodes fully as TLVs: 3+8+4+4+6+3+8+3 = 39 = `0x27`. **The framing is confirmed.**

```
52 50 00 27
02 02 62                    tag 02 battery        98 %
07 03 1a 0c 0d 0c 1f 06     tag 03 clock          2026-12-13 12:31:06 (phone: 12:22 → bottle ~9 min fast)
03 04 02 f1                 tag 04 today total    753 ml (the bottle's own counter)
03 05 07 9e                 tag 05 daily goal     1950 ml
05 10 00 71 00 0d           tag 10 version?       0x0071, 0x000d (the source's "firmware at bytes 25-26")
02 17 00                    tag 17 charging       0 = not charging
07 26 00 09 00 0c 00 3c     tag 26 reminder       off, 09:00–12:00, every 60 min
02 2a 00                    tag 2a ?              0 (unknown)
```

The source's fixed byte offsets (battery 6, clock 9–14, firmware 25–26, charging 31) are just where these TLVs land.
**Parse by tag instead**, so a different firmware or model can't shift the fields.

Open question: the bottle's today total (753 ml) is 95 ml more than the sum of the stored sips (658 ml). Either a sip
was taken between the two reads, or the bottle counts sips the WaterH app already acked. Compare with the WaterH app.

Follow-up: the WaterH app (slow to connect again) then showed **783 ml** after a few more sips (≈ 753 + 30), so the
app agrees with the bottle's counter, not with the 658 ml from the stored sips.

**Resolved (app sip list, 12:26 phone time):** the app also lists 79 ml at 01:55 and 16 ml at 01:56 = **95 ml**. The
app had already synced and acked those during the night, so they were gone from the bottle's storage.

- **Tag `04` (today total) counts every sip of the day, including acked ones.** Acking clears storage, not the counter.
  So it's a reliable whole-day check.
- **The app shows the bottle's timestamps unchanged** (a sip at "12:34" while the phone said 12:26) and doesn't fix
  the ~9 min drift on sync. Our reader should do better: set the clock when it drifts.

**Design consequence:** sips stay the source of truth (they carry a date, so day boundaries and missed syncs work).
The reader also reads tag `04` and logs a warning if the sum of the day's sips differs from it.
- [ ] Does the clock-only write work, and does it blink?
- [ ] Ack: after a full ack, does a second request return `06 00`? (test only once the reader is the only consumer)

### Capture 2026-12-13 (nRF Connect, Android)

`ffe4` notification, one packet:

```
50 54 00 50 4f 06  1a0c0d09121b 00b5 0000 01 62 00
                   1a0c0d091223 002d 0000 01 62 00
                   1a0c0d0b021e 0084 0000 01 62 00
                   1a0c0d0b2513 0081 0000 01 62 00
                   1a0c0d0c0c1b 0071 0000 01 62 00
                   1a0c0d0c1810 003a 0000 01 62 00
```

| Bottle time | ml |
|---|---|
| 2026-12-13 09:18:27 | 181 |
| 09:18:35 | 45 |
| 11:02:30 | 132 |
| 11:37:19 | 129 |
| 12:12:27 | 113 |
| 12:24:16 | 58 |
| **total** | **658** |

What this confirms or corrects:

- **Framing confirmed:** total length `0x0050` = 80 = everything after the length field; TLV length `0x4f` = 79 =
  tag + 6 × 13. So the TLV length byte is `1 + 13·n`, not `13·n` as the source says.
- **One packet can hold many records.** nRF Connect negotiated a larger MTU, so all 6 records came in one 86-byte
  notification. Don't assume one record per packet: parse by the declared length.
- Byte 10 = `01`, byte 11 = `0x62` = 98 % battery, byte 12 = `00`: as documented.
- **Bottle clock looks ~8–10 min fast:** the last sip is stamped 12:24:16, but the screenshot showing it was taken at
  12:16 phone time. Confirm with the bottle-info clock bytes. If confirmed, the reader must set the clock.
- The whole day was still on the bottle at 12:16 (the first sip was at 09:18), so the WaterH app had not synced it
  since the morning. That's the unreliability this project is about.

### Set clock + goal + reminder 2026-12-15 (widget 1.9.0, our bottle)

```
>> 50 54 00 14 03 05 07 d0 07 03 1a 0c 0f 0c 3b 1e 07 26 00 09 00 0c 00 3c
<< 52 50 00 0f
   03 05 07 d0                 tag 05 goal           2000 ml, echoed
   02 03 00                    tag 03 clock          00 = OK
   07 26 00 09 00 0c 00 3c     tag 26 reminder       echoed unchanged
```

**Confirmed:** the command works as documented, and sending back the reminder bytes from bottle info leaves the
reminder settings unchanged. The reply echoes goal and reminder by tag, so "byte 10 = 00" is the clock tag's status.
The display-total write that followed was answered `52 50 00 03 02 04 00` (tag 04, 00 = OK).
