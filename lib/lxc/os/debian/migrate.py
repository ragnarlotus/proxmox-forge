#!/usr/bin/env python3
"""Protected Debian major upgrade: revalidate, review APT plans, apply and verify."""

import base64
import hashlib
import math
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from debian.compatibility import (REVIEWED_PATHS, SOURCE_PATH, fields, assess,
                                  guest_evidence, installed_identity)
from releases import VMID
from debian.releases import major_version
from debian.sources import migrate_sources, inspect_sources

APT = ("env", "LC_ALL=C", "DEBIAN_FRONTEND=noninteractive",
       "APT_LISTCHANGES_FRONTEND=none", "NEEDRESTART_MODE=a", "UCF_FORCE_CONFFOLD=1",
       "apt-get", "-o", "Dpkg::Options::=--force-confdef",
       "-o", "Dpkg::Options::=--force-confold",
       "-o", "APT::Get::allow-remove-essential=false",
       "-o", "APT::Get::allow-change-held-packages=false",
       "-o", "APT::Get::allow-downgrades=false", "-o", "APT::Get::AllowUnauthenticated=false")
PKG = r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?"
VER = r"[0-9][A-Za-z0-9.+:~\-]*"

# Preserve permissions and ownership; never interpret source text as shell.
WRITE_SOURCE = r"""
set -euo pipefail
file="$1"; expected="$2"; shift 2
[[ -f "$file" && ! -L "$file" && ! -L /etc/apt && ! -L /etc/apt/sources.list.d ]]
[[ "$(stat -c %h -- "$file")" == 1 ]]
actual="$(sha256sum -- "$file")"
[[ "${actual%% *}" == "$expected" ]]
tmp="$(mktemp "$(dirname -- "$file")/.forge-release.XXXXXXXX")"
trap 'rm -f -- "$tmp"' EXIT
cp --preserve=all -- "$file" "$tmp"
printf '%s' "$@" | base64 -d > "$tmp"
mv -T -- "$tmp" "$file"
"""


class MigrationError(Exception):
    pass


def guest(vmid, *args, capture=False, timeout=None):
    """Run fixed commands without inheriting the global lock or caller stdin."""
    proc = subprocess.run(["pct", "exec", vmid, "--", *args],
                          stdin=subprocess.DEVNULL, capture_output=capture,
                          text=True, encoding="utf-8", errors="replace",
                          timeout=timeout)
    if capture and proc.stderr:
        print(proc.stderr, file=sys.stderr, end="", flush=True)
    if proc.returncode:
        if capture and proc.stdout:
            print(proc.stdout, end="", flush=True)
        raise subprocess.CalledProcessError(proc.returncode, "pct exec")
    return proc.stdout if capture else ""


def apt(vmid, *args, capture=False):
    return guest(vmid, *APT, *args, capture=capture)


def apt_plan(text):
    """Accept APT's C-locale simulation records and consistent operation counts."""
    installed, removed = {}, set()
    for line in text.splitlines():
        if line.startswith("Inst "):
            match = re.match(r"^Inst (" + PKG + r")(?: \[[^\]]+\])? \((" + VER + r")(?:\s|\))", line)
            if not match or match[1] in installed:
                raise MigrationError("unrecognized APT installation plan")
            installed[match[1]] = match[2]
        elif line.startswith(("Remv ", "Purg ")):
            match = re.match(r"^Remv (" + PKG + r")(?:\s|$)", line)
            if not match or match[1] in removed:
                raise MigrationError("unrecognized APT removal plan")
            removed.add(match[1])
    totals = re.findall(r"^(\d+) upgraded, (\d+) newly installed, (\d+) to remove and (\d+) not upgraded\.$",
                        text, re.M)
    if len(totals) != 1:
        raise MigrationError("APT operation counts unavailable")
    upgraded, new, removals, kept = map(int, totals[0])
    if len(installed) != upgraded + new or len(removed) != removals:
        raise MigrationError("inconsistent APT simulation")
    return installed, removed, kept


def relationship_names(value):
    names = set()
    for relation in value.split(","):
        match = re.fullmatch(r"\s*(" + PKG + r")(?:\s+\([^()]+\))?\s*", relation)
        if match:
            names.add(match[1].split(":")[0])
    return names


