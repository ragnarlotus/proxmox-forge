#!/usr/bin/env python3
"""F153/F154: integration of optional Proxmox root mail with final results.

Real bulk coordinator + F225/F157/F159 records, fake host/LXC operations and
fake sendmail executable. These tests NEVER send actual email or run updates.
"""

import json
import os
import subprocess
import unittest
from pathlib import Path

from test_results import ResultAggregationTests


MAIL_STUB = r"""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

with Path(os.environ["FORGE_TEST_MAIL_LOG"]).open("a", encoding="utf-8") as output:
    output.write(json.dumps({"args": sys.argv[1:], "email": sys.stdin.read()}) + "\n")
sys.exit(int(os.environ.get("FORGE_TEST_MAIL_EXIT", "0")))
"""


class BulkNotificationTests(unittest.TestCase):
    setUp = ResultAggregationTests.setUp
    invoke = ResultAggregationTests.invoke
    inventory = staticmethod(ResultAggregationTests.inventory)

    def prepare_mail(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir(exist_ok=True)
        mailer = bin_dir / "sendmail"
        mailer.write_text(MAIL_STUB, encoding="utf-8")
        mailer.chmod(0o755)
        self.mail_log = self.root / "mail.jsonl"
        self.env["PATH"] = f"{bin_dir}:{self.env['PATH']}"
        self.env["FORGE_TEST_MAIL_LOG"] = str(self.mail_log)

    def messages(self):
        if not self.mail_log.exists():
            return []
        return [json.loads(line) for line in self.mail_log.read_text().splitlines()]

    def test_os_migration_is_in_existing_email_result_table(self):
        self.prepare_mail()
        result, _ = self.invoke("lxc", FORGE_TEST_VMIDS="100",
                                FORGE_TEST_EMAIL_NOTIFICATIONS="true",
                                FORGE_TEST_NOTIFY_MANUAL="all",
                                FORGE_TEST_LXC_OS_RESULT='{"100":["debian:12:bookworm","debian:13:trixie","debian:13:trixie"]}')
        self.assertEqual(result.returncode, 0, result.stderr)
        messages = self.messages()
        self.assertEqual(len(messages), 1)
        self.assertIn("OS: Debian 12", messages[0]["email"])
        self.assertIn("Debian 13", messages[0]["email"])
        self.assertNotIn("target: Debian 13", messages[0]["email"])

    def test_defaults_disable_all_email_even_on_failure(self):
        self.prepare_mail()
        result, _ = self.invoke("all", FORGE_TEST_LXC_CODES='{"111":42}')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("result_global status=PARTIAL", result.stdout)
        self.assertEqual(self.messages(), [])

    def test_errors_only_sends_one_mixed_failure_email_with_own_cause(self):
        self.prepare_mail()
        result, calls = self.invoke(
            "all", FORGE_TEST_EMAIL_NOTIFICATIONS="true",
            FORGE_TEST_LXC_CODES='{"111":42}',
            FORGE_TEST_LXC_DETAIL=json.dumps({
                "111": ["ERROR%3A%20application_update%20%28exit%2042%29"
                        "%3A%20HTTP%20503%3B%20recovery%20succeeded",
                        "application_update", "success"],
            }),
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        messages = self.messages()
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["args"], ["-t", "-oi"])
        email = messages[0]["email"]
        self.assertTrue(email.startswith("To: root\nSubject: [Proxmox Forge] [MANUAL] PARTIAL - update results\n"))
        self.assertIn("Content-Type: text/plain; charset=UTF-8\n", email)
        self.assertIn("| Packages | Application version |", email)
        self.assertIn("result_global status=PARTIAL", email)
        self.assertIn("Failed and blocked targets (1):", email)
        self.assertIn("  111 | guest111 | ERROR", email)
        self.assertIn("ERROR: application_update (exit 42): HTTP 503; recovery succeeded", email)
        self.assertNotIn("\x1b", email)
        self.assertEqual([x["args"][0] for x in calls if x["kind"] == "lxc"],
                         ["100", "111", "115"])
        self.assertEqual(result.stdout.count("Forge final results"), 1)
        self.assertNotIn("email notification failed", result.stderr)

    def test_errors_only_skips_success_empty_disabled_and_only_warnings(self):
        self.prepare_mail()
        scenarios = [
            ("all", {}),
            ("lxc", {"FORGE_TEST_VMIDS": ""}),
            ("all", {"FORGE_TEST_STOPPED_VMIDS": "100,111,115",
                     "FORGE_TEST_UPDATE_HOST": "false"}),
            ("lxc", {"FORGE_TEST_EXCLUDE": "100,111,115"}),
        ]
        for mode, opts in scenarios:
            with self.subTest(mode=mode, opts=opts):
                result, _ = self.invoke(
                    mode, FORGE_TEST_EMAIL_NOTIFICATIONS="true", **opts,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.messages(), [])

    def test_manual_all_policy_sends_success_including_empty(self):
        self.prepare_mail()
        for mode, opts in [
            ("all", {}),
            ("lxc", {"FORGE_TEST_VMIDS": ""}),
        ]:
            with self.subTest(mode=mode, opts=opts):
                result, _ = self.invoke(
                    mode, FORGE_TEST_EMAIL_NOTIFICATIONS="true",
                    FORGE_TEST_NOTIFY_MANUAL="all", **opts,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
        messages = self.messages()
        self.assertEqual(len(messages), 2)
        self.assertTrue(all("Subject: [Proxmox Forge] [MANUAL] SUCCESS" in m["email"]
                            for m in messages))
        self.assertIn("Overall result: SUCCESS (no targets selected)",
                      messages[1]["email"])

    def test_preflight_blocked_is_reported_once_without_mutation(self):
        self.prepare_mail()
        result, calls = self.invoke(
            "all", FORGE_TEST_EMAIL_NOTIFICATIONS="true",
            FORGE_TEST_LOW_SPACE_VMID="111",
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.messages()), 1)
        email = self.messages()[0]["email"]
        self.assertIn("Subject: [Proxmox Forge] [MANUAL] FAILED", email)
        self.assertIn("Failed and blocked targets (4):", email)
        self.assertIn("NOT RUN: LXC 111 root space preflight failed", email)
        self.assertNotIn("host", [c["kind"] for c in calls])
        self.assertNotIn("lxc", [c["kind"] for c in calls])

    def test_host_failure_keeps_exit_42_and_sends_one_partial_summary(self):
        self.prepare_mail()
        result, calls = self.invoke(
            "all", FORGE_TEST_EMAIL_NOTIFICATIONS="true",
            FORGE_TEST_HOST_CODE="42",
            FORGE_TEST_HOST_DETAIL='["ERROR%3A%20packages_update%20%28exit%2042%29","packages_update","-"]',
        )
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(len(self.messages()), 1)
        email = self.messages()[0]["email"]
        self.assertIn("Subject: [Proxmox Forge] [MANUAL] PARTIAL", email)
        self.assertIn("ERROR: packages_update (exit 42)", email)
        self.assertIn("Overall result: PARTIAL", email)
        self.assertNotIn("NOT RUN: host update failed", email)
        self.assertEqual([c["args"][0] for c in calls if c["kind"] == "lxc"],
                         ["100", "111", "115"])

    def test_sendmail_failure_is_warning_and_never_masks_original_exit(self):
        self.prepare_mail()
        for code, opts in [
            (0, {}),
            (42, {"FORGE_TEST_HOST_CODE": "42"}),
        ]:
            with self.subTest(code=code):
                result, _ = self.invoke(
                    "all", FORGE_TEST_EMAIL_NOTIFICATIONS="true",
                    FORGE_TEST_NOTIFY_MANUAL="all",
                    FORGE_TEST_MAIL_EXIT="75", **opts,
                )
                self.assertEqual(result.returncode, code)
                self.assertIn("Forge email notification was not accepted", result.stderr)
                self.assertIn("Forge final results", result.stdout)
        self.assertEqual(len(self.messages()), 2)

    def test_notification_content_ignores_external_input_control_sequences(self):
        self.prepare_mail()
        hostile = "ERROR: application_update (exit 17)\nX-Injected: fake\t\033[31mBAD\033[0m"
        from urllib.parse import quote
        result, _ = self.invoke(
            "lxc", FORGE_TEST_EMAIL_NOTIFICATIONS="true",
            FORGE_TEST_LXC_CODES='{"111":17}',
            FORGE_TEST_LXC_DETAIL=json.dumps({
                "111": [quote(hostile, safe=""), "application_update", "-"],
            }),
        )
        self.assertEqual(result.returncode, 1)
        email = self.messages()[0]["email"]
        self.assertNotIn("\x1b", email)
        # The multiline summary must indent every untrusted line; it can no
        # longer impersonate an email header or a separate result row.
        self.assertIn("      | X-Injected: fake", email)
        self.assertNotIn("\nX-Injected:", email)

    def test_f237_separate_manual_and_scheduled_policies(self):
        scenarios = (
            # mode, manual, scheduled, failing guest, expected status, send?
            ("all", "errors", "all", False, "SUCCESS", False),
            ("scheduled", "errors", "all", False, "SUCCESS", True),
            ("all", "all", "none", False, "SUCCESS", True),
            ("scheduled", "all", "none", True, "PARTIAL", False),
            ("all", "none", "errors", True, "PARTIAL", False),
            ("scheduled", "none", "errors", True, "PARTIAL", True),
            ("scheduled", "all", "errors", False, "SUCCESS", False),
        )
        for mode, manual, scheduled, failing, status, expected in scenarios:
            with self.subTest(mode=mode, manual=manual, scheduled=scheduled,
                              failing=failing):
                self.prepare_mail()
                self.mail_log.unlink(missing_ok=True)
                opts = {
                    "FORGE_TEST_EMAIL_NOTIFICATIONS": "true",
                    "FORGE_TEST_NOTIFY_MANUAL": manual,
                    "FORGE_TEST_NOTIFY_SCHEDULED": scheduled,
                    "FORGE_TEST_LXC_CODES": '{"111":42}' if failing else "{}",
                }
                if mode == "scheduled":
                    opts["FORGE_TEST_SCHEDULED_LXC"] = "100,111,115"
                result, _ = self.invoke(mode, **opts)
                self.assertEqual(result.returncode, 1 if failing else 0, result.stderr)
                messages = self.messages()
                self.assertEqual(len(messages), int(expected))
                if expected:
                    email = messages[0]["email"]
                    origin = "SCHEDULED" if mode == "scheduled" else "MANUAL"
                    self.assertIn(
                        f"Subject: [Proxmox Forge] [{origin}] {status} - update results",
                        email,
                    )
                    self.assertIn(f"result_global status={status}", email)

    def test_scheduled_email_and_history_use_only_authorized_results(self):
        self.prepare_mail()
        fqdn = "test.example"
        run_id = "20261226T020000-123"
        log_dir = self.root / "logs"
        runs = log_dir / fqdn / "runs"
        runs.mkdir(parents=True)
        run_log = runs / f"{run_id}.log"
        run_log.write_text(
            f"2026-12-26T02:00:00+01:00 level=INFO event=run_start "
            f"run_id={run_id} command=update\\ scheduled\n", encoding="utf-8",
        )
        result, calls = self.invoke(
            "scheduled", FORGE_TEST_EMAIL_NOTIFICATIONS="true",
            FORGE_TEST_SCHEDULED_LXC="100,111",
            FORGE_TEST_STOPPED_VMIDS="111,115",
            FORGE_HOST_FQDN=fqdn, FORGE_RUN_LOG=str(run_log),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c["args"][0] for c in calls if c["kind"] == "lxc"], ["100"])
        messages = self.messages()
        self.assertEqual(len(messages), 1)
        email = messages[0]["email"]
        self.assertIn("Subject: [Proxmox Forge] [SCHEDULED] SUCCESS", email)
        global_result = ("result_global status=SUCCESS targets=2 selected=1 attempted=1 "
                         "succeeded=1 failed=0 skipped=1 not_run=0")
        for output in (result.stdout, email, run_log.read_text(encoding="utf-8")):
            self.assertRegex(output, r"(?m)^100\s+\|\s+guest100\s+\|")
            self.assertRegex(output, r"(?m)^111\s+\|\s+guest111\s+\|")
            self.assertNotRegex(output, r"(?m)^(HOST|115)\s+\|")
            self.assertNotIn("guest115", output)
            self.assertNotIn("host updates disabled", output)
            self.assertIn("SKIPPED: container is stopped", output)
            self.assertIn(global_result, output)
        with run_log.open("a", encoding="utf-8") as handle:
            handle.write(f"2026-12-26T02:01:00+01:00 level=INFO event=run_end "
                         f"run_id={run_id} exit_code=0 duration_seconds=60\n")
        history = subprocess.run(
            ["python3", str(Path(__file__).resolve().parents[1] / "lib/ui/history.py"),
             "status", str(log_dir), fqdn, "--json"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(history.returncode, 0, history.stderr)
        value = json.loads(history.stdout)
        self.assertTrue(value["complete"])
        self.assertEqual(value["totals"], {
            "status": "SUCCESS", "targets": 2, "selected": 1, "attempted": 1,
            "succeeded": 1, "failed": 0, "skipped": 1, "not_run": 0,
        })
        self.assertEqual([(r["vmid"], r["status"]) for r in value["targets"]],
                         [("100", "OK"), ("111", "SKIPPED")])

    def test_f237_global_switch_overrides_scheduled_all_policy(self):
        self.prepare_mail()
        result, _ = self.invoke(
            "scheduled", FORGE_TEST_EMAIL_NOTIFICATIONS="false",
            FORGE_TEST_SCHEDULED_LXC="111",
            FORGE_TEST_NOTIFY_SCHEDULED="all",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.messages(), [])

    def test_sender_is_missing_does_not_change_final_result(self):
        # Set an exclusive fake PATH for sendmail lookup, but retain Python and
        # bash for the coordinator by using a non-executable sendmail stub.
        self.prepare_mail()
        (self.root / "bin/sendmail").write_text("#!/bin/sh\nexit 69\n")
        result, _ = self.invoke(
            "all", FORGE_TEST_EMAIL_NOTIFICATIONS="true",
            FORGE_TEST_HOST_CODE="33",
        )
        self.assertEqual(result.returncode, 33)
        self.assertIn("Forge email notification was not accepted", result.stderr)
        self.assertIn("result_global status=PARTIAL", result.stdout)
        self.assertEqual(self.messages(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
