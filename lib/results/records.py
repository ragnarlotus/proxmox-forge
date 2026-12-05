"""Parse authoritative target records and derive the global outcome without presentation."""

import re
import unicodedata
from collections import Counter
from urllib.parse import unquote

FIELDS = (
    "type", "vmid", "name", "selected", "attempted", "status", "reason",
    "apt_upgraded", "app_before", "app_after", "app_repository",
    "failed_stage", "recovery", "result_detail",
)
STATUSES = ("OK", "ERROR", "SKIPPED", "NOT_RUN")
OS_FIELDS = ("os_before", "os_after", "os_target")
OS_IDENTITY = re.compile(r"[a-z][a-z0-9._-]{0,63}:[0-9][A-Za-z0-9._-]{0,63}:[a-z0-9][a-z0-9._-]{0,63}")


def clean(value):
    """No log field may inject an ANSI sequence, newline or terminal control."""
    value = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return "".join(
        " ⏎ " if ch == "\n" else
        " " if unicodedata.category(ch)[0] == "C" else ch
        for ch in value
    ).strip()


def parse(line):
    if not line.startswith("result_target "):
        raise ValueError("not a result_target record")
    record = {}
    for entry in line.rstrip("\n").split()[1:]:
        if "=" not in entry:
            raise ValueError("invalid result_target token")
        key, value = entry.split("=", 1)
        if key in record:
            raise ValueError("duplicate result_target field")
        record[key] = value
    if any(key not in record for key in FIELDS):
        raise ValueError("incomplete result_target record")
    if record["status"] not in STATUSES:
        raise ValueError("unknown result status")
    if record["type"] not in ("host", "lxc"):
        raise ValueError("invalid result target type")
    if record["selected"] not in ("true", "false") or record["attempted"] not in ("true", "false"):
        raise ValueError("invalid selection state")
    if record["type"] == "host":
        if record["vmid"] != "HOST":
            raise ValueError("invalid host identifier")
    elif not re.fullmatch(r"[0-9]+", record["vmid"]):
        raise ValueError("invalid LXC identifier")
    if not re.fullmatch(r"([A-Za-z0-9_.~-]|%[0-9A-F]{2})+", record["result_detail"]):
        raise ValueError("invalid encoded result")
    if "host_platform" in record and not re.fullmatch(
            r"([A-Za-z0-9_.~-]|%[0-9A-F]{2})+", record["host_platform"]):
        raise ValueError("invalid encoded host platform")
    if "exit_code" in record and not re.fullmatch(r"[0-9]+", record["exit_code"]):
        raise ValueError("invalid exit code")
    if any(key in record for key in OS_FIELDS):
        if (record["type"] != "lxc" or record["attempted"] != "true"
                or not all(key in record for key in OS_FIELDS)
                or not record["os_target"].startswith("debian:")
                or any(record[key] != "-" and not OS_IDENTITY.fullmatch(record[key])
                       for key in OS_FIELDS)):
            raise ValueError("invalid distribution observation")
    return record


def os_label(value):
    """Format a validated identity without inventing unknown observations."""
    if value in ("-", None):
        return "—"
    os_id, version, _ = value.split(":")
    return f"{os_id.capitalize()} {version}"


def result_detail(row):
    return clean(unquote(row["result_detail"], encoding="utf-8", errors="replace"))


def summarize(rows):
    """Compute F157 once from exactly the F225 source records.

    Excluded/skipped targets are intentional; eligible NOT_RUN targets are
    blockers, never successes. With no selected targets the run succeeded
    without attempting any updates, rather than claiming an update occurred.
    """
    counts = Counter(row["status"] for row in rows)
    selected = sum(row["selected"] == "true" for row in rows)
    attempted = sum(row["attempted"] == "true" for row in rows)
    incomplete = counts["ERROR"] + counts["NOT_RUN"]
    if incomplete:
        status = "PARTIAL" if counts["OK"] else "FAILED"
    else:
        status = "SUCCESS"
    return counts, selected, attempted, status
