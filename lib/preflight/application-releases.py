#!/usr/bin/env python3
"""Conservative Community Scripts GitHub release availability inspection.

Only literal release guards (or uniquely assigned literal pins) are recognized.
No remote shell code runs here. Unknown layouts or errors retain the backup.
"""
import json
import re
import shlex
import subprocess
import sys
from urllib.parse import quote

PENDING, CURRENT, UNKNOWN = 0, 1, 2
VERSION = re.compile(r"v?[0-9][A-Za-z0-9._+~-]{0,127}\Z")
APP = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,79}\Z")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
GUARD = re.compile(r"\s*(?:if|elif)\s+check_for_gh_release\s+(.+);\s*then\s*(?:#.*)?$")
# Other release-check APIs are not equivalent to GitHub's designated latest.
OTHER = re.compile(r"\b(?:check_for_release|check_for_(?:gh_tag|gitlab_release|codeberg_release|gh_branch|gitlab_tag|codeberg_tag)|git\s+pull)\b")


def command(args, timeout):
    return subprocess.run(args, text=True, encoding="utf-8", errors="strict",
                          stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=timeout, check=True).stdout


def download(url):
    return command(["curl", "--fail", "--silent", "--show-error", "--location",
                    "--connect-timeout", "3", "--max-time", "10", "--max-filesize", "1048576",
                    "--proto", "=https", "--proto-redir", "=https", url], 12)


def clean(version):
    return version[1:] if re.match(r"^v[0-9]", version) else version


def literal_pin(token, preceding, all_lines):
    if VERSION.fullmatch(token):
        return token
    var = re.fullmatch(r"\$\{([A-Z_][A-Z0-9_]*)\}", token)
    if not var:
        raise ValueError("dynamic pin")
    key = var.group(1)
    assignment = re.compile(r"\s*" + key + r'="(v?[0-9][A-Za-z0-9._+~-]*)"\s*')
    values = [assignment.fullmatch(line) for line in preceding]
    values = [match.group(1) for match in values if match]
    # Do not guess a value if the script has another assignment or expansion.
    if len(values) != 1 or sum(bool(re.search(r"\b" + key + r"\s*(?:\+?=)", line))
                               for line in all_lines) != 1:
        raise ValueError("ambiguous pin")
    return values[0]


def release_checks(script):
    lines = [line for line in script.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    checks = []
    unknown = any(OTHER.search(line) or "GH_INCLUDE_PRERELEASE" in line for line in lines)
    for index, line in enumerate(lines):
        if "check_for_gh_release" not in line:
            continue
        match = GUARD.fullmatch(line)
        if not match:
            unknown = True
            continue
        try:
            args = shlex.split(match.group(1), posix=True)
            if not 2 <= len(args) <= 5 or not APP.fullmatch(args[0]) or not REPO.fullmatch(args[1]):
                raise ValueError("unsupported release check")
            if len(args) == 5 and args[4]:
                # Prefix filtering uses the release list/version sorter.
                # A single latest response cannot establish absence of updates.
                raise ValueError("tag prefix")
            pin = literal_pin(args[2], lines[:index], lines) if len(args) >= 3 and args[2] else ""
            checks.append((args[0].lower().replace(" ", ""), args[1], pin))
        except ValueError:
            unknown = True
    return list(dict.fromkeys(checks)), unknown


def marker(vmid, app):
    # Distinguish an incomplete deployment from a successful version marker.
    output = command(["pct", "exec", vmid, "--", "sh", "-c",
                      'if [ -e "$1.pending" ]; then printf "pending\\n"; '
                      'elif [ -f "$1" ]; then cat -- "$1"; else exit 1; fi',
                      "_", "/root/." + app], 15).strip()
    if output == "pending":
        return output
    if not VERSION.fullmatch(output):
        raise ValueError("invalid version marker")
    return output


def latest(repo, pin):
    endpoint = "/releases/tags/" + quote(pin, safe="") if pin else "/releases/latest"
    data = json.loads(download("https://api.github.com/repos/" + repo + endpoint))
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise ValueError("not a stable release")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not VERSION.fullmatch(tag):
        raise ValueError("unknown tag")
    if pin and clean(tag) != clean(pin):
        raise ValueError("pin mismatch")
    return tag


def inspect(vmid, slug):
    script = download("https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/" + slug + ".sh")
    checks, unknown = release_checks(script)
    if not checks:
        return UNKNOWN
    for app, repo, pin in checks:
        try:
            installed = marker(vmid, app)
            if installed == "pending" or clean(installed) != clean(latest(repo, pin)):
                return PENDING
        except (ValueError, OSError, subprocess.SubprocessError):
            unknown = True
    return UNKNOWN if unknown else CURRENT


def main():
    if len(sys.argv) != 3 or not re.fullmatch(r"[1-9][0-9]*", sys.argv[1]) or not re.fullmatch(r"[a-z0-9_-]+", sys.argv[2]):
        return UNKNOWN
    try:
        return inspect(sys.argv[1], sys.argv[2])
    except (ValueError, OSError, subprocess.SubprocessError):
        return UNKNOWN


if __name__ == "__main__":
    sys.exit(main())
