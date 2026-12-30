from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

import numpy as np
import pytest

from config import default_config, validate_config
from core.person_monitor import PersonMonitor
from core.session_service import SessionService
from database.database_manager import Database
from database.schema import MIGRATIONS, migrate
from inference.inference_worker import Observation
from services.evidence_service import EvidenceService
from services.phase2 import activate_phase2
from services.phase2_reports import export as export_phase2_report
from ui.camera_settings import CameraSettings
from ui.main_window import MainWindow


def _box_at(cx, cy, w=60, h=40, frame_shape=(480, 640, 3)):
    fw, fh = frame_shape[1], frame_shape[0]
    x1 = max(1, int(cx * fw - w / 2))
    y1 = max(1, int(cy * fh - h))
    x2 = min(fw - 1, int(cx * fw + w / 2))
    y2 = min(fh - 1, int(cy * fh))
    return (x1, y1, x2, y2)


@pytest.fixture
def mon_env(tmp_path):
    cfg = default_config()
    cfg["roi"]["entrance"] = {
        "entrance": [[0.03, 0.02], [0.97, 0.02], [0.97, 0.98], [0.03, 0.98]],
        "presentation": [[0.25, 0.05], [0.75, 0.05], [0.75, 0.45], [0.25, 0.45]],
        "outside": [[0.05, 0.02], [0.95, 0.02], [0.95, 0.48], [0.05, 0.48]],
        "door": [[0.15, 0.35], [0.85, 0.35], [0.85, 0.65], [0.15, 0.65]],
        "inside": [[0.05, 0.52], [0.95, 0.52], [0.95, 0.98], [0.05, 0.98]],
        "line": [[0.05, 0.50], [0.95, 0.50]],
        "reverse": False,
        "ignored": [[[0.0, 0.0], [0.09, 0.0], [0.09, 0.09], [0.0, 0.09]]],
    }
    db = Database(tmp_path / "storage")
    activate_phase2(cfg, db)
    evidence = EvidenceService(db)
    monitor = PersonMonitor(cfg, db, evidence)
    at = datetime(2026, 12, 29, 10, 0, 0).astimezone()
    yield monitor, cfg, db, evidence, at
    evidence.close()


def _frame():
    return np.zeros((480, 640, 3), np.uint8)


def test_start_with_empty_outside_roi(mon_env):
    m, _, _, _, at = mon_env
    m.start_monitoring_session(at)
    m.health("entrance", "Live", at)
    m.observe({"entrance": Observation(at, _frame(), tracks={}, valid=True)})
    snap = m.snapshot(at)
    assert snap["outside_status"] == "Live"
    assert snap["live_outside"] == 0


def test_start_with_one_person_already_outside(mon_env):
    m, _, _, _, at = mon_env
    m.start_monitoring_session(at)
    m.health("entrance", "Live", at)
    # Center inside Outside ROI [0.05..0.95, 0.02..0.48]; track 2 in ignored corner [0..0.09, 0..0.09].
    tracks = {
        1: _box_at(0.50, 0.25),
        2: _box_at(0.04, 0.06, w=20, h=20),
    }
    m.observe({"entrance": Observation(at, _frame(), tracks=tracks, valid=True)})
    snap = m.snapshot(at)
    assert snap["outside_status"] == "Live"
    assert snap["live_outside"] == 1


def test_start_with_multiple_persons_outside(mon_env):
    m, _, _, _, at = mon_env
    m.start_monitoring_session(at)
    m.health("entrance", "Live", at)
    tracks = {
        1: _box_at(0.25, 0.25),
        2: _box_at(0.50, 0.25),
        3: _box_at(0.75, 0.25),
        4: _box_at(0.02, 0.25, w=16, h=40),  # left of x=0.05 -> outside Outside ROI
        5: _box_at(0.50, 0.75),             # inside Inside ROI -> not counted in Live Outside
    }
    m.observe({"entrance": Observation(at, _frame(), tracks=tracks, valid=True)})
    snap = m.snapshot(at)
    assert snap["outside_status"] == "Live"
    assert snap["live_outside"] == 3


