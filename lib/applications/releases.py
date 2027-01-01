#!/usr/bin/env python3
"""Observe installed and available releases using shared mechanism evidence.

No updater code runs here. Consumers receive verified version evidence.
"""
import json
import re
import subprocess
import sys
from urllib.parse import quote

import apt_packages
import git_releases
import node_packages
import python_packages
from mechanisms import VERSION, ambiguous_markers, identify
from observation import PENDING, CURRENT, UNKNOWN, VersionObservation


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


def stable_tag(data):
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise ValueError("not a stable release")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not VERSION.fullmatch(tag):
        raise ValueError("unknown tag")
    return tag


def numeric_key(tag):
    # Community Scripts _forge_highest_version pads dotted numeric components
    # to six elements. Restrict to simple versions; unfamiliar suffixes retain
    # the protected update rather than using an approximate version sorter.
    v = clean(tag)
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,5}", v):
        raise ValueError("unsupported prefixed release version")
    parts = tuple(map(int, v.split(".")))
    return parts + (0,) * (6 - len(parts))


def latest(repo, pin, prefix=""):
    base = "https://api.github.com/repos/" + repo
    if prefix and not pin:
        data = json.loads(download(base + "/releases?per_page=100"))
        if not isinstance(data, list):
            raise ValueError("invalid release list")
        tags = []
        for item in data:
            if not isinstance(item, dict) or not isinstance(item.get("tag_name"), str):
                raise ValueError("invalid release item")
            if item["tag_name"].startswith(prefix):
                if item.get("draft") is True or item.get("prerelease") is True:
                    continue
                tags.append(stable_tag(item))
        if not tags:
            raise ValueError("no matching stable release")
        # Stable sort selects the last item on ties, as upstream does.
        return sorted(tags, key=numeric_key)[-1]
    endpoint = "/releases/tags/" + quote(pin, safe="") if pin else "/releases/latest"
    tag = stable_tag(json.loads(download(base + endpoint)))
    if pin and clean(tag) != clean(pin):
        raise ValueError("pin mismatch")
    if prefix and not tag.startswith(prefix):
        raise ValueError("pin does not match prefix")
    return tag


def guest(vmid, *args, timeout=30):
    return command(["pct", "exec", vmid, "--", *args], timeout).strip()


def primary_source(evidence):
    """Select the primary identity without using a dependency's version."""
    if evidence.primary_marker is not None:
        return "marker"
    if (evidence.python.primary is not None and not evidence.git.detected
            and not evidence.apt.package and evidence.node.primary is None):
        return "python"
    if ((evidence.node.primary is not None or evidence.node.projects)
            and evidence.python.primary is None and not evidence.git.detected
            and not evidence.apt.package):
        return "node"
    if not evidence.release_guards:
        if evidence.git.detected:
            return "git"
        if evidence.apt.package or (
                evidence.apt.detected and not evidence.python.detected and not evidence.node.detected):
            return "apt"
        if evidence.installed_marker is not None:
            return "legacy"
    return None


def installed_marker(vmid, evidence, name):
    """Read the marker, corroborating a missing source-project deployment."""
    try:
        version = marker(vmid, name)
    except (ValueError, OSError, subprocess.SubprocessError):
        if (name == evidence.primary_marker and evidence.node.projects
                and evidence.node.primary is None):
            version = node_packages.project_version(vmid, evidence.node, guest)
        else:
            version = "-"
    # An explicitly incomplete deployment is not a verified version.
    return version if VERSION.fullmatch(version) else "-"


def observe_release(vmid, evidence, guard, *, installed_only=False):
    installed = installed_marker(vmid, evidence, guard.marker)
    if installed_only or installed == "-":
        return VersionObservation(installed=installed)
    try:
        available = latest(guard.repository, guard.pin, guard.prefix)
    except (ValueError, OSError, subprocess.SubprocessError):
        return VersionObservation(installed=installed)
    state = CURRENT if clean(installed) == clean(available) else PENDING
    return VersionObservation(state, installed, available)


