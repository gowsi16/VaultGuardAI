from datetime import datetime, timedelta, timezone
from core.occupancy_manager import OccupancyManager, occupied, inside
from config import default_config


def test_ledger_stay_and_interruption():
    s = dict(stays={}, occupied=0, occupied_since=None, entries=0, exits=0)
    om = OccupancyManager(default_config())
    now = datetime.now(timezone.utc)
    om.cross(s, now, 12, "ENTRY")
    om.cross(s, now + timedelta(seconds=1), 13, "ENTRY")
    assert inside(s) == 2
    assert om.continuity(s, now + timedelta(seconds=1.5), {12, 13}) == []
    partial = om.cross(s, now + timedelta(seconds=2), 13, "EXIT")
    assert partial["stay"] == 1 and partial["occupancy"] == 1
    assert om.continuity(s, now + timedelta(seconds=5), {}) == [12]
    assert inside(s) == 1
    assert occupied(s, now + timedelta(seconds=6)) == 6
    final = om.cross(s, now + timedelta(seconds=7), 12, "EXIT")
    assert final["stay"] is None and not final["reliable"]
    assert inside(s) == 0
    assert om.cross(s, now + timedelta(seconds=8), 45, "EXIT")["direction"] == "UNMATCHED EXIT"
    assert inside(s) == 0
    om.cross(s, now + timedelta(seconds=9), 10, "ENTRY")
    assert occupied(s, now + timedelta(seconds=11)) == 9
