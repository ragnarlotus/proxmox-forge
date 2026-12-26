#!/usr/bin/env python3
"""F121/CHK04: independently opt-in update and advisory-check scheduling."""

import configparser
import unittest
from pathlib import Path

from test_results import ResultAggregationTests


class ScheduledTimerTests(unittest.TestCase):
    def test_weekly_window_is_saturday_at_0400_in_madrid(self):
        timer = (Path(__file__).resolve().parents[1]
                 / "systemd/proxmox-forge-update.timer").read_text(encoding="utf-8")
        self.assertIn("OnCalendar=Sat *-*-* 04:00:00 Europe/Madrid", timer)
        self.assertIn("Persistent=false", timer)
        self.assertNotIn("Persistent=true", timer)


class CheckTimerTests(unittest.TestCase):
    def read_unit(self, name):
        unit = configparser.ConfigParser(interpolation=None)
        unit.optionxform = str
        unit.read(Path(__file__).resolve().parents[1] / "systemd" / name)
        return unit

    def test_check_timer_owns_a_separate_daily_schedule(self):
        timer = self.read_unit("proxmox-forge-check.timer")
        self.assertEqual(timer["Timer"]["Unit"], "proxmox-forge-check.service")
        self.assertEqual(timer["Timer"]["OnCalendar"], "*-*-* 08:00:00 Europe/Madrid")
        self.assertEqual(timer["Timer"]["Persistent"], "false")
        self.assertEqual(timer["Install"]["WantedBy"], "timers.target")
        self.assertNotIn("proxmox-forge-update", str(dict(timer["Timer"])))
        update = self.read_unit("proxmox-forge-update.timer")
        self.assertEqual(update["Timer"]["Unit"], "proxmox-forge-update.service")

    def test_service_is_unattended_oneshot_check_not_an_update(self):
        unit = self.read_unit("proxmox-forge-check.service")
        service = unit["Service"]
        self.assertEqual(service["ExecStart"], "/opt/proxmox-forge/forge check all --notify")
        self.assertEqual(service["Type"], "oneshot")
        self.assertEqual(service["User"], "root")
        self.assertEqual(service["WorkingDirectory"], "/opt/proxmox-forge")
        self.assertEqual(service["TimeoutStartSec"], "0")
        self.assertEqual(service["StandardInput"], "null")
        self.assertEqual(service["StandardOutput"], "journal")
        self.assertEqual(service["StandardError"], "journal")
        self.assertNotIn("Install", unit)
        self.assertNotIn("ExecStartPre", service)
        self.assertNotIn("ExecStartPost", service)
        self.assertNotIn("SuccessExitStatus", service)
        self.assertNotIn("Restart", service)
        self.assertIn("network-online.target", unit["Unit"]["Wants"])
        self.assertIn("pve-cluster.service", unit["Unit"]["After"])


