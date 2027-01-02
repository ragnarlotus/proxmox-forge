"""Review and rewrite only approved Debian archive sources."""

import re
import sys
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "package-managers" / "apt"))
from release_sources import UnsupportedSource, deb822_sources, list_sources  # noqa: E402


def archive_kind(uri):
    """Recognize only reviewed official archive URL layouts."""
    try:
        parts = urlsplit(uri)
        if (parts.scheme not in {"http", "https"} or parts.username is not None
                or parts.password is not None or parts.port is not None
                or parts.query or parts.fragment):
            return None
    except ValueError:
        return None
    path = parts.path.rstrip("/")
    if parts.hostname in {"deb.debian.org", "ftp.debian.org"} and path == "/debian":
        return "base"
    if (parts.hostname == "deb.debian.org" and path == "/debian-security"
            or parts.hostname == "security.debian.org"
            and path in {"", "/debian-security"}):
        return "security"
    return None


def inspect_sources(sources, codename, architecture):
    """Return blockers observed in active sources."""
    reasons = set()
    roles = set()
    for path, text in sources.items():
        if any(ord(ch) < 32 and ch not in "\t\r\n" for ch in text):
            reasons.add("source_syntax_unreviewed")
            continue
        parser = deb822_sources if path.endswith(".sources") else list_sources
        try:
            for entry in parser(text):
                role = archive_kind(entry.uri)
                if role is None:
                    reasons.add("archive_unverified")
                    continue
                suites = ({codename, codename + "-updates"} if role == "base"
                          else {codename + "-security"})
                if entry.suite not in suites:
                    reasons.add("suite_unreviewed")
                    continue
                if (entry.kind not in {"deb", "deb-src"} or not entry.components
                        or not set(entry.components) <= {
                            "main", "contrib", "non-free", "non-free-firmware"}):
                    reasons.add("source_syntax_unreviewed")
                    continue
                keys = set()
                valid = True
                for option in entry.options:
                    key, sep, value = option.partition("=")
                    if (not sep or key in keys or not (
                            key == "arch" and value == architecture
                            or key == "signed-by"
                            and value == "/usr/share/keyrings/debian-archive-keyring.gpg")):
                        valid = False
                        break
                    keys.add(key)
                if not valid:
                    reasons.add("source_options_unreviewed")
                    continue
                if entry.kind == "deb" and "main" in entry.components:
                    if role == "security" or entry.suite == codename:
                        roles.add(role)
        except UnsupportedSource as exc:
            reasons.add(str(exc))
    if "base" not in roles:
        reasons.add("base_archive_missing")
    if "security" not in roles:
        reasons.add("security_archive_missing")
    return reasons


def migrate_sources(sources, old, new, architecture):
    """Change only reviewed active suite tokens, preserving layout and comments."""
    if inspect_sources(sources, old, architecture):
        raise UnsupportedSource("source_migration_unreviewed")
    mapping = {old + suffix: new + suffix for suffix in ("", "-updates", "-security")}
    suite_pattern = re.compile(r"(?<!\S)(?:" + "|".join(
        re.escape(suite) for suite in mapping) + r")(?!\S)")

    def rewrite_values(text):
        return suite_pattern.sub(lambda match: mapping[match.group()], text)

    def rewrite_legacy(text):
        pattern = re.compile(r"^([ \t]*(?:deb|deb-src)[ \t]+(?:\[[^\]]+\][ \t]+)?\S+[ \t]+)(\S+)")
        return "".join(pattern.sub(
            lambda match: match[1] + mapping[match[2]], line, count=1)
            for line in text.splitlines(keepends=True))

    def rewrite_paragraph(lines):
        if not list(deb822_sources("".join(lines))):
            return "".join(lines)
        result = []
        suites = False
        for line in lines:
            if line.lstrip().startswith("#"):
                result.append(line)
                continue
            if line.startswith((" ", "\t")):
                result.append(rewrite_values(line) if suites else line)
                continue
            key, sep, value = line.partition(":")
            suites = key.lower() == "suites"
            result.append(key + sep + rewrite_values(value) if suites else line)
        return "".join(result)

    def rewrite_deb822(text):
        result, paragraph = [], []
        for line in text.splitlines(keepends=True):
            if line.strip():
                paragraph.append(line)
            else:
                result.append(rewrite_paragraph(paragraph))
                result.append(line)
                paragraph = []
        result.append(rewrite_paragraph(paragraph))
        return "".join(result)

    migrated = {}
    for path, text in sources.items():
        deb822 = path.endswith(".sources")
        parser = deb822_sources if deb822 else list_sources
        rewritten = rewrite_deb822(text) if deb822 else rewrite_legacy(text)
        expected = [replace(entry, suite=mapping[entry.suite]) for entry in parser(text)]
        if list(parser(rewritten)) != expected:
            raise UnsupportedSource("source_migration_mismatch")
        migrated[path] = rewritten
    if inspect_sources(migrated, new, architecture):
        raise UnsupportedSource("source_migration_unverified")
    return migrated
