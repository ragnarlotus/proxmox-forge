#!/usr/bin/env python3
"""Identify literal npm targets and source-project manifests; observe read-only evidence."""
from collections import Counter
from dataclasses import dataclass
import json
import posixpath
import re
import shlex
import subprocess

from definition_shell import code_lines

NAME = re.compile(r"(?:@[a-z0-9][a-z0-9._-]{0,62}/)?[a-z0-9][a-z0-9._-]{0,127}\Z")
STABLE = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
SEMVER = re.compile(STABLE + r"(?:-[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?(?:\+[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?\Z")
PATH = re.compile(r"/[A-Za-z0-9_./+@-]+\Z")
OPERATION = re.compile(r"(?<![A-Za-z0-9_-])(?:npm|pnpm|yarn)\s+(?:[^\s]+\s+)*?"
                       r"(?:install|i|add|update|up|upgrade|ci|link|uninstall|remove|rebuild|run|build|cache|config)\b"
                       r"|\bsetup_nodejs\b")
CONTEXT = re.compile(r"\b(?:PATH|HOME|NVM_DIR|NODE_PATH|NODE_OPTIONS|XDG_CONFIG_HOME|"
                     r"npm_config_[A-Za-z0-9_]+|NPM_CONFIG_[A-Za-z0-9_]+)\s*=|"
                     r"\b(?:nvm|mise|fnm|volta|npm\s+config)\b")
PENDING, CURRENT, UNKNOWN = 0, 1, 2


@dataclass(frozen=True)
class NpmTarget:
    executable: str
    package: str


@dataclass(frozen=True)
class NodeEvidence:
    detected: bool
    targets: tuple[NpmTarget, ...]
    primary: NpmTarget | None
    projects: tuple[str, ...]
    slug: str


def absolute(path):
    return isinstance(path, str) and bool(PATH.fullmatch(path)) and posixpath.normpath(path) == path


def version_token(version):
    return isinstance(version, str) and len(version) <= 128 and bool(SEMVER.fullmatch(version))


