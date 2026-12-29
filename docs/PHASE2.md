# Phase 2 operation and validation

VaultGuardAI is a local Python 3.11 / PySide6 desktop application. Start with `python main.py` on Windows or `python3 main.py` on Ubuntu, then click **Start Monitoring**. Use **Stop Monitoring** to flush recording and evidence. Open visits remain unresolved; stopping never fabricates a physical exit.

## Installation

Windows: install Python 3.11, run `py -3.11 -m venv .venv`, `.venv\Scripts\python -m pip install -r requirements.txt`, then `.venv\Scripts\python main.py`. For CPU only, install compatible CPU PyTorch wheels first as noted in requirements.txt.

Ubuntu: install Python 3.11, venv support and system libraries needed by OpenCV/PySide6; run `python3.11 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt`, then `.venv/bin/python main.py`. Install `libsecret-tools` and unlock a desktop keyring for protected RTSP URLs, or use environment-variable URLs.

## Configuration

The Configuration page contains general, camera, zone, ROI, RFID, SOP, model, recording, storage and report settings. Configure at most six cameras and six active zones. Each active zone needs one unique camera. The initial roles are `vault_inside` (Vault Room), `vault_entrance` (Vault Entrance), and `branch_entrance` (Branch Entrance). Historical zone IDs and observations remain in SQLite after a zone is archived.

In Camera Configuration select source type, resolution, inference rate and optional substream. Keep authenticated RTSP URLs in the OS credential store via **Configure protected RTSP credentials**. The optional substream takes priority for capture; choose the main stream if maximum evidence resolution is needed. Test each connection before monitoring. Configure the Vault Entrance for 8–12 inference FPS, Vault Room for 5–8, Branch Entrance for 3–5 as starting targets; measure actual throughput on the target i3.

In ROI Configuration draw normalized regions over a live preview. For vault crossing configure outside, doorway transition, inside and a crossing line. Confirm direction with controlled entry and exit passes; reverse the line if necessary. A body must reach the destination region for a count. Detection, approach, presentation, RFID and exclusion regions are separate. Normal monitoring shows person boxes; calibration overlays require developer mode.

The RFID Configuration page accepts reader metadata and tag registration without employee records. A keyboard wedge can submit physical scans. The manufacturer protocol and SDK are not present in this workspace. To add the hardware adapter, supply the vendor SDK binary/library, API header or Python binding, integration manual, OS/architecture requirements, connection settings, a reader model identifier, and sample documented read/status callbacks. Implement `connect`, `poll` and `close` in `services/rfid.py`, register the adapter factory, and test both independent readers on hardware. Do not use the simulator for production observations.

SOP Rules lists versioned templates. Use **Test rule** for a side effect free condition preview, **Restore version** for rollback and **Restore default** for the template. Unsupported observations are marked unavailable and disabled. The minimum occupancy default is two with zero grace; maximum is four; individual dwell threshold is 600 seconds. Exit RFID is optional and disabled.

Recording settings control FPS, width, pre/post event time and memory/queue bounds. Current `.avi` output is an unannotated resized derivative, not a byte identical copy of the RTSP main stream. Storage cleanup is disabled by default; enabling it applies distinct normal, violation, video and report retention periods while preserving active visit evidence. Reports can be generated locally for visits, combined sessions and date intervals. Combined session PDFs are generated after completion; daily PDFs are optional. No report is sent externally.

## Audit and recovery

`occupancy_events` is the physical count ledger. Vault Entrance crossings change vault occupancy; Vault Room person detections validate it; RFID reads never change it. Branch occupancy needs an operator opening count. Until entered, Live Outside displays Unknown. Reconciliation writes an audit correction and a count offset while retaining original events. Combined sessions and visits have separate IDs. A restart marks open visits for review and records a monitoring gap. Unknown exit association leaves the visit open for audited correction.

SQLite migrations are additive and backed up automatically before upgrading an existing database. New tables include `combined_sessions`, `visit_sessions`, `occupancy_baselines`, `tag_registry`, `rfid_presence`, `evidence_samples`, `configuration_history` and `recordings`. Legacy sessions, reports and enterprise records remain readable. The database and evidence live under `storage/`.

Run developer tests with `.venv/Scripts/python -m pytest -q` on Windows or `.venv/bin/python -m pytest -q` on Ubuntu. Fixtures use temporary directories and controlled frames. No physical RFID reader, live 4K RTSP source, trained ID-card weights or Intel i3 reference host was supplied. The ID-card model therefore reports unavailable; it never claims a hidden or absent card from a generic rectangle. On-site validation must cover two reader SDK connections, camera direction/ROI calibration, face and card evidence, counting under occlusion, reconnection, recording, storage pressure, restart and performance on both operating systems.
