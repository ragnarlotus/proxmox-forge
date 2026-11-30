#!/usr/bin/env python3
"""Validate read-only LXC restore observations and serialize the restore plan."""

import json
import sys


def snapshot_list_safe(snapshots):
    """Reject persistent snapshots and malformed entries before forced restore."""
    return isinstance(snapshots, list) and all(
        isinstance(item, dict) and item.get("name") == "current"
        for item in snapshots
    )


def restore_fields(plan):
    """Return the existing ordered Bash restore-plan fields."""
    if not isinstance(plan, dict):
        raise ValueError("restore plan is not an object")

    rootfs = plan.get("rootfs")
    if not isinstance(rootfs, str):
        raise ValueError("restore plan has no rootfs")

    current_rootfs_volume = plan.get("current_rootfs_volume")
    if not isinstance(current_rootfs_volume, str):
        raise ValueError("restore plan has no current rootfs volume")

    mounts = plan.get("mounts")
    if not isinstance(mounts, list):
        raise ValueError("restore plan mounts are not an array")

    preserve = plan.get("preserve")
    if not isinstance(preserve, list):
        raise ValueError("restore plan preserve list is not an array")

    storages = plan.get("storages")
    if not isinstance(storages, list):
        raise ValueError("restore plan storages are not an array")

    fields = [rootfs, str(len(mounts))]

    for mount in mounts:
        if not isinstance(mount, dict):
            raise ValueError("invalid restore mount entry")
        key = mount.get("key")
        value = mount.get("value")
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("restore mount has no key or value")
        fields.extend((key, value))

    fields.append(str(len(preserve)))
    for item in preserve:
        if not isinstance(item, dict):
            raise ValueError("invalid preserve entry")
        key = item.get("key")
        volume = item.get("volume")
        value = item.get("value")
        if not isinstance(key, str) or not isinstance(volume, str) or not isinstance(value, str):
            raise ValueError("preserve entry has no key, volume, or value")
        fields.append(volume)

    fields.append(str(len(storages)))
    for storage in storages:
        if not isinstance(storage, str) or not storage:
            raise ValueError("invalid restore storage entry")
        fields.append(storage)
    # Build the complete record before writing anything. A NUL in a field
    # would otherwise introduce an extra Bash argument.
    if any("\0" in field for field in fields):
        raise ValueError("restore plan contains a NUL byte")
    return fields


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("plan", "snapshots"):
        sys.exit("usage: restore_data.py plan|snapshots")
    mode = sys.argv[1]
    try:
        data = json.load(sys.stdin)
    except ValueError as exc:
        if mode == "snapshots":
            sys.exit(f"ERROR: could not parse current LXC snapshot list: {exc}")
        sys.exit(f"invalid restore plan JSON: {exc}")

    if mode == "snapshots":
        if not snapshot_list_safe(data):
            sys.exit("ERROR: refusing pct restore --force: persistent LXC snapshots may be destroyed")
        return 0

    try:
        fields = restore_fields(data)
        record = b"\0".join(field.encode() for field in fields) + b"\0"
    except ValueError as exc:
        sys.exit(str(exc))
    sys.stdout.buffer.write(record)
    return 0


if __name__ == "__main__":
    sys.exit(main())