def inspect(vmid, slug, package_status=None, *, script, installed_only=False):
    """Collect the same application-version evidence for every consumer.

    The installed-only operation uses the same primary source without
    querying unrelated components or comparing available releases.
    """
    evidence = identify(slug, script)
    primary = primary_source(evidence)
    observations = []
    selected = VersionObservation()

    def add(source, result):
        nonlocal selected
        observations.append(result)
        if source == primary:
            selected = result

    if evidence.python.detected and (not installed_only or primary == "python"):
        add("python", python_packages.observe(vmid, evidence.python, guest, installed_only=installed_only))
    if (evidence.node.detected or evidence.node.projects) and (not installed_only or primary == "node"):
        # A primary release marker owns the manifest fallback; don't read it
        # again just to identify a secondary registry dependency.
        if evidence.node.targets or primary == "node":
            add("node", node_packages.observe(vmid, evidence.node, guest,
                                             installed_only=installed_only,
                                             include_project=primary == "node"))
    if (evidence.git.detected and (not installed_only or primary == "git")):
        add("git", git_releases.observe(vmid, evidence.git, guest, latest, installed_only=installed_only))
    if primary == "apt":
        add("apt", apt_packages.observe(vmid, evidence.apt, package_status, guest,
                                        installed_only=installed_only))
    if primary == "legacy":
        add("legacy", VersionObservation(installed=installed_marker(vmid, evidence, evidence.installed_marker)))

    ambiguous = ambiguous_markers(evidence.release_guards)
    for guard in evidence.release_guards:
        if guard.marker in ambiguous:
            continue
        is_primary = primary == "marker" and guard.marker == evidence.primary_marker
        if installed_only and not is_primary:
            continue
        result = observe_release(vmid, evidence, guard, installed_only=installed_only)
        add("marker" if is_primary else "component", result)

    if installed_only:
        return VersionObservation(installed=selected.installed)
    # A verified independent component update remains pending, but never
    # supplies the primary application's version. Unresolved version
    # selectors cannot establish a current comparison.
    if any(item.status == PENDING for item in observations):
        state = PENDING
    elif selected.status == CURRENT and not evidence.release_unsupported:
        state = CURRENT
    else:
        state = UNKNOWN
    return VersionObservation(state, selected.installed, selected.available)


def installed_version(vmid, slug, script):
    """Use the same installed-version source as full availability discovery."""
    version = inspect(vmid, slug, script=script, installed_only=True).installed
    if not re.fullmatch(r"v?[0-9][A-Za-z0-9._+~:-]{0,127}", version):
        raise ValueError("unverified installed version")
    return version


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--requires-apt":
        slug = sys.argv[2]
        if not re.fullmatch(r"[a-z0-9_-]+", slug):
            return UNKNOWN
        script = sys.stdin.read(1048578)
        # Empty input carries no generic release or APT proof.
        if len(script) > 1048577:
            return UNKNOWN
        return PENDING if identify(slug, script).requires_apt else CURRENT
    if len(sys.argv) == 4 and sys.argv[1] == "--installed-version":
        vmid, slug = sys.argv[2:]
        if not re.fullmatch(r"[1-9][0-9]*", vmid) or not re.fullmatch(r"[a-z0-9_-]+", slug):
            return UNKNOWN
        try:
            script = sys.stdin.read(1048578)
            if not script.strip() or len(script) > 1048577:
                return UNKNOWN
            print(installed_version(vmid, slug, script))
            return PENDING
        except (ValueError, OSError, subprocess.SubprocessError):
            return UNKNOWN
    args = sys.argv[1:]
    if len(args) not in (2, 3) or not re.fullmatch(r"[1-9][0-9]*", args[0]) or not re.fullmatch(r"[a-z0-9_-]+", args[1]):
        return UNKNOWN
    status = args[2] if len(args) == 3 else "unchecked"
    if status not in ("0", "1", "2", "unchecked"):
        return UNKNOWN
    try:
        # The guarded Bash wrapper supplies the shared definition as data.
        script = sys.stdin.read(1048578)
        if not script.strip() or len(script) > 1048577:
            return UNKNOWN
        result = inspect(args[0], args[1],
                         None if status == "unchecked" else int(status), script=script)
    except (ValueError, OSError, subprocess.SubprocessError):
        result = VersionObservation()
    print("probe", result.installed)
    if result.available != "-":
        print("available", result.available)
    return result.status



if __name__ == "__main__":
    sys.exit(main())
