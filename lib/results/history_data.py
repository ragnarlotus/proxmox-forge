"""Read and validate retained authoritative Forge run logs without rendering."""

import re
import shlex

from records import clean, parse, result_detail, summarize

RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}-[0-9]+")
FQDN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
EVENT = re.compile(
    r"^([0-9]{4}-[0-9]{2}-[0-9]{2}T[^ ]+) "
    r"level=(?:INFO|WARN|ERROR) event=(run_start|run_end|recovery_artifact|"
    r"backup_artifact|reboot_status|target_update_start|target_update_end|"
    r"stage_start|stage_end)(?: |$)"
)
GLOBAL = re.compile(r"^result_global status=(SUCCESS|PARTIAL|FAILED) ")


def event_fields(line):
    """Decode the logger's shell-escaped tokens as data, never execute them."""
    match = EVENT.match(line)
    if not match:
        return None
    try:
        words = shlex.split(line.rstrip("\n"))
    except ValueError as exc:
        raise ValueError("malformed structured event") from exc
    values = {}
    for token in words[1:]:
        if "=" in token:
            key, value = token.split("=", 1)
            if key in values:
                raise ValueError("duplicate structured event field")
            values[key] = value
    return match.group(1), values


def parse_global(line):
    if not GLOBAL.match(line):
        raise ValueError("malformed global result")
    values = {}
    for token in line.rstrip("\n").split()[1:]:
        if "=" not in token:
            raise ValueError("malformed global result field")
        key, value = token.split("=", 1)
        if key in values:
            raise ValueError("duplicate global result field")
        values[key] = value
    expected = ("targets", "selected", "attempted", "succeeded",
                "failed", "skipped", "not_run")
    if any(not values.get(key, "").isdigit() for key in expected):
        raise ValueError("invalid global result count")
    return {"status": values["status"], **{key: int(values[key]) for key in expected}}


def number_or_none(value):
    return int(value) if value is not None and value.isdigit() else None


def optional(value):
    return None if value in (None, "", "-") else clean(value)


