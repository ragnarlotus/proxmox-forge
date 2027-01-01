#!/usr/bin/env python3
"""Bounded Git release evidence from literal update commands, never executed."""
from dataclasses import dataclass
import ast
import posixpath
import re
import subprocess

from definition_shell import function_body

PATH = r"/[A-Za-z0-9_./+\-]+"
REPO = r"[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*"
URL = r"https://github\.com/(" + REPO + r")"
TAG = re.compile(r"v?[0-9][A-Za-z0-9._+-]{0,127}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
PULL = re.compile(r"git (?:-C (" + PATH + r") )?pull "
                  + URL + r" (\$" + IDENT + r"|refs/tags/[A-Za-z0-9._+-]+)"
                  r"(?: --(?:force|ff-only))?")
GROUP = re.compile(r"\{ (?:date; )?(?:git stash; )?(git .*); \} "
                   r">> \./[A-Za-z0-9_./-]+")
SELECTOR = re.compile(r'(' + IDENT + r')=\$\((?:\$' + IDENT
                      + r'|python3?) -c "([^"\n]+)"\)')
DELEGATE = re.compile(r"(?:\$STD )?\./([A-Za-z0-9_.-]+\.sh) update(?: -[yY])?")
UPDATE_ENTRY = re.compile(r'(?:if|elif) \[ "\$1" = "update" \]; then')
PENDING, CURRENT, UNKNOWN = 0, 1, 2


@dataclass(frozen=True)
class GitTarget:
    directory: str
    repository: str
    tag: str
    # The unqualified release variable used by some updaters may also
    # resolve to a branch. Check that collision before claiming evidence.
    unqualified: bool = False


@dataclass(frozen=True)
class Delegate:
    directory: str
    filename: str
    guard: str


@dataclass(frozen=True)
class GitEvidence:
    target: GitTarget | None
    delegate: Delegate | None
    debian_dispatch: bool
    detected: bool
    complete: bool


def absolute(path):
    return bool(re.fullmatch(PATH, path)) and posixpath.normpath(path) == path


def repository(url):
    match = re.fullmatch(URL, url)
    if not match:
        raise ValueError("unsupported Git repository")
    name = match[1].removesuffix(".git")
    if not re.fullmatch(REPO, name) or any(part in (".", "..") for part in name.split("/")):
        raise ValueError("invalid Git repository")
    return name


def valid_tag(tag):
    return bool(TAG.fullmatch(tag)) and ".." not in tag and not tag.endswith((".", ".lock"))


def selector_repo(code):
    """Recognize the Python JSON/urllib latest-release selector as data.

    Match the small AST data flow, not an application-specific function
    snapshot. Names of the temporary Python variables are immaterial.
    """
    try:
        nodes = ast.parse(code).body
        if len(nodes) != 5:
            return None
        _, _, data, parsed, _ = nodes
        if not (isinstance(data, ast.Assign) and len(data.targets) == 1
                and isinstance(data.targets[0], ast.Name)
                and isinstance(parsed, ast.Assign) and len(parsed.targets) == 1
                and isinstance(parsed.targets[0], ast.Name)):
            return None
        source, result = data.targets[0].id, parsed.targets[0].id
        if source == result:
            return None
        urls = [node.value for node in ast.walk(data.value)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)]
        if len(urls) != 1:
            return None
        match = re.fullmatch(r"https://api\.github\.com/repos/(" + REPO + r")/releases/latest", urls[0])
        if not match:
            return None
        template = (f"import json; import urllib.request; {source} = "
                    f"urllib.request.urlopen({urls[0]!r}).read(); "
                    f"{result} = json.loads({source}); print({result}['tag_name'])")
        return match[1] if ast.dump(ast.parse(code)) == ast.dump(ast.parse(template)) else None
    except (SyntaxError, ValueError, RecursionError):
        return None


