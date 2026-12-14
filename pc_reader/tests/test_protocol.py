"""Bytes are real notifications from our Boost 32 oz (docs/BLE_PROTOCOL.md), same cases as the phone's tests."""
import re
from datetime import datetime, timedelta

import protocol as p


def hx(s: str) -> bytes:
    return bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", s))


# 2026-12-13, nRF Connect: six sips in one notification.
SIP_DUMP = hx(
    "50 54 00 50 4f 06"
    "1a0c0d09121b 00b5 0000 01 62 00"
    "1a0c0d091223 002d 0000 01 62 00"
    "1a0c0d0b021e 0084 0000 01 62 00"
    "1a0c0d0b2513 0081 0000 01 62 00"
    "1a0c0d0c0c1b 0071 0000 01 62 00"
    "1a0c0d0c1810 003a 0000 01 62 00"
)

# Same day, reply to the bottle-info request.
INFO_REPLY = hx(
    "52 50 00 27 02 02 62 07 03 1a 0c 0d 0c 1f 06 03 04 02 f1 03 05 07 9e"
    "05 10 00 71 00 0d 02 17 00 07 26 00 09 00 0c 00 3c 02 2a 00"
)

MLS = [181, 45, 132, 129, 113, 58]


def test_commands_match_the_known_bytes():
    assert p.cmd_bottle_info() == hx("47 54 00 01 ff")
    assert p.cmd_request_sips() == hx("47 54 00 01 06")
    assert p.cmd_ack_sips(78) == hx("52 50 00 04 03 06 00 4e")
    assert p.cmd_display_today(753) == hx("50 54 00 04 03 04 02 f1")
    assert p.cmd_set_clock(datetime(2026, 12, 13, 12, 31, 6)) == hx("50 54 00 08 07 03 1a 0c 0d 0c 1f 06")


def test_parses_bottle_info_by_tag():
    info = p.parse_info(INFO_REPLY)
    assert info == p.Info(battery_pct=98, clock=datetime(2026, 12, 13, 12, 31, 6),
                          today_ml=753, goal_ml=1950, charging=False)


def test_non_info_packet_is_not_bottle_info():
    assert p.parse_info(SIP_DUMP) is None
    assert p.parse_info(hx("52 50 00 03 02 06 00")) is None


def test_recognises_the_sips_available_reply():
    assert p.parse_sips_available(hx("52 50 00 03 02 06 01")) is True
    assert p.parse_sips_available(hx("52 50 00 03 02 06 00")) is False
    assert p.parse_sips_available(INFO_REPLY) is None


def test_assembles_sips_from_one_notification():
    a = p.SipAssembler()
    assert a.offer(SIP_DUMP)
    assert a.complete
    sips = a.sips()
    assert sips[0] == p.Sip(datetime(2026, 12, 13, 9, 18, 27), 181)
    assert [s.ml for s in sips] == MLS
    assert a.record_bytes == 78


def test_assembles_sips_split_across_small_notifications():
    a = p.SipAssembler()
    chunks = [SIP_DUMP[i:i + 20] for i in range(0, len(SIP_DUMP), 20)]
    for c in chunks[:-1]:
        a.offer(c)
    assert not a.complete
    a.offer(chunks[-1])
    assert a.complete
    assert [s.ml for s in a.sips()] == MLS


def test_ignores_packets_before_the_sip_dump():
    a = p.SipAssembler()
    assert not a.offer(hx("52 50 00 03 02 06 01"))
    assert not a.offer(INFO_REPLY)
    assert a.offer(SIP_DUMP)
    assert len(a.sips()) == 6


def test_incomplete_dump_yields_only_whole_records():
    a = p.SipAssembler()
    a.offer(SIP_DUMP[:6 + 13 * 2 + 5])
    assert not a.complete
    assert len(a.sips()) == 2
    assert a.record_bytes == 26   # ack only what we have


def test_corrects_sip_times_for_bottle_clock_drift():
    d = p.drift(datetime(2026, 12, 13, 12, 31, 6), datetime(2026, 12, 13, 12, 22, 0))
    assert d == timedelta(seconds=546)
    sip = p.Sip(datetime(2026, 12, 13, 12, 24, 16), 58)
    assert p.correct(sip, d, datetime(2026, 12, 13, 12, 22, 0)).time == datetime(2026, 12, 13, 12, 15, 10)


def test_sip_stamped_with_reset_clock_gets_the_sync_time():
    now = datetime(2026, 12, 13, 12, 22, 0)
    assert p.correct(p.Sip(datetime(2000, 1, 1, 0, 3, 0), 40), timedelta(0), now).time == now


def test_corrected_time_never_lies_in_the_future():
    now = datetime(2026, 12, 13, 12, 22, 0)
    assert p.correct(p.Sip(datetime(2026, 12, 13, 12, 40, 0), 40), timedelta(0), now).time == now
