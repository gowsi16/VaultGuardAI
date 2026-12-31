# Live Monitoring modes

Run `python main.py` from the repository root on Windows. The application uses
its `.venv` interpreter when present. Build the x86 RFID bridge first with
`rfid_bridge\build.cmd` and follow [RFID setup](RFID.md) for reader and antenna
configuration.

Choose a mode from the dropdown at the top of **Live Monitoring**, then click
**Start Monitoring**. The dropdown locks until **Stop Monitoring** is clicked.

| Mode | Session owned devices | Main view |
| --- | --- | --- |
| Unified Monitoring | Enabled cameras and RFID readers | Camera dashboard with RFID status and activity |
| Camera Monitoring | Enabled cameras | Camera dashboard; RFID dependent SOP steps are Not Active |
| RFID Monitoring | Enabled RFID readers | RFID summary and live tag table |

Unified Monitoring is the default. Enabled session owned readers start inventory
automatically and resume it after a bounded reconnection. A reader failure leaves
camera monitoring running and marks tag presence uncertain. Stop closes only
session owned readers. Standalone controls in **Configuration → RFID Setup** remain available
for setup; a session owned reader displays **Controlled by Monitoring Session**.

Monitoring session history records the exact mode, start and end times, duration,
status, linked RFID reads, camera events, violations and report reference. Older
sessions retain their records and display **Legacy Monitoring** because their
original mode was not recorded.

RFID Monitoring does not infer a physical person count or a vault crossing from
tag reads. Physical CF81x validation still requires the installed reader and
antennas; simulator readers are used only in automated tests.
