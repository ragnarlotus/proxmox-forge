"""Canonical release catalog observations; no package or release upgrades."""

import re
import subprocess
from dataclasses import dataclass

META_RELEASE = "https://changelogs.ubuntu.com/meta-release"
META_RELEASE_LTS = "https://changelogs.ubuntu.com/meta-release-lts"
VERSION = re.compile(r"([1-9][0-9]{0,2})\.(0[1-9]|1[0-2])(?:\.[0-9]{1,6})*")
CODENAME = re.compile(r"[a-z][a-z0-9-]{0,63}")
FAILURES = {"metadata_unavailable", "metadata_invalid"}


def series(version):
    match = VERSION.fullmatch(version)
    return (int(match[1]), int(match[2])) if match else None


def valid_version(version):
    return series(version) is not None


def adjacent_release(installed, target, lts=None):
    """Reject missing release steps, even if a catalog omits an intermediate."""
    before, after = series(installed), series(target)
    if before is None or after is None:
        return False
    months = (after[0] - before[0]) * 12 + after[1] - before[1]
    if lts is None:
        return months == 6 or (months == 24 and before[1] == after[1] == 4)
    return (months == 24 and before[1] == after[1] == 4) if lts else months == 6


@dataclass(frozen=True)
class Release:
    version: str
    codename: str
    supported: bool
    lts: bool


@dataclass(frozen=True)
class Catalog:
    releases: tuple
    reason: str


@dataclass(frozen=True)
class Reference:
    full: Catalog
    lts: Catalog


def validate_catalog(releases, lts_only=False):
    versions = [series(release.version) for release in releases]
    if (not releases or any(version is None for version in versions)
            or versions != sorted(set(versions))
            or len({release.codename for release in releases}) != len(releases)
            or not any(release.supported for release in releases)
            or (lts_only and not all(release.lts for release in releases))):
        raise ValueError("invalid Ubuntu release catalog")
    return tuple(releases)


def parse_metadata(text, lts_only=False):
    """Read official stanza data, including unsupported entries for ordering."""
    releases = []
    fields = {}
    last = None

    def append():
        if not fields:
            return
        if not {"Dist", "Version", "Supported"} <= fields.keys():
            raise ValueError("incomplete Ubuntu release")
        version, sep, suffix = fields["Version"].partition(" ")
        number = series(version)
        codename = fields["Dist"]
        if (number is None or (sep and suffix != "LTS")
                or not CODENAME.fullmatch(codename)
                or fields["Supported"] not in {"0", "1"}):
            raise ValueError("invalid Ubuntu release")
        releases.append(Release(f"{number[0]}.{number[1]:02d}", codename,
                                fields["Supported"] == "1", suffix == "LTS"))

    for line in text.splitlines() + [""]:
        if not line.strip():
            append()
            fields, last = {}, None
        elif line.startswith((" ", "\t")):
            # Descriptive fields can continue; version, name and support must not.
            if last is None or last in {"Dist", "Version", "Supported"}:
                raise ValueError("invalid Ubuntu release continuation")
        else:
            key, sep, value = line.partition(":")
            if not sep or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", key) or key in fields:
                raise ValueError("invalid Ubuntu release field")
            fields[key], last = value.strip(), key
    return validate_catalog(releases, lts_only)


def fetch_catalog(url, lts_only=False):
    try:
        result = subprocess.run(
            ["curl", "-q", "--fail", "--silent", "--show-error", "--location",
             "--connect-timeout", "3", "--max-time", "10",
             "--max-filesize", "1048576", "--proto", "=https",
             "--proto-redir", "=https", url],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="strict", timeout=12, check=True,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return Catalog((), "metadata_unavailable")
    try:
        return Catalog(parse_metadata(result.stdout, lts_only), "metadata_available")
    except ValueError:
        return Catalog((), "metadata_invalid")


def reference_reason(reference):
    reasons = {reference.full.reason, reference.lts.reason}
    if "metadata_available" in reasons:
        return "metadata_available"
    return "metadata_invalid" if "metadata_invalid" in reasons else "metadata_unavailable"


def fetch_stable():
    reference = Reference(fetch_catalog(META_RELEASE), fetch_catalog(META_RELEASE_LTS, True))
    return reference, reference_reason(reference)


def encode_catalog(catalog):
    if not catalog.releases:
        return catalog.reason
    return ",".join(f"{r.version}:{r.codename}:{int(r.supported)}:{int(r.lts)}"
                    for r in catalog.releases)


def reference_fields(reference):
    return encode_catalog(reference.full), encode_catalog(reference.lts)


def decode_catalog(value, lts_only=False):
    if value in FAILURES:
        return Catalog((), value)
    if len(value) > 16384:
        raise ValueError("oversized Ubuntu release reference")
    releases = []
    for item in value.split(","):
        version, codename, supported, lts = item.split(":")
        if (not re.fullmatch(r"[1-9][0-9]{0,2}\.(?:0[1-9]|1[0-2])", version)
                or not CODENAME.fullmatch(codename)
                or supported not in {"0", "1"} or lts not in {"0", "1"}):
            raise ValueError("invalid Ubuntu release reference")
        releases.append(Release(version, codename, supported == "1", lts == "1"))
    return Catalog(validate_catalog(releases, lts_only), "metadata_available")


def parse_reference(data, extra, reason):
    reference = Reference(decode_catalog(data), decode_catalog(extra, True))
    if reason != reference_reason(reference):
        raise ValueError("inconsistent Ubuntu release reference")
    return reference, reason


def observe(version, reference, metadata_reason):
    """Follow LTS-to-LTS or the interim release sequence without skipping releases."""
    installed_series = series(version)
    if installed_series is None:
        return "unknown", "installed_version_unknown", None, None
    if reference is None:
        return "unknown", metadata_reason, None, None
    matches = [r for c in (reference.full, reference.lts) for r in c.releases
               if series(r.version) == installed_series]
    if not matches:
        reason = metadata_reason if metadata_reason in FAILURES else "installed_release_unverified"
        return "unknown", reason, None, None
    installed = matches[0]
    if any((r.codename, r.lts) != (installed.codename, installed.lts) for r in matches):
        return "unknown", "metadata_invalid", None, None
    catalog = reference.lts if installed.lts else reference.full
    if not catalog.releases:
        return "unknown", catalog.reason, None, None
    stable = next(r for r in reversed(catalog.releases) if r.supported)
    if any((r.codename, r.lts) != (stable.codename, stable.lts)
           for c in (reference.full, reference.lts) for r in c.releases
           if r.version == stable.version):
        return "unknown", "metadata_invalid", None, None
    latest = series(stable.version)
    if installed_series > latest:
        return "ahead", "installed_release_newer_than_catalog", stable, None
    releases = [series(r.version) for r in catalog.releases]
    if installed_series not in releases:
        return "unknown", "installed_release_unverified", None, None
    if installed_series == latest:
        return "current", "current_release_installed", stable, None
    if (releases.index(latest) - releases.index(installed_series) == 1
            and adjacent_release(installed.version, stable.version, installed.lts)):
        return "available", "next_supported_release", stable, stable
    return "intermediate_required", "non_adjacent_release", stable, None