def test_camera_connecting_disconnected_and_stale(mon_env):
    m, _, _, _, at = mon_env
    m.start_monitoring_session(at)
    snap_conn = m.snapshot(at)
    assert snap_conn["outside_status"] == "Unavailable"
    assert snap_conn["live_outside"] == 0

    m.health("entrance", "Live", at)
    m.observe({"entrance": Observation(at, _frame(), tracks={1: _box_at(0.50, 0.25)}, valid=True)})
    assert m.snapshot(at)["outside_status"] == "Live"
    assert m.snapshot(at)["live_outside"] == 1

    # Stale when observations stop updating past stale threshold
    stale_snap = m.snapshot(at + timedelta(seconds=12))
    assert stale_snap["outside_status"] == "Unavailable"
    assert stale_snap["camera_counts"]["entrance"]["status"] == "Stale"
    assert stale_snap["live_outside"] == 0

    # Detector unavailable (valid=False)
    m.observe({"entrance": Observation(at + timedelta(seconds=13), _frame(), tracks={}, valid=False)})
    assert m.snapshot(at + timedelta(seconds=13))["outside_status"] == "Unavailable"

    # Disconnected / Offline camera
    m.observe({"entrance": Observation(at + timedelta(seconds=14), _frame(), tracks={1: _box_at(0.50, 0.25)}, valid=True)})
    m.health("entrance", "Offline", at + timedelta(seconds=15))
    off_snap = m.snapshot(at + timedelta(seconds=15))
    assert off_snap["outside_status"] == "Unavailable"
    assert off_snap["live_outside"] == 0
    assert off_snap["camera_counts"]["entrance"]["count"] == 0
    assert off_snap["camera_counts"]["entrance"]["status"] == "Unavailable"


def test_vault_disconnect_clears_display_without_recording_exit(mon_env):
    m, _, db, _, at = mon_env
    sid = m.start_monitoring_session(at)
    m.health('vault', 'Live', at)
    m.observe({'vault': Observation(at, _frame(), tracks={7: _box_at(0.5, 0.75)}, valid=True)})
    before = m.snapshot(at)
    assert before['live_inside'] == 1
    occupancy = m.occupancy('vault')
    m.health('vault', 'Offline', at + timedelta(seconds=1))
    after = m.snapshot(at + timedelta(seconds=1))
    assert after['live_inside'] == 0
    assert after['inside_status'] == 'Unavailable'
    assert after['camera_counts']['vault']['count'] == 0
    assert after['session']['exits'] == 0
    assert m.occupancy('vault') == occupancy
    assert db.get_monitoring_session(sid)['session']['exits'] == 0


def test_person_enters_and_leaves_outside_roi(mon_env):
    m, _, _, _, at = mon_env
    m.start_monitoring_session(at)
    m.health("entrance", "Live", at)
    frame = _frame()
    m.observe({"entrance": Observation(at, frame, tracks={}, valid=True)})
    assert m.snapshot(at)["live_outside"] == 0

    m.observe({"entrance": Observation(at + timedelta(seconds=1), frame, tracks={10: _box_at(0.50, 0.25)}, valid=True)})
    assert m.snapshot(at + timedelta(seconds=1))["live_outside"] == 1

    # Person leaves Outside ROI
    m.observe({"entrance": Observation(at + timedelta(seconds=2), frame, tracks={10: _box_at(0.02, 0.25, w=16, h=40)}, valid=True)})
    assert m.snapshot(at + timedelta(seconds=2))["live_outside"] == 0


def test_partial_doorway_crossing_does_not_count(mon_env):
    m, _, _, _, at = mon_env
    sid = m.start_monitoring_session(at)
    m.health("entrance", "Live", at)
    frame = _frame()
    # Approach from outside up to the doorway line without completing crossing into inside ROI
    positions = [(0.5, 0.20), (0.5, 0.35), (0.5, 0.45), (0.5, 0.50), (0.5, 0.45), (0.5, 0.20)]
    for i, (cx, cy) in enumerate(positions):
        t = at + timedelta(milliseconds=250 * i)
        m.observe({"entrance": Observation(t, frame, tracks={1: _box_at(cx, cy)}, valid=True)})
    snap = m.snapshot(at + timedelta(seconds=2))
    assert snap["session"]["id"] == sid
    assert snap["session"]["entries"] == 0
    assert snap["session"]["exits"] == 0
    assert snap["live_inside"] == 0