class ScheduledUpdateTests(unittest.TestCase):
    setUp = ResultAggregationTests.setUp
    invoke = ResultAggregationTests.invoke
    inventory = staticmethod(ResultAggregationTests.inventory)

    @staticmethod
    def called(calls, kind):
        return [call["args"][0] for call in calls if call["kind"] == kind]

    def test_no_authorized_targets_is_fail_closed_even_when_manual_scopes_enabled(self):
        result, calls = self.invoke("scheduled", FORGE_TEST_SCHEDULED_HOST="false",
                                    FORGE_TEST_SCHEDULED_LXC="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no authorized targets", result.stderr)
        self.assertEqual(calls, [])
        self.assertNotIn("Forge final results", result.stdout)

    def test_only_one_authorized_lxc_is_updated(self):
        result, calls = self.invoke("scheduled", FORGE_TEST_SCHEDULED_LXC="111")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.called(calls, "lxc"), ["111"])
        self.assertEqual(self.called(calls, "space"), ["111"])
        self.assertEqual(self.called(calls, "memory"), ["111"])
        self.assertEqual(self.called(calls, "host"), [])
        rows = self.inventory(result)
        self.assertEqual(
            [(row["vmid"], row["status"], row["reason"]) for row in rows],
            [("111", "OK", "completed")],
        )
        self.assertEqual(result.stdout.count("Forge final results"), 1)
        self.assertIn("Totals: targets=1 selected=1 attempted=1 "
                      "OK=1 ERROR=0 SKIPPED=0 NOT_RUN=0", result.stdout)
        self.assertIn("Overall result: SUCCESS", result.stdout)

    def test_scheduled_selection_stays_within_authorized_scope(self):
        result, calls = self.invoke(
            "scheduled", FORGE_TEST_UPDATE_HOST="false",
            FORGE_TEST_UPDATE_STOPPED_LXC="true",
            FORGE_TEST_STOPPED_VMIDS="111",
            FORGE_TEST_SCHEDULED_HOST="true",
            FORGE_TEST_SCHEDULED_LXC="115,100",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c["kind"] for c in calls].count("host"), 1)
        self.assertEqual(self.called(calls, "lxc"), ["100", "115"])
        self.assertEqual(
            [(r["vmid"], r["status"]) for r in self.inventory(result)],
            [("HOST", "OK"), ("100", "OK"), ("115", "OK")],
        )

    def test_host_only_does_not_select_manual_running_guest_scope(self):
        result, calls = self.invoke("scheduled", FORGE_TEST_SCHEDULED_HOST="true",
                                    FORGE_TEST_SCHEDULED_LXC="")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len([c for c in calls if c["kind"] == "host"]), 1)
        self.assertEqual(self.called(calls, "lxc"), [])
        rows = self.inventory(result)
        self.assertEqual([(r["vmid"], r["status"]) for r in rows],
                         [("HOST", "OK")])
        self.assertEqual(calls[0]["kind"], "inventory")
        self.assertIn("Totals: targets=1 selected=1 attempted=1 "
                      "OK=1 ERROR=0 SKIPPED=0 NOT_RUN=0", result.stdout)

    def test_exclude_overrides_authorization(self):
        result, calls = self.invoke("scheduled", FORGE_TEST_SCHEDULED_LXC="100,111",
                                    FORGE_TEST_EXCLUDE="guest111")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.called(calls, "lxc"), ["100"])
        rows = self.inventory(result)
        self.assertEqual([(r["vmid"], r["status"], r["reason"]) for r in rows],
                         [("100", "OK", "completed"), ("111", "SKIPPED", "excluded")])

    def test_stopped_policy_disabled_and_templates_never_start(self):
        result, calls = self.invoke(
            "scheduled", FORGE_TEST_SCHEDULED_LXC="100,111,115",
            FORGE_TEST_VMIDS="115",
            FORGE_TEST_INVENTORY_VMIDS="100,111,115",
            FORGE_TEST_STOPPED_VMIDS="100", FORGE_TEST_TEMPLATE_VMIDS="111",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.called(calls, "lxc"), ["115"])
        self.assertEqual(
            [(r["vmid"], r["reason"]) for r in self.inventory(result)],
            [("100", "stopped"), ("111", "template"), ("115", "completed")],
        )

    def test_enabled_stopped_policy_never_widens_scheduled_authorization(self):
        result, calls = self.invoke(
            "scheduled", FORGE_TEST_SCHEDULED_LXC="100,115",
            FORGE_TEST_UPDATE_STOPPED_LXC="true",
            FORGE_TEST_STOPPED_VMIDS="100,111",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.called(calls, "lxc"), ["100", "115"])
        self.assertEqual(self.called(calls, "space"), ["115"])
        self.assertEqual(self.called(calls, "memory"), ["115"])
        rows = self.inventory(result)
        self.assertEqual([(r["vmid"], r["status"]) for r in rows],
                         [("100", "OK"), ("115", "OK")])

    def test_stale_authorized_vmid_blocks_before_mutation(self):
        result, calls = self.invoke("scheduled", FORGE_TEST_SCHEDULED_HOST="true",
                                    FORGE_TEST_SCHEDULED_LXC="111,999")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("authorized scheduled LXC 999 does not exist", result.stderr)
        self.assertEqual([c["kind"] for c in calls], ["inventory"])

    def test_preflight_fails_before_host_or_lxc_changes(self):
        result, calls = self.invoke("scheduled", FORGE_TEST_SCHEDULED_HOST="true",
                                    FORGE_TEST_SCHEDULED_LXC="111",
                                    FORGE_TEST_LOW_SPACE_VMID="111")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.called(calls, "host"), [])
        self.assertEqual(self.called(calls, "lxc"), [])
        self.assertEqual(
            [(r["vmid"], r["status"]) for r in self.inventory(result)],
            [("HOST", "NOT_RUN"), ("111", "NOT_RUN")],
        )
        self.assertIn("result_global status=FAILED targets=2 selected=2 attempted=0 "
                      "succeeded=0 failed=0 skipped=0 not_run=2", result.stdout)
        self.assertIn("Failed and blocked targets (2):", result.stdout)

    def test_failed_authorized_guest_keeps_original_result_and_continues(self):
        result, calls = self.invoke(
            "scheduled", FORGE_TEST_SCHEDULED_LXC="100,111",
            FORGE_TEST_LXC_CODES='{"100":42}',
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.called(calls, "lxc"), ["100", "111"])
        rows = self.inventory(result)
        self.assertEqual(
            [(r["vmid"], r["status"]) for r in rows],
            [("100", "ERROR"), ("111", "OK")],
        )
        self.assertIn("Failed and blocked targets (1):", result.stdout)
        self.assertIn("Overall result: PARTIAL", result.stdout)


if __name__ == "__main__":
    unittest.main()
