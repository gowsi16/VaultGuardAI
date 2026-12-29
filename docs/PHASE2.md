# VaultGuardAI Operations and Validation

VaultGuardAI is a local Python 3.11 / PySide6 desktop application. Start with `.\.venv\Scripts\python.exe main.py` on Windows or `.venv/bin/python main.py` on Ubuntu, then click **Start Monitoring**. Use **Stop Monitoring** to end the active monitoring session, flush recording/evidence, and save session duration and status. Stopping never fabricates a physical exit. Clicking **Start Monitoring** again creates a new monitoring session ID while keeping prior sessions and evidence intact.

## Installation

Windows: install Python 3.11, run `py -3.11 -m venv .venv`, `.venv\Scripts\python -m pip install -r requirements.txt`, then `.venv\Scripts\python main.py`. For CPU only, install compatible CPU PyTorch wheels first as noted in `requirements.txt`.

Ubuntu: install Python 3.11, venv support and system libraries needed by OpenCV/PySide6; run `python3.11 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt`, then `.venv/bin/python main.py`. Install `libsecret-tools` and unlock a desktop keyring for protected RTSP URLs, or use environment-variable URLs.

## Configuration

The Configuration page contains general, camera, zone, ROI, RFID, SOP rule, model, recording, storage and report settings. Configure up to six cameras and six active zones. Each active zone maps to a unique camera. Historical camera/zone IDs and observations remain in SQLite after a camera or zone is removed.

In Camera Configuration paste the single RTSP/HTTP URL (show/hide supported, credentials encrypted via OS protection and redacted from logs), assign Camera Name and Zone, and use **Test Connection**, **Connect Camera**, **Disconnect**, **Save Configuration**, or **Remove Camera** independently per camera. Draw **Outside ROI**, **Doorway ROI**, **Inside ROI**, **Entry line**, **Exit line**, **Ignore ROI**, and **Reverse entry and exit direction** directly on the live preview canvas. Normal live monitoring previews show person detection boxes only; double-click any connected camera feed for fullscreen diagnostic view (ROIs, Face/ID card/track overlays, and diagnostic status).

The RFID Configuration page accepts reader metadata and tag registration without employee records. A keyboard wedge can submit physical scans. Manufacturer SDK adapters must be supplied separately when integrating proprietary readers (`connect`, `poll`, `close` in `services/rfid.py`); simulator adapters are disabled during live monitoring.

## Monitoring Sessions, Occupancy and Audit

- **Monitoring Sessions vs. Visits:** `monitoring_sessions` tracks each Start/Stop operator run (`Session ID`, timezone-aware start/end, duration, entry/exit counters, peak occupancy, violation count, status, PDF report path). `monitoring_session_links` links each run's events, snapshots, visits, and violations. `occupancy_events` and `visits` maintain physical vault crossings independently; stopping preserves open vault occupancy and displays Dwell Time as **Unknown** if original entry timestamps are unavailable.
- **Live Outside:** Counts distinct confirmed person tracks detected inside the configured Outside ROI (`0..N` when live frames are active, `Connecting` while awaiting frames, `Unavailable` if camera or person detector is unavailable, `Stale` if frames stop updating). Historical branch baselines are stored separately.
- **Live Inside:** Displays crossing-derived confirmed vault occupancy alongside observed Inside ROI counts and shows a discrepancy warning whenever observed and crossing counts disagree.
- **Session History:** Displays all 12 session summary columns in the configured local timezone, supports date range & status filtering, opens timeline/snapshots/visits/violations detail tabs, and generates/opens local PDF reports (`reports/`).

SQLite schema migrations (`schema_version` 1 through 6) are additive and create pre-upgrade backups in `storage/`. All developer tests use temporary directories and synthetic frames. On-site hardware validation must verify live RTSP cameras (including RFC 7616 SHA-256 Digest auth cameras), physical RFID reader hardware, trained ID card/door weights, overnight midnight rollover on the target host, and long-duration stability on Windows/Ubuntu.
