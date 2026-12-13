from datetime import date, datetime, timedelta

import pytest

KEY = "test-key"
SIPS = [
    {"ts": "2026-12-13T12:12:27", "ml": 113},
    {"ts": "2026-12-13T12:24:16", "ml": 58},
]


@pytest.fixture
def client(store, monkeypatch):
    import app
    monkeypatch.setattr(app, "SYNC_KEY", KEY)
    syncs = []
    monkeypatch.setattr(app, "do_sync", lambda: syncs.append(1) or (True, "synced"))
    app.syncs = syncs
    return app.app.test_client()


def post(client, body, key=KEY):
    return client.post(f"/bottle?key={key}", json=body)


def test_wrong_key_is_refused_and_nothing_stored(client, store):
    r = post(client, {"sips": SIPS}, key="nope")
    assert r.status_code == 403
    assert store.daily_totals() == {}


def test_stores_sips_and_reports_replays_as_not_new(client):
    r = post(client, {"sips": SIPS})
    assert r.status_code == 200
    assert r.get_json()["new"] == 2
    assert post(client, {"sips": SIPS}).get_json()["new"] == 0


def test_invalid_batch_is_400_and_nothing_stored(client, store):
    r = post(client, {"sips": SIPS + [{"ts": "2000-01-01T00:00:00", "ml": 50}]})
    assert r.status_code == 400
    assert store.daily_totals() == {}


def test_missing_sips_list_is_400(client):
    assert post(client, {"nope": []}).status_code == 400


def test_new_sips_trigger_a_sync_in_bottle_mode(client, monkeypatch):
    import app
    monkeypatch.setattr(app, "WATER_SOURCE", "bottle")
    r = post(client, {"sips": SIPS})
    assert app.syncs == [1]
    assert r.get_json()["sync"] == {"ok": True, "result": ["synced"]}
    post(client, {"sips": SIPS})                  # nothing new: no extra Garmin call
    assert app.syncs == [1]


def test_no_sync_in_cloud_mode(client, monkeypatch):
    import app
    monkeypatch.setattr(app, "WATER_SOURCE", "cloud")
    r = post(client, {"sips": SIPS})
    assert app.syncs == []
    assert r.get_json()["sync"] is None


def test_bottle_day_counter_is_compared_with_stored_sips(client):
    # Real 2026-12-13 case: the counter said 753 while the stored sips summed to
    # 658, because the WaterH app had already taken two night sips (95 ml).
    body = {"sips": [{"ts": "2026-12-13T09:18:27", "ml": 181},
                     {"ts": "2026-12-13T09:18:35", "ml": 45},
                     {"ts": "2026-12-13T11:02:30", "ml": 132},
                     {"ts": "2026-12-13T11:37:19", "ml": 129}] + SIPS,
            "bottle_today": {"date": "2026-12-13", "ml": 753}}
    j = post(client, body).get_json()
    assert j["counter"] == {"date": "2026-12-13", "bottle_ml": 753,
                            "stored_ml": 658, "diff_ml": 95}


# --- run_sync with the bottle as the source ---------------------------------

class FakeGarmin:
    def __init__(self, day_ml):
        self.day_ml = day_ml          # {"YYYY-MM-DD": ml already in Garmin}
        self.added = []

    def get_hydration_data(self, cdate):
        return {"valueInML": self.day_ml.get(cdate, 0)}

    def add_hydration_data(self, value_in_ml, cdate):
        self.added.append((cdate, value_in_ml))
        self.day_ml[cdate] = self.day_ml.get(cdate, 0) + value_in_ml


def test_run_sync_pushes_bottle_totals_without_touching_waterh_cloud(store, monkeypatch):
    import waterh_to_garmin as w2g
    today = datetime.now(w2g.TZ).date()
    store.store_sips([
        {"ts": f"{today}T08:00:00", "ml": 200},
        {"ts": f"{today}T09:00:00", "ml": 150},
        {"ts": f"{today - timedelta(days=1)}T21:00:00", "ml": 300},
    ])
    garmin = FakeGarmin({})
    monkeypatch.setattr(w2g, "WATER_SOURCE", "bottle")
    monkeypatch.setattr(w2g, "garmin_connect", lambda: garmin)

    def no_cloud(*a, **k):
        raise AssertionError("WaterH cloud must not be used in bottle mode")
    monkeypatch.setattr(w2g, "waterh_login", no_cloud)

    w2g.run_sync()
    assert sorted(garmin.added) == sorted([(today.isoformat(), 350.0),
                                           ((today - timedelta(days=1)).isoformat(), 300.0)])
    w2g.run_sync()                    # second run: nothing new, nothing pushed
    assert len(garmin.added) == 2
