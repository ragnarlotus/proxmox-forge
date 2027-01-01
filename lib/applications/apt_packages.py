#!/usr/bin/env python3
"""Identify APT application packages and observe installed/upgrade evidence.

Static recognition is deliberately limited to literal updater operations.
An installed package and a matching updater identity are both required;
an unrelated OS upgrade cannot establish an application version.
"""
from dataclasses import dataclass
import re
import shlex
import subprocess

from observation import PENDING, CURRENT, UNKNOWN, VersionObservation

PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]{1,127}\Z")
VERSION = re.compile(r"[0-9][A-Za-z0-9.+~:-]{0,127}\Z")
PATH = r"/[A-Za-z0-9_./+\-]+"
FILE_GUARD = re.compile(r"if \[\[ ! (-[fd]) (" + PATH + r") \]\]; then\Z")
PACKAGE_GUARD = re.compile(r"if ! dpkg -l ([a-z0-9][a-z0-9+.-]+) &>/dev/null; then\Z")
MESSAGE = re.compile(r'msg_(?:info|ok|error) "[^"\\`]*"\Z')


@dataclass(frozen=True)
class AptEvidence:
    detected: bool
    package: str | None
    complete: bool
    targeted: bool
    upgrade_args: tuple[str, ...]
    guards: tuple[tuple[str, str], ...]


def message(line):
    return bool(MESSAGE.fullmatch(line)) and "$(" not in line


def operation(line):
    """Recognize only literal APT commands, not shell expansions or pipelines."""
    if line == "apt_update_safe":
        return "refresh", ()
    try:
        tokens = shlex.split(line)
    except ValueError:
        return None
    if tokens[:1] == ["$STD"]:
        tokens = tokens[1:]
    if not tokens or tokens[0] not in ("apt", "apt-get"):
        return None
    args = [arg for arg in tokens[1:] if arg not in ("-y", "--yes", "--assume-yes")]
    if args in (["update"], ["update", "--allow-releaseinfo-change"]):
        # This describes upstream intent only; Forge always refreshes strictly.
        return "refresh", ()
    if args in (["upgrade"], ["full-upgrade"], ["dist-upgrade"]):
        # apt upgrade permits new dependencies while apt-get upgrade does
        # not, unless --with-new-pkgs is supplied. Simulate the same operation.
        if args == ["upgrade"] and tokens[0] == "apt":
            return "global", ("--with-new-pkgs", "upgrade")
        return "global", ("dist-upgrade" if args == ["full-upgrade"] else args[0],)
    if args[:1] == ["install"]:
        packages = tuple(arg for arg in args[1:] if arg != "--only-upgrade")
        # Never discard unrecognized/dynamic arguments.
        if packages and all(PACKAGE.fullmatch(arg) for arg in packages):
            return "targeted", packages
    return "unsupported", ()


def identify_apt(slug, body, release_guards):
    if not body:
        return AptEvidence(False, None, False, False, (), ())
    lines = body.splitlines()
    # Do not mistake here-document data or escaped multiline content for code.
    if "<<" in body:
        return AptEvidence(False, None, False, False, (), ())
    guards, operations = [], []
    complete, depth = True, 0
    i = 0
    while i < len(lines):
        line = lines[i]
        file_guard, pkg_guard = FILE_GUARD.fullmatch(line), PACKAGE_GUARD.fullmatch(line)
        if depth == 0 and (file_guard or pkg_guard) and i + 3 < len(lines):
            if (message(lines[i + 1]) and lines[i + 1].startswith("msg_error ")
                    and lines[i + 2:i + 4] == ["exit", "fi"]):
                guards.append(file_guard.groups() if file_guard else ("package", pkg_guard[1]))
                i += 4
                continue
        op = operation(line) if depth == 0 else None
        if op:
            operations.append(op)
            if op[0] == "unsupported":
                complete = False
        elif (line in ("header_info", "check_container_storage", "check_container_resources")
              or message(line) or (line == "exit" and i == len(lines) - 1)):
            pass
        else:
            complete = False
        # APT invocations inside a release guard are not independent probes.
        if re.match(r"^(?:if|for|while|until|case)\b", line):
            depth += 1
        elif re.fullmatch(r"(?:fi|done|esac);?", line):
            depth = max(0, depth - 1)
        i += 1
    upgrades = [op for op in operations if op[0] in ("global", "targeted")]
    detected = bool(upgrades or any(op[0] == "unsupported" for op in operations))
    complete = complete and len(upgrades) == 1 and depth == 0
    targeted = any(op[0] == "targeted" for op in upgrades)
    packages = {pkg for kind, values in upgrades if kind == "targeted" for pkg in values}
    scopes = {values for kind, values in upgrades if kind == "global"}
    upgrade_args = next(iter(scopes)) if len(scopes) == 1 and not targeted else ()
    package = None
    if targeted and len(packages) == 1:
        name = next(iter(packages))
        # An explicit install target alone can be a dependency. Corroborate
        # with the verified launcher identity or a literal installation guard.
        if name == slug or ("package", name) in guards:
            package = name
    elif scopes and not targeted and PACKAGE.fullmatch(slug):
        # A literal package guard or the conventional package default-file
        # guard, corroborated by the verified launcher and installed dpkg
        # record, identifies a global APT application. Never infer identity
        # from generic paths or an LXC name.
        if ("package", slug) in guards or ("-f", "/etc/default/" + slug) in guards:
            package = slug
    if release_guards:
        package, complete = None, False
    if targeted and package is None:
        complete = False
    return AptEvidence(detected, package, complete, targeted, upgrade_args, tuple(guards))


