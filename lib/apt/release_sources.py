#!/usr/bin/env python3
"""Parse the supported subset of APT sources for distribution migration review.

Unknown syntax, unreviewed archive locations and policy options are blockers,
not candidates for a global codename substitution.
"""

import re
from dataclasses import dataclass, replace
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Source:
    kind: str
    uri: str
    suite: str
    components: tuple
    options: tuple = ()


class UnsupportedSource(ValueError):
    pass


def list_sources(text):
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.fullmatch(r"(deb|deb-src)\s+(?:\[([^\[\]]+)\]\s+)?(\S+)\s+(\S+)\s+(.+)", line)
        if not match:
            raise UnsupportedSource("source_syntax_unreviewed")
        kind, options, uri, suite, components = match.groups()
        yield Source(kind, uri, suite, tuple(components.split()),
                     tuple((options or "").split()))


def deb822_sources(text):
    stanza = {}
    last = None

    def entries(fields):
        enabled = fields.get("enabled", "yes").lower()
        if enabled == "no":
            return
        if enabled != "yes":
            raise UnsupportedSource("source_syntax_unreviewed")
        required = {"types", "uris", "suites", "components"}
        allowed = required | {"enabled", "architectures", "signed-by"}
        if not required <= fields.keys() or not fields.keys() <= allowed:
            raise UnsupportedSource("source_options_unreviewed")
        if any(not fields[key].split() for key in required):
            raise UnsupportedSource("source_syntax_unreviewed")
        options = tuple(
            f"{option}={','.join(fields[key].split())}"
            for key, option in (("architectures", "arch"), ("signed-by", "signed-by"))
            if key in fields
        )
        for kind in fields["types"].split():
            for uri in fields["uris"].split():
                for suite in fields["suites"].split():
                    yield Source(kind, uri, suite,
                                 tuple(fields["components"].split()), options)

    for line in text.splitlines() + [""]:
        if not line.strip():
            if stanza:
                yield from entries(stanza)
            stanza, last = {}, None
        elif line.lstrip().startswith("#"):
            continue
        elif line.startswith((" ", "\t")):
            if last is None:
                raise UnsupportedSource("source_syntax_unreviewed")
            stanza[last] += " " + line.strip()
        else:
            key, sep, value = line.partition(":")
            key = key.lower()
            if not sep or not re.fullmatch(r"[a-z][a-z0-9-]*", key) or key in stanza:
                raise UnsupportedSource("source_syntax_unreviewed")
            stanza[key] = value.strip()
            last = key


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
