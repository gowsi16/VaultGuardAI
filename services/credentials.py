"""OS-protected camera secrets. Never persist plaintext credential material."""
import base64
import ctypes
import os
from pathlib import Path
import re
import shutil
import subprocess


def _name(reference):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', reference):
        raise ValueError('Invalid credential reference.')
    return reference


def _dpapi(data, decrypt=False):
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_char))]
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    output = Blob()
    library = ctypes.WinDLL('crypt32', use_last_error=True)
    api = library.CryptUnprotectData if decrypt else library.CryptProtectData
    api.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    api.restype = wintypes.BOOL
    if not api(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise OSError(ctypes.get_last_error(), 'OS credential protection unavailable.')
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(output.data, ctypes.c_void_p))


class CredentialStore:
    def __init__(self, root=None):
        self.root = Path(root) if root else Path(__file__).resolve().parents[1] / 'storage' / 'credentials'

    def save(self, reference, secret):
        reference = _name(reference)
        if os.name == 'nt':
            from config import _atomic_write
            from services.local_storage import protect
            protect(self.root)
            _atomic_write(self.root / (reference + '.dpapi'), base64.b64encode(_dpapi(secret.encode())).decode())
        else:
            command = shutil.which('secret-tool')
            if not command: raise ValueError('Install libsecret-tools and unlock the desktop keyring, or use an environment-variable URL.')
            result = subprocess.run([command, 'store', '--label=VaultGuardAI camera', 'application', 'VaultGuardAI', 'camera', reference],
                                    input=secret, text=True, capture_output=True, timeout=15)
            if result.returncode: raise OSError('Desktop keyring could not save the camera credential.')
        return 'vault-secret:' + reference

    def load(self, reference):
        reference = _name(reference)
        if os.name == 'nt':
            encoded = (self.root / (reference + '.dpapi')).read_bytes()
            return _dpapi(base64.b64decode(encoded, validate=True), decrypt=True).decode()
        command = shutil.which('secret-tool')
        if not command: raise ValueError('Desktop keyring unavailable.')
        result = subprocess.run([command, 'lookup', 'application', 'VaultGuardAI', 'camera', reference],
                                text=True, capture_output=True, timeout=15)
        if result.returncode or not result.stdout.strip(): raise OSError('Camera credential unavailable.')
        return result.stdout.rstrip('\n')

    def delete(self, reference):
        reference = _name(reference)
        if os.name == 'nt':
            (self.root / (reference + '.dpapi')).unlink(missing_ok=True)
            return
        command = shutil.which('secret-tool')
        if command:
            subprocess.run([command, 'clear', 'application', 'VaultGuardAI', 'camera', reference],
                           text=True, capture_output=True, timeout=15)
