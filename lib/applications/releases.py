#!/usr/bin/env python3
"""Conservative Community Scripts GitHub release availability inspection.

Recognize literal release guards and reviewed package/native update methods.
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


# Reviewed executable bodies from official Community Scripts and WGDashboard.
# Exact structural recognition is deliberate: a new migration or update command
# must not be silently skipped. Comments and surrounding whitespace do not
# affect matching. These strings are compared as data, never executed.
REVIEWED_BODIES = {
    "wireguard": r'''header_info
check_container_storage
check_container_resources
run_os_update''',
    "pihole": r'''header_info
check_container_storage
check_container_resources
if [[ ! -d /etc/pihole ]]; then
msg_error "No ${APP} Installation Found!"
exit
fi
msg_info "Updating PiHole"
set +e
apt_update_safe
$STD apt upgrade -y
/usr/local/bin/pihole -up
msg_ok "Updated PiHole"
msg_ok "Updated successfully!"
exit''',
    "plex": r'''header_info
check_container_storage
check_container_resources
if ! dpkg -l plexmediaserver &>/dev/null; then
msg_error "No ${APP} Installation Found!"
exit
fi
if [[ -f /etc/apt/sources.list.d/plexmediaserver.sources ]]; then
local current_uri
current_uri=$(grep -oP '(?<=URIs: ).*' /etc/apt/sources.list.d/plexmediaserver.sources 2>/dev/null || true)
if [[ "$current_uri" == *"downloads.plex.tv/repo/deb"* ]]; then
msg_info "Migrating to new Plex repository"
rm -f /etc/apt/sources.list.d/plexmediaserver.sources
rm -f /usr/share/keyrings/PlexSign.asc
setup_deb822_repo \
"plexmediaserver" \
"https://downloads.plex.tv/plex-keys/PlexSign.v2.key" \
"https://repo.plex.tv/deb/" \
"public" \
"main"
msg_ok "Migrated to new Plex repository"
fi
elif compgen -G "/etc/apt/sources.list.d/plex*.list" >/dev/null; then
msg_info "Migrating to new Plex repository (deb822)"
rm -f /etc/apt/sources.list.d/plex*.list
rm -f /usr/share/keyrings/PlexSign.asc
rm -f /usr/share/keyrings/plexmediaserver.v2.gpg
setup_deb822_repo \
"plexmediaserver" \
"https://downloads.plex.tv/plex-keys/PlexSign.v2.key" \
"https://repo.plex.tv/deb/" \
"public" \
"main"
msg_ok "Migrated to new Plex repository (deb822)"
elif [[ ! -f /etc/apt/sources.list.d/plexmediaserver.sources ]]; then
msg_info "Setting up Plex repository"
setup_deb822_repo \
"plexmediaserver" \
"https://downloads.plex.tv/plex-keys/PlexSign.v2.key" \
"https://repo.plex.tv/deb/" \
"public" \
"main"
msg_ok "Set up Plex repository"
fi
if [[ -f /usr/local/bin/plexupdate ]] || [[ -d /opt/plexupdate ]]; then
msg_info "Removing legacy plexupdate"
rm -rf /opt/plexupdate /usr/local/bin/plexupdate
crontab -l 2>/dev/null | grep -v plexupdate | crontab - 2>/dev/null || true
msg_ok "Removed legacy plexupdate"
fi
msg_info "Updating Plex Media Server"
apt_update_safe
$STD apt install -y plexmediaserver
msg_ok "Updated Plex Media Server"
msg_info "Restarting Plex Media Server"
systemctl restart plexmediaserver
msg_ok "Restarted Plex Media Server"
msg_ok "Updated successfully!"
exit''',
    "audiobookshelf": r'''header_info
check_container_storage
check_container_resources
if [[ ! -f /etc/default/audiobookshelf ]]; then
msg_error "No ${APP} Installation Found!"
exit
fi
msg_info "Updating AudiobookShelf"
apt_update_safe
$STD apt upgrade -y
msg_ok "Updated AudiobookShelf"
msg_ok "Updated successfully!"
exit''',
    "debian": r'''header_info
check_container_storage
check_container_resources
if [[ ! -d /var ]]; then
msg_error "No ${APP} Installation Found!"
exit
fi
msg_info "Updating $APP LXC"
apt_update_safe
$STD apt -y upgrade
msg_ok "Updated $APP LXC"
msg_ok "Updated successfully!"
exit''',
    "wireguard_deb": r'''if [[ ! -d /etc/wireguard ]]; then
msg_error "No ${APP} Installation Found!"
exit
fi
ensure_dependencies git
msg_info "Updating LXC"
apt_update_safe
$STD apt upgrade -y
if [[ -d /etc/wgdashboard ]]; then
sleep 2
cd /etc/wgdashboard/src
$STD ./wgd.sh update -y
$STD ./wgd.sh start
fi
msg_ok "Updated LXC"
msg_ok "Updated successfully!"''',
    "wgdashboard": r'''_determineOS
if ! python3 --version > /dev/null 2>&1
then
printf "[WGDashboard] Python is not installed, trying to install now\n"
_installPython
else
printf "[WGDashboard] %s Python is installed\n" "$heavy_checkmark"
fi
_checkPythonVersion
_installPythonVenv
_installPythonPip
new_ver=$($venv_python -c "import json; import urllib.request; data = urllib.request.urlopen('https://api.github.com/repos/WGDashboard/WGDashboard/releases/latest').read(); output = json.loads(data);print(output['tag_name'])")
if [ "$commandConfirmed" = "true" ]; then
printf "[WGDashboard] Confirmation granted.\n"
up="Y"
else
printf "[WGDashboard] Are you sure you want to update to the %s? (Y/N): " "$new_ver"
read up
fi
if [ "$up" = "Y" ] || [ "$up" = "y" ]; then
printf "[WGDashboard] Shutting down WGDashboard\n"
if check_wgd_status; then
stop_wgd
fi
mv wgd.sh wgd.sh.old
printf "[WGDashboard] Downloading %s from GitHub..." "$new_ver"
{ date; git stash; git pull https://github.com/WGDashboard/WGDashboard.git $new_ver --force; } >> ./log/update.txt
chmod +x ./wgd.sh
sudo ./wgd.sh install
printf "[WGDashboard] Update completed!\n"
rm wgd.sh.old
else
printf "[WGDashboard] Update Canceled.\n"
fi''',
}


def function_body(script, name):
    matches = re.findall(r"^(?:function )?" + re.escape(name) +
                         r"\(\) \{\n(.*?)^\}", script, re.M | re.S)
    if len(matches) != 1:
        return None
    return "\n".join(line.strip() for line in matches[0].splitlines()
                     if line.strip() and not line.lstrip().startswith("#"))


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
            prefix = args[4] if len(args) == 5 else ""
            if prefix and not re.fullmatch(r"[A-Za-z0-9._+-]{1,32}", prefix):
                raise ValueError("dynamic tag prefix")
            pin = literal_pin(args[2], lines[:index], lines) if len(args) >= 3 and args[2] else ""
            checks.append((args[0].lower().replace(" ", ""), args[1], pin, prefix))
        except ValueError:
            unknown = True
    return list(dict.fromkeys(checks)), unknown


def primary_marker(slug, checks, unknown):
    """Select a uniquely identified application marker, not a dependency."""
    exact = [check for check in checks if check[0] == slug]
    if len(exact) == 1:
        return exact[0][0]
    if not exact and len(checks) == 1 and not unknown:
        return checks[0][0]
    return None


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


def inspect_reviewed(vmid, slug, script, package_status, observation=None, candidate=None):
    expected = REVIEWED_BODIES.get(slug)
    if not expected or slug in ("wireguard_deb", "wgdashboard"):
        return None
    if function_body(script, "update_script") != expected:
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
    reviewed = inspect_reviewed(vmid, slug, script, package_status, observation, candidate)
    if reviewed is not None:
        return reviewed
    checks, unknown = release_checks(script)
    if not checks:
        return UNKNOWN
    primary = primary_marker(slug, checks, unknown)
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
    if slug == "wireguard":
        # Reuse the reviewed Git-commit verification when the release tag
        # is not present locally. A remote tag by itself proves nothing.
        observed = {}
        inspect_reviewed(vmid, slug, script, CURRENT, observed)
        version = observed.get("version", "")
    else:
        checks, unknown = release_checks(script)
        if checks:
            name = primary_marker(slug, checks, unknown)
        elif not any("check_for_gh_release" in line for line in script.splitlines()
                     if not line.lstrip().startswith("#")):
            # Preserve the canonical marker convention for older definitions
            # that do not contain a literal release guard.
            name = slug
        else:
            name = None
        version = marker(vmid, name) if name else ""
    if not VERSION.fullmatch(version):
        raise ValueError("unverified installed version")
    return version


def main():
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
