# Monitoring options

The checked installation uses the following factory values. Saving changes in the app writes a local override to `storage/settings.yaml`. Restart monitoring to apply saved changes.

## Navigation

| Page | Available actions |
| --- | --- |
| Live Monitoring | View connected cameras only in an equal-split grid (person boxes on normal preview; double-click for fullscreen diagnostics), Live Outside ROI count, Live Inside crossing vs ROI count, session Entry/Exit counters, Dwell Time, Live Activity, Entry & Exit Snaps, Face & ID Card Snaps, and independent per-person workflow status. |
| Session History | View Monitoring Sessions (12 columns in local timezone), Combined Sessions, Individual Visits, and Legacy Sessions; filter by session ID, date range and status; inspect timeline, snapshots, visits and violations; generate and open PDF audit reports. |
| Alerts | Search session IDs, messages and notes. Filter by status and review details. |
| Camera Configuration | Configure RTSP URLs per camera (Show/Hide, OS credential storage), Test Connection, Connect, Disconnect, Save, Remove Camera, and draw Outside ROI, Doorway ROI, Inside ROI, Entry line, Exit line, Ignore ROI, and Reverse direction on live preview. |
| AI Model Settings | Choose local weights, model thresholds, backend, capture quality and tracker parameters. |
| System Settings | Set branch, device ID, overlays, performance display, timing, retention and crossing sensitivity. |
| About | View the product version and scope. |

The app has no password prompt or administrator lock. Any operator at the running desktop can access these options. Thumbnails start hidden. Local audit logging, OS storage permissions and stream credentials remain in place.

## Device and cameras

| Setting | Current value |
| --- | --- |
| Branch and device | Main Branch, VLT-01 |
| Entrance and vault inputs | USB 0 and USB 1 |
| Requested video per camera | 1920 × 1080, 30 FPS |
| Rotation and horizontal flip | 0°, off |
| Reconnect delay | 3 seconds |
| Synchronized video test | Off |
| Recording offsets | 0 seconds on both cameras |
| Stream URLs and video files | Unset |
| Detection overlays | On |
| Developer performance metrics | Off |
| Retention | 90 days for closed sessions and managed evidence and reports |

Source choices are USB, RTSP, IP stream, local MP4 or AVI, and disabled. USB resolution choices are 1280 × 720, 1920 × 1080, 2560 × 1440 and 3840 × 2160. Rotation choices are 0°, 90°, 180° and 270°. Delivered resolution and frame rate depend on the devices.

## Timing and tracking

| Setting | Current value |
| --- | --- |
| Confirm arrival | 1 second |
| Confirm empty vault | 5 seconds |
| No-entry inactivity timeout | 60 seconds |
| Wait for remaining person | 30 seconds |
| Track loss tolerance | 2 seconds |
| Inference target | 8 updates per second |
| Stable capture | At least 3 frames spanning 0.4 seconds |
| Blur threshold | 35, variance of the Laplacian |
| Crossing confirmation | 2 destination frames |
| Line hysteresis and minimum movement | 0.02 and 0.06 in normalized coordinates |
| ByteTrack high and low thresholds | 0.50 and 0.10 |
| New track threshold | 0.60 |
| Match threshold | 0.80 |
| Track buffer | 30 frames |

## Models

All four model configurations use CPU. The YOLO models also offer OpenVINO for compatible exports. Minimum size refers to the short side of the detection in original pixels.

| Model | Setting and file availability | Confidence | IoU | Input size | Minimum size |
| --- | --- | ---: | ---: | ---: | ---: |
| Person, YOLO11n | Enabled, installed | 25% | 0.45 | 640 | 24 px |
| Face, YuNet | Enabled, installed | 85% | 0.30 | 640 | 60 px |
| ID card | Enabled, weights missing | 55% | 0.45 | 640 | 48 px |
| Door | Disabled, weights missing | 65% | 0.45 | 416 | 32 px |

The [model configuration](../config/models.yaml) contains the exact paths. Card captures remain pending without the custom weights.

## Camera regions

These are starting positions for calibration. Percentages measure from the left and top edges of each oriented image.

| Region | Horizontal range | Vertical range |
| --- | --- | --- |
| Entrance | 3–97% | 4–98% |
| ID presentation | 25–75% | 10–98% |
| Door | 22–78% | 8–78% |
| Outside | Full width | 0–50% |
| Inside | Full width | 50–100% |

The crossing line runs horizontally across the middle. Top to bottom counts as entry, bottom to top as exit. Direction reversal is off. Neither camera has ignored regions.
