#!/usr/bin/env python3
"""Identify application update mechanisms from verified definition text.

Pure read-only interpretation shared by availability and installed-version
observations. Literal release guards are evidence, not commands to execute.
Legacy reviewed adapters are transitional and must not grow.
"""
from collections import Counter
from dataclasses import dataclass
from typing import NamedTuple
import re
import shlex

from apt_packages import AptEvidence, identify_apt
import git_releases
import node_packages
import python_packages
from legacy import LEGACY_APT_REQUIRED, REVIEWED_BODIES, function_body


VERSION = re.compile(r"v?[0-9][A-Za-z0-9._+~-]{0,127}\Z")
APP = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,79}\Z")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
GUARD = re.compile(r"\s*(?:if|elif)\s+check_for_gh_release\s+(.+);\s*then\s*(?:#.*)?$")
# Other release-check APIs are not equivalent to GitHub's designated latest.
OTHER = re.compile(r"\b(?:check_for_release|check_for_(?:gh_tag|gitlab_release|codeberg_release|gh_branch|gitlab_tag|codeberg_tag))\b")
GIT_PULL = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?pull\b")
# A uv tool operation outside the supported canonical Python update
# subset remains indeterminate, rather than a release-guard no-op.
UV_TOOL_UPDATE = re.compile(r"(?:^|[\s/\'\"])uv[\'\"]?\s+tool\s+(?:install|upgrade)\b")


class ReleaseGuard(NamedTuple):
    marker: str
    repository: str
    pin: str
    prefix: str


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


def release_checks(script, *, recognized_git=False):
    lines = [line for line in script.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    checks = []
    unknown = any(OTHER.search(line) or (not recognized_git and GIT_PULL.search(line))
                  or UV_TOOL_UPDATE.search(line)
                  or "GH_INCLUDE_PRERELEASE" in line for line in lines)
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
            prefix = args[4] if len(args) == 5 else ""
            if prefix and not re.fullmatch(r"[A-Za-z0-9._+-]{1,32}", prefix):
                raise ValueError("dynamic tag prefix")
            pin = literal_pin(args[2], lines[:index], lines) if len(args) >= 3 and args[2] else ""
            checks.append(ReleaseGuard(args[0].lower().replace(" ", ""), args[1], pin, prefix))
        except ValueError:
            unknown = True
    return list(dict.fromkeys(checks)), unknown


def ambiguous_markers(checks):
    counts = Counter(guard.marker for guard in checks)
    return {marker for marker, count in counts.items() if count > 1}


def primary_marker(slug, checks, unknown):
    """Select a uniquely identified application marker, not a dependency."""
    exact = [check for check in checks if check.marker == slug]
    if len(exact) == 1:
        return exact[0].marker
    if not exact and len(checks) == 1 and not unknown:
        return checks[0].marker
    return None


@dataclass(frozen=True)
class DefinitionEvidence:
    release_guards: tuple[ReleaseGuard, ...]
    apt: AptEvidence
    git: git_releases.GitEvidence
    python: python_packages.PythonEvidence
    node: node_packages.NodeEvidence
    primary_marker: str | None
    installed_marker: str | None
    unsupported: bool
    legacy_adapter: str | None
    legacy_matches: bool
    requires_apt: bool


def identify(slug, script):
    """Describe only the mechanisms supported by the supplied definition.

    A legacy adapter with a changed body remains unknown for availability.
    Preserve the old marker convention for definitions without release
    guards, but not when an unhandled mechanism makes that identity unsafe.
    """
    legacy = slug if slug in LEGACY_APT_REQUIRED else None
    body = function_body(script, "update_script")
    git = git_releases.identify(script, body)
    recognized_git = git.complete and sum(len(GIT_PULL.findall(line)) for line in script.splitlines()
                                         if not line.lstrip().startswith("#")) == 1
    checks, unsupported = release_checks(script, recognized_git=recognized_git)
    python = python_packages.identify(slug, script, body, has_release_guards=bool(checks))
    node = node_packages.identify(slug, script, body)
    apt = identify_apt(slug, body, checks)
    debian = git_releases.debian_body(script, body)
    debian_apt = identify_apt(slug, debian, checks)
    unsupported = (unsupported or python.detected or node.detected or
                   (git.detected and not git.complete) or bool(ambiguous_markers(checks)))
    unsupported = unsupported or (legacy is None and apt.detected and bool(checks))
    primary = primary_marker(slug, checks, unsupported)
    installed = primary
    if (legacy is not None or not apt.detected) and not git.detected and not checks and not unsupported and not any(
            "check_for_gh_release" in line for line in script.splitlines()
            if not line.lstrip().startswith("#")):
        installed = slug

    matches = legacy is not None and body == REVIEWED_BODIES[legacy]
    return DefinitionEvidence(tuple(checks), apt, git, python, node, primary, installed, unsupported,
                              legacy, matches, LEGACY_APT_REQUIRED[legacy]
                              if legacy is not None else apt.detected or debian_apt.detected)
