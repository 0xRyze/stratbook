"""Exchange API keys: stored in the OS keychain, never in files the repo or Claude can see.

macOS: the login Keychain (``security`` command, service "stratbook").
Elsewhere: ``~/.stratbook/secrets/<name>.json`` with owner-only permissions (0600), and
the dashboard says so.
"""
import json
import os
import platform
import subprocess
from typing import Dict, Optional

from . import state

SERVICE = "stratbook"


def backend() -> str:
    return "macOS Keychain" if platform.system() == "Darwin" else "private file (~/.stratbook/secrets, owner-only)"


def save(name: str, secret: Dict[str, str]) -> None:
    blob = json.dumps(secret)
    if platform.system() == "Darwin":
        subprocess.run(["security", "add-generic-password", "-U", "-s", SERVICE, "-a", name, "-w", blob],
                       check=True, capture_output=True)
        return
    d = state.home() / "secrets"
    d.mkdir(mode=0o700, exist_ok=True)
    p = d / f"{name}.json"
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(blob)


def load(name: str) -> Optional[Dict[str, str]]:
    if platform.system() == "Darwin":
        r = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-a", name, "-w"],
                           capture_output=True, text=True)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
    p = state.home() / "secrets" / f"{name}.json"
    return json.loads(p.read_text()) if p.exists() else None


def delete(name: str) -> None:
    if platform.system() == "Darwin":
        subprocess.run(["security", "delete-generic-password", "-s", SERVICE, "-a", name], capture_output=True)
        return
    p = state.home() / "secrets" / f"{name}.json"
    if p.exists():
        p.unlink()
