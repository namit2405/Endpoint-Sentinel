"""Read the immutable Windows release catalog from package sources."""

import hashlib
import json
import re
from pathlib import Path


BACKEND = Path(__file__).resolve().parent.parent
ROOT = BACKEND / "Installer" / "Windows"
WINDOWS_FILES = {
    "windows-agent.ps1": ROOT / "package" / "windows-agent.ps1",
    "windows-version.txt": ROOT / "package" / "windows-version.txt",
    "windows-integrity.ps1": ROOT / "package" / "windows-integrity.ps1",
    "windows-audit.ps1": ROOT / "windows_audit.ps1",
}
CATALOG = ROOT / "package" / "release-lock.json"


class PackageIntegrityError(Exception):
    """The release does not match its reviewed catalog."""


def verified_catalog():
    try:
        lock = json.loads(CATALOG.read_text(encoding="utf-8"))
        version = WINDOWS_FILES["windows-version.txt"].read_text(encoding="utf-8").strip()
        observed = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in WINDOWS_FILES.items()}
    except (OSError, UnicodeError, ValueError) as exc:
        raise PackageIntegrityError("Windows release files are missing or invalid") from exc
    if not re.fullmatch(r"\d+\.\d+\.\d+", version) or lock != {"version": version, "sha256": observed}:
        raise PackageIntegrityError("Windows package does not match its immutable release catalog")
    return lock