def check_removals(vmid, installed, removed):
    """Require planned replacements explicitly Providing and Replacing removals."""
    pending = {name.split(":")[0] for name in removed}
    if not pending:
        return
    if len(pending) != len(removed):
        raise MigrationError("ambiguous multiarch removal")
    # Query exact simulated versions in bounded batches. Ambiguous duplicate
    # metadata must agree on the replacement relationship.
    entries = list(installed.items())
    for i in range(0, len(entries), 100):
        batch = entries[i:i+100]
        output = guest(vmid, "env", "LC_ALL=C", "apt-cache", "show",
                       *(f"{name}={version}" for name, version in batch),
                       capture=True, timeout=60)
        records = {}
        for paragraph in re.split(r"\n\s*\n", output.strip()):
            values = {}
            last = None
            for line in paragraph.splitlines():
                if line.startswith((" ", "\t")):
                    if last is not None:
                        values[last] += " " + line.strip()
                    continue
                key, sep, value = line.partition(":")
                if sep:
                    values[key] = value.strip()
                    last = key
            key = (values.get("Package"), values.get("Version"))
            records.setdefault(key, []).append(
                relationship_names(values.get("Provides", "")) &
                relationship_names(values.get("Replaces", "")))
        for package, version in batch:
            matches = records.get((package.split(":")[0], version), [])
            if matches:
                covered = set.intersection(*matches) & pending
                for name in sorted(covered):
                    print(f"migration_package_replacement={name} replacement={package}", flush=True)
                pending -= covered
        if not pending:
            return
    raise MigrationError("unreviewed APT removals: " + ",".join(sorted(pending)))


def disk_growth(text):
    """Round positive disk growth up; never credit estimated frees."""
    match = re.search(r"^After this operation, ([0-9]+(?:\.[0-9]+)?)\s*([kMGT]?B) "
                      r"(of additional disk space will be used|disk space will be freed)\.$",
                      text, re.M)
    if not match:
        raise MigrationError("APT disk-space estimate unavailable")
    amount, unit, action = match.groups()
    scale = {"B": 1, "kB": 1000, "MB": 1000000, "GB": 1000000000, "TB": 1000000000000}
    return 0 if action == "disk space will be freed" else math.ceil(float(amount) * scale[unit] / 1024)


def check_disk(vmid, required_kib):
    result = guest(vmid, "bash", "-ec", r"""
devices="$(stat -c %d / /usr /var /var/lib/dpkg /var/lib/apt/lists /var/cache/apt/archives /etc/apt)"
[[ "$(printf '%s\n' "$devices" | sort -u | wc -l)" == 1 ]]
df -Pk / | awk 'NR==2 {print $4}'
""", capture=True, timeout=15).strip()
    if not re.fullmatch(r"[0-9]{1,18}", result) or int(result) < required_kib:
        raise MigrationError("insufficient or unverified migration disk space")


def upgrade(vmid, operation, reserve, allow_replacements=False, require_complete=False):
    """Review, predownload, check free space, re-simulate and execute once."""
    options = () if allow_replacements else ("--no-remove",)
    simulation = apt(vmid, "-s", *options, operation, capture=True)
    print(simulation, end="", flush=True)
    planned = apt_plan(simulation)
    installed, removed, kept = planned
    if require_complete and kept:
        raise MigrationError("APT would keep packages back")
    if removed:
        if not allow_replacements:
            raise MigrationError("APT proposed removals during a no-removal phase")
        check_removals(vmid, installed, removed)
    if not installed and not removed:
        check_disk(vmid, reserve)
        return
    download = apt(vmid, "-y", "--download-only", *options, operation, capture=True)
    print(download, end="", flush=True)
    check_disk(vmid, reserve + disk_growth(download))
    if apt_plan(apt(vmid, "-s", *options, operation, capture=True)) != planned:
        raise MigrationError("APT plan changed after download")
    apt(vmid, "-y", "--no-download", *options, operation)


def review(vmid, candidate, info, disk, ram):
    observed = guest_evidence(vmid)
    status, reasons, _ = assess(candidate, info, disk, ram, observed)
    if status != "review_required":
        raise MigrationError("migration prerequisites changed: " + ",".join(sorted(reasons)))
    if guest(vmid, "dpkg", "--audit", capture=True, timeout=30).strip():
        raise MigrationError("dpkg audit is not clean")
    return observed


def write_sources(vmid, before, after):
    for path, text in before.items():
        if text == after[path]:
            continue
        if not SOURCE_PATH.fullmatch(path):
            raise MigrationError("invalid source path")
        old_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        encoded = base64.b64encode(after[path].encode("utf-8")).decode("ascii")
        chunks = [encoded[i:i+24000] for i in range(0, len(encoded), 24000)]
        guest(vmid, "bash", "-c", WRITE_SOURCE, "_", path, old_hash, *chunks, timeout=30)


def verify_sources(vmid, expected, codename, architecture):
    evidence, sources = guest_evidence(vmid)
    if (evidence["layout"] != "standard" or evidence["pins"] != "absent"
            or evidence["architecture"] != architecture or evidence["foreign_architectures"]
            or evidence["holds"] or sources != expected
            or inspect_sources(sources, codename, architecture)):
        raise MigrationError("APT source or package policy changed during migration")
    return evidence


