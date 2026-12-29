Phase 2 configuration, installation, operation and validation: [docs/PHASE2.md](docs/PHASE2.md).

# VaultGuardAI

**VaultGuardAI · Phase 1 · V1.0**

Native Python 3.11 desktop software for one entrance and one vault camera pair. All video processing, evidence and reports stay local. The app measures observed activity and capture completion. It does **not** verify a person's identity, read card text, store embeddings or match individuals across cameras.

![Live Monitoring with no cameras connected](docs/dashboard.png)

[View the configured options and factory settings](docs/SETTINGS.md)

## Install

Run commands from the `VaultGuardAI` project root. A 64-bit Python 3.11 installation including pip and venv is required. Use a private installation directory writable by the monitoring account. Keep the project off shared and synchronized drives.

### Windows 10 or 11 (PowerShell)

Install 64-bit CPython 3.11 with **Add Python to PATH** enabled. Verify `python --version` before creating the environment. If a different version is first on PATH, specify the full path to Python 3.11.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\run.bat
```

The launcher uses the project environment if present. From a standard terminal `python main.py` also detects the local `.venv`. For testing or maintenance, activate the environment with `.\.venv\Scripts\Activate.ps1` or call its Python executable directly. The batch file needs no PowerShell activation.

### Ubuntu 22.04 or 24.04 (Bash)

Use a graphical login with access to both video devices. Install Python 3.11 with venv using your organization's Python distribution or a user-managed CPython installation. The default Ubuntu Python version may differ. Leave the system interpreter in place.

```bash
sudo apt update
sudo apt install libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-xinerama0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libegl1
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt
bash run.sh
```

Direct launch on either OS in the active environment is `python main.py`. Close the window for orderly shutdown. Restarting from a settings prompt reopens the desktop and reloads all sources.

## Model installation

Only install trusted weights. In particular a PyTorch checkpoint can execute code when loaded. The app reads local files and does not fetch weights. Use **AI Model Settings** to override paths, adjust detection quality, inference size and tracking thresholds. Paths are absolute or relative to this folder.

| Role | Default path | Source |
| --- | --- | --- |
| Person | `models/person/yolo11n.pt` | [Ultralytics YOLO11n](https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt) |
| ID card | `models/id_card/best.pt` | Supply a trained custom ID-card detector |
| Face | `models/face/face_detection_yunet.onnx` | [OpenCV Zoo YuNet 2023mar](https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx), renamed as shown |
| Door | `models/door/best.pt` | Optional custom door-state detector. Enable it after installation |

Check the upstream terms for the [Ultralytics software and models](https://github.com/ultralytics/ultralytics/blob/main/LICENSE) and [YuNet](https://github.com/opencv/opencv_zoo/blob/main/models/face_detection_yunet/LICENSE) before redistribution or deployment. The two public model downloads used for local testing had SHA-256 digests `0ebbc80d4a7680d14987a577cd21342b65ecfd94632bd9a8da63ae6417644ee1` and `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`, respectively. Model binaries are excluded from source control.

## Camera setup

1. Launch the app under the Windows or Ubuntu account that will run monitoring. All configuration pages open directly.
2. Open **Camera Configuration**. Choose each source independently. USB defaults are indices 0 and 1. Set the requested resolution and frame rate, orientation, flip and reconnect delay. Compare actual dimensions and measured rates after connection. External streams determine their own output sizes.
3. For a protected IP or RTSP stream, set an environment variable containing the full URL before launch. Enter the literal reference `${VAULT_CAMERA}` in the camera URL field. Use a separate variable for each camera. Never put credentials in YAML. Avoid typing secrets into shell history or copying them into logs.
4. Save and restart monitoring. Draw the entrance area around people approaching the door and a smaller presentation area where one person can show a card. Draw ignored regions over irrelevant areas. Use the camera's final rotation and flip before calibrating geometry.
5. In the vault view draw outside and inside zones on opposite sides of the doorway. Span the walking path with the crossing line. The person's feet must reach both zones and travel past the line's dead band. Set the door region for the optional door detector. Reverse direction if the observed movement is inverted. Coordinates are fractions of the oriented image, so a change of aspect ratio or camera angle merits recalibration.
6. Choose **Save changes** and restart. Factory YAML lives in `config/`. The saved override is `storage/settings.yaml`. Editing factory values won't override a saved snapshot. Back up settings before modifying them by hand.

## Recorded-video testing

In **Camera Configuration**, enable **Synchronized video test** and choose an MP4 or AVI for each view. Set each start offset to the number of seconds to skip in that recording. Use constant-frame-rate videos of the same activity and include several seconds of empty room at the end. After restart the two decoders advance on one playback clock, paced to the slower source or inference rate. Slow inference extends wall time without advancing the timeline past unprocessed pairs. Timestamps start at local replay time and advance by elapsed media time. Playback stops at the end of the shorter recording.

Any file input selects isolated `storage/video-tests/` records, even when mixed with a live source. With synchronization off, sources advance independently in real time. Restore both live inputs and disable synchronized testing to return to production history. No test detections are injected by the application.

If a recording ends before closure, the test session is marked **INTERRUPTED** for review. Restarting a test begins a new playback. The application never invents exits for truncated footage.

## What the monitor records

* **Arrival.** A track's center must be inside the entrance polygon for one second by default. A short geometric handoff can preserve its temporary P label across a tracking change. Two similar overlapping boxes can still cause tracking errors. No manual registration is required.
* **Presentation.** The first incomplete candidate in the presentation area gets focus. Each accepted face and card crop has its own timestamp. Confidence, minimum short side, clipping, aspect, local contrast, Laplacian sharpness and stability affect acceptance. The best stable sample is retained. These checks are heuristics for visibility. A detected card masks its printed portrait. When the card model is unavailable this masking cannot operate, so review possible printed-face captures. A partial record persists if only one image is usable.
* **Vault.** A V track is independent of P labels. A bottom-center trajectory must cross the finite line from one zone to the other, clear hysteresis and minimum travel, and remain in the destination for the configured frame count. Zone A to B increments occupancy, B to A decrements it. An unmatched outward event creates a discrepancy without a negative count. Counts come from crossings even if someone disappears behind a locker. Individual stays are only reported when continuity is reliable.
* **Validation.** Each entry compares the number of completed records against entries so far. Late evidence cannot erase a missed step. Extra entries trigger immediate alerts. Fewer entries trigger a warning after the configured remaining-person interval or at closure. A vault crossing with no confirmed entrance creates an exception session for review.
* **Closure.** After a confirmed entry, matched counts and zero occupancy, a continuous five-second clear inside-zone observation is required by default. A fresh detection cancels the empty timer. The camera must be operational. Approaches without entry close as **NO ENTRY** after inactivity and a clear vault view. A monitoring interruption triggers review. The ledger resumes after a live restart with individual continuity marked uncertain. A missed exit can leave a session active until the discrepancy is investigated. Restarting cannot clear the ledger.
* **Review.** Session History supports ID, date, status, result and alert filters. View details shows activity, captures, crossings and alerts. Double-click an event with evidence on the live timeline or select an image link in session details. PDF export covers the selected session and CSV covers the filtered history. Automatic reports are created in the background under `reports/` in the active data directory. The next startup retries automatic reports without a recorded successful export.

### Model and calibration notes

ID model classes must include `id_card`, `identity_card`, `identification_card` or `employee_id_card`. The door model must declare both `open` and `closed`. Prefixing or suffixing these labels with `door` is supported. Case and punctuation are ignored. A generic object class will not count as an ID. Repeated matching door observations are required for a change event. Without a door detector the crossing logic stays active.

YuNet runs on OpenCV CPU. Optional YOLO ONNX exports require `python -m pip install onnx onnxruntime` and compatible class metadata. For OpenVINO, install `python -m pip install "openvino>=2024.0.0"`, select the OpenVINO engine and browse to an Ultralytics `*_openvino_model` directory containing the corresponding XML, BIN and metadata.yaml. Match inference size to the export. Validate the chosen backend and input size with local footage before deployment.

### Local access and retention

There is no app password. Anyone with access to the running desktop can change settings, select models, view evidence and export reports. The dashboard hides thumbnails until **Show images** is selected and hides them again for each new session. Evidence access, settings changes and exports are recorded in the local SQLite audit log. File permissions under `storage/` and `logs/` and camera stream authentication remain in effect. The app does not encrypt the database, images or reports. Use a dedicated OS account and lock the workstation when unattended.

Daily cleanup in the active data directory checks closed sessions against the configured retention period (default 90 days). It removes their managed session JPEGs, automatic reports and related database records. Active sessions, persistent numbering, audit logs and separately exported copies are retained. Restrict exported files independently. Back up the whole private data directory with the application closed. Never put live evidence in a source repository.

## Performance and operation

Each live source has one latest-frame slot. Inference reads the freshest available observations. A separate tracking worker processes ByteTrack updates. The session worker commits changes through the SQLite and evidence workers before accepting the next batch. Report generation runs on its own queue. Qt displays immutable image buffers, receives events via signals and adds timeline rows only when events change.

Enable **System Settings → Show developer performance metrics** for measured camera rates, processing rate per batch, inference latency, preview refresh rate, machine CPU usage, process memory, frames replaced before inference and queued frames. The UI rate counts ticks delivering new previews. Hover over **Currently Inside** for current reliable stays and unknown-duration counts. The time visible on the dashboard comes from observations and the live clock. Recorded sessions use media time.

For a small CPU-only installation, begin with 720p or 1080p inputs and the default 8 inference updates per second. Measure the live performance on the target computer. A rising frame replacement count is expected when capture is faster than inference. If the achieved inference rate misses doorway events, tune inference sizes and camera placement before adjusting movement thresholds. The requested 2K and 4K resolutions depend on camera support, bandwidth and decoding capacity.

## Testing and troubleshooting

With the virtual environment active, run `python -m pytest -q` from this directory. Tests create disposable SQLite databases and media. Integration tests use local model files and sample images included with Ultralytics. Tests requiring unavailable weights skip rather than invent results. For a targeted check use `python -m pytest -q tests/test_startup.py tests/test_end_to_end.py`.

| Symptom | Check |
| --- | --- |
| Missing package or DLL | Use the 64-bit 3.11 environment used for installation. Run `python -m pip check`. On Windows check the current Microsoft Visual C++ x64 runtime. |
| Qt reports a platform plugin error | Run in a graphical login. Check the Ubuntu dependencies above. Avoid forcing Qt5 plugin paths for PySide6. |
| Startup reports locked storage | Close any other running instance in the same installation. Check write access and free space. On Windows use a local NTFS directory under the monitoring account. |
| Camera offline | Check USB index, exclusive access, OS permissions, stream connectivity, environment variables and codec. The details appear on the camera page. Live sources retry. |
| MODEL MISSING or Invalid | Inspect AI Model Settings and the file paths and class names above. Reapply settings after replacing model files. Without a working person model only previews are available. |
| An ID or face stays pending | Check model state, presentation position, lighting, blur, minimum pixel size, overlap and uninterrupted visibility. Present one card at a time. |
| Session won't close | Check matched counts and the clear inside-zone view. Review missed crossings and camera gaps. A timeout cannot substitute for a missing exit. |
| No previous history visible | Check whether a video source is selected. Video and live data are isolated. |
| PDF unavailable | Review free space, file locks and output permissions. Missing evidence is labeled in the PDF. Managed exports are retried on startup. |

## Source layout

```text
VaultGuardAI/
  main.py  requirements.txt  README.md  run.bat  run.sh
  config/     __init__.py  default.yaml  cameras.yaml  models.yaml  roi.yaml
  core/       runtime.py  session_service.py  session_manager.py  state_machine.py
              workflow_manager.py  occupancy_manager.py  event_manager.py  alert_manager.py
  cameras/    camera_manager.py  camera_worker.py  video_source.py
  inference/  inference_worker.py  person_detector.py  person_tracker.py
              id_card_detector.py  face_detector.py  door_detector.py
  engines/    entrance_engine.py  capture_engine.py  quality_engine.py
              crossing_engine.py  vault_engine.py
  database/   database_manager.py  schema.py
  services/   evidence_service.py  local_storage.py  notification_service.py
              exports.py  report_service.py
  ui/         main_window.py  dashboard.py  history_page.py  alerts_page.py
              camera_settings.py  model_settings.py  system_settings.py
              roi_editor.py  icons.py
    widgets/  activity.py  captures.py  live_camera.py  settings.py
    styles/   app.qss
  assets/     icons/  logos/
  models/     person/  id_card/  face/  door/
  storage/    sessions/  reports/  video-tests/  vault.sqlite3  (created as needed)
  logs/       vault.log  (rotating)
  docs/       dashboard.png  VALIDATION.md  SETTINGS.md  prompt.txt
  releases/   VaultGuardAI-V1.0.zip
  tests/      pytest fixtures, component and end-to-end checks
```

## Before deployment

See [validation and limitations](docs/VALIDATION.md) for the tests run and remaining checks.

1. Train or obtain the site-specific ID-card and optional door detectors. Measure false positives and misses under real lighting, including printed card portraits, partial obstruction and two people presenting together.
2. Calibrate the polygons and line with both camera feeds. Compare synchronized recordings with independently recorded arrivals, entries, exits and stay intervals. Include simultaneous crossings, re-entry and blind spots.
3. Run a sustained on-site test with both cameras, including reconnection, application restart, disk pressure and power recovery. Perform this on each OS and computer type that will be deployed. A successful component test does not establish field accuracy.
4. Consider an audited administrator reconciliation workflow for genuinely missed crossings and local storage encryption for sensitive deployments. Keep any corrections separate from observed evidence.