def target_from(body, directory=None):
    if not body or "<<" in body or "\\\n" in body:
        return None
    pulls = []
    lines = body.splitlines()
    for i, line in enumerate(lines):
        group = GROUP.fullmatch(line)
        match = PULL.fullmatch(group[1] if group else line)
        if match:
            pulls.append((i, match))
    # An additional unrecognized pull or checkout invalidates the association.
    if len(pulls) != 1 or len(re.findall(r"\bgit\s+(?:-C\s+\S+\s+)?pull\b", body)) != 1:
        return None
    if re.search(r"\bgit\s+(?:checkout|switch|reset|clone|merge|rebase|fetch)\b", body):
        return None
    index, match = pulls[0]
    changes = [(i, line[3:]) for i, line in enumerate(lines) if line.startswith("cd ")]
    if changes:
        if (len(changes) != 1 or changes[0][0] >= index
                or not absolute(changes[0][1]) or directory is not None):
            return None
        directory = changes[0][1]
    if match[1]:
        if directory is not None:
            return None
        directory = match[1]
    if not directory or not absolute(directory):
        return None
    try:
        repo = repository("https://github.com/" + match[2])
    except ValueError:
        return None
    ref = match[3]
    if ref.startswith("refs/tags/"):
        tag = ref.removeprefix("refs/tags/")
        return GitTarget(directory, repo, tag) if valid_tag(tag) else None
    name = ref[1:]
    assignments = [m for line in lines[:index]
                   if (m := SELECTOR.fullmatch(line)) and m[1] == name]
    if len(assignments) != 1 or len(re.findall(r"\b" + name + r"\s*\+?=", body)) != 1:
        return None
    if selector_repo(assignments[0][2]) != repo:
        return None
    return GitTarget(directory, repo, "", True)


def delegate_from(body):
    """One literal optional directory guard, cd and local script update."""
    if not body or "<<" in body:
        return None
    lines = body.splitlines()
    calls = [(i, m) for i, line in enumerate(lines) if (m := DELEGATE.fullmatch(line))]
    if len(calls) != 1:
        return None
    i, call = calls[0]
    if i == 0:
        return None
    directory = re.fullmatch(r"cd (" + PATH + r")", lines[i - 1])
    if not directory or not absolute(directory[1]):
        return None
    # Only a flat, literal optional directory guard is accepted. Additional
    # control flow in the guard's prefix could select a different updater.
    start = i - 2
    while start >= 0 and (re.fullmatch(r"sleep [0-9]+", lines[start])
                          or re.fullmatch(r'msg_info "[^"\x60]*"', lines[start])):
        start -= 1
    if start < 0:
        return None
    guard = re.fullmatch(r"if \[\[ -d (" + PATH + r") \]\]; then", lines[start])
    if not guard or not absolute(guard[1]):
        return None
    if directory[1] != guard[1] and not directory[1].startswith(guard[1].rstrip("/") + "/"):
        return None
    return Delegate(directory[1], call[1], guard[1])


def debian_body(script, body):
    # Current Community Scripts run_os_update dispatches on the running OS,
    # not installation defaults. Only the known Debian branch is interpreted.
    if body and body.splitlines().count("run_os_update") == 1:
        return function_body(script, "update_deb_based")
    return None


def identify(script, body):
    debian = debian_body(script, body)
    selected = debian if debian is not None else body
    target = target_from(selected)
    delegate = delegate_from(selected)
    if target and delegate:
        return GitEvidence(None, None, debian is not None, True, False)
    detected = bool(target or delegate or (selected and re.search(
        r"\bgit\s+(?:-C\s+\S+\s+)?pull\b|\./\S+\.sh\s+update\b", selected)))
    # Only a plain literal pull with a fixed checkout and tag can establish
    # a no-op. Delegation, variables, OS dispatch and extra operations retain
    # the protected update workflow, even when a release matches HEAD.
    complete = bool(target and target.tag and not debian and selected
                    and all(PULL.fullmatch(line)
                            or (line.startswith("cd ") and absolute(line[3:]))
                            or line in ("header_info", "check_container_storage", "check_container_resources")
                            or (line == "exit" and i == len(selected.splitlines()) - 1)
                            for i, line in enumerate(selected.splitlines())))
    return GitEvidence(target, delegate, debian is not None, detected, complete)


