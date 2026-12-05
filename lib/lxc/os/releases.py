#!/usr/bin/env python3
"""Read-only release discovery using previously inspected LXC OS identity."""

import re
import subprocess
import sys
from dataclasses import dataclass

DEBIAN_STABLE_URL = "https://deb.debian.org/debian/dists/stable/Release"
VERSION = re.compile(r"([1-9][0-9]{0,2})(?:\.[0-9]{1,6})*")
OS_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
CODENAME = re.compile(r"[a-z][a-z0-9-]{0,63}")
VMID = re.compile(r"[1-9][0-9]{0,8}")


@dataclass(frozen=True)
class Release:
    major: int
    codename: str


def major_version(value):
    match = VERSION.fullmatch(value)
    return int(match.group(1)) if match else None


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


def fetch_debian_stable():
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


def discover(targets, reference=None):
    """Report one observation per VMID; reuse an explicit run-local reference."""
    stable, metadata_reason = reference or (None, "metadata_unavailable")
    fetched = reference is not None
    for vmid, os_id, version in targets:
        installed = major_version(version)
        reference = None
        if os_id == "unknown":
            status, reason = "unknown", "installed_os_unknown"
        elif os_id != "debian":
            status, reason = "unsupported", "distribution_not_supported"
        elif installed is None:
            status, reason = "unknown", "installed_version_unknown"
        else:
            if not fetched:
                stable, metadata_reason = fetch_debian_stable()
                fetched = True
            reference = stable
            if stable is None:
                status, reason = "unknown", metadata_reason
            elif installed == stable.major:
                status, reason = "current", "stable_major_installed"
            elif installed > stable.major:
                status, reason = "ahead", "installed_major_newer_than_stable"
            elif installed + 1 == stable.major:
                status, reason = "available", "next_stable_major"
            else:
                status, reason = "intermediate_required", "non_adjacent_major"

        candidate = reference if status == "available" else None
        yield {
            "vmid": vmid,
            "os_id": os_id,
            "os_version": version,
            "os_release_status": status,
            "stable_version": str(reference.major) if reference else "-",
            "stable_codename": reference.codename if reference else "-",
            "target_version": str(candidate.major) if candidate else "-",
            "target_codename": candidate.codename if candidate else "-",
            "reason": reason,
        }


def parse_targets(args):
    """Consume already-inspected VMID, os_id and os_version triples."""
    if not args or len(args) % 3:
        raise ValueError("expected VMID OS_ID OS_VERSION triples")
    targets = []
    seen = set()
    for i in range(0, len(args), 3):
        vmid, os_id, version = args[i:i + 3]
        if not VMID.fullmatch(vmid) or vmid in seen:
            raise ValueError("invalid or duplicate VMID")
        seen.add(vmid)
        if not OS_ID.fullmatch(os_id):
            os_id = "unknown"
        if len(version) > 64 or major_version(version) is None:
            version = "unknown"
        targets.append((vmid, os_id, version))
    return targets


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


def main(args):
    try:
        reference = None
        if args[:1] == ["--reference"]:
            if len(args) < 4:
                raise ValueError("missing run-local stable reference")
            reference = parse_reference(*args[1:4])
            args = args[4:]
        targets = parse_targets(args)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    for observation in discover(targets, reference):
        print(" ".join(f"{key}={value}" for key, value in observation.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
