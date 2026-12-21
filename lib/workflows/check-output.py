#!/usr/bin/env python3
"""Finalize one validated check snapshot for console and optional root mail."""

import shutil
import subprocess
import sys
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB / "i18n"))
from translate import tr  # noqa: E402

sys.path.insert(0, str(LIB / "discovery"))
from check_records import has_updates, parse_records  # noqa: E402

sys.path.insert(0, str(LIB / "ui"))
from check_report import render  # noqa: E402

sys.path.insert(0, str(LIB / "notifications"))
from root_mail import send_root_mail  # noqa: E402


def finalize(lines, notify, width):
    if notify not in ("none", "enabled", "disabled"):
        raise ValueError("invalid check notification mode")
    rows = parse_records(lines)
    text, status = render(rows, width)
    sys.stdout.write(text)
    sys.stdout.flush()

    if notify == "disabled":
        print(tr("check.notify.disabled"), file=sys.stderr)
    elif notify == "enabled" and any(has_updates(row) for row in rows):
        # The console and email consume the same parsed observations. Keep
        # partial results and warnings; never re-inspect a guest for mail.
        try:
            body, _ = render(rows, 110)
            send_root_mail(tr("check.notify.subject"), body)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            print(tr("check.notify.failed", reason=str(exc)), file=sys.stderr)
        else:
            print(tr("check.notify.accepted"), file=sys.stderr)
    return status


def main():
    try:
        if len(sys.argv) != 2:
            raise ValueError("invalid check output arguments")
        return finalize(sys.stdin, sys.argv[1], shutil.get_terminal_size((120, 24)).columns)
    except (ValueError, OSError) as exc:
        print(tr("check.error.render", reason=str(exc)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
