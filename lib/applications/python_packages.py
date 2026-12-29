#!/usr/bin/env python3
"""Read-only Python distribution evidence from literal pip/uv update targets.

Use the guest's package manager to select newer distributions in the actual
environment. Do not execute update definitions, install, resolve/build source
distributions, or infer versions from a package/repository name alone.
"""
from collections import Counter
from dataclasses import dataclass
import json
import posixpath
import re
import shlex
import subprocess
import tomllib

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
REQUIREMENT = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]{0,127})(?:\[([A-Za-z0-9_.,-]+)\])?\Z")
VERSION = re.compile(r"[0-9][A-Za-z0-9._+~-]{0,127}\Z")
PATH = re.compile(r"/[A-Za-z0-9_./+\-]+\Z")
PYTHON = re.compile(r"python(?:[23](?:\.[0-9]+)?)?\Z")
PIP = re.compile(r"pip(?:[23](?:\.[0-9]+)?)?\Z")
VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
ARRAY = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\[@\]\}\Z")
OPERATION = re.compile(
    r"(?<![A-Za-z0-9_-])(?:uv\s+(?:pip\s+(?:install|sync)|tool\s+(?:install|upgrade))"
    r"|uv\s+(?:sync|lock)\b|(?:pip[23]?(?:\.[0-9]+)?|python[23]?(?:\.[0-9]+)?\s+-m\s+pip)\s+install)\b"
)
PENDING, CURRENT, UNKNOWN = 0, 1, 2


@dataclass(frozen=True)
class PythonTarget:
    manager: str
    executable: str
    interpreter: str
    package: str
    update: bool


@dataclass(frozen=True)
class PythonEvidence:
    detected: bool
    targets: tuple[PythonTarget, ...]
    primary: PythonTarget | None


