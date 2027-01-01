#!/usr/bin/env python3
"""Observe installed and available releases using shared mechanism evidence.

No remote shell code runs here. Unknown layouts or errors retain the backup.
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

PENDING, CURRENT, UNKNOWN = 0, 1, 2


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


def primary_python(evidence):
    # A primary marker or another verified application identity takes
    # precedence. Python dependencies must not overwrite those versions.
    return (evidence.python.primary is not None and evidence.primary_marker is None
            and not evidence.git.detected and not evidence.apt.package
            and evidence.node.primary is None)


def primary_node(evidence):
    return ((evidence.node.primary is not None or bool(evidence.node.projects))
            and evidence.primary_marker is None and evidence.python.primary is None
            and not evidence.git.detected and not evidence.apt.package)


def inspect(vmid, slug, package_status=None, observation=None, *, script, candidate=None, report=False):
    """Observe releases once; distinguish version equality from updater safety.

    Report mode concerns verified application versions. The existing gate
    still requires complete evidence that the whole updater has no work.
    """
    evidence = identify(slug, script)
    checks, unknown = evidence.release_guards, evidence.unsupported
    python_primary = primary_python(evidence)
    node_primary = primary_node(evidence)
    python_status = node_status = UNKNOWN
    node_observed = False
    if evidence.python.detected and (python_primary or not checks):
        # Observe Python even if an independent release guard is current or
        # pending. Preserve the authoritative installed-version observation.
        python_observation = observation if python_primary or not (
            evidence.python.primary or checks or node_primary or evidence.git.detected or evidence.apt.detected) else None
        python_status = python_packages.observe(
            vmid, evidence.python, python_observation,
            candidate if python_primary else None, guest, report=report and python_primary)
    if (evidence.node.detected or evidence.node.projects) and (node_primary or not checks):
        # Preserve an independently established primary identity. A registry
        # dependency can be pending without becoming the application's version.
        node_observation = observation if node_primary or not (
            evidence.node.primary or evidence.node.projects or checks or python_primary
            or evidence.git.detected or evidence.apt.detected) else None
        node_status = node_packages.observe(
            vmid, evidence.node, node_observation, candidate if node_primary else None, guest,
            report=report and node_primary)
        node_observed = True
    if (observation is not None and not observation and not checks
            and evidence.python.primary is not None and evidence.node.primary is not None
            and not evidence.git.detected and not evidence.apt.package):
        observation.update(kind="probe", version="-")
    python_pending, node_pending = python_status == PENDING, node_status == PENDING
    component_pending = python_pending or node_pending
    primary_current = ((python_primary and python_status == CURRENT) or
                       (node_primary and node_status == CURRENT))
    if not report and candidate is None and ((python_primary and python_pending) or (node_primary and node_pending)):
        return PENDING
    if not checks:
        if component_pending and (python_primary or node_primary or not (evidence.git.detected or evidence.apt.detected)):
            return PENDING
        if report and primary_current:
            return UNKNOWN if evidence.release_unsupported else CURRENT
        try:
            if evidence.git.detected:
                result = git_releases.observe(vmid, evidence.git, observation, candidate, guest, latest, report=report)
            elif evidence.apt.detected:
                result = apt_packages.observe(vmid, evidence.apt, package_status,
                                              None if python_primary or node_primary else observation,
                                              None if python_primary or node_primary else candidate, guest,
                                              report=report and not (python_primary or node_primary))
            else:
                return UNKNOWN
        except (ValueError, OSError, subprocess.SubprocessError):
            if component_pending:
                return PENDING
            raise
        if component_pending:
            return PENDING
        if result == CURRENT:
            if not report:
                return UNKNOWN if unknown else CURRENT
            # A separate package-only no-op cannot resolve an unverified
            # Python/Node application. Without an identified app package or
            # checkout, retain the original strict package-only evidence.
            if (evidence.release_unsupported or python_primary or node_primary or
                    (not evidence.git.detected and not evidence.apt.package and unknown)):
                return UNKNOWN
        return result
    primary = evidence.primary_marker
    if observation is not None and primary is None and not python_primary and not node_primary:
        # Never substitute a guessed canonical marker for ambiguous checks.
        observation.update(kind="marker", version="-")
    pending = component_pending
    primary_incomplete = False
    ambiguous = ambiguous_markers(checks)
    for app, repo, pin, prefix in checks:
        if app in ambiguous:
            continue
        if observation is not None and app == primary:
            observation.update(kind="marker", version="-")
        try:
            installed = marker(vmid, app)
        except (ValueError, OSError, subprocess.SubprocessError):
            unknown = True
            # A source project is independent installed-version evidence.
            # An absent marker can force a protected deployment even when
            # the manifest matches; the advisory report compares versions.
            if (not report or app != primary or not evidence.node.projects or
                    evidence.node.primary is not None):
                continue
            installed = node_packages.project_version(vmid, evidence.node, guest)
            if not installed:
                continue
            if observation is not None:
                observation.update(kind="probe", version=installed)
        else:
            if observation is not None and app == primary and installed != "pending":
                observation.update(kind="marker", version=installed)
        try:
            if installed == "pending":
                if app == primary:
                    primary_incomplete = True
                if not report and candidate is None:
                    pending = True
                else:
                    unknown = True
            else:
                remote = latest(repo, pin, prefix)
                if clean(installed) != clean(remote):
                    pending = True
                    if candidate is not None and app == primary:
                        candidate["version"] = remote
                elif app == primary:
                    primary_current = True
            # The protected update gate needs only the first affirmative
            # result; a report continues to observe the primary app even
            # when a dependency was the first pending release.
            if pending and not report and candidate is None:
                return PENDING
        except (ValueError, OSError, subprocess.SubprocessError):
            unknown = True
    if evidence.python.detected and not python_primary and not pending:
        pending = python_packages.observe(vmid, evidence.python, None, None, guest) == PENDING
    if evidence.node.detected and not node_observed and not pending:
        pending = node_packages.observe(vmid, evidence.node, None, None, guest) == PENDING
    if (not report and observation is not None and primary is not None and not primary_incomplete
            and observation.get("version") == "-" and evidence.node.projects
            and evidence.node.primary is None):
        version = node_packages.project_version(vmid, evidence.node, guest)
        if version:
            observation.update(kind="probe", version=version)
    if evidence.git.detected:
        # A mixed marker/Git updater has no independent primary Git identity.
        # Report verified pending work, but never overwrite marker evidence.
        try:
            pending = pending or git_releases.observe(vmid, evidence.git, None, None, guest, latest) == PENDING
        except (ValueError, OSError, subprocess.SubprocessError):
            unknown = True
    if pending:
        return PENDING
    if report:
        # A verified primary version is not made indeterminate by runtime
        # setup or dependency maintenance. Still reject ambiguous release
        # selectors; positive component updates above remain visible.
        return CURRENT if primary_current and not evidence.release_unsupported else UNKNOWN
    return UNKNOWN if unknown else CURRENT


def installed_version(vmid, slug, script):
    """Observe the same installed-version source without checking releases."""
    evidence = identify(slug, script)
    if primary_python(evidence):
        observed = {}
        python_packages.observe(vmid, evidence.python, observed, None, guest, version_only=True)
        version = observed.get("version", "")
    elif primary_node(evidence):
        observed = {}
        node_packages.observe(vmid, evidence.node, observed, None, guest, version_only=True)
        version = observed.get("version", "")
    elif evidence.git.detected and not evidence.release_guards:
        observed = {}
        git_releases.observe(vmid, evidence.git, observed, None, guest, latest, version_only=True)
        version = observed.get("version", "")
    elif evidence.apt.detected and not evidence.release_guards:
        _, version, _ = apt_packages.installed_version(vmid, evidence.apt, guest)
    else:
        name = evidence.installed_marker
        try:
            version = marker(vmid, name) if name else ""
        except (ValueError, OSError, subprocess.SubprocessError):
            if not (evidence.node.projects and evidence.primary_marker is not None
                    and evidence.node.primary is None):
                raise
            version = node_packages.project_version(vmid, evidence.node, guest)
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
    report = args[:1] == ["--report"]
    if report:
        args = args[1:]
    if len(args) not in (2, 3) or not re.fullmatch(r"[1-9][0-9]*", args[0]) or not re.fullmatch(r"[a-z0-9_-]+", args[1]):
        return UNKNOWN
    status = args[2] if len(args) == 3 else "unchecked"
    if status not in ("0", "1", "2", "unchecked"):
        return UNKNOWN
    observation = {}
    candidate = {} if report else None
    try:
        # The guarded Bash wrapper supplies the shared definition as data.
        script = sys.stdin.read(1048578)
        if not script.strip() or len(script) > 1048577:
            return UNKNOWN
        result = inspect(args[0], args[1],
                         None if status == "unchecked" else int(status), observation,
                         script=script, candidate=candidate, report=report)
    except (ValueError, OSError, subprocess.SubprocessError):
        result = UNKNOWN
    # This is supplementary installed-version evidence, not the decision.
    # Preserve it even when the upstream availability query was unsuccessful.
    if observation:
        print(observation["kind"], observation["version"])
    if report and result == PENDING and candidate.get("version"):
        print("candidate", candidate["version"])
    return result


if __name__ == "__main__":
    sys.exit(main())