def test_confirmed_vault_entry_and_exit_and_independent_workflows(mon_env):
    m, _, db, _, at = mon_env
    sid = m.start_monitoring_session(at)
    m.health("entrance", "Live", at)
    m.health("vault", "Live", at)
    frame = _frame()
    # Simulated doorway crossing outside -> line -> inside on entrance camera
    entry_traj = [(0.5, 0.20), (0.5, 0.35), (0.5, 0.55), (0.5, 0.65), (0.5, 0.75)]
    for i, (cx, cy) in enumerate(entry_traj):
        t = at + timedelta(milliseconds=200 * (i + 1))
        m.observe({"entrance": Observation(t, frame, tracks={101: _box_at(cx, cy)}, valid=True)})
    m.observe({"vault": Observation(at + timedelta(seconds=1, milliseconds=500), frame, tracks={201: _box_at(0.5, 0.75)}, valid=True)})
    snap_in = m.snapshot(at + timedelta(seconds=2))
    assert snap_in["live_inside"] == 1
    assert snap_in["session"]["entries"] == 1
    assert snap_in["session"]["exits"] == 0
    assert snap_in["observed_inside"] == 1

    # Second independent person arrives at entrance, remains outside
    m.observe({"entrance": Observation(at + timedelta(seconds=3), frame, tracks={2: _box_at(0.5, 0.25)}, valid=True)})
    snap_two = m.snapshot(at + timedelta(seconds=3))
    wf_values = list(snap_two["workflows"].values())
    assert len(wf_values) >= 2
    p2_steps = {s["key"]: s["status"] for s in wf_values[-1]}
    assert p2_steps["person_detected"] == "Done"
    assert p2_steps["entry"] == "Pending"
    assert p2_steps["exit"] == "Pending"

    # Confirmed exit for track 101
    exit_traj = [(0.5, 0.75), (0.5, 0.60), (0.5, 0.40), (0.5, 0.28), (0.5, 0.18)]
    for i, (cx, cy) in enumerate(exit_traj):
        t = at + timedelta(seconds=4, milliseconds=200 * i)
        m.observe({"entrance": Observation(t, frame, tracks={101: _box_at(cx, cy)}, valid=True)})
    snap_out = m.snapshot(at + timedelta(seconds=6))
    assert snap_out["live_inside"] == 1  # Vault camera still observes its last person.
    assert snap_out["session"]["entries"] == 1
    assert snap_out["session"]["exits"] == 1

    row = db.get_monitoring_session(sid)["session"]
    assert row["peak_occupancy"] == 1
    assert row["entries"] == 1 and row["exits"] == 1


def test_stop_and_start_fresh_monitoring_session_retains_history(mon_env):
    m, _, db, _, at = mon_env
    s1 = m.start_monitoring_session(at)
    m.health("entrance", "Live", at)
    frame = _frame()
    for i, (cx, cy) in enumerate([(0.5, 0.20), (0.5, 0.35), (0.5, 0.55), (0.5, 0.65), (0.5, 0.75)]):
        m.observe({"entrance": Observation(at + timedelta(milliseconds=200 * i), frame, tracks={5: _box_at(cx, cy)}, valid=True)})
    assert m.snapshot(at + timedelta(seconds=2))["session"]["entries"] == 1

    # Stop monitoring without fabricating exits!
    ended_id = m.stop_monitoring_session(at + timedelta(seconds=10))
    assert ended_id == s1
    assert m.occupancy("vault") == 1
    s1_stored = db.get_monitoring_session(s1)["session"]
    assert s1_stored["end"] is not None
    assert s1_stored["duration"] == pytest.approx(10.0)
    assert s1_stored["entries"] == 1 and s1_stored["exits"] == 0
    assert s1_stored["status"] == "INTERRUPTED"

    stopped_snap = m.snapshot(at + timedelta(seconds=11))
    assert stopped_snap["session"] is None
    assert stopped_snap["events"] == []
    assert stopped_snap["workflows"] == {}

    # Start a fresh session
    s2 = m.start_monitoring_session(at + timedelta(seconds=15))
    assert s2 != s1
    s2_snap = m.snapshot(at + timedelta(seconds=15))
    assert s2_snap["session"]["id"] == s2
    assert (s2_snap["session"]["entries"], s2_snap["session"]["exits"]) == (0, 0)


