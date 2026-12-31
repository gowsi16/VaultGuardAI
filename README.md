# VaultGuardAI

**AI-Powered Vault Monitoring & Auditing System**

VaultGuardAI is a Python desktop application designed for banking vault monitoring. It combines computer vision, IP cameras, RFID observations and configurable SOP rules to monitor vault activities, capture evidence and maintain audit records.

---

## Features

- **Live Monitoring** — Monitor active cameras and person detections.
- **Person Counting** — Observe people inside and outside the vault.
- **Entry & Exit Detection** — Confirm directional doorway crossings.
- **RFID Monitoring** — Monitor tags, readers and antennas.
- **Evidence Capture** — Store face, ID card, entry and exit snapshots.
- **SOP Compliance** — Detect configured operational violations.
- **Session History** — Review previous monitoring sessions.
- **PDF Reports** — Generate audit reports with supporting evidence.
- **System Health** — Monitor hardware and application status.
- **Dark Interface** — Desktop interface built with PySide6.

---

## Monitoring Modes

| Mode | Function |
|---|---|
| Unified Monitoring | Cameras, RFID and SOP monitoring |
| Camera Monitoring | Computer vision and camera evidence |
| RFID Monitoring | RFID inventory and tag presence |

See [mode usage](docs/MONITORING_MODES.md) for detailed mode behavior.

---

## System Architecture

```mermaid
flowchart TD
    A[IP Cameras] --> B[Computer Vision]
    C[RFID Readers] --> D[RFID Service]
    B --> E[Monitoring Engine]
    D --> E
    E --> F[SOP Rule Engine]
    E --> G[Evidence Storage]
    F --> H[Alerts]
    E --> I[SQLite Database]
    G --> J[PDF Reports]
    I --> J
    E --> K[Live Dashboard]
```

---

## Vault Monitoring Workflow

1. Start monitoring.
2. Connect configured cameras and RFID readers.
3. Detect people approaching the vault.
4. Capture face and ID card evidence when available.
5. Record RFID observations.
6. Confirm physical vault entry.
7. Monitor occupancy and SOP conditions.
8. Confirm physical vault exit.
9. Calculate dwell time from entry and exit timestamps.
10. Save evidence and generate audit reports.

---

## Camera Zones

| Zone | Purpose |
|---|---|
| Vault Room | Inside occupancy monitoring |
| Vault Entrance | Entry, exit and evidence capture |
| Branch Entrance | Branch entrance monitoring |
| Hall | Configurable outside person counting |

Configure cameras using RTSP URLs and draw monitoring regions directly on camera previews.

---

## Main Menu

| Menu | Description |
|---|---|
| Live Monitoring | Start monitoring and view live activity |
| Evidence | Review snapshots and recordings |
| Reports | Review sessions, alerts and PDF reports |
| Configuration | Configure cameras, RFID, zones and SOP rules |

Live Monitoring defaults to Unified Monitoring; select Camera Monitoring or RFID Monitoring before starting a session (stop the active session before changing modes). Evidence groups entry and exit, face, ID card, violation, and recording files, while the All Evidence Records tab retains the complete audit view. Reports includes session history, alerts and violations, event history, daily, weekly, and monthly reports, and PDF export. Configuration includes General Settings, Camera Setup, Zone & ROI Setup, RFID Setup, SOP Rules, Recording & Storage, and System Health. Historical records stay in the existing SQLite database.

---

## Technology Stack

| Component | Technology |
|---|---|
| Language | Python 3.11 |
| Desktop UI | PySide6 |
| Computer Vision | OpenCV |
| Person Detection | Ultralytics YOLO |
| Object Tracking | ByteTrack |
| Face Detection | OpenCV YuNet |
| Database | SQLite |
| PDF Generation | ReportLab |
| Configuration | YAML |
| RFID | Reader SDK / adapter architecture |

---

## Installation

### Requirements

- Windows 10/11 or Ubuntu
- Python 3.11 (64-bit)
- Intel CPU
- 8 GB RAM recommended for initial testing
- RTSP-compatible IP cameras
- RFID hardware and compatible SDK for physical RFID monitoring

### Windows

Clone the repository.

```powershell
git clone https://github.com/gowsi16/VaultGuardAI.git
cd VaultGuardAI
```

Create the virtual environment.

```powershell
python -m venv .venv
```

Install dependencies.

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip

.\.venv\Scripts\python.exe -m pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cpu

.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Start the application.

```powershell
.\run.bat
```

Alternatively

