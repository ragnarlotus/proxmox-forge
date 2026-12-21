#!/usr/bin/env python3
"""Render a single advisory check snapshot for humans, with no guest access."""

import shutil
import sys
import textwrap
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB / "i18n"))
from translate import tr  # noqa: E402

sys.path.insert(0, str(LIB / "discovery"))
from check_records import has_updates, incomplete, parse_records, warning_codes  # noqa: E402


def cells(row):
    packages = row["apt_upgraded"] if row["package_status"] == "pending" else ""
    app = ""
    if row["application_status"] == "pending":
        installed, candidate = row.get("app_version", "-"), row.get("app_candidate")
        if candidate and installed != "-" and installed.lstrip("v") != candidate.lstrip("v"):
            app = f"{installed} → {candidate}"
        elif candidate and installed == "-":
            app = tr("check.application.candidate", version=candidate)
        else:
            app = tr("check.application.available")
    os_release = ""
    if row["os_status"] == "available":
        os_release = f"Debian {row['os_from']} → {row['os_target']} ({row['os_codename']})"
    return row["vmid"], row["name"], packages, app, os_release


def grid(values, width):
    """Bound column widths and preserve long names/versions by wrapping."""
    headings = [tr("table.header." + key) for key in ("vmid", "name", "apt", "version")]
    headings.append(tr("check.header.os"))
    minimums, caps = (4, 6, 8, 12, 12), (9, 24, 12, 40, 42)
    sizes = list(minimums)
    desired = [
        min(cap, max(minimums[i], len(headings[i]), *(len(row[i]) for row in values)))
        for i, cap in enumerate(caps)
    ]
    remaining = max(0, width - sum(sizes) - 3 * (len(sizes) - 1))
    while remaining and sizes != desired:
        for i in (0, 1, 2, 3, 4):
            if remaining and sizes[i] < desired[i]:
                sizes[i] += 1
                remaining -= 1

    def physical(row):
        columns = [textwrap.wrap(value, size, break_long_words=True, break_on_hyphens=False)
                   or [""] for value, size in zip(row, sizes)]
        for idx in range(max(map(len, columns))):
            yield " | ".join(
                (column[idx] if idx < len(column) else "").ljust(size)
                for column, size in zip(columns, sizes)
            ).rstrip()

    yield from physical(headings)
    yield "-+-".join("-" * size for size in sizes)
    for row in values:
        yield from physical(row)


def render(rows, width=120):
    """One report text and exit status; reusable by notification delivery."""
    pending = [row for row in rows if has_updates(row)]
    warnings = [(row, code) for row in rows for code in warning_codes(row)]
    partial = any(incomplete(row) for row in rows)
    lines = [tr("check.title"), ""]
    if pending:
        lines.extend(grid([cells(row) for row in pending], max(60, width)))
        lines.extend(("", tr("check.total.one") if len(pending) == 1 else tr("check.total", count=len(pending))))
        if any(row["os_status"] == "available" for row in pending):
            lines.append(tr("check.os_note"))
    else:
        key = ("check.no_targets" if not rows else
               "check.none_confirmed" if warnings else "check.none")
        lines.append(tr(key))
    if warnings:
        lines.extend(("", tr("check.warnings")))
        for row, code in warnings:
            reason = tr("check.warning." + code, stable=row.get("os_stable", "-"))
            if code == "os_unknown":
                key = "os.plan.reason." + row["os_reason"]
                detail = tr(key)
                if detail != key:
                    reason += " " + detail
            lines.append("  - " + tr("check.warning.target", vmid=row["vmid"], name=row["name"], reason=reason))
    if partial:
        lines.extend(("", tr("check.incomplete")))
    return "\n".join(lines) + "\n", 1 if partial else 0


def main():
    try:
        rows = parse_records(sys.stdin)
        text, status = render(rows, shutil.get_terminal_size((120, 24)).columns)
        sys.stdout.write(text)
        return status
    except (ValueError, OSError) as exc:
        print(tr("check.error.render", reason=str(exc)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
