#!/usr/bin/env python3
"""Observe installed and available releases using shared mechanism evidence.

No remote shell code runs here. Unknown layouts or errors retain the backup.
"""
import json
import re
import subprocess
import sys
from urllib.parse import quote

from legacy import REVIEWED_BODIES, function_body
from mechanisms import VERSION, identify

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


def package_state(vmid, status, package=None, candidate=None):
    # The coordinator has already refreshed and simulated APT when enabled.
    # No second refresh for the common current case. For an application-only
    # condition, inspect the actual application package rather than treating
    # unrelated OS upgrades as application updates.
    if status == CURRENT:
        return CURRENT
    if status == UNKNOWN:
        return UNKNOWN
    if status != PENDING:
        return UNKNOWN
    if not package:
        # Generic OS launcher: no independently identifiable application.
        return UNKNOWN
    output = guest(vmid, "env", "LC_ALL=C", "DEBIAN_FRONTEND=noninteractive",
                   "apt-get", "-s", "install", "--only-upgrade", package, timeout=120)
    summaries = re.findall(r"^([0-9]+) upgraded, ([0-9]+) newly installed, "
                           r"([0-9]+) to remove and [0-9]+ not upgraded\.$",
                           output, re.M)
    if len(summaries) != 1:
        return UNKNOWN
    pending = any(int(n) for n in summaries[0]) or re.search(r"^(Inst|Remv|Conf) ", output, re.M)
    if pending and candidate is not None:
        # Use the same package-specific simulation, not an extra policy or
        # upstream query. Only an unambiguous upgrade of the app itself
        # establishes its candidate; dependency-only changes do not.
        versions = re.findall(r"^Inst " + re.escape(package)
                              + r"(?::[a-z0-9-]+)? \[[^\]\n]+\] \(([^ \n)]+)", output, re.M)
        if len(versions) == 1 and re.fullmatch(r"v?[0-9][A-Za-z0-9._+~:-]{0,127}", versions[0]):
            candidate["version"] = versions[0]
        elif int(summaries[0][0]) == 0:
            return UNKNOWN
    return PENDING if pending else CURRENT


def pihole_state(vmid, observation=None, candidate=None):
    # Pi-hole's own updatechecker refreshes version metadata only. Do not run
    # pihole -up --check-only: its update script can install dependencies first.
    # Require a fresh cache with all three stable branches and version pairs.
    output = guest(vmid, "sh", "-c",
                   'before=$(stat -c "%i:%y" /etc/pihole/versions 2>/dev/null || :); '
                   '/usr/local/bin/pihole updatechecker >&2 && '
                   'after=$(stat -c "%i:%y" /etc/pihole/versions) && '
                   '[ "$before" != "$after" ] && cat /etc/pihole/versions',
                   timeout=120)
    fields = {}
    for line in output.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key in fields:
            return UNKNOWN
        fields[key] = value
    if observation is not None and VERSION.fullmatch(fields.get("CORE_VERSION", "")):
        observation.update(kind="probe", version=fields["CORE_VERSION"])
    states = []
    for component in ("CORE", "WEB", "FTL"):
        if fields.get(component + "_BRANCH") != "master":
            states.append(UNKNOWN)
            continue
        local = fields.get(component + "_VERSION", "")
        remote = fields.get("GITHUB_" + component + "_VERSION", "")
        if not VERSION.fullmatch(local) or not VERSION.fullmatch(remote):
            states.append(UNKNOWN)
        else:
            states.append(CURRENT if clean(local) == clean(remote) else PENDING)
            if component == "CORE" and candidate is not None and clean(local) != clean(remote):
                candidate["version"] = remote
    return combine(states)


def combine(states):
    if PENDING in states:
        return PENDING
    return UNKNOWN if UNKNOWN in states else CURRENT


def plex_state(vmid, status, observation=None, candidate=None):
    # The reviewed Plex updater also migrates old APT sources and removes
    # plexupdate. Inspect those guards before deciding that APT suffices.
    layout = guest(vmid, "sh", "-c",
                   'if [ -f /usr/local/bin/plexupdate ] || [ -d /opt/plexupdate ]; then '
                   'echo migration; '
                   'elif [ ! -f /etc/apt/sources.list.d/plexmediaserver.sources ]; then '
                   'echo migration; else '
                   'sed -n "s/^URIs: //p" /etc/apt/sources.list.d/plexmediaserver.sources; fi')
    if layout == "migration" or "downloads.plex.tv/repo/deb" in layout:
        return UNKNOWN if candidate is not None else PENDING
    if layout.rstrip("/") != "https://repo.plex.tv/deb":
        return UNKNOWN
    installed = guest(vmid, "dpkg-query", "-W",
                      "-f=${db:Status-Abbrev}\\t${Version}\\n", "plexmediaserver")
    state, sep, version = installed.partition("\t")
    if not state.startswith("ii") or not sep or not re.fullmatch(r"v?[0-9][A-Za-z0-9._+~:-]{0,127}", version):
        return UNKNOWN
    if observation is not None:
        observation.update(kind="probe", version=version)
    return package_state(vmid, status, "plexmediaserver", candidate)


