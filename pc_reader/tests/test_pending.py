from datetime import datetime

import pytest

import pending
from protocol import Sip

A = Sip(datetime(2026, 12, 13, 9, 18, 27), 181)
B = Sip(datetime(2026, 12, 13, 9, 18, 35), 45)


def test_missing_file_is_empty(tmp_path):
    assert pending.load(tmp_path / "q.json") == []


def test_add_skips_duplicates_and_junk(tmp_path):
    q = tmp_path / "q.json"
    pending.add(q, [A, B])
    assert pending.add(q, [A, Sip(A.time, 0), Sip(A.time, 5000)]) == [A, B]
    assert pending.load(q) == [A, B]


def test_remove_keeps_what_was_not_uploaded(tmp_path):
    q = tmp_path / "q.json"
    pending.add(q, [A, B])
    assert pending.remove(q, [A]) == [B]
    assert pending.load(q) == [B]


def test_body_matches_the_server_format():
    assert pending.body([Sip(datetime(2026, 12, 13, 12, 0, 0), 58)]) == {
        "sips": [{"ts": "2026-12-13T12:00:00", "ml": 58}]}


def test_broken_file_fails_loudly(tmp_path):
    q = tmp_path / "q.json"
    q.write_text("not json")
    with pytest.raises(ValueError):
        pending.load(q)
