#!/usr/bin/env python3
"""Check advisory record validation and reporting independently of guest access."""
import importlib.util
import os
from pathlib import Path
from unittest import TestCase, mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("forge_check_report", ROOT / "lib/ui/check-report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)

HOST = ("check_target type=host vmid=HOST name=bv.example inspection=ok "
        "package_status=pending application_status=disabled hook_status=disabled "
        "apt_upgraded=3 apt_installed=0 apt_removed=0 apt_kept=0 os_status=disabled")
GUEST = ("check_target type=lxc vmid=100 name=guest inspection=ok "
         "package_status=current application_status=current hook_status=none "
         "apt_upgraded=0 apt_installed=1 apt_removed=2 apt_kept=0 "
         "os_status=current os_from=13 os_stable=13 os_target=- os_codename=- os_reason=current")


class CheckReportTests(TestCase):
    def setUp(self):
        language = mock.patch.dict(os.environ, {"FORGE_LANGUAGE": "en"})
        language.start()
        self.addCleanup(language.stop)

    def test_invalid_records_are_rejected(self):
        for line in (HOST.replace("apt_upgraded=3", "apt_upgraded=0"),
                     HOST + " app_candidate=v2.0",
                     GUEST.replace("vmid=100", "vmid=100;bad"),
                     GUEST.replace("os_status=current", "os_status=available"),
                     GUEST + " app_version=1.0",
                     GUEST.replace("name=guest", "name=guest\x1b[2J"),
                     GUEST + " apt_kept=10"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                report.parse_records([line])
        with self.assertRaises(ValueError):
            report.parse_records([GUEST, GUEST])

    def test_maintenance_and_unknown_are_not_confirmed_updates(self):
        rows = report.parse_records([GUEST])
        text, status = report.render(rows)
        self.assertEqual(status, 0)
        self.assertIn("No updates available.", text)
        self.assertNotIn("guest", text)
        unknown = GUEST.replace("application_status=current", "application_status=unknown")
        text, status = report.render(report.parse_records([HOST, unknown]))
        self.assertEqual(status, 1)
        self.assertIn("bv.example", text)
        self.assertIn("guest): Could not determine application update availability.", text)
        self.assertIn("1 target.", text)

    def test_known_unsupported_and_hooks_are_advisory_only(self):
        guest = GUEST.replace("os_status=current", "os_status=unsupported").replace(
            "hook_status=none", "hook_status=required")
        text, status = report.render(report.parse_records([guest]))
        self.assertEqual(status, 0)
        self.assertIn("No updates confirmed.", text)
        self.assertIn("Custom hooks configured", text)
        self.assertIn("not supported", text)

    def test_narrow_grid_wraps_without_losing_version_evidence(self):
        guest = GUEST.replace("application_status=current", "application_status=pending")
        guest += " app_slug=example app_version=1.0.0 app_candidate=2.0.0"
        text, status = report.render(report.parse_records([HOST, guest]), width=60)
        self.assertEqual(status, 0)
        self.assertIn("1.0.0", text)
        self.assertIn("2.0.0", text)
        self.assertTrue(all(len(line) <= 60 for line in text.splitlines()))
