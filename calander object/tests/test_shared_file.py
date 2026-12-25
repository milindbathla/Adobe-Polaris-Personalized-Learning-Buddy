"""The gateway and the orchestrator are two processes on one calendar.json: each must see the other's writes."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.json_store import JSONCalendarStore
from src.models import CalendarEvent


def _event(event_id):
    return CalendarEvent(event_id=event_id, student_id="S9999", type="MISC", title=event_id,
                         start=datetime(2027, 2, 1, 7, tzinfo=timezone.utc),
                         end=datetime(2027, 2, 1, 8, tzinfo=timezone.utc),
                         lock="FLEXIBLE", source="AGENT", created_by="STUDENT")


def test_one_store_sees_and_keeps_the_others_writes(tmp_path):
    web, buddy = JSONCalendarStore(base_data_dir=tmp_path), JSONCalendarStore(base_data_dir=tmp_path)
    web.create_event(_event("first"))
    buddy.create_event(_event("from_buddy"))
    assert web.get_active_event("S9999", "from_buddy") is not None
    web.create_event(_event("from_web"))
    on_disk = JSONCalendarStore(base_data_dir=tmp_path).get_or_load_calendar("S9999")
    assert [e.event_id for e in on_disk.active_events] == ["first", "from_buddy", "from_web"]
