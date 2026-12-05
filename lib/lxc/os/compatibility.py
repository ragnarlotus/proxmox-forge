#!/usr/bin/env python3
"""Review existing Debian LXC evidence before an OS migration is considered.

This guarded helper is read-only. Passing the package prerequisites does not
prove compatibility of installed applications or authorize migration.
"""

import base64
import re
import subprocess
import sys
from pathlib import Path

from releases import VMID, major_version

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apt"))
from release_sources import inspect_sources  # noqa: E402

# Reviewed migration policy, distinct from dynamic stable-release discovery.
# Future stable releases need their own release-note review before execution.
REVIEWED_PATHS = {(12, 13): ("bookworm", "trixie")}
ARCHITECTURES = {"amd64", "arm64", "armhf", "ppc64el", "s390x"}
PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?")
SOURCE_PATH = re.compile(r"/etc/apt/(?:sources\.list|sources\.list\.d/[A-Za-z0-9_.-]+\.(?:list|sources))")
MAX_OUTPUT = 2 * 1024 * 1024

# Execute only fixed read-only commands inside the guest. The output is framed
# with base64 to preserve file boundaries, never evaluated as shell on the host.
# The parent validates every field and reports codes, not raw repository URLs.
PROBE = r"""
set -euo pipefail
export LC_ALL=C
emit() { printf '%s\t' "$1"; printf '%s' "$2" | base64 -w0; printf '\n'; }
emit_file() { printf '%s\t' "$1"; base64 -w0 -- "$2"; printf '\n'; }

layout=standard
paths="$(apt-config shell ETC Dir::Etc/d SOURCES Dir::Etc::sourcelist/f \
  PARTS Dir::Etc::sourceparts/d PREF Dir::Etc::preferences/f \
  PREFPARTS Dir::Etc::preferencesparts/d)"
expected="$(printf "%s\n" "ETC='/etc/apt/'" "SOURCES='/etc/apt/sources.list'" \
  "PARTS='/etc/apt/sources.list.d/'" "PREF='/etc/apt/preferences'" \
  "PREFPARTS='/etc/apt/preferences.d/'")"
[[ "$paths" == "$expected" && -z "${APT_CONFIG:-}" ]] || layout=unreviewed
effective="$(apt-config dump)"
if grep -Eiq '^(RootDir|APT::Default-Release|Binary::apt-get::(Dir|RootDir|APT|Acquire))([ :]|$)' <<< "$effective"; then
  layout=unreviewed
fi
if grep -Eiq '^(Acquire::Allow(InsecureRepositories|WeakRepositories|DowngradeToInsecureRepositories)|APT::Get::(AllowUnauthenticated|AllowChangeHeldPackages|AllowRemoveEssential|force-yes)) "(1|true|yes)";' <<< "$effective"; then
  layout=unreviewed
fi
for dir in /etc/apt /etc/apt/sources.list.d /etc/apt/preferences.d; do
  [[ ! -L "$dir" ]] || layout=unreviewed
done
pins=absent
for file in /etc/apt/preferences /etc/apt/preferences.d/*; do
  if [[ -e "$file" || -L "$file" ]]; then
    pins=present
  fi
done
emit layout "$layout"
emit pins "$pins"
architecture="$(dpkg --print-architecture)"
foreign_architectures="$(dpkg --print-foreign-architectures)"
holds="$(apt-mark showhold)"
emit architecture "$architecture"
emit foreign_architectures "$foreign_architectures"
emit holds "$holds"
[[ -f /etc/os-release && -r /etc/os-release ]] || exit 1
[[ "$(stat -Lc %s /etc/os-release)" -le 16384 ]] || exit 1
emit_file os_release /etc/os-release
# Never read nonstandard paths, symlinked sources or nonregular files.
[[ "$layout" == standard ]] || exit 0
count=0
total=0
for file in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do
  [[ -e "$file" || -L "$file" ]] || continue
  [[ -f "$file" && ! -L "$file" && -r "$file" ]] || exit 1
  size="$(stat -c %s -- "$file")"
  count=$((count + 1))
  total=$((total + size))
  [[ "$count" -le 128 && "$size" -le 131072 && "$total" -le 1048576 ]] || exit 1
  emit_file "$file" "$file"
done
"""


def fields(record):
    result = {}
    for token in record.split():
        key, sep, value = token.partition("=")
        if not sep or not re.fullmatch(r"[a-z_][a-z_0-9]*", key) or key in result:
            raise ValueError("invalid observation record")
        result[key] = value
    return result


