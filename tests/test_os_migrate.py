#!/usr/bin/env python3
"""Test release source preservation, APT review and upgrade ordering."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib/lxc/os"))
from debian import migrate
from debian.sources import migrate_sources, UnsupportedSource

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
    def test_moved_entrypoint_revalidates_plan_and_archive_before_mutation(self):
        env = {"FORGE_LOCK_FD": "200", "FORGE_RUNTIME_GUARD": "/fixture/guard",
               "FORGE_RESOURCE_PLAN_READY": "true", "FORGE_SCHEDULED_MODE": "manual"}
        args = ["103", "backups:backup/test.tar.zst", "12", "13", "trixie",
                "vmid=103", "256", "128"]
        with patch.dict(os.environ, env), patch.object(migrate.subprocess, "run") as run, \
                patch.object(migrate, "migrate") as execute:
            self.assertEqual(migrate.main(args), 0)
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(commands[0], ["bash", env["FORGE_RUNTIME_GUARD"]])
            self.assertIn(str(ROOT / "lib/lxc/resources/decisions.sh"), commands[1])
            self.assertIn(str(ROOT / "lib/config/get.sh"), commands[1])
            self.assertEqual(commands[2], ["bash", str(ROOT / "lib/backup/lxc/migration-coverage.sh"),
                                           args[0], args[1]])
            self.assertTrue(all(call.kwargs["pass_fds"] == (200,) and call.kwargs["check"]
                                for call in run.call_args_list))
            execute.assert_called_once_with("103", "12", "13", "trixie", {"vmid": "103"}, 256, 128)
            execute.reset_mock()
            run.side_effect = [None, None, subprocess.CalledProcessError(42, commands[2])]
            self.assertEqual(migrate.main(args), 42)
            execute.assert_not_called()

    def test_identity_parser_handles_quoted_and_rejects_malformed_values(self):
        parser = ROOT / "lib/lxc/os/identity.py"
        valid = 'ID=debian\nVERSION_ID="13"\nVERSION_CODENAME=trixie\n'
        for data, expected in ((valid, "debian:13:trixie"),
                               (valid + 'VERSION_ID="12"\n', None),
                               (valid.replace('"13"', '"$(whoami)"'), None),
                               (valid.replace("VERSION_CODENAME=trixie", ""), None)):
            with self.subTest(data=data):
                result = subprocess.run(["python3", str(parser)], input=data,
                                        text=True, capture_output=True, check=False)
                if expected:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), expected)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")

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


class CoverageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-migration-coverage-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        module = self.root / "PVE/LXC/Config.pm"
        module.parent.mkdir(parents=True)
        module.write_text(r'''
package PVE::LXC::Config;
use JSON::PP;
sub load_config { decode_json($ENV{TEST_CURRENT}) }
sub parse_pct_config { decode_json($_[1]) }
sub parse_volume {
  my ($class, $key, $raw) = @_;
  my ($type, $volume, $backup) = split /,/, $raw;
  return {type=>$type, volume=>$volume, backup=>$backup};
}
sub mountpoint_backup_enabled { $_[2]->{backup} eq "1" }
1;
''', encoding="utf-8")
        guard = self.root / "guard"
        guard.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        pvesm = self.root / "pvesm"
        pvesm.write_text('#!/bin/sh\n[ "$1" = extractconfig ] || exit 2\nprintf "%s" "$TEST_ARCHIVE"\n',
                         encoding="utf-8")
        pvesm.chmod(0o755)
        self.lock = self.root / "lock"
        self.volume = "backup:backup/vzdump-lxc-103.tar.zst"
        self.lock.write_text(f"migration_backup\t103\t{self.volume}\n", encoding="utf-8")
        self.env = {**os.environ, "FORGE_RUNTIME_GUARD": str(guard),
                    "FORGE_LOCK_FILE": str(self.lock), "PERL5LIB": str(self.root),
                    "PATH": f"{self.root}:{os.environ['PATH']}"}

    def invoke(self, current, archive=None):
        import json
        args = ["bash", str(ROOT / "lib/backup/lxc/migration-coverage.sh"), "103"]
        if archive is not None:
            args.append(self.volume)
        return subprocess.run(args, env={**self.env, "TEST_CURRENT": json.dumps(current),
                                        "TEST_ARCHIVE": json.dumps(archive)},
                              capture_output=True, text=True, check=False)

    def test_covered_mounts_pass_and_archive_must_match(self):
        current = {"rootfs": "volume,local:103,1", "mp0": "volume,local:104,1"}
        self.assertEqual(self.invoke(current).returncode, 0)
        self.assertEqual(self.invoke(current, current).returncode, 0)
        self.assertNotEqual(self.invoke(current, {"rootfs": current["rootfs"]}).returncode, 0)
        self.lock.write_text("", encoding="utf-8")
        self.assertNotEqual(self.invoke(current, current).returncode, 0)

    def test_uncovered_mounts_snapshots_and_devices_refused(self):
        root = {"rootfs": "volume,local:103,1"}
        for extra in (
            {"mp0": "volume,local:104,0"}, {"mp0": "bind,/data,0"},
            {"unused0": "local:105"}, {"dev0": "/dev/sda"},
            {"snapshots": {"old": {}}}, {"pending": {"rootfs": "other"}},
            {"lxc": [["lxc.mount.entry", "/data"]]},
        ):
            with self.subTest(extra=extra):
                self.assertNotEqual(self.invoke({**root, **extra}).returncode, 0)


if __name__ == "__main__":
    unittest.main()
