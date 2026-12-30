"""Persisted names for the three operator monitoring modes."""

UNIFIED = 'Unified Monitoring'
CAMERA = 'Camera Monitoring'
RFID = 'RFID Monitoring'
MODES = (UNIFIED, CAMERA, RFID)


def uses_cameras(mode):
    return mode in (UNIFIED, CAMERA)


def uses_rfid(mode):
    return mode in (UNIFIED, RFID)
