#!/usr/bin/env python3
"""Present supported Forge commands in the configured UI language."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "i18n"))
from translate import tr  # noqa: E402

COMMANDS = (
    ("validate-config", "validate"),
    ("show-config", "show"),
    ("status [--json]", "status"),
    ("history [RUN_ID] [--json]", "history"),
    ("host update", "host"),
    ("lxc list-targets", "list"),
    ("lxc update TARGET [TARGET...]", "lxc"),
    ("lxc update all", "lxc_all"),
    ("update all", "all"),
    ("host check [--notify]", "host_check"),
    ("lxc check TARGET [TARGET...] [--notify]", "lxc_check"),
    ("lxc check all [--notify]", "lxc_check_all"),
    ("check all [--notify]", "check_all"),
    ("update scheduled", "scheduled"),
    ("self-update [BRANCH|VERSION|COMMIT]", "self"),
    ("--version", "version"),
    ("back", "back"),
    ("help", "help"),
)

print(tr("cli.help.title"))
print()
print(tr("cli.help.commands"))
width = max(29, max(len(command) for command, _ in COMMANDS))
for command, key in COMMANDS:
    print(f"  {command:<{width}} {tr('cli.help.' + key)}")

print()
print(tr("cli.help.check_notify"))
