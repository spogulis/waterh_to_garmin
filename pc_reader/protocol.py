"""WaterH bottle BLE protocol (docs/BLE_PROTOCOL.md). Pure Python, no Bluetooth, so it is unit-tested.

Same logic as the phone reader (waterh-widget BottleProtocol.kt).
Packet: [2 ASCII magic][u16 BE length of what follows][TLV...],
TLV = [len = 1 + value size][tag][value]. A GT request carries a bare tag.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

CHAR_NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"   # bottle -> us
CHAR_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"    # us -> bottle (write without response)

GT = b"GT"   # get
PT = b"PT"   # put / sip log
RP = b"RP"   # reply / ack

TAG_BATTERY = 0x02
TAG_CLOCK = 0x03
TAG_TODAY = 0x04
TAG_GOAL = 0x05
TAG_SIPS = 0x06
TAG_CHARGING = 0x17
TAG_INFO = 0xFF

RECORD_SIZE = 13
MAX_SIP_ML = 2000                    # same limit as the server
EARLIEST = datetime(2024, 1, 1)      # a flat battery restarts the bottle clock at 2000
RESET_CLOCK = datetime(2000, 1, 1)


@dataclass(frozen=True)
class Sip:
    time: datetime
    ml: int


@dataclass(frozen=True)
class Info:
    battery_pct: int | None
    clock: datetime | None
    today_ml: int | None
    goal_ml: int | None
    charging: bool


# --- commands -----------------------------------------------------------------

def _u16(v: int) -> bytes:
    if not 0 <= v <= 0xFFFF:
        raise ValueError(f"value {v} does not fit in 16 bits")
    return v.to_bytes(2, "big")


def _frame(magic: bytes, payload: bytes) -> bytes:
    return magic + _u16(len(payload)) + payload


def _tlv(tag: int, value: bytes) -> bytes:
    return bytes([len(value) + 1, tag]) + value


def cmd_bottle_info() -> bytes:
    return _frame(GT, bytes([TAG_INFO]))


def cmd_request_sips() -> bytes:
    return _frame(GT, bytes([TAG_SIPS]))


def cmd_ack_sips(record_bytes: int) -> bytes:
    """Deletes the first `record_bytes` bytes of sip records from the bottle."""
    return _frame(RP, _tlv(TAG_SIPS, _u16(record_bytes)))


def cmd_display_today(ml: int) -> bytes:
    """Today's total for the bottle's screen (it shows the % of its goal)."""
    return _frame(PT, _tlv(TAG_TODAY, _u16(ml)))


def cmd_set_clock(t: datetime) -> bytes:
    return _frame(PT, _tlv(TAG_CLOCK, bytes([t.year - 2000, t.month, t.day, t.hour, t.minute, t.second])))


# --- replies ------------------------------------------------------------------

def _tlvs(b: bytes, start: int, until: int) -> list[tuple[int, bytes]]:
    """TLVs in b[start:until]. A TLV cut short by `until` yields the bytes it has."""
    out = []
    i = start
    while i + 1 < until:
        length = b[i]
        if length == 0:
            break
        out.append((b[i + 1], bytes(b[i + 2:min(i + 1 + length, until)])))
        i += 1 + length
    return out


def _date_time(b: bytes, at: int) -> datetime | None:
    if len(b) < at + 6:
        return None
    y, mo, d, h, mi, s = b[at:at + 6]
    try:
        return datetime(2000 + y, mo, d, h, mi, s)
    except ValueError:
        return None


def _u16_at(b: bytes, at: int) -> int:
    return int.from_bytes(b[at:at + 2], "big")


def parse_info(packet: bytes) -> Info | None:
    """Reply to cmd_bottle_info(), or None for any other packet."""
    if not packet.startswith(RP):
        return None
    tags = dict(_tlvs(packet, 4, len(packet)))
    if TAG_CLOCK not in tags or TAG_BATTERY not in tags:
        return None
    battery = tags[TAG_BATTERY]
    return Info(
        battery_pct=battery[0] if battery else None,
        clock=_date_time(tags[TAG_CLOCK], 0),
        today_ml=_u16_at(tags[TAG_TODAY], 0) if len(tags.get(TAG_TODAY, b"")) >= 2 else None,
        goal_ml=_u16_at(tags[TAG_GOAL], 0) if len(tags.get(TAG_GOAL, b"")) >= 2 else None,
        charging=bool(tags.get(TAG_CHARGING, b"")[:1] not in (b"", b"\x00")),
    )


def parse_sips_available(packet: bytes) -> bool | None:
    """Reply to cmd_request_sips(): True = a dump follows, False = nothing stored, None = other packet."""
    if not packet.startswith(RP):
        return None
    tlvs = _tlvs(packet, 4, len(packet))
    if not tlvs:
        return None
    tag, value = tlvs[0]
    if tag != TAG_SIPS or len(value) != 1:
        return None
    return value[0] == 1


def drift(bottle_clock: datetime, pc_now: datetime) -> timedelta:
    """How far the bottle clock is ahead of this PC (negative = behind)."""
    return bottle_clock - pc_now


def correct(sip: Sip, clock_drift: timedelta, pc_now: datetime) -> Sip:
    """PC-clock time of a sip. A reset bottle clock gives no usable time, so such sips,
    and any that would land in the future, are put at `pc_now`."""
    if sip.time < EARLIEST:
        return Sip(pc_now, sip.ml)
    t = sip.time - clock_drift
    return Sip(min(t, pc_now), sip.ml)


class SipAssembler:
    """Collects the sip dump (a PT packet, possibly continued over several
    notifications) until the declared length has arrived."""

    def __init__(self) -> None:
        self.expected = -1
        self.buffer = bytearray()

    @property
    def started(self) -> bool:
        return self.expected >= 0

    @property
    def complete(self) -> bool:
        return self.started and len(self.buffer) >= self.expected

    @property
    def record_bytes(self) -> int:
        """Bytes of whole records parsed so far: what may be acked."""
        return len(self.sips()) * RECORD_SIZE

    def offer(self, packet: bytes) -> bool:
        """Returns True if the packet belonged to the dump."""
        if not self.started:
            if len(packet) < 6 or not packet.startswith(PT) or packet[5] != TAG_SIPS:
                return False
            self.expected = _u16_at(packet, 2)
            self.buffer += packet[4:]
            return True
        if self.complete:
            return False
        self.buffer += packet
        return True

    def sips(self) -> list[Sip]:
        b = bytes(self.buffer)
        out = []
        for tag, value in _tlvs(b, 0, min(len(b), max(self.expected, 0))):
            if tag != TAG_SIPS:
                continue
            for i in range(0, len(value) - RECORD_SIZE + 1, RECORD_SIZE):
                out.append(Sip(_date_time(value, i) or RESET_CLOCK, _u16_at(value, i + 6)))
        return out