```powershell
.\.venv\Scripts\python.exe main.py
```

### Ubuntu

Install Python 3.11, its venv support and the required Qt system libraries.

```bash
sudo apt update
sudo apt install libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-xinerama0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libegl1
```

```bash
python3.11 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt

bash run.sh
```

Ubuntu's default Python version may differ. Install Python 3.11 separately if required.

---

## AI Model Setup

Place trusted model files in the following directories.

| Model | Path |
|---|---|
| Person Detection | `models/person/yolo11n.pt` |
| Face Detection | `models/face/face_detection_yunet.onnx` |
| ID Card Detection | `models/id_card/best.pt` |
| Door Detection | `models/door/best.pt` |

ID card and door detection require compatible custom models. Optional detectors can be configured in the application.

The application loads local model files. Review upstream model licenses before commercial deployment.

---

## Camera Configuration

1. Open **Configuration**.
2. Select **Camera Setup**.
3. Add a camera.
4. Paste its RTSP URL.
5. Test the connection.
6. Connect the camera.
7. Configure monitoring regions.
8. Save the configuration.

Example RTSP URL

```text
rtsp://username:password@192.168.1.100:554/stream
```

Special characters in credentials must be URL-encoded.

---

## ROI Configuration

Configure regions using the camera preview.

- Outside ROI
- Doorway ROI
- Inside ROI
- Person Detection ROI
- ID Card Presentation ROI
- Ignore Region
- Entry Line
- Exit Line

Calibrate the regions using the final camera position and resolution.

---

## RFID Setup

Configure the reader using supported connection methods and map antenna observations to the appropriate zones.

**Configuration → RFID Setup** contains the native Qt reader configuration, standalone inventory, presence, history and diagnostics tabs. See [RFID installation and mapping](docs/RFID.md) for the Windows x86 bridge build, reader connection, and antenna setup.

Available functionality depends on the installed SDK and reader adapter.

For CF811 hardware using the supplied 32-bit Windows SDK, a separate x86 bridge may be required. Ubuntu requires compatible Linux libraries or a documented communication protocol.

Physical RFID integration must be validated with the actual reader.

---

## SOP Rules

Examples of configurable monitoring conditions include

- RFID missing at entry
- Extra RFID detected
- Single person inside vault
- Maximum occupancy exceeded
- Excessive dwell time
- Outside operating hours
- Incomplete entry evidence
- Occupancy mismatch
- Camera disconnected
- RFID reader disconnected

Rules should be configured according to the bank's approved SOP.

---

## Evidence & Reports

VaultGuardAI stores available evidence locally.

- Entry snapshots
- Exit snapshots
- Face snapshots
- ID card snapshots
- Violation evidence
- Session events
- RFID observations

Dwell time is calculated from confirmed entry and exit timestamps when reliable associations are available.

PDF reports support session review and audit documentation.

---

## Project Structure

```text
VaultGuardAI/
├── main.py
├── requirements.txt
├── run.bat
├── run.sh
├── config/
├── core/
├── cameras/
├── inference/
├── engines/
├── database/
├── services/
├── ui/
├── models/
├── storage/
├── logs/
├── docs/
└── tests/
```

---

## Testing

Run automated tests using the project environment.

```bash
python -m pytest -q
```

For Windows

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Validate camera detection, crossing counts, RFID coverage and evidence quality using real deployment conditions.

---

## Data Security

- Evidence is stored locally.
- Restrict access to application data and exported reports.
- Use a dedicated operating-system account.
- Keep camera credentials private.
- Exclude sensitive recordings, databases and RFID logs from Git.
- Configure retention according to bank policy.

The application does not establish employee identity through facial recognition.

---

## Performance

For CPU-based deployment

- Start with 720p or 1080p camera streams.
- Use lightweight person detection models.
- Configure inference rates per camera.
- Use OpenVINO where compatible.
- Benchmark performance on the actual deployment computer.

---

## Limitations

- Camera occlusion can affect person counting.
- RFID coverage depends on antenna placement and tag orientation.
- Card visibility detection requires suitable models or configured candidate detection.
- RFID reads alone cannot confirm a person's identity.
- Missing camera observations may require manual review.
- Hardware compatibility requires physical validation.

---

## Repository

[VaultGuardAI](https://github.com/gowsi16/VaultGuardAI)

---

## License

Review the repository license and third-party dependency licenses before redistribution or commercial deployment.

---

**VaultGuardAI — Intelligent Vault Monitoring, Evidence Collection and SOP Compliance.**