def migrate(vmid, from_version, target_version, codename, info, disk, ram):
    path = REVIEWED_PATHS.get((major_version(from_version), major_version(target_version)))
    if not path or codename != path[1] or target_version != str(major_version(target_version)):
        raise MigrationError("migration path is not reviewed")
    candidate = dict(vmid=vmid, os_id="debian", os_version=from_version,
                     os_release_status="available", target_version=target_version,
                     target_codename=codename, stable_version=target_version,
                     stable_codename=codename)
    evidence, original = review(vmid, candidate, info, disk, ram)
    arch = evidence["architecture"]
    reserve = max(disk, 512) * 1024
    check_disk(vmid, reserve)
    print("migration_phase=prepare_installed_release", flush=True)
    apt(vmid, "-o", "APT::Update::Error-Mode=any", "update")
    upgrade(vmid, "dist-upgrade", reserve, require_complete=True)
    evidence = verify_sources(vmid, original, path[0], arch)
    identity = installed_identity(evidence["os_release"])
    if identity["ID"] != "debian" or major_version(identity["VERSION_ID"]) != major_version(from_version) or identity["VERSION_CODENAME"] != path[0]:
        raise MigrationError("installed release changed during preparation")
    target_sources = migrate_sources(original, path[0], path[1], arch)
    print("migration_phase=switch_sources", flush=True)
    write_sources(vmid, original, target_sources)
    verify_sources(vmid, target_sources, path[1], arch)
    apt(vmid, "-o", "APT::Update::Error-Mode=any", "update")
    print("migration_phase=minimal_upgrade", flush=True)
    upgrade(vmid, "upgrade", reserve)
    verify_sources(vmid, target_sources, path[1], arch)
    print("migration_phase=full_upgrade", flush=True)
    upgrade(vmid, "dist-upgrade", reserve, allow_replacements=True, require_complete=True)
    apt(vmid, "check")
    if guest(vmid, "dpkg", "--audit", capture=True, timeout=30).strip():
        raise MigrationError("dpkg audit failed after migration")
    evidence = verify_sources(vmid, target_sources, path[1], arch)
    identity = installed_identity(evidence["os_release"])
    if identity != {"ID": "debian", "VERSION_ID": target_version, "VERSION_CODENAME": codename}:
        raise MigrationError("installed OS did not reach the authorized release")
    if apt_plan(apt(vmid, "-s", "dist-upgrade", capture=True)) != ({}, set(), 0):
        raise MigrationError("migration left pending package changes")
    print(f"os_release_upgrade=success vmid={vmid} os_from={from_version} os_target={target_version} os_codename={codename}", flush=True)


def main(args):
    # Revalidate the inherited runtime and immutable plan even if Python is
    # called directly from a guarded run. No guest operation inherits the lock.
    try:
        if len(args) != 8:
            raise MigrationError("invalid migration arguments")
        vmid, backup, from_version, target, codename, info, disk, ram = args
        if not VMID.fullmatch(vmid) or not all(re.fullmatch(r"[1-9][0-9]{0,6}", n) for n in (disk, ram)):
            raise MigrationError("invalid migration arguments")
        fd = int(os.environ.get("FORGE_LOCK_FD", ""))
        guard = os.environ.get("FORGE_RUNTIME_GUARD", "")
        if fd < 3 or not guard or os.environ.get("FORGE_RESOURCE_PLAN_READY") != "true" or os.environ.get("FORGE_SCHEDULED_MODE") == "scheduled":
            raise MigrationError("migration authorization missing")
        subprocess.run(["bash", guard], pass_fds=(fd,), check=True)
        decisions = str(Path(__file__).resolve().parents[2] / "resources/decisions.sh")
        config = str(Path(__file__).resolve().parents[3] / "config/get.sh")
        coverage = str(Path(__file__).resolve().parents[3] / "backup/lxc/migration-coverage.sh")
        subprocess.run(["bash", "-c", r'''
source "$1" && forge_resource_load_plan &&
[[ "${FORGE_PLAN_DECISION[$2]:-}" != skip &&
   "${FORGE_PLAN_OS_DECISION[$2]:-}" == approved &&
   "${FORGE_PLAN_OS_FROM[$2]:-}" == "$3" &&
   "${FORGE_PLAN_OS_TARGET[$2]:-}" == "$4" &&
   "${FORGE_PLAN_OS_CODENAME[$2]:-}" == "$5" ]] &&
source "$6" && config_get &&
[[ "${CONFIG[CREATE_BACKUP_BEFORE_LXC_UPDATE]}" == true &&
   "${CONFIG[ROLLBACK_ON_FAILURE]}" == true &&
   "${CONFIG[HEALTH_CHECK]}" == true &&
   "${CONFIG[MIN_ROOT_DISK_FREE_MB]}" == "$7" &&
   "${CONFIG[MIN_RAM_AVAILABLE_MB]}" == "$8" ]]
''', "_", decisions, vmid, from_version, target, codename, config, disk, ram], pass_fds=(fd,), check=True)
        subprocess.run(["bash", coverage, vmid, backup], pass_fds=(fd,), check=True)
        migrate(vmid, from_version, target, codename, fields(info), int(disk), int(ram))
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: migration command failed (exit {exc.returncode})", file=sys.stderr)
        return exc.returncode if 0 < exc.returncode < 256 else 1
    except (OSError, ValueError, subprocess.SubprocessError, MigrationError) as exc:
        print(f"ERROR: release migration refused or failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