def normalize(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("invalid distribution name")
    return re.sub(r"[-_.]+", "-", name).lower()


def absolute(path):
    return bool(PATH.fullmatch(path)) and posixpath.normpath(path) == path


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


def literal_path(token, lines, index):
    def replace(match):
        name = match[1] or match[2]
        assignments = []
        depth = 0
        for line in lines[:index]:
            if re.match(r"^(?:if|for|while|until|case)\b", line):
                depth += 1
            elif re.fullmatch(r"(?:fi|done|esac);?", line) or re.match(r"^done\s+<", line):
                depth = max(0, depth - 1)
            elif depth == 0 and re.match(r"^(?:local )?" + re.escape(name) + "=", line):
                assignments.append(line.partition("=")[2])
        if len(assignments) != 1 or sum(bool(re.search(r"\b" + name + r"\s*\+?=", line))
                                       for line in lines) != 1:
            raise ValueError("dynamic interpreter path")
        value = assignments[0]
        if value[:1] == value[-1:] and value.startswith(('"', "'")):
            value = value[1:-1]
        if not absolute(value):
            raise ValueError("dynamic interpreter path")
        return value
    result = VAR.sub(replace, token)
    if not absolute(result):
        raise ValueError("unverified interpreter path")
    return result


def safe_with_array(name, lines, index):
    """Allow only arrays populated as repeated --with arguments.

    These affect dependencies, not the primary tool name or index selection.
    Any other write, expansion, or indirect usage keeps the target unknown.
    """
    prefix = re.escape(name)
    init = [i for i, line in enumerate(lines) if line == name + "=()"]
    if len(init) != 1 or init[0] >= index:
        return False
    appends = []
    for i, line in enumerate(lines):
        if not re.search(r"\b" + prefix + r"\b", line) or i == init[0]:
            continue
        if re.fullmatch(prefix + r'\+=\(--with "\$[A-Za-z_][A-Za-z0-9_]*"\)', line):
            appends.append(i)
        elif OPERATION.search(line) and '"$' + '{' + name + '[@]}"' in line:
            continue
        else:
            return False
    return bool(appends) and all(init[0] < i < index for i in appends)


def parse_command(line, lines, index):
    """Return explicit registry distributions from a supported literal command."""
    # The canonical retry form repeats the same tool install in a fallback.
    # Parse only the command; identify() requires corroborating retry evidence.
    retry = re.fullmatch(r"(.*) && \{ ([A-Za-z_][A-Za-z0-9_]*)=1; break; \}", line)
    fallback = re.fullmatch(r"\(\(([A-Za-z_][A-Za-z0-9_]*)\)\) \|\| (.*)", line)
    command = retry[1] if retry else fallback[2] if fallback else line
    try:
        tokens = shlex.split(command)
    except ValueError:
        return (), None
    if tokens[:1] == ["$STD"]:
        tokens = tokens[1:]
    if not tokens:
        return (), None
    executable = tokens.pop(0)
    basename = posixpath.basename(executable)
    if basename != executable and not absolute(executable):
        return (), None
    interpreter = ""
    if basename == "uv" and tokens[:2] in (["tool", "install"], ["tool", "upgrade"], ["pip", "install"]):
        manager = "uv-" + tokens.pop(0)
        operation = tokens.pop(0)
    elif PYTHON.fullmatch(basename) and tokens[:3] == ["-m", "pip", "install"]:
        manager, operation = "pip-module", "install"
        tokens = tokens[3:]
    elif PIP.fullmatch(basename) and tokens[:1] == ["install"]:
        manager, operation = "pip", tokens.pop(0)
    else:
        return (), None
    # Without a literal interpreter, an activation/PATH change may make the
    # manager refer to another environment. Never guess which one.
    if manager in ("pip", "pip-module") and not absolute(executable) and any(
            re.search(r"(?:^|\s)(?:source|\.)\s+.*activate\b|\b(?:PATH|VIRTUAL_ENV|PYTHONPATH)\s*=", item)
            for item in lines):
        return (), None
    if any(re.search(r"\b(?:PIP|UV)_(?:INDEX|EXTRA_INDEX|DEFAULT_INDEX|FIND_LINKS|NO_INDEX|"
                     r"CONFIG|CONSTRAINT|OVERRIDE|EXCLUDE_NEWER|PRERELEASE|TARGET|PREFIX|"
                     r"USER|PLATFORM|PYTHON_VERSION|ABI|IMPLEMENTATION|TOOL_DIR)[A-Z_]*\s*=", item)
           for item in lines):
        return (), None
    if manager != "uv-tool" and any(re.match(r"^(?:\$STD )?cd\s+", item) for item in lines):
        return (), None
    if manager == "uv-tool" and any(re.search(r"\b(?:HOME|XDG_DATA_HOME)\s*=", item) for item in lines):
        return (), None
    upgrade = operation == "upgrade"
    packages = []
    try:
        while tokens:
            token = tokens.pop(0)
            if token in ("-U", "--upgrade", "--force-reinstall", "--reinstall") and operation == "install":
                upgrade = True
            elif token == "--force" and manager == "uv-tool" and operation == "install":
                upgrade = True
            elif token in ("--no-cache", "--no-cache-dir", "--no-deps", "--no-input", "-q", "--quiet"):
                continue
            elif token in ("--python", "-p") and manager.startswith("uv-") and tokens and not interpreter:
                value = tokens.pop(0)
                if manager == "uv-pip":
                    interpreter = literal_path(value, lines, index)
                    if not PYTHON.fullmatch(posixpath.basename(interpreter)):
                        return (), None
                elif re.fullmatch(r"3\.[0-9]{1,2}(?:\.[0-9]{1,2})?", value):
                    interpreter = value
                else:
                    return (), None
            elif token == "--with" and manager == "uv-tool" and tokens:
                if not REQUIREMENT.fullmatch(tokens.pop(0)):
                    return (), None
            elif (array := ARRAY.fullmatch(token)) and manager == "uv-tool":
                if not safe_with_array(array[1], lines, index):
                    return (), None
            elif match := REQUIREMENT.fullmatch(token):
                packages.append(normalize(match[1]))
            else:
                # Pins, requirements files, direct URLs, editable installs,
                # alternative indexes/options and unresolved paths are unknown.
                return (), None
    except ValueError:
        return (), None
    if not packages or (manager == "uv-tool" and len(packages) != 1) or (manager == "uv-pip" and not interpreter):
        return (), None
    # Unqualified pip install is not an update operation; tool installation
    # may still identify its installed distribution, but not a candidate.
    if not upgrade and manager != "uv-tool":
        return (), None
    targets = tuple(PythonTarget(manager, executable, interpreter, package, upgrade) for package in packages)
    return targets, (("retry", retry[2]) if retry else ("fallback", fallback[1]) if fallback else None)


def identify(slug, script, body, *, has_release_guards=False):
    """Only independent update targets in the canonical update function."""
    lines = code_lines(body)
    detected = not lines and any(OPERATION.search(line) for line in script.splitlines()
                                 if not line.lstrip().startswith("#"))
    targets, retries = [], {}
    stack = []
    for index, line in enumerate(lines):
        if "release" not in stack and OPERATION.search(line):
            detected = True
        if re.match(r"^elif\b", line) or line == "else":
            if stack:
                stack[-1] = "release" if re.match(r"^elif check_for_gh_release\b", line) else "conditional"
            continue
        if re.match(r"^(?:if|for|while|until|case)\b", line):
            # A release guard rebuilds dependencies for that release, not an
            # independent package-based application update.
            stack.append("release" if re.match(r"^if check_for_gh_release\b", line)
                         else "retry" if re.fullmatch(r"for [A-Za-z_][A-Za-z0-9_]* in [0-9 ]+; do", line)
                         else "conditional")
            continue
        if re.fullmatch(r"(?:fi|done|esac);?", line) or re.match(r"^done\s+<", line):
            if stack:
                stack.pop()
            continue
        if stack and stack != ["retry"]:
            continue
        parsed, control = parse_command(line, lines, index)
        if not parsed:
            continue
        if control and control[0] == "retry" and stack == ["retry"]:
            retries[control[1]] = parsed if control[1] not in retries else ()
        elif control and control[0] == "fallback" and not stack:
            if retries.get(control[1]) == parsed and control[1] + "=0" in lines[:index]:
                targets.extend(parsed)
        elif not stack and not control:
            targets.extend(parsed)
    # Different mechanisms or interpreter requests for one distribution
    # could refer to unrelated environments. Do not choose arbitrarily.
    unique = tuple(dict.fromkeys(targets))
    counts = Counter(target.package for target in unique)
    unique = tuple(target for target in unique if counts[target.package] == 1)
    identity = normalize(slug) if NAME.fullmatch(slug) else ""
    exact = [target for target in unique if target.package == identity]
    compact = [target for target in unique if target.package.replace("-", "") == identity.replace("-", "")]
    primary = exact[0] if len(exact) == 1 else compact[0] if not exact and len(compact) == 1 else None
    # One verified uv tool has an independent installed application identity
    # even if its CLI/package name differs from the Community Scripts slug.
    if primary is None and not has_release_guards and len(unique) == 1 and unique[0].manager == "uv-tool":
        primary = unique[0]
    return PythonEvidence(detected, unique, primary)


def guest_uv(vmid, executable, guest):
    if absolute(executable):
        try:
            guest(vmid, "test", "-x", executable)
        except subprocess.CalledProcessError as error:
            if error.returncode == 1:
                return None
            raise
        return executable
    # Community Scripts invokes uv from its standard installation path; the
    # noninteractive pct PATH may omit it. No installation or setup helper.
    output = guest(vmid, "sh", "-c",
                   'if command -v uv >/dev/null 2>&1; then command -v uv; '
                   'elif [ -x /usr/local/bin/uv ]; then printf "%s\\n" /usr/local/bin/uv; '
                   'elif [ -x /root/.local/bin/uv ]; then printf "%s\\n" /root/.local/bin/uv; '
                   'else printf "%s\\n" missing; fi')
    if output == "missing":
        return None
    if not absolute(output) or posixpath.basename(output) != "uv":
        raise ValueError("unverified uv executable")
    return output


def tool_environment(vmid, target, executable, guest):
    if executable:
        root = guest(vmid, executable, "tool", "dir", "--offline", "--no-cache")
    else:
        root = guest(vmid, "sh", "-c",
                     'printf "%s\\n" "${UV_TOOL_DIR:-${XDG_DATA_HOME:-/root/.local/share}/uv/tools}"')
    if not absolute(root):
        raise ValueError("invalid uv tool directory")
    directory = root.rstrip("/") + "/" + target.package
    receipt = guest(vmid, "head", "-c", "262145", "--", directory + "/uv-receipt.toml")
    if len(receipt.encode("utf-8")) >= 262145:
        raise ValueError("oversized uv receipt")
    data = tomllib.loads(receipt).get("tool")
    if not isinstance(data, dict) or not isinstance(data.get("requirements"), list) or not data["requirements"]:
        raise ValueError("invalid uv tool receipt")
    requirement = data["requirements"][0]
    if isinstance(requirement, str):
        match = REQUIREMENT.fullmatch(requirement)
        if not match or normalize(match[1]) != target.package:
            raise ValueError("unverified uv tool requirement")
    elif isinstance(requirement, dict):
        if normalize(requirement.get("name")) != target.package:
            raise ValueError("unverified uv tool name")
        # A receipt can contain pinned or direct URL sources or custom
        # options. Keep installed evidence; do not infer an applicable upgrade
        # using different index/constraint semantics.
        if set(requirement) - {"name", "extras"}:
            return directory + "/bin/python", False
    else:
        raise ValueError("unverified uv tool requirement")
    applicable = not any(data.get(key) for key in ("constraints", "overrides", "excludes",
                                                    "build-constraint-dependencies", "options"))
    return directory + "/bin/python", applicable


# Fallback for an installed uv tool when uv itself is missing. -I -S -B
# prevents application imports, .pth startup code and bytecode writes.
VENV_METADATA = """import importlib.metadata as m, json, pathlib, sys
root = pathlib.Path(sys.executable).parent.parent
if not (root / 'pyvenv.cfg').is_file():
    raise SystemExit(2)
paths = {str(p.resolve()) for p in (root / 'lib' / ('python%d.%d' % sys.version_info[:2]) / 'site-packages',
         root / 'lib64' / ('python%d.%d' % sys.version_info[:2]) / 'site-packages') if p.is_dir()}
print(json.dumps([{'name': d.metadata['Name'], 'version': d.version,
                  'editable_project_location': 'direct' if d.read_text('direct_url.json') else None}
                  for d in m.distributions(path=sorted(paths))]))
"""


def records(output):
    if len(output) > 1048576:
        raise ValueError("oversized package list")
    items = json.loads(output)
    if not isinstance(items, list) or len(items) > 4096:
        raise ValueError("invalid package list")
    result = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("invalid package record")
        name, version = normalize(item.get("name")), item.get("version")
        if name in result or not isinstance(version, str) or not version or len(version) > 128:
            raise ValueError("ambiguous package record")
        result[name] = item
    return result


def list_command(target, executable, interpreter):
    if target.manager.startswith("uv-"):
        return ("env", "UV_KEYRING_PROVIDER=disabled", executable, "pip", "list",
                "--python", interpreter, "--no-python-downloads", "--no-cache",
                "--color", "never", "--format", "json")
    if target.manager == "pip-module":
        base = (target.executable, "-B", "-m", "pip")
    else:
        base = (target.executable,)
    return ("env", "PYTHONDONTWRITEBYTECODE=1", "PIP_KEYRING_PROVIDER=disabled",
            *base, "--disable-pip-version-check", "--no-cache-dir", "--no-input", "list", "--format", "json")


def installed(vmid, target, guest, *, version_only=False):
    executable, interpreter, applicable = target.executable, target.interpreter, True
    if target.manager.startswith("uv-"):
        executable = guest_uv(vmid, target.executable, guest)
        if target.manager == "uv-tool":
            interpreter, applicable = tool_environment(vmid, target, executable, guest)
            # If install explicitly asks for a particular Python version,
            # compare only within the installed compatible interpreter.
            if target.interpreter and executable and not version_only:
                version = guest(vmid, interpreter, "-I", "-S", "-B", "-c",
                                'import sys; print(".".join(map(str, sys.version_info[:3])))')
                applicable = applicable and (version == target.interpreter or version.startswith(target.interpreter + "."))
        if not executable:
            return records(guest(vmid, interpreter, "-I", "-S", "-B", "-c", VENV_METADATA)), None
    command = list_command(target, executable, interpreter)
    offline = ("--offline",) if target.manager.startswith("uv-") else ()
    return records(guest(vmid, *command, *offline, timeout=30)), command if applicable else None


def observe(vmid, evidence, observation, candidate, guest, *, version_only=False):
    if observation is not None:
        observation.update(kind="probe", version="-")
    groups = {}
    for target in evidence.targets:
        if version_only and target != evidence.primary:
            continue
        key = (target.manager, target.executable, target.interpreter,
               target.package if target.manager == "uv-tool" else "")
        groups.setdefault(key, []).append(target)
    pending = False
    for targets in sorted(groups.values(), key=lambda items: evidence.primary not in items):
        try:
            packages, command = installed(vmid, targets[0], guest, version_only=version_only)
            selected = {}
            for target in targets:
                item = packages.get(target.package)
                if not item or not VERSION.fullmatch(item["version"]):
                    continue
                if target == evidence.primary and observation is not None:
                    observation["version"] = item["version"]
                if target.update and not item.get("editable_project_location"):
                    selected[target.package] = target
            if version_only or not selected or not command:
                continue
            # Query only the updater's selected distributions, not hundreds of
            # unrelated installed dependencies. The manager selects versions
            # according to its own index, Python and platform rules.
            exclusions = tuple(arg for name in packages if name not in selected for arg in ("--exclude", name))
            outdated = records(guest(vmid, *command, "--outdated", *exclusions, timeout=90))
            if set(outdated) - selected.keys():
                continue
            for name, row in outdated.items():
                target, version = selected[name], packages[name]["version"]
                latest = row.get("latest_version")
                if (row["version"] != version or not isinstance(latest, str)
                        or not VERSION.fullmatch(latest) or latest == version
                        or row.get("latest_filetype") not in ("wheel", "sdist")):
                    continue
                pending = True
                if target == evidence.primary and candidate is not None:
                    candidate["version"] = latest
            if pending and candidate is None:
                return PENDING
        except (ValueError, OSError, subprocess.SubprocessError, RecursionError):
            continue
    # An empty outdated listing does not prove that dependencies, indexes,
    # migrations or force-reinstall work are current. Preserve protection.
    return PENDING if pending else UNKNOWN
