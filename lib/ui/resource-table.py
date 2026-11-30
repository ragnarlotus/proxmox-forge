#!/usr/bin/env python3
"""Render an already validated resource deficit; never authorize changes."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "i18n"))
from translate import tr  # noqa: E402


def format_ram(value):
    mib = int(value)
    if mib % 1024 == 0:
        return f"{mib // 1024} GB"
    return f"{value} MB"


def format_storage(value):
    if value[-1:] in ("K", "M", "G", "T"):
        return f"{value[:-1]} {value[-1]}B"
    return f"{value} B"


def render(vmid, name, columns):
    headers = [""]
    current = [tr("resource.plan.current")]
    required = [tr("resource.plan.required")]
    for kind, actual, minimum in columns:
        if kind == "cpu":
            headers.append("CPU")
            current.append(actual)
            required.append(minimum)
        elif kind == "ram":
            headers.append("RAM")
            current.append(format_ram(actual))
            required.append(format_ram(minimum))
        elif kind == "storage":
            headers.append(tr("resource.plan.storage"))
            current.append(format_storage(actual))
            required.append(f"{minimum} GB")
        else:
            raise ValueError("unknown resource column")
    rows = (headers, current, required)
    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = [tr("resource.plan.deficit", vmid=vmid, name=name), ""]
    for row in rows:
        lines.append("  ".join(value.ljust(width) if i < len(row) - 1 else value
                               for i, (value, width) in enumerate(zip(row, widths))))
    return "\n".join(lines) + "\n\n"


def main():
    args = sys.argv[1:]
    if len(args) < 5 or (len(args) - 2) % 3:
        sys.exit("usage: resource-table.py VMID NAME RESOURCE CURRENT REQUIRED [...]")
    vmid, name, *values = args
    columns = list(zip(values[::3], values[1::3], values[2::3]))
    # The guarded Bash planner selects the deficient columns, in CPU/RAM/disk order.
    # Rendering must not recalculate or modify its authorization decision.
    kinds = [column[0] for column in columns]
    if kinds != [kind for kind in ("cpu", "ram", "storage") if kind in kinds]:
        sys.exit("invalid resource columns")
    try:
        sys.stdout.write(render(vmid, name, columns))
    except ValueError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