def resolve(vmid, evidence, guest):
    if evidence.debian_dispatch:
        # Match the shared dispatcher's Debian/Ubuntu family without sourcing
        # os-release or trusting the installer's var_os.
        fields = guest(vmid, "sh", "-c",
                       'if [ -f /etc/alpine-release ]; then echo ID=alpine; '
                       'else cat /etc/os-release; fi').splitlines()
        ids = [line.partition("=")[2].strip('"\'').lower() for line in fields
               if line.startswith(("ID=", "ID_LIKE="))]
        families = {word for value in ids for word in value.split()}
        if "alpine" in families or not families & {"debian", "ubuntu"}:
            return None
    if evidence.target:
        return evidence.target
    delegate = evidence.delegate
    if not delegate:
        return None
    guest(vmid, "test", "-d", delegate.guard)
    script = guest(vmid, "head", "-c", "1048577", "--",
                   delegate.directory + "/" + delegate.filename)
    if len(script.encode("utf-8")) >= 1048577:
        return None
    lines = [line.strip() for line in script.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    targets = [lines[i + 1] for i, line in enumerate(lines[:-2])
               if UPDATE_ENTRY.fullmatch(line)
               and re.match(r"^(?:elif |else$|fi$)", lines[i + 2])]
    if len(targets) != 1 or not re.fullmatch(IDENT, targets[0]):
        return None
    return target_from(function_body(script, targets[0]), delegate.directory)


def local_git(vmid, target, guest, *args):
    # Partial clones must not lazily fetch missing objects during inspection.
    return guest(vmid, "env", "GIT_OPTIONAL_LOCKS=0", "GIT_NO_LAZY_FETCH=1",
                 "git", "-C", target.directory, *args)


def read_checkout(vmid, target, guest):
    def git(*args):
        return local_git(vmid, target, guest, *args)
    root = git("rev-parse", "--show-toplevel")
    if not absolute(root) or (root != target.directory and
                              not target.directory.startswith(root.rstrip("/") + "/")):
        raise ValueError("unverified checkout")
    # The explicit updater repository supplies the authoritative release
    # references. The stored origin can be absent, renamed or transferred;
    # corroborate HEAD against release tag commits instead.
    head = git("rev-parse", "--verify", "HEAD")
    if not SHA.fullmatch(head):
        raise ValueError("invalid Git HEAD")
    tags = git("tag", "--points-at", "HEAD").splitlines()
    return head, [tag for tag in tags if valid_tag(tag)]


def remote_commit(vmid, target, tag, guest, *, unqualified=False):
    if not valid_tag(tag):
        raise ValueError("invalid release tag")
    ref = "refs/tags/" + tag
    branch = "refs/heads/" + tag
    names = (ref, ref + "^{}", branch) if unqualified else (ref, ref + "^{}")
    # Use only the verified HTTPS repository. No fetch/pull, remote helper
    # protocols, credential prompt, or checkout-local configuration.
    output = guest(vmid, "env", "GIT_TERMINAL_PROMPT=0", "GIT_CONFIG_NOSYSTEM=1",
                   "GIT_CONFIG_GLOBAL=/dev/null", "git", "-C", "/",
                   "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
                   "ls-remote", "--exit-code", "https://github.com/" + target.repository + ".git",
                   *names, timeout=45)
    values = {}
    for line in output.splitlines():
        sha, sep, name = line.partition("\t")
        if not sep or not SHA.fullmatch(sha) or name not in names or name in values:
            raise ValueError("ambiguous Git reference")
        values[name] = sha
    if ref not in values or branch in values:
        raise ValueError("missing or ambiguous release tag")
    return values.get(ref + "^{}", values[ref])


def observe(vmid, evidence, observation, candidate, guest, latest, *, version_only=False, report=False):
    if observation is not None:
        observation.update(kind="probe", version="-")
    target = resolve(vmid, evidence, guest)
    if not target:
        return UNKNOWN
    head, tags = read_checkout(vmid, target, guest)
    installed = None
    verified = {}
    if len(tags) == 1:
        try:
            verified[tags[0]] = remote_commit(vmid, target, tags[0], guest, unqualified=target.unqualified)
            if verified[tags[0]] == head:
                installed = tags[0]
        except (ValueError, OSError, subprocess.SubprocessError):
            pass  # Failure to verify a local tag is not an installed version.
    if installed and observation is not None:
        observation["version"] = installed
    if installed and version_only:
        return UNKNOWN
    tag = target.tag or latest(target.repository, "")
    commit = verified.get(tag) or remote_commit(vmid, target, tag, guest, unqualified=target.unqualified)
    if head == commit:
        if observation is not None:
            observation["version"] = tag
        # Git equality alone does not establish that the surrounding
        # updater (dependencies, migrations, restarts) is a no-op.
        return CURRENT if report or evidence.complete else UNKNOWN
    if installed:
        if candidate is not None and installed != tag:
            candidate["version"] = tag
        return PENDING
    # A different untagged HEAD could be ahead or divergent. Only locally
    # available ancestry evidence proves it is behind the selected release.
    # Never fetch objects merely to establish advisory availability.
    try:
        local_git(vmid, target, guest, "merge-base", "--is-ancestor", head, commit)
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN
    return PENDING