def guest_evidence(vmid):
    proc = subprocess.run(
        ["pct", "exec", vmid, "--", "bash", "-c", PROBE],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=True,
        encoding="utf-8", errors="strict",
    )
    if len(proc.stdout) > MAX_OUTPUT:
        raise ValueError("oversized inspection")
    evidence = {}
    sources = {}
    for line in proc.stdout.splitlines():
        key, sep, data = line.partition("\t")
        if not sep or key in evidence or key in sources:
            raise ValueError("invalid inspection record")
        value = base64.b64decode(data, validate=True).decode("utf-8")
        if SOURCE_PATH.fullmatch(key):
            sources[key] = value
        elif key in {"layout", "pins", "architecture", "foreign_architectures",
                     "holds", "os_release"}:
            evidence[key] = value
        else:
            raise ValueError("unknown inspection field")
    if set(evidence) != {"layout", "pins", "architecture", "foreign_architectures",
                         "holds", "os_release"}:
        raise ValueError("incomplete inspection")
    if evidence["layout"] not in {"standard", "unreviewed"} or evidence["pins"] not in {
            "absent", "present"}:
        raise ValueError("invalid inspection state")
    return evidence, sources


def installed_identity(text):
    """Use only the three scalar identity fields, without shell evaluation."""
    result = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if key not in {"ID", "VERSION_ID", "VERSION_CODENAME"}:
            continue
        if not sep or key in result:
            raise ValueError("ambiguous installed identity")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value):
            raise ValueError("invalid installed identity")
        result[key] = value
    if set(result) != {"ID", "VERSION_ID", "VERSION_CODENAME"}:
        raise ValueError("incomplete installed identity")
    return result


def assess(candidate, info, min_disk_mib, min_ram_mib, observed=None):
    vmid = candidate["vmid"]
    installed = major_version(candidate.get("os_version", ""))
    target = major_version(candidate.get("target_version", ""))
    path = REVIEWED_PATHS.get((installed, target))
    reasons = set()
    holds = []
    if (not path or candidate.get("os_id") != "debian"
            or candidate.get("os_release_status") != "available"
            or candidate.get("target_version") != str(target)
            or candidate.get("target_codename") != path[1]
            or candidate.get("stable_version") != str(target)
            or candidate.get("stable_codename") != path[1]):
        return "blocked", {"migration_path_unreviewed"}, holds

    if (info.get("vmid") != vmid or info.get("type") != "lxc"
            or info.get("template") != "false" or info.get("state") != "running"
            or info.get("os_id") != "debian"
            or info.get("os_version") != candidate.get("os_version")):
        return "unknown", {"installed_evidence_mismatch"}, holds

    if info.get("package_manager") != "apt":
        reasons.add("package_manager_unverified")
    if info.get("dpkg_audit") != "clean":
        reasons.add("dpkg_not_clean")
    if info.get("package_process") != "none":
        reasons.add("package_manager_busy_or_unknown")
    for key, minimum, code in (
        ("root_free_kb", min_disk_mib, "root_space"),
        ("mem_available_kb", min_ram_mib, "memory"),
    ):
        value = info.get(key, "")
        if not re.fullmatch(r"[0-9]{1,18}", value):
            reasons.add(code + "_unknown")
        elif int(value) < minimum * 1024:
            reasons.add(code + "_insufficient")

    try:
        evidence, sources = observed if observed is not None else guest_evidence(vmid)
        identity = installed_identity(evidence["os_release"])
        if (identity["ID"] != "debian"
                or identity["VERSION_ID"] != info["os_version"]
                or identity["VERSION_CODENAME"] != path[0]):
            return "unknown", reasons | {"installed_evidence_mismatch"}, holds
        holds = sorted(set(evidence["holds"].splitlines()))
        if any(not PACKAGE.fullmatch(package) for package in holds):
            raise ValueError("invalid package hold")
    except (OSError, subprocess.SubprocessError, ValueError):
        return "unknown", reasons | {"inspection_unavailable"}, []

    if holds:
        reasons.add("held_packages")
    if evidence["layout"] != "standard":
        reasons.add("apt_layout_unreviewed")
    else:
        reasons.update(inspect_sources(sources, path[0], evidence["architecture"]))
    if evidence["pins"] != "absent":
        reasons.add("apt_preferences_present")
    if evidence["architecture"] not in ARCHITECTURES:
        reasons.add("architecture_unreviewed")
    if evidence["foreign_architectures"]:
        reasons.add("multiarch_unreviewed")

    # A clean APT source layout does not establish support for arbitrary
    # installed software, including applications without a Forge launcher.
    return ("blocked" if reasons else "review_required"), reasons, holds


def main(args):
    if len(args) != 4:
        return 2
    try:
        candidate, info = fields(args[0]), fields(args[1])
        vmid = candidate.get("vmid", "")
        if not VMID.fullmatch(vmid):
            raise ValueError("invalid VMID")
        if any(not re.fullmatch(r"[1-9][0-9]{0,6}", v) or int(v) > 1048576
               for v in args[2:]):
            raise ValueError("invalid capacity threshold")
        state, reasons, holds = assess(candidate, info, int(args[2]), int(args[3]))
    except ValueError:
        print("ERROR: invalid distribution compatibility input", file=sys.stderr)
        return 2
    print(
        f"os_compatibility={state} vmid={vmid} "
        f"reasons={','.join(sorted(reasons)) or '-'} "
        f"held_packages={','.join(holds) or '-'} application_compatibility=unknown"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
