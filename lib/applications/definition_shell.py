#!/usr/bin/env python3
"""Read literal shell definition lines without executing or parsing embedded data."""
import re
import shlex


def code_lines(body):
    """Discard literal heredoc payloads; do not interpret shell data as code."""
    if not body:
        return []
    lines, delimiter, continuation = [], None, ""
    for line in body.splitlines():
        if delimiter is not None:
            if line == delimiter:
                delimiter = None
            continue
        line = continuation + line
        if line.endswith("\\"):
            continuation = line[:-1].rstrip() + " "
            continue
        continuation = ""
        if re.search(r"(?<!<)<<(?!<)", line):
            # One quoted/unquoted literal delimiter is enough for common
            # service-file generation. Complex or unterminated data is unknown.
            if len(re.findall(r"(?<!<)<<(?!<)", line)) != 1:
                return []
            match = re.search(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1(?=\s|[><]|$)", line)
            if not match:
                return []
            delimiter = match[2]
            lines.append("# heredoc command")
        else:
            # Do not interpret text embedded in a multiline quoted shell
            # argument as standalone package operations.
            try:
                shlex.split(line, comments=True)
            except ValueError:
                return []
            lines.append(line)
    return [] if delimiter is not None or continuation else lines