def test_start_while_person_already_inside_preserves_occupancy(mon_env):
    m, _, db, _, at = mon_env
    m.start_monitoring_session(at)
    with db.connect() as conn:
        conn.execute("INSERT INTO occupancy_events VALUES (?,?,?,?,?,?)",
                     ("occ-pre", None, "vault", None, at.isoformat(), "ENTRY"))
    m.stop_monitoring_session(at + timedelta(seconds=5))

    s2 = m.start_monitoring_session(at + timedelta(seconds=10))
    snap = m.snapshot(at + timedelta(seconds=10))
    assert snap["live_inside"] == 0  # Historical occupancy is not a live observation.
    assert m.occupancy('vault') == 1
    assert snap["entry_time_unknown"] is True
    assert snap["session"]["entries"] == 0
    assert snap["session"]["exits"] == 0
    assert db.get_monitoring_session(s2)["session"]["peak_occupancy"] == 1


def test_historical_sessions_retain_timestamps_evidence_and_pdf(mon_env, tmp_path):
    m, _, db, evidence, at = mon_env
    s1 = m.start_monitoring_session(at)
    p = m._journey("entrance", "77", at)
    m._capture(p, "face", np.full((80, 80, 3), 120, np.uint8), at + timedelta(seconds=1))
    m.flush_evidence(wait=True)
    m.cross(p, "ENTRY", at + timedelta(seconds=2))
    m.stop_monitoring_session(at + timedelta(seconds=20))

    pdf_path = tmp_path / "reports" / f"{s1}.pdf"
    export_phase2_report(db, "monitoring", s1, pdf_path)
    assert pdf_path.is_file() and pdf_path.read_bytes().startswith(b"%PDF")

    hist = db.monitoring_history()
    assert len(hist) == 1
    row = hist[0]
    assert row["id"] == s1
    assert row["report_available"] == "Available"
    details = db.get_monitoring_session(s1)
    assert len(details["events"]) >= 2
    assert len(details["snapshots"]) >= 1
    assert len(details["visits"]) == 1


def test_completed_visit_persists_entry_exit_and_dwell(mon_env):
    m, _, db, _, at = mon_env
    sid = m.start_monitoring_session(at)
    person = m._journey('entrance', 'dwell-person', at)
    visit_id = m.cross(person, 'ENTRY', at)
    m.cross(person, 'EXIT', at + timedelta(hours=1, minutes=2, seconds=3))
    visit = next(v for v in db.get_monitoring_session(sid)['visits'] if v['id'] == visit_id)
    assert visit['entry'] == at.isoformat()
    assert visit['exit'] == (at + timedelta(hours=1, minutes=2, seconds=3)).isoformat()
    assert visit['dwell'] == 3723


def test_no_duplicate_session_on_repeated_start(mon_env, tmp_path):
    m, cfg, db, _, at = mon_env
    s1 = m.start_monitoring_session(at)
    s1_again = m.start_monitoring_session(at + timedelta(seconds=1))
    assert s1 == s1_again
    assert len(db.monitoring_history()) == 1

    # Also test via SessionService
    db2 = Database(tmp_path / "svc")
    cfg2 = default_config()
    activate_phase2(cfg2, db2)
    svc = SessionService(cfg2, db2)
    try:
        st1 = svc.start_monitoring()
        st2 = svc.start_monitoring()
        assert st1["session"]["id"] == st2["session"]["id"]
        assert len(db2.monitoring_history()) == 1
    finally:
        svc.stop()


def test_new_session_counters_and_ui_reset(mon_env, qt, tmp_path):
    m, cfg, db, _, at = mon_env
    window = MainWindow(tmp_path, cfg, db)
    try:
        s1 = m.start_monitoring_session(at)
        p = m._journey("entrance", "9", at)
        m.cross(p, "ENTRY", at + timedelta(seconds=1))
        m.cross(p, "EXIT", at + timedelta(seconds=4))
        window.live.update_state(m.snapshot(at + timedelta(seconds=5)))
        assert window.live.metrics[2].value.text() == "1"
        assert window.live.metrics[3].value.text() == "1"
        assert window.live.timeline.feed.count() > 0

        m.stop_monitoring_session(at + timedelta(seconds=6))
        s2 = m.start_monitoring_session(at + timedelta(seconds=10))
        window.live.update_state(m.snapshot(at + timedelta(seconds=10)))
        assert s2 != s1
        assert window.live.metrics[2].value.text() == "0"
        assert window.live.metrics[3].value.text() == "0"
        assert window.live.sid == s2
        for row in range(window.live.steps.rowCount()):
            assert window.live.steps.item(row, 1).text() == "Pending"
    finally:
        window.close()


