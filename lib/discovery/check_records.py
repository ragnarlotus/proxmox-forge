"""Validate and classify advisory observations, never installed-update results."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lxc/os"))
from ubuntu.releases import adjacent_release, series  # noqa: E402

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
VMID = re.compile(r"[1-9][0-9]*")
VERSION = re.compile(r"v?[0-9][A-Za-z0-9._+~:-]{0,127}")
OS_VERSION = re.compile(r"[1-9][0-9]{0,2}(?:\.[0-9]{1,6})*")
MAJOR = re.compile(r"[1-9][0-9]{0,2}")
OS_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
OS_NAMES = {"debian": "Debian", "ubuntu": "Ubuntu"}
CODENAME = re.compile(r"[a-z][a-z0-9-]{0,63}")
COUNT = re.compile(r"[0-9]{1,10}")
STATUSES = {"pending", "current", "unknown", "disabled"}
INSPECTIONS = {"ok", "changed", "startup_failed", "restore_failed", "not_inspected", "discovery_failed"}
OS_STATUSES = {"available", "unknown", "unsupported", "current", "ahead", "intermediate_required"}
IDENTITY = {"type", "vmid", "name", "inspection"}
ROUTINE = {"package_status", "application_status", "hook_status", "os_status"}
COUNTS = {"apt_upgraded", "apt_installed", "apt_removed", "apt_kept"}
APP = {"app_slug", "app_version"}
OS = {"os_id", "os_from", "os_stable", "os_target", "os_codename", "os_reason"}


def require(condition):
    if not condition:
        raise ValueError("invalid advisory check record")


def parse(line):
    tokens = line.split()
    require(bool(tokens) and tokens[0] == "check_target")
    row = {}
    for token in tokens[1:]:
        key, sep, value = token.partition("=")
        require(sep and value and key not in row)
        row[key] = value

    require(IDENTITY <= row.keys())
    host = row["type"] == "host"
    require((host and row["vmid"] == "HOST") or
            (row["type"] == "lxc" and VMID.fullmatch(row["vmid"])))
    require(NAME.fullmatch(row["name"]) and row["inspection"] in INSPECTIONS)

    if row["inspection"] != "ok":
        require(row.keys() == IDENTITY)
        return row

    allowed = IDENTITY | ROUTINE | COUNTS | APP | {"app_candidate"} | OS
    require(ROUTINE <= row.keys() and row.keys() <= allowed)
    require(row["package_status"] in STATUSES and row["application_status"] in STATUSES)
    require(row["hook_status"] in {"undetermined", "current", "pending", "none", "unknown", "disabled"})
    counts = COUNTS & row.keys()
    if row["package_status"] in {"pending", "current"}:
        require(counts == COUNTS and all(COUNT.fullmatch(row[key]) for key in counts))
        require((int(row["apt_upgraded"]) > 0) == (row["package_status"] == "pending"))
    else:
        require(not counts)
    app = APP & row.keys()
    if app:
        require(app == APP and (row["app_slug"] == "@local" or
                                re.fullmatch(r"[a-z0-9_-]+", row["app_slug"])))
        if row["app_slug"] == "@local":
            require(not host)
        require(row["app_version"] == "-" or VERSION.fullmatch(row["app_version"]))
        require(row["application_status"] != "disabled")
    if "app_candidate" in row:
        require(app == APP and row["application_status"] == "pending" and
                VERSION.fullmatch(row["app_candidate"]))
    if row.get("app_slug") == "@local":
        if row["application_status"] == "current":
            require(row["app_version"] != "-")
        elif row["application_status"] == "pending":
            require("app_candidate" in row and
                    row["app_version"].removeprefix("v") != row["app_candidate"].removeprefix("v"))
    if row["hook_status"] in {"current", "pending"}:
        require(row.get("app_slug") == "@local" and row["app_version"] != "-"
                and row["application_status"] == row["hook_status"])
    if host:
        require(row["package_status"] != "disabled" and row["application_status"] == "disabled"
                and row["hook_status"] == "disabled" and row["os_status"] == "disabled"
                and not (OS & row.keys()))
    else:
        require(row["os_status"] in OS_STATUSES and OS <= row.keys())
        require(re.fullmatch(r"[a-z_]+", row["os_reason"]))
        require(row["os_from"] == "-" or
                (len(row["os_from"]) <= 64 and OS_VERSION.fullmatch(row["os_from"])))
        os_id = row["os_id"]
        require(OS_ID.fullmatch(os_id))
        if os_id == "ubuntu":
            stable = series(row["os_stable"])
            require(row["os_stable"] == "-" or
                    (stable and row["os_stable"] == f"{stable[0]}.{stable[1]:02d}"))
        else:
            require(row["os_stable"] == "-" or MAJOR.fullmatch(row["os_stable"]))
        if row["os_status"] == "available":
            require(os_id in OS_NAMES and OS_VERSION.fullmatch(row["os_from"])
                    and CODENAME.fullmatch(row["os_codename"])
                    and row["os_stable"] == row["os_target"] != "-")
            if os_id == "debian":
                require(MAJOR.fullmatch(row["os_target"])
                        and int(row["os_from"].split(".")[0]) + 1 == int(row["os_target"]))
            else:
                require(adjacent_release(row["os_from"], row["os_target"]))
        else:
            require(row["os_target"] == row["os_codename"] == "-")
        if row["os_status"] == "intermediate_required":
            require(os_id in OS_NAMES and row["os_stable"] != "-")
    return row


def parse_records(lines):
    rows = []
    ids = set()
    for line in lines:
        if not line.strip():
            continue
        row = parse(line)
        require(row["vmid"] not in ids)
        ids.add(row["vmid"])
        rows.append(row)
    return rows


def has_updates(row):
    return row["inspection"] == "ok" and (
        row["package_status"] == "pending" or row["application_status"] == "pending"
        or row["os_status"] == "available"
    )


def incomplete(row):
    """Known unsupported release checks and configured hooks are warnings, not probe failures."""
    return row["inspection"] != "ok" or any(
        row[key] == "unknown" for key in ("package_status", "application_status", "hook_status", "os_status")
    )


def warning_codes(row):
    if row["inspection"] != "ok":
        return [row["inspection"]]
    codes = []
    for field, status, code in (
        ("package_status", "unknown", "package_unknown"),
        ("application_status", "unknown", "application_unknown"),
        ("hook_status", "undetermined", "hooks_required"),
        ("hook_status", "unknown", "hooks_unknown"),
        ("os_status", "unknown", "os_unknown"),
        ("os_status", "unsupported", "os_unsupported"),
        ("os_status", "intermediate_required", "os_intermediate"),
    ):
        if row[field] == status:
            if (code == "hooks_required" and row.get("app_slug") == "@local"
                    and row["application_status"] == "unknown"):
                continue
            codes.append(code)
    return codes