def wireguard_state(vmid, script, status, observation=None, candidate=None):
    if observation is not None:
        observation.update(kind="probe", version="-")
    if function_body(script, "update_deb_based") != REVIEWED_BODIES["wireguard_deb"]:
        return UNKNOWN
    layout = guest(vmid, "sh", "-c",
                   'test -d /etc/wireguard && command -v apt-get >/dev/null && '
                   'if ! command -v git >/dev/null; then echo dependency; '
                   'elif [ -d /etc/wgdashboard ]; then echo dashboard; else echo packages; fi')
    if layout == "dependency":
        return UNKNOWN if candidate is not None else PENDING
    if layout == "packages":
        return package_state(vmid, status, "wireguard", candidate)
    if layout != "dashboard":
        return UNKNOWN
    # WGDashboard's updater pulls the GitHub latest release tag. Inspect its
    # installed update function, not just the official Community Scripts wrapper.
    updater = guest(vmid, "cat", "/etc/wgdashboard/src/wgd.sh")
    if function_body(updater, "update_wgd") != REVIEWED_BODIES["wgdashboard"]:
        return UNKNOWN
    tag = latest("WGDashboard/WGDashboard", "")
    head = guest(vmid, "git", "-C", "/etc/wgdashboard", "rev-parse", "HEAD")
    refs = guest(vmid, "git", "ls-remote", "--exit-code",
                 "https://github.com/WGDashboard/WGDashboard.git",
                 "refs/tags/" + tag, "refs/tags/" + tag + "^{}", timeout=45)
    values = {}
    for line in refs.splitlines():
        sha, sep, name = line.partition("\t")
        if not sep or not re.fullmatch(r"[0-9a-f]{40}", sha) or name in values:
            return UNKNOWN
        values[name] = sha
    target = values.get("refs/tags/" + tag + "^{}", values.get("refs/tags/" + tag))
    if not target or not re.fullmatch(r"[0-9a-f]{40}", head):
        return UNKNOWN
    # Do not alter the checkout or local patches. A nonmatching commit needs
    # the existing protected update; exact tag commit confirms current.
    if head != target:
        return PENDING
    if observation is not None:
        observation.update(kind="probe", version=tag)
    return package_state(vmid, status, "wireguard", {} if candidate is not None else None)


def inspect_reviewed(vmid, evidence, script, package_status, observation=None, candidate=None):
    slug = evidence.legacy_adapter
    if slug is None:
        return None
    if not evidence.legacy_matches:
        return UNKNOWN
    if slug == "debian":
        guest(vmid, "test", "-d", "/var")
        return package_state(vmid, package_status)
    if slug == "audiobookshelf":
        guest(vmid, "test", "-f", "/etc/default/audiobookshelf")
        return package_state(vmid, package_status, "audiobookshelf", candidate)
    if slug == "plex":
        return plex_state(vmid, package_status, observation, candidate)
    if slug == "pihole":
        return pihole_state(vmid, observation, candidate)
    if slug == "wireguard":
        return wireguard_state(vmid, script, package_status, observation, candidate)
    return UNKNOWN


def inspect(vmid, slug, package_status=None, observation=None, *, script, candidate=None):
    evidence = identify(slug, script)
    reviewed = inspect_reviewed(vmid, evidence, script, package_status, observation, candidate)
    if reviewed is not None:
        return reviewed
    checks, unknown = evidence.release_guards, evidence.unsupported
    if not checks:
        return UNKNOWN
    primary = evidence.primary_marker
    if observation is not None and primary is None:
        # Never substitute a guessed canonical marker for ambiguous checks.
        observation.update(kind="marker", version="-")
    pending = False
    for app, repo, pin, prefix in checks:
        try:
            if observation is not None and app == primary:
                observation.update(kind="marker", version="-")
            installed = marker(vmid, app)
            if observation is not None and app == primary and installed != "pending":
                observation.update(kind="marker", version=installed)
            if installed == "pending":
                if candidate is None:
                    pending = True
                else:
                    unknown = True
            else:
                remote = latest(repo, pin, prefix)
                if clean(installed) != clean(remote):
                    pending = True
                    if candidate is not None and app == primary:
                        candidate["version"] = remote
            # The protected update gate needs only the first affirmative
            # result; a report continues to observe the primary app even
            # when a dependency was the first pending release.
            if pending and candidate is None:
                return PENDING
        except (ValueError, OSError, subprocess.SubprocessError):
            unknown = True
    return PENDING if pending else UNKNOWN if unknown else CURRENT


def installed_version(vmid, slug, script):
    """Observe the same installed-version source without checking releases."""
    evidence = identify(slug, script)
    if evidence.legacy_adapter == "wireguard":
        # Reuse the reviewed Git-commit verification when the release tag
        # is not present locally. A remote tag by itself proves nothing.
        observed = {}
        inspect_reviewed(vmid, evidence, script, CURRENT, observed)
        version = observed.get("version", "")
    else:
        name = evidence.installed_marker
        version = marker(vmid, name) if name else ""
    if not VERSION.fullmatch(version):
        raise ValueError("unverified installed version")
    return version


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--requires-apt":
        slug = sys.argv[2]
        if not re.fullmatch(r"[a-z0-9_-]+", slug):
            return UNKNOWN
        script = sys.stdin.read(1048578)
        # Legacy package probes must retain APT index evidence even when
        # fetching the definition failed. Empty input carries no release proof.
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
                         script=script, candidate=candidate)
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