def test_old_session_counters_remain_stored(mon_env):
    m, _, db, _, at = mon_env
    s1 = m.start_monitoring_session(at)
    p = m._journey("entrance", "12", at)
    m.cross(p, "ENTRY", at + timedelta(seconds=1))
    m.cross(p, "EXIT", at + timedelta(seconds=3))
    m.stop_monitoring_session(at + timedelta(seconds=5))

    s2 = m.start_monitoring_session(at + timedelta(seconds=10))
    assert m.snapshot(at + timedelta(seconds=10))["session"]["entries"] == 0

    rows = {r["id"]: r for r in db.monitoring_history()}
    assert (rows[s1]["entries"], rows[s1]["exits"], rows[s1]["peak_occupancy"]) == (1, 1, 1)
    assert (rows[s2]["entries"], rows[s2]["exits"]) == (0, 0)


def test_midnight_date_change_local_timezone_and_filters(mon_env):
    m, _, db, _, _ = mon_env
    local_tz = datetime.now().astimezone().tzinfo
    start = datetime(2026, 12, 29, 23, 55, 0, tzinfo=local_tz)
    end = datetime(2026, 12, 30, 0, 5, 0, tzinfo=local_tz)
    sid = m.start_monitoring_session(start)
    m.stop_monitoring_session(end)

    all_rows = db.monitoring_history()
    assert len(all_rows) == 1
    row = all_rows[0]
    assert row["id"] == sid
    assert row["start_date"] == "2026-12-29"
    assert row["end_date"] == "2026-12-30"
    assert row["duration_seconds"] == pytest.approx(600.0)
    assert len(db.monitoring_history(start="2026-12-29", end="2026-12-29")) == 1
    assert len(db.monitoring_history(start="2026-12-30", end="2026-12-30")) == 0


def test_database_migration_compatibility(tmp_path):
    db_dir = tmp_path / "legacy"
    db_dir.mkdir(parents=True)
    db_file = db_dir / "vault.sqlite3"
    with sqlite3.connect(db_file) as conn:
        for num, sql in enumerate(MIGRATIONS[:5], start=1):
            conn.executescript(f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version={num};\nCOMMIT;")
        conn.execute(
            "INSERT INTO sessions(id,start,end,status,compliance,entries,exits,count,cards,faces,branch,device_id,state,report) "
            "VALUES ('VLT-20261229-0001','2026-12-29T09:00:00+05:30','2026-12-29T09:10:00+05:30',"
            "'COMPLETED','COMPLIANT',1,1,1,0,0,'Main','VLT-01','{}',NULL)"
        )
        conn.commit()

    db = Database(db_dir)
    assert list(db_dir.glob("vault.pre-v6.*.sqlite3"))
    with db.connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) == 8
        legacy = conn.execute("SELECT id FROM sessions").fetchone()
        assert legacy and legacy["id"] == "VLT-20261229-0001"
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"monitoring_sessions", "monitoring_session_links"} <= tables


def test_live_inside_discrepancy_and_no_multi_camera_double_count(mon_env, qt, tmp_path):
    m, cfg, db, _, at = mon_env
    m.start_monitoring_session(at)
    m.health("entrance", "Live", at)
    m.health("vault", "Live", at)
    frame = _frame()
    # First clear startup baseline check with 0 inside, then observe 2 people in Inside ROI while crossing occupancy = 0 -> discrepancy
    m.observe({"vault": Observation(at, frame, tracks={}, valid=True)})
    tracks_inside = {1: _box_at(0.35, 0.75), 2: _box_at(0.65, 0.75)}
    m.observe({
        "entrance": Observation(at + timedelta(seconds=1), frame, tracks={10: _box_at(0.50, 0.25)}, valid=True),
        "vault": Observation(at + timedelta(seconds=1), frame, tracks=tracks_inside, valid=True),
    })
    snap = m.snapshot(at + timedelta(seconds=1))
    assert snap["live_outside"] == 1
    assert snap["observed_inside"] == 2
    assert snap["live_inside"] == 2
    assert snap["inside_discrepancy"] is True

    window = MainWindow(tmp_path, cfg, db)
    try:
        window.live.update_state(snap)
        assert window.live.metrics[1].value.text() == '2'
    finally:
        window.close()


