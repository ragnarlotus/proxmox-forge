#!/usr/bin/env python3
"""Parse the reviewed subset of legacy and deb822 APT source syntax."""

import re
from dataclasses import dataclass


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
