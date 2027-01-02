#!/usr/bin/env python3
"""Check advisory record validation and reporting independently of guest access."""
import importlib.util
import io
import os
import subprocess
from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr
from unittest import TestCase, mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("forge_check_report", ROOT / "lib/ui/check_report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)
from check_records import parse_records  # noqa: E402

HOST = ("check_target type=host vmid=HOST name=bv.example inspection=ok "
        "package_status=pending application_status=disabled hook_status=disabled "
        "apt_upgraded=3 apt_installed=0 apt_removed=0 apt_kept=0 os_status=disabled")
GUEST = ("check_target type=lxc vmid=100 name=guest inspection=ok "
         "package_status=current application_status=current hook_status=none "
         "apt_upgraded=0 apt_installed=1 apt_removed=2 apt_kept=0 "
         "os_status=current os_id=debian os_from=13 os_stable=13 os_target=- os_codename=- os_reason=current")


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
                parse_records([line])
        with self.assertRaises(ValueError):
            parse_records([GUEST, GUEST])

    def test_local_identity_and_candidate_are_validated(self):
        base = GUEST.replace("application_status=current", "application_status=pending")
        local = base + " app_slug=@local app_version=1.0 app_candidate=2.0"
        text, status = report.render(parse_records([local]))
        self.assertEqual(status, 0)
        self.assertIn("1.0 → 2.0", text)
        self.assertNotIn("@local", text)
        for invalid in (
            local.replace("app_candidate=2.0", "app_candidate=v1.0"),
            local.replace(" app_candidate=2.0", ""),
            local.replace("hook_status=none", "hook_status=disabled"),
            GUEST + " app_slug=@local app_version=-",
        ):
            with self.subTest(line=invalid), self.assertRaises(ValueError):
                parse_records([invalid])

    def test_maintenance_and_unknown_are_not_confirmed_updates(self):
        rows = parse_records([GUEST])
        text, status = report.render(rows)
        self.assertEqual(status, 0)
        self.assertIn("No updates available.", text)
        self.assertNotIn("guest", text)
        unknown = GUEST.replace("application_status=current", "application_status=unknown")
        text, status = report.render(parse_records([HOST, unknown]))
        self.assertEqual(status, 1)
        self.assertIn("bv.example", text)
        self.assertIn("guest): Could not determine application update availability.", text)
        self.assertIn("1 target.", text)

    def test_known_unsupported_and_hooks_are_advisory_only(self):
        guest = GUEST.replace("os_status=current", "os_status=unsupported").replace(
            "hook_status=none", "hook_status=required")
        text, status = report.render(parse_records([guest]))
        self.assertEqual(status, 0)
        self.assertIn("No updates confirmed.", text)
        self.assertIn("Custom hooks configured", text)
        self.assertIn("not supported", text)

    def test_ubuntu_candidate_validation_and_rendering(self):
        ubuntu = GUEST.replace("os_id=debian", "os_id=ubuntu").replace(
            "os_status=current", "os_status=available").replace(
            "os_from=13", "os_from=24.04").replace("os_stable=13", "os_stable=26.04").replace(
            "os_target=-", "os_target=26.04").replace("os_codename=-", "os_codename=resolute")
        text, status = report.render(parse_records([ubuntu]))
        self.assertEqual(status, 0)
        self.assertIn("Ubuntu 24.04 → 26.04 (resolute)", text)
        for invalid in (
            ubuntu.replace("os_id=ubuntu", "os_id=debian"),
            ubuntu.replace("os_id=ubuntu", "os_id=unknown"),
            ubuntu.replace("os_from=24.04", "os_from=22.04"),
            ubuntu.replace("os_target=26.04", "os_target=26.04.1"),
        ):
            with self.subTest(line=invalid), self.assertRaises(ValueError):
                parse_records([invalid])
        intermediate = ubuntu.replace("os_status=available", "os_status=intermediate_required").replace(
            "os_target=26.04", "os_target=-").replace("os_codename=resolute", "os_codename=-")
        text, status = report.render(parse_records([intermediate]))
        self.assertEqual(status, 0)
        self.assertIn("Stable Ubuntu 26.04 is available", text)
        self.assertNotIn("Stable Debian", text)

    def test_narrow_grid_wraps_without_losing_version_evidence(self):
        guest = GUEST.replace("application_status=current", "application_status=pending")
        guest += " app_slug=example app_version=1.0.0 app_candidate=2.0.0"
        text, status = report.render(parse_records([HOST, guest]), width=60)
        self.assertEqual(status, 0)
        self.assertIn("1.0.0", text)
        self.assertIn("2.0.0", text)
        self.assertTrue(all(len(line) <= 60 for line in text.splitlines()))

# Exercise finalization without touching a real mail transport.
output_spec = importlib.util.spec_from_file_location(
    "forge_check_output", ROOT / "lib/workflows/check-output.py")
output = importlib.util.module_from_spec(output_spec)
output_spec.loader.exec_module(output)


class CheckOutputTests(TestCase):
    def setUp(self):
        language = mock.patch.dict(os.environ, {"FORGE_LANGUAGE": "en"})
        language.start()
        self.addCleanup(language.stop)

    def test_invalid_snapshot_cannot_send_mail(self):
        with mock.patch.object(output, "send_root_mail") as send:
            with self.assertRaises(ValueError):
                output.finalize([HOST, HOST], "enabled", 120)
            send.assert_not_called()

    def test_no_mail_if_console_render_or_write_fails(self):
        with mock.patch.object(output, "send_root_mail") as send:
            with mock.patch.object(output.sys.stdout, "write", side_effect=OSError("closed")):
                with self.assertRaises(OSError):
                    output.finalize([HOST], "enabled", 120)
            send.assert_not_called()

    def test_timeout_and_missing_transport_preserve_check_status(self):
        for error in (subprocess.TimeoutExpired("sendmail", 30), FileNotFoundError("missing")):
            with self.subTest(error=error), mock.patch.object(
                    output, "send_root_mail", side_effect=error) as send:
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    rc = output.finalize([HOST], "enabled", 120)
                self.assertEqual(rc, 0)
                self.assertIn("bv.example", stdout.getvalue())
                self.assertIn("notification was not accepted", stderr.getvalue())
                send.assert_called_once()

    def test_application_or_os_candidate_alone_triggers_email(self):
        app = GUEST.replace("application_status=current", "application_status=pending")
        app += " app_slug=example app_version=1.0 app_candidate=2.0"
        os_candidate = GUEST.replace("os_status=current", "os_status=available").replace(
            "os_from=13", "os_from=12").replace("os_target=-", "os_target=13").replace(
            "os_codename=-", "os_codename=trixie")
        ubuntu = os_candidate.replace("os_id=debian", "os_id=ubuntu").replace(
            "os_from=12", "os_from=24.04").replace("os_stable=13", "os_stable=26.04").replace(
            "os_target=13", "os_target=26.04").replace("os_codename=trixie", "os_codename=resolute")
        for record, expected in ((app, "1.0 → 2.0"), (os_candidate, "Debian 12 → 13 (trixie)"),
                                 (ubuntu, "Ubuntu 24.04 → 26.04 (resolute)")):
            with self.subTest(record=record), mock.patch.object(
                    output, "send_root_mail") as send, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(output.finalize([record], "enabled", 120), 0)
                send.assert_called_once()
                self.assertIn(expected, send.call_args.args[1])

    def test_no_send_for_maintenance_hook_or_unsupported_release_warnings(self):
        guest = GUEST.replace("hook_status=none", "hook_status=required").replace(
            "os_status=current", "os_status=unsupported")
        with mock.patch.object(output, "send_root_mail") as send, redirect_stdout(io.StringIO()):
            self.assertEqual(output.finalize([guest], "enabled", 120), 0)
            self.assertEqual(output.finalize([], "enabled", 120), 0)
            send.assert_not_called()
