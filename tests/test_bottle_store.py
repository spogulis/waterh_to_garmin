from datetime import date

import pytest

# Real sips from the 2026-12-13 capture (docs/BLE_PROTOCOL.md).
CAPTURE = [
    {"ts": "2026-12-13T09:18:27", "ml": 181},
    {"ts": "2026-12-13T09:18:35", "ml": 45},
    {"ts": "2026-12-13T11:02:30", "ml": 132},
    {"ts": "2026-12-13T11:37:19", "ml": 129},
    {"ts": "2026-12-13T12:12:27", "ml": 113},
    {"ts": "2026-12-13T12:24:16", "ml": 58},
]


def test_store_counts_new_sips_and_skips_replays(store):
    assert store.store_sips(CAPTURE) == 6
    # The bottle replays unacked sips on every sync: same records again add nothing.
    assert store.store_sips(CAPTURE) == 0
    assert store.store_sips(CAPTURE + [{"ts": "2026-12-13T12:34:00", "ml": 30}]) == 1


def test_daily_totals_group_by_local_date(store):
    store.store_sips(CAPTURE + [
        {"ts": "2026-12-12T23:59:59", "ml": 200},
        {"ts": "2026-12-14T00:00:00", "ml": 70},
    ])
    totals = store.daily_totals()
    assert totals[date(2026, 12, 13)] == 658
    assert totals[date(2026, 12, 12)] == 200
    assert totals[date(2026, 12, 14)] == 70


@pytest.mark.parametrize("bad", [
    {"ts": "2026-12-13T09:18:27", "ml": 0},          # no intake
    {"ts": "2026-12-13T09:18:27", "ml": 2001},       # more than any bottle holds
    {"ts": "2026-12-13T09:18:27", "ml": "181"},      # not a number
    {"ts": "2000-01-01T00:00:05", "ml": 50},         # bottle clock reset after a dead battery
    {"ts": "not a time", "ml": 50},
    {"ml": 50},
])
def test_invalid_sip_rejects_whole_batch(store, bad):
    with pytest.raises(ValueError):
        store.store_sips(CAPTURE[:2] + [bad])
    assert store.daily_totals() == {}