def test_dashboard_connected_grid_fullscreen_diagnostic_and_no_phase2_branding(mon_env, qt, tmp_path):
    m, cfg, db, _, at = mon_env
    window = MainWindow(tmp_path, cfg, db)
    try:
        # Initially no camera is connected -> neither entrance nor vault is shown
        assert not window.live.cameras["entrance"].isVisibleTo(window.live)
        assert not window.live.cameras["vault"].isVisibleTo(window.live)

        # Connect one camera -> only connected camera shown
        window.set_camera("entrance", "Live", "1280x720")
        assert window.live.cameras["entrance"].property("connected") is True
        assert window.live.cameras["vault"].property("connected") is False
        assert window.live.cameras["entrance"].viewport.diagnostic is False

        # No Phase 2 / V2 visible branding in window text
        from PySide6.QtWidgets import QLabel
        labels = [lbl.text() for lbl in window.findChildren(QLabel)]
        assert not any("PHASE 2" in txt.upper() or "V2.0" in txt.upper() for txt in labels)
    finally:
        window.close()


def test_roi_lines_and_removed_camera_keeps_history(qt, tmp_path):
    cfg = default_config()
    cfg["roi"]["vault"]["entry_line"] = [[0.2, 0.4], [0.8, 0.4]]
    cfg["roi"]["vault"]["exit_line"] = [[0.2, 0.6], [0.8, 0.6]]
    cfg["roi"]["vault"]["reverse"] = True
    validate_config(cfg)

    settings = CameraSettings(cfg, lambda c: None)
    try:
        out = deepcopy(cfg)
        settings.collect(out)
        assert out["roi"]["vault"]["entry_line"] == [[0.2, 0.4], [0.8, 0.4]]
        assert out["roi"]["vault"]["exit_line"] == [[0.2, 0.6], [0.8, 0.6]]
        assert out["roi"]["vault"]["reverse"] is True
    finally:
        settings.close()

    # Historical camera references preserved when removing camera in config store
    db = Database(tmp_path / "hist_cam")
    activate_phase2(cfg, db)
    ev = EvidenceService(db)
    mon = PersonMonitor(cfg, db, ev)
    try:
        at = datetime(2026, 12, 29, 12, 0, 0).astimezone()
        p = mon._journey("entrance", "1", at)
        mon.cross(p, "ENTRY", at + timedelta(seconds=1))
        mon.store.remove_cameras({"entrance"})
        visits = mon.store.rows("visits")
        assert visits and visits[0]["camera_id"] == "entrance"
    finally:
        ev.close()


def test_monitoring_history_page_12_columns_and_runtime_restart(qt, tmp_path):
    from PySide6.QtCore import Qt
    from core.runtime import Runtime

    cfg = default_config()
    for c in cfg["cameras"].values():
        c["type"] = "disabled"
    for mod in cfg["models"].values():
        mod["enabled"] = False
    db = Database(tmp_path / "rt")
    activate_phase2(cfg, db)
    window = MainWindow(tmp_path, cfg, db)
    runtime = Runtime(tmp_path, cfg, db, window)
    try:
        runtime.start()
        runtime.start()  # repeated start must not duplicate
        qt.processEvents()
        rows_active = db.monitoring_history()
        assert len(rows_active) == 1
        sid1 = rows_active[0]["id"]
        assert window.live.sid == sid1
        assert not window.start_button.isEnabled()
        assert window.stop_button.isEnabled()

        runtime.stop_monitoring()
        qt.processEvents()
        assert window.start_button.isEnabled()
        assert window.start_button.text() == "Start Monitoring"
        assert not window.stop_button.isEnabled()
        assert window.live.sid is None

        runtime.start()
        qt.processEvents()
        rows_two = db.monitoring_history()
        assert len(rows_two) == 2
        assert rows_two[0]["id"] != sid1
        assert window.live.sid == rows_two[0]["id"]

        expected_headers = [
            "Session ID", "Monitoring mode", "Start date", "Start time", "End date", "End time", "Duration",
            "Entry count", "Exit count", "Peak vault occupancy", "Session status",
            "Violation count", "Report availability",
        ]
        window.monitoring_history.refresh()
        model = window.monitoring_history.table.model()
        actual_headers = [model.headerData(i, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole) for i in range(model.columnCount())]
        assert actual_headers == expected_headers
        assert model.rowCount() == 2
    finally:
        runtime.stop()
        window.close()
