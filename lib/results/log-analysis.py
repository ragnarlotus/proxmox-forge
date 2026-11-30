#!/usr/bin/env python3
"""Read stage-scoped observations from sanitized Forge logs."""
from collections import deque
import re
import sys

EXPLICIT_ERROR = re.compile(
    r'^\s*(ERROR:|Error:|error:|FATAL:|Fatal:|fatal:|Failed:|failed:|Failed to |'
    r'E:|Err:[0-9]+|npm (ERR!|error)|pnpm (ERR|error)|ERR_PNPM_|'
    r'yarn (error|ERR!)|dpkg: error|curl: \([0-9]+\)|'
    r'Traceback \(most recent call last\):|\w*(Error|Exception):|'
    r'Exception in thread |Error response from daemon:|CMake Error|'
    r'make: \*\*\*|gmake: \*\*\*|\[[Ee][Rr][Rr][Oo][Rr]\]|File "[^"]+", line [0-9]+)'
)
SHORTFALL = re.compile(
    r'under-provisioned|insufficient\s+(cpu|ram|memory|resources?)|'
    r'not\s+enough\s+(cpu|ram|memory)|out of memory|cannot allocate memory|'
    r'oom[- ]killed|memory limit exceeded', re.IGNORECASE
)
REQUIREMENTS = re.compile(
    r'Required:\s*[0-9]+\s*CPU,\s*[0-9]+\s*MB\s*RAM\s*\|\s*'
    r'Current:\s*[0-9]+\s*CPU,\s*[0-9]+\s*MB\s*RAM'
)
VERSION = re.compile(r'v?[0-9][A-Za-z0-9._+~:-]*')


def stage_events(lines, stage):
    """Preserve the existing stage marker rules and latest-stage semantics."""
    token = f" stage={stage} "
    active = False
    for raw in lines:
        line = raw.rstrip("\n")
        if " event=stage_start " in line:
            active = token in line
            if active:
                yield "start", line
        elif " event=stage_end " in line:
            if active and token in line:
                active = False
                yield "end", line
        elif active:
            yield "output", line


def application_versions(lines, slug):
    old = new = deployed = ""
    succeeded = False
    for kind, line in stage_events(lines, "application_update"):
        if kind == "start":
            old = new = deployed = ""
            succeeded = False
        elif kind == "end":
            succeeded = " status=success " in line
        else:
            if f"Update available: {slug} " in line:
                parts = re.split(r" +", line.rsplit("Update available: ", 1)[1])
                if len(parts) >= 4 and parts[0] == slug and parts[2] == "->":
                    old, new = parts[1], parts[3]
            if f"Deployed: {slug} (" in line:
                value = line.rsplit("Deployed: ", 1)[1]
                if value.startswith(slug + " ("):
                    deployed = value.split("(", 1)[1].split(")", 1)[0]
    if succeeded and deployed == new and VERSION.fullmatch(old) and VERSION.fullmatch(new):
        return f"{old}|{new}"
    return None


def truncate(line):
    if len(line) > 500:
        return line[:500] + " [line truncated; see log]"
    return line


def stage_diagnostics(lines, stage):
    count = 0
    first = []
    tail = deque(maxlen=8)
    shortage = False
    requirement = ""
    for kind, line in stage_events(lines, stage):
        if kind == "start":
            count = 0
            first.clear()
            tail.clear()
            shortage = False
            requirement = ""
        elif kind == "output":
            if REQUIREMENTS.search(line):
                requirement = truncate(line[line.index("Required:"):])
            resource_error = bool(SHORTFALL.search(line))
            shortage |= resource_error
            if resource_error or EXPLICIT_ERROR.match(line):
                count += 1
                value = truncate(line)
                if count <= 4:
                    first.append(value)
                tail.append(value)
    result = []
    if shortage:
        if requirement:
            result.append("ERROR: Insufficient update CPU/RAM: " + requirement)
        else:
            result.append("ERROR: Updater reported insufficient CPU or memory")
    if count > 12:
        result.extend(first)
        result.append(f"[{count - 12} diagnostic lines omitted; see log]")
    elif count > 8:
        result.extend(first[:count - 8])
    result.extend(tail)
    return result


def main():
    if len(sys.argv) != 4:
        return 1
    mode, path, selector = sys.argv[1:]
    try:
        with open(path, encoding="utf-8", errors="surrogateescape", newline="\n") as lines:
            if mode == "versions" and re.fullmatch(r"[a-z0-9_-]+", selector):
                result = application_versions(lines, selector)
                if result is None:
                    return 1
                output = [result]
            elif mode == "diagnostics" and re.fullmatch(r"[a-z][a-z0-9_-]*", selector):
                output = stage_diagnostics(lines, selector)
            else:
                return 1
        for line in output:
            sys.stdout.buffer.write((line + "\n").encode("utf-8", errors="surrogateescape"))
    except OSError as exc:
        print(f"ERROR: could not read stage log: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
