#!/usr/bin/env python3
"""Interpret live Proxmox backup jobs without executing backup mutations."""

import json
import os
import re
import subprocess
import sys


def is_false(value):
    return value is None or value is False or value == 0 or value == "" or value == "0"


def contains_vmid(value, wanted):
    return value is not None and wanted in [item for item in re.split(r"[,\s]+", str(value)) if item]


def load_jobs(stream):
    jobs = json.load(stream)
    if not isinstance(jobs, list):
        raise ValueError("backup jobs response is not an array")
    return jobs


def enabled_node_jobs(jobs, node):
    for job in jobs:
        if not isinstance(job, dict):
            continue
        if "enabled" in job and is_false(job["enabled"]):
            continue
        if job.get("node") is not None and str(job["node"]) != node:
            continue
        yield job


def matching_jobs(jobs, node, vmid):
    matches = []
    for job in enabled_node_jobs(jobs, node):
        if job.get("vmid") is not None:
            applies = contains_vmid(job["vmid"], vmid)
        else:
            applies = not is_false(job.get("all")) and not contains_vmid(job.get("exclude"), vmid)
        if applies:
            matches.append(job)
    return matches


def node_storages(jobs, node):
    # Host configuration backups consider every enabled job for the node,
    # not just jobs matching an individual guest.
    storages = set()
    for job in enabled_node_jobs(jobs, node):
        storage = job.get("storage")
        if storage is None or isinstance(storage, (dict, list)):
            continue

        storage = str(storage)
        if storage:
            storages.add(storage)
    return sorted(storages)


def scalar_value(key, value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, dict):
        parts = []
        for subkey in sorted(value):
            subvalue = value[subkey]
            if isinstance(subvalue, (dict, list)):
                raise ValueError(f"unsupported nested value in backup option {key}")
            if subvalue is None:
                text = ""
            elif isinstance(subvalue, bool):
                text = "1" if subvalue else "0"
            else:
                text = str(subvalue)
            parts.append(f"{subkey}={text}")
        return ",".join(parts)
    raise ValueError(f"unsupported Proxmox backup option shape for {key}")


def backup_parameters(jobs, node, vmid, usage):
    matches = matching_jobs(jobs, node, vmid)
    if not matches:
        raise ValueError(f"no enabled Proxmox backup job applies to LXC {vmid}")
    if len(matches) > 1:
        raise ValueError(
            f"multiple enabled Proxmox backup jobs apply to LXC {vmid}; "
            "Forge will not choose implicitly"
        )
    job = matches[0]
    accepted = set(re.findall(r"^\s*--([a-z0-9][a-z0-9-]*)\b", usage, re.MULTILINE))

    if not accepted:
        raise ValueError("could not discover vzdump CLI parameters")

    skip = {
        "all",
        "enabled",
        "exclude",
        "id",
        "next-run",
        "node",
        "repeat-missed",
        "schedule",
        "type",
        "vmid",
    }
    params = []

    if job.get("id") is not None and "job-id" in accepted:
        params.append(("job-id", str(job["id"])))

    for key in sorted(job):
        if key in skip or key not in accepted:
            continue

        # Forge currently creates LXC backups; Proxmox documents fleecing as VM-only.
        if key == "fleecing":
            continue

        value = scalar_value(key, job[key])
        if value is not None:
            params.append((key, value))

    storages = [value for name, value in params if name == "storage"]

    if len(storages) != 1:
        raise ValueError("backup plan must contain exactly one storage parameter")

    if not storages[0]:
        raise ValueError("backup storage value is missing")

    output = [storages[0]]
    for name, value in params:
        output.extend((f"--{name}", value))
    # A NUL in API text would split an argument in the Bash consumer.
    if any("\0" in item for item in output):
        raise ValueError("backup policy contains a NUL byte")
    return output


def fail(vmid, reason):
    print(f"CONFLICT: LXC {vmid}: {reason}", file=sys.stderr)
    return False


def check_conflicts(jobs, node, create_backup, automatic_recovery, vmids):
    ok = True

    for vmid in vmids:
        if not vmid.isdigit():
            ok = fail(vmid, "invalid VMID") and ok
            continue

        try:
            if not create_backup:
                raise ValueError("backup-only updates require CREATE_BACKUP_BEFORE_LXC_UPDATE=true")

            matching = matching_jobs(jobs, node, vmid)

            if len(matching) != 1:
                raise ValueError(f"expected one applicable enabled backup job, found {len(matching)}")
            job = matching[0]
            if not isinstance(job.get("storage"), str) or not job["storage"]:
                raise ValueError("backup job has no storage")

            if not automatic_recovery:
                continue

            # pct restore --force could destroy older persistent snapshots. Do not
            # remove them automatically or start an update that cannot be recovered.
            snaps = subprocess.run(
                ["pvesh", "get", f"/nodes/{node}/lxc/{vmid}/snapshot",
                 "--output-format", "json"],
                capture_output=True, text=True, check=True,
            )
            snapshots = json.loads(snaps.stdout)
            if not isinstance(snapshots, list) or any(
                not isinstance(s, dict) or s.get("name") != "current"
                for s in snapshots
            ):
                raise ValueError(
                    "automatic backup restore would destroy existing persistent snapshots; "
                    "review/remove them manually before updating"
                )

            config = subprocess.run(
                ["pct", "config", vmid], capture_output=True, text=True, check=True,
            )
            rootfs = [line.split(":", 1)[1].strip()
                      for line in config.stdout.splitlines()
                      if line.startswith("rootfs:")]
            if len(rootfs) != 1 or not re.match(r"^[a-zA-Z0-9_-]+:[^,\s]+", rootfs[0]):
                raise ValueError("backup recovery requires a storage-backed rootfs")

        except (ValueError, KeyError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
            ok = fail(vmid, exc) and ok
    return 0 if ok else 1


def main():
    mode, node, *args = sys.argv[1:]
    try:
        jobs = load_jobs(sys.stdin)
    except ValueError as exc:
        if mode == "conflicts":
            sys.exit(f"ERROR: invalid Proxmox backup job data: {exc}")
        sys.exit(str(exc))
    try:
        if mode == "storages" and not args:
            for storage in node_storages(jobs, node):
                print(storage)
        elif mode == "plan" and len(args) == 1:
            fields = backup_parameters(jobs, node, args[0], os.environ["USAGE_TEXT"])
            sys.stdout.buffer.write(b"\0".join(item.encode() for item in fields) + b"\0")
        elif mode == "conflicts" and len(args) >= 3:
            return check_conflicts(jobs, node, args[0] == "true", args[1] == "true", args[2:])
        else:
            raise ValueError("invalid backup job helper arguments")
    except (ValueError, KeyError) as exc:
        sys.exit(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
