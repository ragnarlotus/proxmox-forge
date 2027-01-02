"""Official Debian stable metadata and Debian major-release comparison."""

import re
import subprocess
from dataclasses import dataclass

DEBIAN_STABLE_URL = "https://deb.debian.org/debian/dists/stable/Release"
VERSION = re.compile(r"([1-9][0-9]{0,2})(?:\.[0-9]{1,6})*")
CODENAME = re.compile(r"[a-z][a-z0-9-]{0,63}")


@dataclass(frozen=True)
class Release:
    major: int
    codename: str

    @property
    def version(self):
        return str(self.major)


def major_version(value):
    match = VERSION.fullmatch(value)
    return int(match.group(1)) if match else None


def valid_version(version):
    return major_version(version) is not None


def parse_debian_release(text):
    """Validate metadata fields; never execute downloaded content."""
    required = {"Origin", "Label", "Suite", "Version", "Codename"}
    fields = {}
    for line in text.splitlines():
        if line.startswith((" ", "\t")) or not line:
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError("invalid Debian Release header")
        if key in required:
            if key in fields:
                raise ValueError("duplicate Debian Release field")
            fields[key] = value.strip()
    if (set(fields) != required or fields["Origin"] != "Debian"
            or fields["Label"] != "Debian" or fields["Suite"] != "stable"):
        raise ValueError("not official stable Debian release metadata")
    major = major_version(fields["Version"])
    codename = fields["Codename"]
    if (major is None or not CODENAME.fullmatch(codename)
            or codename in {"stable", "oldstable", "oldoldstable", "testing",
                            "unstable", "sid", "experimental"}):
        raise ValueError("invalid stable Debian version or codename")
    return Release(major, codename)


def fetch_stable():
    """Fetch advisory release metadata over HTTPS with bounded transport."""
    try:
        result = subprocess.run(
            ["curl", "-q", "--fail", "--silent", "--show-error", "--location",
             "--connect-timeout", "3", "--max-time", "10",
             "--max-filesize", "1048576", "--proto", "=https",
             "--proto-redir", "=https", DEBIAN_STABLE_URL],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="strict", timeout=12, check=True,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None, "metadata_unavailable"
    try:
        return parse_debian_release(result.stdout), "metadata_available"
    except ValueError:
        return None, "metadata_invalid"


def compare(version, stable, metadata_reason):
    installed = major_version(version)
    if stable is None:
        return "unknown", metadata_reason
    if installed == stable.major:
        return "current", "stable_major_installed"
    if installed > stable.major:
        return "ahead", "installed_major_newer_than_stable"
    if installed + 1 == stable.major:
        return "available", "next_stable_major"
    return "intermediate_required", "non_adjacent_major"


def parse_reference(version, codename, reason):
    """Accept only a bounded previous discovery result (including failures)."""
    if version == codename == "-" and reason in {"metadata_unavailable", "metadata_invalid"}:
        return None, reason
    if (re.fullmatch(r"[1-9][0-9]{0,2}", version)
            and CODENAME.fullmatch(codename)
            and codename not in {"stable", "oldstable", "oldoldstable", "testing",
                                 "unstable", "sid", "experimental"}
            and reason == "metadata_available"):
        return Release(int(version), codename), reason
    raise ValueError("invalid run-local stable reference")


def observe(version, reference, metadata_reason):
    status, reason = compare(version, reference, metadata_reason)
    return status, reason, reference, reference if status == "available" else None


def reference_fields(reference):
    return (reference.version, reference.codename) if reference else ("-", "-")
