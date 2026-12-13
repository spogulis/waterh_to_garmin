"""Switching WATER_SOURCE from cloud to bottle mid-day.

The two sources never overlap: the cloud holds the sips the WaterH app took
off the bottle, the bottle still holds the rest (which our reader now gets).
So on the switch day the bottle sips must be added on top of the cloud amount.
"""
import json
from datetime import datetime, timedelta

from test_bottle_endpoint import FakeGarmin


def _setup(store, monkeypatch, state, garmin_today_ml):
    import waterh_to_garmin as w2g
    today = datetime.now(w2g.TZ).date()
    w2g.STATE_PATH.write_text(json.dumps(state(today)))
    garmin = FakeGarmin({today.isoformat(): garmin_today_ml})
    monkeypatch.setattr(w2g, "WATER_SOURCE", "bottle")
    monkeypatch.setattr(w2g, "garmin_connect", lambda: garmin)
    return w2g, today, garmin


def test_switch_day_adds_bottle_sips_on_top_of_cloud_water(store, monkeypatch):
    # Cloud already pushed 783 ml today; the bottle still had 150 ml the app never took.
    w2g, today, garmin = _setup(store, monkeypatch, lambda d: {d.isoformat(): 783}, 783)
    store.store_sips([{"ts": f"{today}T13:05:00", "ml": 100},
                      {"ts": f"{today}T13:40:00", "ml": 50}])
    w2g.run_sync()
    assert garmin.added == [(today.isoformat(), 150.0)]
    assert garmin.day_ml[today.isoformat()] == 933

    w2g.run_sync()                                   # nothing new: nothing more
    assert len(garmin.added) == 1

    store.store_sips([{"ts": f"{today}T15:00:00", "ml": 70}])
    w2g.run_sync()                                   # later sips keep adding
    assert garmin.added[-1] == (today.isoformat(), 70.0)


def test_switch_day_leaves_coffee_alone(store, monkeypatch):
    # 783 cloud + 200 coffee already in Garmin; only the new bottle sips go on top.
    w2g, today, garmin = _setup(
        store, monkeypatch,
        lambda d: {d.isoformat(): 783, f"manual:{d.isoformat()}": 200}, 983)
    store.store_sips([{"ts": f"{today}T13:05:00", "ml": 100}])
    w2g.run_sync()
    assert garmin.added == [(today.isoformat(), 100.0)]


def test_lost_state_stays_conservative_in_bottle_mode(store, monkeypatch):
    # No state at all (file lost): never assume Garmin lacks the bottle water.
    w2g, today, garmin = _setup(store, monkeypatch, lambda d: {}, 500)
    store.store_sips([{"ts": f"{today}T13:05:00", "ml": 300}])
    w2g.run_sync()
    assert garmin.added == []


def test_yesterday_from_cloud_is_not_touched_by_empty_bottle_day(store, monkeypatch):
    w2g, today, garmin = _setup(
        store, monkeypatch,
        lambda d: {d.isoformat(): 783, (d - timedelta(days=1)).isoformat(): 1900}, 783)
    w2g.run_sync()
    assert garmin.added == []