def identity(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        return ""
    return re.sub(r"[-_.]+", "", name.rsplit("/", 1)[-1])


def tokens(line):
    try:
        args = shlex.split(line)
    except ValueError:
        return []
    return args[1:] if args[:1] == ["$STD"] else args


def npm_targets(args):
    """Recognize only explicit global registry updates, not dependencies or pins."""
    if not args or posixpath.basename(args[0]) != "npm":
        return ()
    executable, *args = args
    if executable != "npm" and not absolute(executable):
        return ()
    global_flags = ("-g", "--global")
    if not any(arg in global_flags for arg in args):
        return ()
    args = [arg for arg in args if arg not in global_flags]
    if not args or args[0] not in ("install", "i", "update", "up", "upgrade"):
        return ()
    operation, *args = args
    packages = []
    for arg in args:
        if arg in ("--force", "-f", "--no-audit", "--no-fund", "--ignore-scripts",
                   "--legacy-peer-deps", "--omit=dev", "--production", "--silent", "--quiet"):
            continue
        if operation in ("install", "i"):
            arg = arg.removesuffix("@latest")
        if not NAME.fullmatch(arg):
            # Reject ranges, non-latest tags, aliases, URL/local installs,
            # alternate registry, prefix, user and workspace options.
            return ()
        packages.append(NpmTarget(executable, arg))
    return tuple(packages)


def project_operation(args):
    if not args or posixpath.basename(args[0]) not in ("npm", "pnpm", "yarn"):
        return False
    if "/" in args[0] and not absolute(args[0]):
        return False
    # Global installs and explicit local target packages are not proof that
    # the current directory is an application source tree.
    if len(args) < 2 or any(a in ("-g", "--global") for a in args[1:]):
        return False
    if args[1] in ("ci", "install"):
        options = ("--force", "--frozen-lockfile", "--no-frozen-lockfile", "--ignore-scripts",
                   "--no-audit", "--no-fund", "--production", "--prod", "--omit=dev",
                   "--legacy-peer-deps", "--prefer-offline", "--offline", "--silent", "--no-optional")
        return all(arg in options for arg in args[2:])
    return args[1:] in (["build"], ["run", "build"])


def identify(slug, script, body):
    """Interpret only literal commands in the update function, never execute it."""
    lines = code_lines(body)
    detected = not lines and any(OPERATION.search(line) for line in script.splitlines()
                                 if not line.lstrip().startswith("#"))
    changed_context = any(CONTEXT.search(line) for line in lines)
    targets, projects, stack, directory = [], [], [], None
    for line in lines:
        if not any(scope == "release" for scope in stack) and OPERATION.search(line):
            detected = True
        if re.match(r"^elif\b", line) or line == "else":
            if stack:
                stack[-1] = "release" if re.match(r"^elif check_for_gh_release\b", line) else "conditional"
            directory = None
            continue
        if re.match(r"^(?:if|for|while|until|case)\b", line):
            stack.append("release" if re.match(r"^if check_for_gh_release\b", line) else "conditional")
            directory = None
            continue
        if re.fullmatch(r"(?:fi|done|esac);?", line) or re.match(r"^done\s+<", line):
            if stack:
                stack.pop()
            directory = None
            continue
        args = tokens(line)
        if args[:1] == ["cd"]:
            directory = args[1] if len(args) == 2 and absolute(args[1]) else None
            continue
        # A manifest is installed-version evidence only, even when the
        # build is gated by a source release. Do not query npm for its release.
        if directory and all(scope == "release" for scope in stack) and project_operation(args):
            projects.append(directory)
        if not stack and not changed_context:
            targets.extend(npm_targets(args))
    unique = tuple(dict.fromkeys(targets))
    counts = Counter(target.package for target in unique)
    unique = tuple(target for target in unique if counts[target.package] == 1)
    matching = [target for target in unique if identity(target.package) == identity(slug)]
    primary = matching[0] if len(matching) == 1 else None
    return NodeEvidence(detected, unique, primary, tuple(dict.fromkeys(projects)), slug)


def json_object(output, limit=1048576):
    if len(output) > limit:
        raise ValueError("oversized npm metadata")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate npm metadata key")
            result[key] = value
        return result

    data = json.loads(output, object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError("invalid npm metadata")
    return data


# npm writes its registry cache and diagnostic logs even for read-only queries.
# Use an isolated temporary cache, removed on exit; never alter app files,
# npm configuration, or the user's persistent cache. Noninteractive flags and
# guest/host timeouts bound the operation. Only fixed commands and validated
# literal arguments are passed to this trusted shell fragment.
NPM_QUERY = """cache=$(mktemp -d /tmp/forge-npm.XXXXXXXX) || exit 2
trap 'rm -rf -- "$cache"' EXIT
exe=$1
shift
timeout -k 2 45 "$exe" --global --cache "$cache" --logs-max=0 --loglevel=error \\
  --no-update-notifier --ignore-scripts --fetch-retries=0 --fetch-timeout=15000 "$@"
"""


def query(vmid, executable, names, operation, guest):
    args = ("sh", "-c", NPM_QUERY, "_", executable, operation, "--depth=0", "--json")
    if operation == "ls":
        args += ("--long", "--offline")
    try:
        return json_object(guest(vmid, *args, "--", *names, timeout=55))
    except subprocess.CalledProcessError as error:
        # npm outdated returns 1 for a positive result, also for errors.
        # Require the expected structured rows and no error diagnostics.
        if operation != "outdated" or error.returncode != 1 or error.stderr or not error.stdout:
            raise
        return json_object(error.stdout)


def installed_rows(data, names):
    if data.get("error") or data.get("problems") or not isinstance(data.get("dependencies"), dict):
        raise ValueError("unverified installed npm packages")
    rows = {}
    for name in names:
        row = data["dependencies"].get(name)
        if (not isinstance(row, dict) or row.get("name") != name
                or not version_token(row.get("version")) or not absolute(row.get("path"))
                or not row["path"].endswith("/node_modules/" + name)
                or any(row.get(flag) for flag in ("invalid", "missing", "extraneous", "problems", "link"))):
            continue
        rows[name] = row
    return rows


def registry_install(data, name, row):
    # A linked, local, Git or otherwise non-registry installation is not an
    # independently verified registry update. Keep its installed observation.
    resolved = row.get("resolved")
    sources = data.get("_dependencies", {})
    if not isinstance(sources, dict) or sources.get(name, "*") != "*":
        return False
    return resolved is None or (isinstance(resolved, str) and resolved.startswith("https://")
                                and "/-/" in resolved and resolved.endswith(".tgz"))


def newer(current, wanted):
    # Restrict candidate comparison to stable, plain semver triples. Do not
    # guess ordering for prereleases, build metadata or a regressed latest tag.
    if not all(isinstance(v, str) and len(v) <= 128 and re.fullmatch(STABLE, v)
               for v in (current, wanted)):
        return False
    return tuple(map(int, wanted.split("."))) > tuple(map(int, current.split(".")))


def project_version(vmid, evidence, guest):
    matches = []
    for directory in evidence.projects:
        try:
            manifest = json_object(guest(vmid, "head", "-c", "262145", "--",
                                         directory + "/package.json"), limit=262144)
        except (ValueError, OSError, subprocess.SubprocessError, RecursionError):
            continue
        if (identity(manifest.get("name")) and identity(manifest.get("name")) == identity(evidence.slug)
                and version_token(manifest.get("version"))):
            matches.append(manifest["version"])
    return matches[0] if len(matches) == 1 else ""


def observe(vmid, evidence, observation, candidate, guest, *, version_only=False, report=False):
    if observation is not None:
        observation.update(kind="probe", version="-")
    groups = {}
    for target in evidence.targets:
        if not version_only or target == evidence.primary:
            groups.setdefault(target.executable, []).append(target)
    pending = current = False
    for executable, targets in groups.items():
        try:
            data = query(vmid, executable, tuple(t.package for t in targets), "ls", guest)
            rows = installed_rows(data, tuple(t.package for t in targets))
            if evidence.primary in targets and observation is not None:
                if row := rows.get(evidence.primary.package):
                    observation["version"] = row["version"]
            if version_only:
                continue
            eligible = {name: row for name, row in rows.items() if registry_install(data, name, row)}
            if not eligible:
                continue
            outdated = query(vmid, executable, tuple(eligible), "outdated", guest)
            if set(outdated) - eligible.keys():
                continue
            for name, row in outdated.items():
                installed = eligible[name]
                if (not isinstance(row, dict) or row.get("current") != installed["version"]
                        or row.get("location") != installed["path"] or row.get("wanted") != row.get("latest")
                        or not newer(installed["version"], row.get("wanted"))):
                    continue
                pending = True
                if candidate is not None and evidence.primary in targets and name == evidence.primary.package:
                    candidate["version"] = row["wanted"]
            primary = evidence.primary
            if (report and not pending and primary in targets and
                    primary.package in eligible and primary.package not in outdated):
                response = guest(vmid, "sh", "-c", NPM_QUERY, "_", executable, "view",
                                 "--json", "--", primary.package + "@latest", "version", timeout=55)
                if len(response) <= 1024:
                    latest_version = json.loads(response)
                    current = (version_token(latest_version) and
                               latest_version == eligible[primary.package]["version"])
            if pending and candidate is None:
                break
        except (ValueError, OSError, subprocess.SubprocessError, RecursionError):
            continue
    if observation is not None and evidence.primary is None and evidence.projects:
        version = project_version(vmid, evidence, guest)
        if version:
            observation["version"] = version
    # Even a current registry target does not prove that the entire updater
    # (dependencies, reinstalls, migrations, setup_nodejs) has no work.
    return PENDING if pending else CURRENT if report and current else UNKNOWN
