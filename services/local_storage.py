"""Keep new local data private to the account running the desktop."""
import os
from pathlib import Path
import subprocess


def protect(directory: Path):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if directory.is_symlink():
        raise RuntimeError("Storage must be a local directory.")
    if os.name != "nt":
        directory.chmod(0o700)
        return
    # Apply a protected DACL on our app directory. Do not change any parent ACLs.
    import csv
    system = Path(os.environ["SystemRoot"]) / "System32"
    options = dict(check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    result = subprocess.run([system / "whoami.exe", "/user", "/fo", "csv", "/nh"], **options)
    sid = next(csv.reader(result.stdout.decode("ascii", "replace").splitlines()))[-1]
    if not sid.startswith("S-1-"):
        raise RuntimeError("Cannot determine local user.")
    subprocess.run([system / "icacls.exe", directory, "/inheritance:r", "/grant:r",
                    f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"], **options)
