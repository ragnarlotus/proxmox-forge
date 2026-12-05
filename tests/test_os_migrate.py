#!/usr/bin/env python3
"""Test release source preservation, APT review and upgrade ordering."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib/lxc/os"))
import migrate
from release_sources import migrate_sources, UnsupportedSource

SOURCE = (
    "# bookworm comment\n"
    "deb http://deb.debian.org/debian bookworm main contrib\n"
    "deb http://security.debian.org bookworm-security main\n"
    "# deb https://vendor.example bookworm stable\n"
)
DEB822 = (
    "Types: deb\nURIs: https://deb.debian.org/debian\n"
    "Suites: bookworm\n bookworm-updates\nComponents: main\n\n"
    "Types: deb\nURIs: https://deb.debian.org/debian-security\n"
    "Suites: bookworm-security\nComponents: main\n\n"
    "Enabled: no\nURIs: https://vendor.example/bookworm\nSuites: bookworm\n"
)
PLAN = (
    "1 upgraded, 1 newly installed, 1 to remove and 0 not upgraded.\n"
    "Inst base-files [12.4] (13.1 Debian:stable [amd64])\n"
    "Remv libssl3 [3.0.1]\n"
    "Inst libssl3t64 (3.5.0 Debian:stable [amd64])\n"
)


class MigrationTests(unittest.TestCase):
    def test_legacy_and_deb822_change_only_active_suite_tokens(self):
        for path, original in (("/etc/apt/sources.list", SOURCE),
                               ("/etc/apt/sources.list.d/debian.sources", DEB822)):
            new = migrate_sources({path: original}, "bookworm", "trixie", "amd64")[path]
            self.assertIn("trixie-security", new)
            if path.endswith(".sources"):
                self.assertIn("Suites: trixie\n trixie-updates", new)
                self.assertIn("https://vendor.example/bookworm\nSuites: bookworm", new)
            else:
                self.assertIn("# bookworm comment", new)
                self.assertIn("# deb https://vendor.example bookworm stable", new)
        with self.assertRaises(UnsupportedSource):
            migrate_sources({"/etc/apt/sources.list": SOURCE +
                             "deb https://vendor.example bookworm stable\n"},
                            "bookworm", "trixie", "amd64")

    def test_apt_simulation_requires_consistent_counts(self):
        installed, removed, kept = migrate.apt_plan(PLAN)
        self.assertEqual(installed, {"base-files": "13.1", "libssl3t64": "3.5.0"})
        self.assertEqual(removed, {"libssl3"})
        self.assertEqual(kept, 0)
        with self.assertRaises(migrate.MigrationError):
            migrate.apt_plan(PLAN.replace("1 to remove", "2 to remove"))

    def test_replacement_requires_both_relationships(self):
        installed, removed, _ = migrate.apt_plan(PLAN)
        metadata = "Package: libssl3t64\nVersion: 3.5.0\nProvides: libssl3 (= 3.5.0)\nReplaces: libssl3\n"
        with patch.object(migrate, "guest", return_value=metadata):
            migrate.check_removals("103", installed, removed)
        with patch.object(migrate, "guest", return_value=metadata.replace("Replaces: libssl3", "Replaces: other")):
            with self.assertRaises(migrate.MigrationError):
                migrate.check_removals("103", installed, removed)

    def test_download_disk_check_and_single_install(self):
        with patch.object(migrate, "apt", side_effect=[
                PLAN, "After this operation, 12.3 MB of additional disk space will be used.\n",
                PLAN, ""]) as apt, patch.object(migrate, "check_disk") as disk, \
                patch.object(migrate, "check_removals"):
            migrate.upgrade("103", "dist-upgrade", 1024, allow_replacements=True, require_complete=True)
        self.assertEqual(apt.call_count, 4)
        self.assertIn("--download-only", apt.call_args_list[1].args)
        self.assertIn("--no-download", apt.call_args_list[-1].args)
        disk.assert_called_once_with("103", 1024 + 12012)

    def test_changed_plan_or_unreviewed_removal_prevents_install(self):
        changed = PLAN.replace("13.1 Debian", "13.2 Debian")
        with patch.object(migrate, "apt", side_effect=[
                PLAN, "After this operation, 0 B of additional disk space will be used.\n", changed]) as apt, \
                patch.object(migrate, "check_disk"), patch.object(migrate, "check_removals"):
            with self.assertRaises(migrate.MigrationError):
                migrate.upgrade("103", "dist-upgrade", 1024, allow_replacements=True)
            self.assertEqual(apt.call_count, 3)
        with patch.object(migrate, "apt", return_value=PLAN) as apt:
            with self.assertRaises(migrate.MigrationError):
                migrate.upgrade("103", "upgrade", 1024)
            apt.assert_called_once()


if __name__ == "__main__":
    unittest.main()
