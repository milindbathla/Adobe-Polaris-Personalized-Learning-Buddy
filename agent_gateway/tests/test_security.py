"""Local API and file-store protections."""
from __future__ import annotations

import pytest

from agent_gateway import localguard
from agent_gateway.calendar_tools import load_calendar_package


@pytest.mark.parametrize("headers,ok", [
    ({"host": "127.0.0.1:8100"}, True),
    ({"host": "gateway:8100"}, True),
    ({"host": "127.0.0.1:8100", "origin": "http://127.0.0.1:8100"}, True),
    ({"host": "127.0.0.1:8100", "origin": "https://evil.example"}, False),
    ({"host": "127.0.0.1:8100", "origin": "null"}, False),
    ({"host": "evil.example:8100"}, False),
    ({}, False),
])
def test_an_open_api_refuses_browsers_on_other_sites(headers, ok):
    assert (localguard.refusal(headers, []) is None) is ok


@pytest.mark.parametrize("sid", ["..", ".", "../escaped", "/tmp/escaped", "a/b", "", "S1\n"])
def test_a_student_id_cannot_leave_the_calendar_store(tmp_path, sid):
    store = load_calendar_package().json_store.JSONCalendarStore(base_data_dir=tmp_path / "data")
    with pytest.raises(ValueError):
        store.get_or_load_calendar(sid)
    assert not (tmp_path / "escaped").exists() and not (tmp_path / "data" / "calendar.json").exists()
