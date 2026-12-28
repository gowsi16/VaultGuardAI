# Phase 1 verification

## Installation and automated checks

Tested on Windows with Python 3.11.2 and a clean project virtual environment installed from the README. This environment used CPU PyTorch 2.11.0, torchvision 0.26.0, Ultralytics 8.4.39, OpenCV 4.14.0, PySide6 6.12.1 and ReportLab 4.5.1.

* `python -m pip check` found no dependency conflicts.
* `python -m pytest -q` passed **126 tests** with the local YOLO11n and YuNet files installed.
* Both `python main.py` and `run.bat` reached the ready screen in offscreen Qt runs using temporary data directories with cameras disabled. An additional subprocess test exercised restart and exit with missing recordings and missing weights. The dashboard was inspected at 1366 × 716.
* Tests passed for stable arrivals and temporary IDs, multiple independent captures in both orders, card-portrait rejection, ambiguous ownership, poor-quality crops, directional crossing, partial exits, occlusion, no-entry closure, re-entry during clear-room verification, interrupted recordings, camera loss, alert generation and consecutive sessions.
* SQLite tests covered independent connections, rollback, sequence persistence and reopening an active session with preserved occupancy. A controlled test placed the final capture 35 milliseconds after a crossing. It remained a violation. At identical timestamps capture was processed first.
* Report tests rendered generated PDF pages and checked labels, timings, chronology, missing images, pagination and uncertain stays. Separate checks covered CSV filters, evidence access, atomic image writes, retention, retrying a queued report and failed export cleanup.

## Two recorded-input integration tests

Both checks used temporary clips generated from the images distributed with the installed Ultralytics package. The application processed these clips through its normal camera, inference, tracking, storage, UI and reporting code. These fixtures are synthetic and are excluded from live data.

1. A stationary entrance image followed by an empty view and continuously empty vault produced a **NO ENTRY** session, person images and a PDF. The absent ID model produced zero card records.
2. A separate pair used one image for an entrance presentation and a different moving crop to cross the doorway in both directions. The run produced one qualified face, zero cards, one entry, one exit and zero final occupants. The session closed as **COMPLETED** with an independent **NON-COMPLIANT** SOP result. The test confirmed the missing-card alert, evidence file dimensions, individual duration and automatic PDF.

## Outstanding validation

There were no site-specific ID or door weights, physical USB camera pair, authenticated RTSP source or real vault recording available for these checks. The successful-card and door-transition logic was verified with controlled observations. No accuracy, false-positive rate, throughput, long-term stability or camera-resolution claim follows from these checks.

The optional OpenVINO and YOLO ONNX export backends were not exercised. The Ubuntu launcher received a syntax check only. Validate Ubuntu, actual camera drivers and service-account permissions on the target machines. Direct power-loss testing, long-duration thermal behavior, real stream recovery and access-control review remain on-site tasks.

Temporary labels may change after prolonged occlusion or a restart. No biometric matching is used. An unmatched entry can keep a live session open indefinitely. Clear-room confirmation depends on camera coverage, detection quality and correct zone placement. The PDF uses standard Helvetica, which has limited non-Latin glyph support. Files are protected by OS permissions. The application allows local operators to change settings and access evidence without a password. Encryption at rest must be provided by the deployment environment.
