#!/usr/bin/env python3
"""Read-only release discovery using previously inspected LXC OS identity."""

import re
import sys

from debian import releases as debian
from ubuntu import releases as ubuntu

VERSION = re.compile(r"[1-9][0-9]{0,2}(?:\.[0-9]{1,6})*")
OS_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
VMID = re.compile(r"[1-9][0-9]{0,8}")
ADAPTERS = {"debian": debian, "ubuntu": ubuntu}


def discover(targets, references=None):
    """Report one observation per VMID; reuse up to one reference per distribution."""
    references = dict(references or {})
    for vmid, os_id, version in targets:
        stable = candidate = None
        reference_fields = {}
        adapter = ADAPTERS.get(os_id)
        if os_id == "unknown":
            status, reason = "unknown", "installed_os_unknown"
        elif adapter is None:
            status, reason = "unsupported", "distribution_not_supported"
        elif not adapter.valid_version(version):
            status, reason = "unknown", "installed_version_unknown"
        else:
            if os_id not in references:
                references[os_id] = adapter.fetch_stable()
            reference, metadata_reason = references[os_id]
            status, reason, stable, candidate = adapter.observe(version, reference, metadata_reason)
            data, extra = adapter.reference_fields(reference)
            reference_fields = {
                "reference_data": data, "reference_extra": extra,
                "reference_reason": metadata_reason,
            }
        yield {
            "vmid": vmid,
            "os_id": os_id,
            "os_version": version,
            "os_release_status": status,
            "stable_version": stable.version if stable else "-",
            "stable_codename": stable.codename if stable else "-",
            "target_version": candidate.version if candidate else "-",
            "target_codename": candidate.codename if candidate else "-",
            "reason": reason,
            **reference_fields,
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
        if len(version) > 64 or not VERSION.fullmatch(version):
            version = "unknown"
        targets.append((vmid, os_id, version))
    return targets


def main(args):
    try:
        references = {}
        if args[:1] == ["--reference"]:
            if len(args) < 5 or args[1] not in ADAPTERS:
                raise ValueError("missing or unsupported run-local stable reference")
            references[args[1]] = ADAPTERS[args[1]].parse_reference(*args[2:5])
            args = args[5:]
        targets = parse_targets(args)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    for observation in discover(targets, references):
        print(" ".join(f"{key}={value}" for key, value in observation.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
