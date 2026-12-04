import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


frontend = Path(__file__).resolve().parents[2] / "frontend"
sys.path.insert(0, str(frontend))
from views import attention, notifications  # noqa: E402


@pytest.mark.parametrize("view", [attention, notifications])
@pytest.mark.parametrize("zone", ["naive", "zulu", "utc", "offset"])
def test_ago_handles_utc_and_offset_timestamps(view, zone):
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    if zone == "naive":
        stamp = past.replace(tzinfo=None).isoformat()
    elif zone == "zulu":
        stamp = past.isoformat().replace("+00:00", "Z")
    elif zone == "offset":
        stamp = past.astimezone(timezone(timedelta(hours=5, minutes=30))).isoformat()
    else:
        stamp = past.isoformat()
    assert view.ago(stamp) == "5 min ago"


def test_invalid_timestamp_behavior():
    assert attention.ago("not-a-date") == "not-a-date"
    assert notifications.ago("not-a-date") == ""
    assert attention.ago(None) == "never"
