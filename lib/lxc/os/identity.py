#!/usr/bin/env python3
"""Parse the installed distribution identity as data, without evaluating shell."""

import re
import sys


def installed_identity(text):
    """Use only the three scalar identity fields, without shell evaluation."""
    result = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if key not in {"ID", "VERSION_ID", "VERSION_CODENAME"}:
            continue
        if not sep or key in result:
            raise ValueError("ambiguous installed identity")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value):
            raise ValueError("invalid installed identity")
        result[key] = value
    if set(result) != {"ID", "VERSION_ID", "VERSION_CODENAME"}:
        raise ValueError("incomplete installed identity")
    return result


def main():
    try:
        data = sys.stdin.buffer.read(16385)
        if len(data) > 16384:
            raise ValueError("oversized installed identity")
        identity = installed_identity(data.decode("utf-8"))
        value = ":".join(identity[key] for key in ("ID", "VERSION_ID", "VERSION_CODENAME"))
        if not re.fullmatch(r"[a-z][a-z0-9._-]{0,63}:[0-9][A-Za-z0-9._-]{0,63}:[a-z0-9][a-z0-9._-]{0,63}", value):
            raise ValueError("unsupported installed identity")
        print(value)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