def installed_package(vmid, package, guest):
    if not PACKAGE.fullmatch(package):
        raise ValueError("invalid application package")
    output = guest(vmid, "dpkg-query", "-W", "-f=${db:Status-Abbrev}\\t${binary:Package}\\t${Version}\\n", "--", package)
    fields = output.split("\t")
    if len(fields) != 3 or not re.fullmatch(r"[ih]i ", fields[0]):
        raise ValueError("package is not uniquely installed")
    name, version = fields[1:]
    if not re.fullmatch(re.escape(package) + r"(?::[a-z0-9-]+)?", name) or not VERSION.fullmatch(version):
        raise ValueError("unverified installed package identity/version")
    return name, version, fields[0].startswith("h")


def installed_version(vmid, evidence, guest):
    if not evidence.package:
        raise ValueError("no verified application package")
    # Check the literal installation guards without executing updater code.
    name, version, held = installed_package(vmid, evidence.package, guest)
    for kind, value in evidence.guards:
        if kind in ("-f", "-d"):
            guest(vmid, "test", kind, value)
        elif value != evidence.package:
            installed_package(vmid, value, guest)
    return name, version, held


def simulate(vmid, arguments, guest):
    """Reuse the already-refreshed APT indexes; never refresh or mutate here."""
    output = guest(vmid, "env", "LC_ALL=C", "DEBIAN_FRONTEND=noninteractive",
                   "apt-get", "-s", *arguments, timeout=120)
    summaries = re.findall(r"^([0-9]+) upgraded, ([0-9]+) newly installed, "
                           r"([0-9]+) to remove and [0-9]+ not upgraded\.$", output, re.M)
    return output, tuple(map(int, summaries[0])) if len(summaries) == 1 else None


def cache_current(vmid, name, installed, guest):
    # A successful no-change simulation can also mean a kept-back package.
    # Require explicit equality of the installed and candidate versions.
    output = guest(vmid, "env", "LC_ALL=C", "apt-cache", "policy", "--", name)
    lines = output.splitlines()
    if not lines or lines[0] != name + ":":
        return UNKNOWN
    local = re.findall(r"^  Installed: (\S+)$", output, re.M)
    remote = re.findall(r"^  Candidate: (\S+)$", output, re.M)
    return CURRENT if local == [installed] and remote == [installed] else UNKNOWN


def observe(vmid, evidence, status, guest, *, installed_only=False):
    """Observe the package and its compatible candidate on refreshed indexes."""
    installed = "-"
    try:
        if not evidence.package:
            # A fully identified package-only updater has no separate app.
            if not installed_only and evidence.complete:
                for kind, value in evidence.guards:
                    if kind in ("-f", "-d"):
                        guest(vmid, "test", kind, value)
                    else:
                        installed_package(vmid, value, guest)
                if status in (PENDING, CURRENT):
                    return VersionObservation(CURRENT)
            return VersionObservation()

        name, installed, held = installed_version(vmid, evidence, guest)
        if installed_only or status not in (PENDING, CURRENT):
            return VersionObservation(installed=installed)

        # Compare the same manager candidate regardless of package-workflow
        # status. Matching policy is affirmative equality, not merely an empty
        # dry-run. A changed candidate needs an applicable simulated upgrade.
        try:
            if cache_current(vmid, name, installed, guest) == CURRENT:
                return VersionObservation(CURRENT, installed, installed)
        except (ValueError, OSError, subprocess.SubprocessError):
            # A failed policy query is not equality, but a verified actual
            # upgrade can still establish a positive candidate.
            pass
        if held:
            return VersionObservation(installed=installed)
        args = ("install", "--only-upgrade", "--", name) if evidence.targeted else evidence.upgrade_args
        if not args:
            return VersionObservation(installed=installed)
        output, summary = simulate(vmid, args, guest)
        if summary is None:
            return VersionObservation(installed=installed)
        inst_actions = re.findall(r"^Inst .+$", output, re.M)
        upgraded_actions = [line for line in inst_actions if re.match(r"^Inst \S+ \[[^\]\n]+\] \(", line)]
        if len(inst_actions) != summary[0] + summary[1] or len(upgraded_actions) != summary[0]:
            return VersionObservation(installed=installed)
        if len(re.findall(r"^Remv .+$", output, re.M)) != summary[2]:
            return VersionObservation(installed=installed)
        package_lines = re.findall(r"^Inst (" + re.escape(evidence.package)
                                   + r"(?::[a-z0-9-]+)?) (.*)$", output, re.M)
        if len(package_lines) != 1 or summary[0] == 0:
            return VersionObservation(installed=installed)
        actual, action = package_lines[0]
        if actual not in (evidence.package, name):
            return VersionObservation(installed=installed)
        match = re.match(r"\[([^\]]+)\] \(([^ )]+)(?: |\))", action)
        if not match or match[1] != installed or not VERSION.fullmatch(match[2]):
            return VersionObservation(installed=installed)
        new = match[2]
        cmp = subprocess.run(["dpkg", "--compare-versions", installed, "lt", new],
                             stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        if cmp.returncode == 0:
            return VersionObservation(PENDING, installed, new)
        return VersionObservation(installed=installed)
    except (ValueError, OSError, subprocess.SubprocessError):
        return VersionObservation(installed=installed)
