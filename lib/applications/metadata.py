#!/usr/bin/env python3
"""Inspect Community Scripts text as data, without executing it."""

import re
import sys

GENERATED = b"# Community-Scripts update entrypoint (generated - do not edit by hand)."
OFFICIAL_URL = b'https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main'
LEGACY = re.compile(
    rb"https?://(?:raw\.githubusercontent\.com/(?:community-scripts/ProxmoxVE|tteck/Proxmox)/"
    rb"(?:refs/heads/)?main|github\.com/(?:community-scripts/ProxmoxVE|tteck/Proxmox)/raw/main)"
    rb"/ct/([a-z0-9_-]+)\.sh"
)
URL = re.compile(rb"https?://[A-Za-z0-9][A-Za-z0-9.-]*(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/%+?=&#:@,;!-]*)?")
SOURCE = re.compile(rb"^#\s*Source:\s*(https?://[^\s|]+)")
GITHUB = re.compile(rb"(?:^|[\s|])Github:\s*(https?://[^\s|]+)")


def launcher_slug(script):
    """Return (status, slug): 0 official, 1 malformed, 2 unrelated."""
    lines = script.split(b"\n")
    if GENERATED in lines:
        fields = {}
        for key in (b"SCRIPT_SLUG", b"UPDATE_SCRIPT_NAME", b"COMMUNITY_SCRIPTS_URL"):
            prefix = b"export " + key + b"="
            matches = [line[len(prefix):] for line in lines if line.startswith(prefix)]
            if len(matches) != 1:
                return 1, b""
            fields[key] = matches[0]
        slug = re.fullmatch(rb'"([a-z0-9_-]+)"', fields[b"SCRIPT_SLUG"])
        if (not slug or fields[b"SCRIPT_SLUG"] != fields[b"UPDATE_SCRIPT_NAME"]
                or fields[b"COMMUNITY_SCRIPTS_URL"] != b'"' + OFFICIAL_URL + b'"'
                or b"${COMMUNITY_SCRIPTS_URL}/ct/${UPDATE_SCRIPT_NAME}.sh" not in script):
            return 1, b""
        return 0, slug.group(1)

    if b"community-scripts/ProxmoxVE" not in script and b"tteck/Proxmox" not in script:
        return 2, b""
    matches = set(LEGACY.findall(script))
    if len(matches) != 1:
        return 1, b""
    return 0, matches.pop()


def repository_url(script):
    """Use the first Github/Source metadata entries in the first 40 lines."""
    source = github = b""
    for line in script.split(b"\n")[:40]:
        if not line.startswith(b"#"):
            continue
        if not source:
            match = SOURCE.search(line)
            if match:
                source = match.group(1)
        if not github:
            match = GITHUB.search(line)
            if match:
                github = match.group(1)
    for candidate in (github, source):
        if URL.fullmatch(candidate):
            return candidate
    return b"-"


def resource_declarations(script):
    """Extract the existing top-level APP= through header_info boundary."""
    block = []
    started = False
    for line in script.split(b"\n"):
        if not started and line.startswith(b"APP="):
            started = True
        if started:
            if re.match(rb"^header_info(?:\s|$)", line):
                return b"\n".join(block)
            block.append(line)
    return None


def installer_os(script):
    """Recognize literal installer defaults and fixed OS selectors as data.

    Only the simple top-level APP declaration header is supported. Conditional,
    ambiguous or dynamic declarations are unknown, not evaluated.
    """
    fields = {}
    started = False
    for line in script.splitlines():
        line = line.strip()
        if not started:
            if re.fullmatch(rb'APP="[^"\r\n]+"', line):
                started = True
            continue
        if re.fullmatch(rb"header_info(?:[ \t]+.*)?", line) or re.fullmatch(
                rb"function[ \t]+update_script[ \t]*\(\)[ \t]*\{", line):
            if set(fields) != {b"var_os", b"var_version"}:
                return None
            os_id, fixed_os = fields[b"var_os"]
            version, fixed_version = fields[b"var_version"]
            return b" ".join((os_id, version, fixed_os, fixed_version))
        if not line or line.startswith(b"#"):
            continue
        assignment = re.fullmatch(rb'(var_[a-z0-9_]+)="([^"\r\n]*)"', line)
        if not assignment:
            return None
        key, value = assignment.groups()
        if key not in {b"var_os", b"var_version"}:
            # Other simple variable defaults do not affect OS identity.
            if not (re.fullmatch(rb"[A-Za-z0-9_.;,+ /:-]*", value) or re.fullmatch(
                    rb"\$\{" + key + rb":-[A-Za-z0-9_.;,+ /:-]*\}", value)):
                return None
            continue
        if key in fields:
            return None
        default = re.fullmatch(rb"\$\{" + key + rb":-([a-z0-9][a-z0-9._-]{0,63})\}", value)
        if default:
            fields[key] = (default.group(1), b"false")
        elif re.fullmatch(rb"[a-z0-9][a-z0-9._-]{0,63}", value):
            fields[key] = (value, b"true")
        else:
            return None
    return None


def main():
    if len(sys.argv) != 2:
        return 1
    script = sys.stdin.buffer.read()
    mode = sys.argv[1]
    if mode == "launcher":
        status, result = launcher_slug(script)
        if status:
            return status
    elif mode == "repository":
        result = repository_url(script)
    elif mode == "installer-os":
        result = installer_os(script)
        if result is None:
            return 1
    elif mode == "resources":
        result = resource_declarations(script)
        if result is None:
            return 1
    else:
        return 1
    sys.stdout.buffer.write(result + b"\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