def read_run(path):
    """Only recorded data is shown; absent details are never reconstructed."""
    summary = {
        "run_id": path.stem,
        "started_at": None,
        "finished_at": None,
        "duration_seconds": None,
        "command": None,
        "status": "UNKNOWN",
        "complete": False,
        "exit_code": None,
        "totals": None,
        "targets": [],
        "log_path": str(path),
    }
    rows = []
    backups = {}
    reboots = {}
    target_durations = {}
    target_stages = {}
    active_target = None
    active_stage = None
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("result_target "):
                rows.append(parse(line))
                continue
            if line.startswith("result_global "):
                if summary["totals"] is not None:
                    raise ValueError("duplicate global result")
                summary["totals"] = parse_global(line)
                summary["status"] = summary["totals"]["status"]
                continue
            decoded = event_fields(line)
            if decoded is None:
                continue
            when, value = decoded
            kind = value.get("event")
            if kind == "run_start":
                if summary["started_at"] is not None:
                    raise ValueError("duplicate run start")
                if value.get("run_id") != path.stem:
                    raise ValueError("run start identifier mismatch")
                summary["started_at"] = when
                summary["command"] = optional(value.get("command"))
            elif kind == "run_end":
                if summary["complete"]:
                    raise ValueError("duplicate run end")
                if value.get("run_id") != path.stem:
                    raise ValueError("run end identifier mismatch")
                code = number_or_none(value.get("exit_code"))
                if code is None:
                    raise ValueError("invalid run exit code")
                summary["exit_code"] = code
                summary["finished_at"] = when
                summary["duration_seconds"] = number_or_none(value.get("duration_seconds"))
                summary["complete"] = True
            elif kind == "target_update_start":
                # Target stages are serialized by the CLI. Stage events do not
                # carry a VMID, so associate them only with the active target.
                vmid = value.get("vmid", "")
                if value.get("type") == "host":
                    active_target = ("host", "HOST")
                elif vmid.isdigit():
                    active_target = ("lxc", vmid)
                else:
                    active_target = None
                active_stage = None
            elif kind == "stage_start":
                stage = value.get("stage", "")
                if active_target and re.fullmatch(r"[a-z][a-z0-9_-]*", stage):
                    active_stage = stage
                else:
                    active_stage = None
            elif kind == "stage_end":
                stage = value.get("stage", "")
                if (active_target and active_stage == stage
                        and value.get("status") in ("success", "failed", "logging_failed")):
                    target_stages.setdefault(active_target, []).append({
                        "name": stage,
                        "status": value["status"],
                        "duration_seconds": number_or_none(value.get("duration_seconds")),
                    })
                active_stage = None
            elif kind == "target_update_end":
                vmid = value.get("vmid", "")
                key = (("host", "HOST") if value.get("type") == "host"
                       else ("lxc", vmid) if vmid.isdigit() else None)
                if key is not None and value.get("status") in ("success", "failed"):
                    target_durations[key] = number_or_none(value.get("duration_seconds"))
                if key == active_target:
                    active_target = None
                    active_stage = None
            elif kind == "recovery_artifact":
                vmid = value.get("vmid", "")
                if vmid.isdigit() and value.get("backup"):
                    backups[("lxc", vmid)] = clean(value["backup"])
            elif kind == "backup_artifact":
                if value.get("type") == "host" and value.get("backup"):
                    backups[("host", "HOST")] = clean(value["backup"])
            elif kind == "reboot_status":
                vmid = value.get("vmid")
                target = ("lxc", vmid) if vmid and vmid.isdigit() else ("host", "HOST")
                state = value.get("reboot_required")
                if state in ("yes", "no", "unknown"):
                    reboots[target] = state

    if summary["totals"] is not None:
        totals = summary["totals"]
        if totals["targets"] != len(rows):
            raise ValueError("global target count differs from recorded rows")
        actual = {
            "succeeded": sum(r["status"] == "OK" for r in rows),
            "failed": sum(r["status"] == "ERROR" for r in rows),
            "skipped": sum(r["status"] == "SKIPPED" for r in rows),
            "not_run": sum(r["status"] == "NOT_RUN" for r in rows),
            "selected": sum(r["selected"] == "true" for r in rows),
            "attempted": sum(r["attempted"] == "true" for r in rows),
        }
        if any(totals[key] != count for key, count in actual.items()):
            raise ValueError("global result differs from authoritative target records")
        if totals["status"] != summarize(rows)[3]:
            raise ValueError("global status differs from authoritative target records")

    for row in rows:
        key = row["type"], row["vmid"]
        attempted = row["attempted"] == "true"
        summary["targets"].append({
            "type": row["type"],
            "vmid": row["vmid"],
            "name": clean(row["name"]),
            "selected": row["selected"] == "true",
            "attempted": attempted,
            "status": row["status"],
            "reason": row["reason"],
            "exit_code": number_or_none(row.get("exit_code")),
            "apt_upgraded": number_or_none(row.get("apt_upgraded")),
            "app_before": optional(row.get("app_before")),
            "app_after": optional(row.get("app_after")),
            "app_repository": optional(row.get("app_repository")),
            "os_before": optional(row.get("os_before")),
            "os_after": optional(row.get("os_after")),
            "os_target": optional(row.get("os_target")),
            "failed_stage": optional(row.get("failed_stage")),
            "recovery": optional(row.get("recovery")),
            "result_detail": result_detail(row),
            "reboot_required": reboots.get(key) if attempted else None,
            "backup": backups.get(key) if attempted else None,
            "duration_seconds": target_durations.get(key) if attempted else None,
            "stages": target_stages.get(key, []) if attempted else [],
        })
    return summary


def available_runs(root, fqdn):
    if not root.is_absolute() or not FQDN.fullmatch(fqdn):
        raise ValueError("invalid log directory or Proxmox hostname")
    folder = root / fqdn / "runs"
    if not folder.exists():
        return []
    if not folder.is_dir():
        raise ValueError("run log path is not a directory")
    return sorted(
        (path for path in folder.iterdir()
         if RUN_ID.fullmatch(path.stem) and path.suffix == ".log"
         and path.is_file() and not path.is_symlink()),
        key=lambda path: path.stem, reverse=True,
    )
