"""Mechanism-based Git and release evidence, with no updater execution."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "lib/applications"), *sys.path]):
    import git_releases
    import mechanisms

    spec = importlib.util.spec_from_file_location(
        "forge_git_application_releases", ROOT / "lib/applications/releases.py")
    releases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(releases)


OLD = "a" * 40
NEW = "b" * 40
ANNOTATION = "c" * 40
DIRECT = """update_script() {
  header_info
  git -C /opt/example pull https://github.com/org/project.git refs/tags/v2.0
}
"""
DELEGATED = """update_script() {
  header_info
  run_os_update
}
update_deb_based() {
  ensure_dependencies git
  apt_update_safe
  $STD apt upgrade -y
  if [[ -d /opt/example ]]; then
    sleep 2
    cd /opt/example/src
    $STD ./manage.sh update -y
    $STD ./manage.sh start
  fi
}
update_alpine() {
  apk upgrade
}
"""
LOCAL = """#!/bin/bash
refresh_components() {
  verify_dependencies
  version=$($venv_python -c "import json; import urllib.request; data = urllib.request.urlopen('https://api.github.com/repos/org/project/releases/latest').read(); result = json.loads(data);print(result['tag_name'])")
  if [ "$confirmed" = "Y" ]; then
    { date; git stash; git pull https://github.com/org/project.git $version --force; } >> ./log/update.txt
    if ! ./manage.sh install; then
      report_error
      return 1
    fi
  fi
}
if [ "$1" = "start" ]; then
  start_service
elif [ "$1" = "update" ]; then
  refresh_components
fi
"""


def responses(args, *, head=OLD, tags="v1.0", local=LOCAL,
              origin="https://github.com/org/project.git", os_release="ID=debian", ancestor=False):
    """Respond only to the allowed read-only guest operations."""
    if args[:2] == ("sh", "-c"):
        return os_release
    if args[:2] == ("test", "-d"):
        return ""
    if args[:2] == ("head", "-c"):
        return local
    if args[:3] == ("env", "GIT_OPTIONAL_LOCKS=0", "GIT_NO_LAZY_FETCH=1"):
        args = args[3:]
    if args[:2] == ("git", "-C"):
        if args[3:] == ("rev-parse", "--show-toplevel"):
            return "/opt/example"
        if args[3:] == ("remote", "get-url", "origin"):
            return origin
        if args[3:] == ("rev-parse", "--verify", "HEAD"):
            return head
        if args[3:] == ("tag", "--points-at", "HEAD"):
            return tags
        if args[3:5] == ("merge-base", "--is-ancestor"):
            if ancestor:
                return ""
            raise subprocess.CalledProcessError(1, args)
    if args[0] == "env" and "ls-remote" in args:
        if "refs/tags/v1.0" in args:
            return f"{OLD}\trefs/tags/v1.0"
        if "refs/tags/v2.0" in args:
            return f"{ANNOTATION}\trefs/tags/v2.0\n{NEW}\trefs/tags/v2.0^{{}}"
    raise AssertionError(f"Unexpected guest operation: {args}")


class GitMechanismTests(unittest.TestCase):
    def observe(self, script, *, report=False, **kwargs):
        observation, candidate = {}, {}
        with patch.object(releases, "guest", side_effect=lambda vmid, *args, **kw: responses(args, **kwargs)) as guest, \
                patch.object(releases, "latest", return_value="v2.0") as latest:
            state = releases.inspect("111", "unrelated-slug", releases.CURRENT, observation,
                                     script=script, candidate=candidate, report=report)
        return state, observation, candidate, guest, latest

    def test_literal_tag_advisory_and_annotated_commit(self):
        state, observed, candidate, guest, latest = self.observe(DIRECT)
        self.assertEqual(state, releases.PENDING)
        self.assertEqual(observed, {"kind": "probe", "version": "v1.0"})
        self.assertEqual(candidate, {"version": "v2.0"})
        latest.assert_not_called()
        self.assertEqual(sum("ls-remote" in call.args for call in guest.call_args_list), 2)
        state, observed, candidate, guest, latest = self.observe(DIRECT, head=NEW, tags="v2.0")
        self.assertEqual(state, releases.CURRENT)
        self.assertEqual(observed["version"], "v2.0")
        self.assertEqual(candidate, {})
        self.assertEqual(sum("ls-remote" in call.args for call in guest.call_args_list), 1)

    def test_delegate_is_not_tied_to_application_or_exact_body(self):
        evidence = mechanisms.identify("independent-name", DELEGATED)
        self.assertTrue(evidence.requires_apt)
        self.assertTrue(evidence.git.debian_dispatch)
        for local in (LOCAL, LOCAL.replace("report_error", "new_error_handler")):
            state, observed, candidate, guest, latest = self.observe(DELEGATED, local=local)
            self.assertEqual(state, releases.PENDING)
            self.assertEqual(observed["version"], "v1.0")
            self.assertEqual(candidate, {"version": "v2.0"})
            latest.assert_called_once_with("org/project", "")
            self.assertIn("/opt/example/src/manage.sh", guest.call_args_list[2].args)

    def test_matching_git_does_not_hide_unverified_maintenance(self):
        for script in (DELEGATED, DIRECT.replace("header_info", "header_info\n  migrate_database")):
            state, observed, candidate, _, _ = self.observe(script, head=NEW, tags="v2.0")
            self.assertEqual(state, releases.UNKNOWN)
            self.assertEqual(observed["version"], "v2.0")
            self.assertEqual(candidate, {})

    def test_report_equal_verified_checkout_is_current_despite_maintenance(self):
        for script in (DELEGATED, DIRECT.replace("header_info", "header_info\n  migrate_database")):
            state, observed, candidate, _, _ = self.observe(
                script, report=True, head=NEW, tags="v2.0")
            self.assertEqual((state, observed["version"], candidate),
                             (releases.CURRENT, "v2.0", {}))
            state, observed, candidate, _, _ = self.observe(
                script, report=True, head="d" * 40, tags="")
            self.assertEqual((state, observed["version"], candidate),
                             (releases.UNKNOWN, "-", {}))

    def test_unverified_head_never_becomes_a_version_transition(self):
        state, observed, candidate, _, _ = self.observe(DELEGATED, head="d" * 40, tags="")
        self.assertEqual(state, releases.UNKNOWN)
        self.assertEqual(observed["version"], "-")
        self.assertEqual(candidate, {})
        state, observed, candidate, _, _ = self.observe(DELEGATED, head="d" * 40, tags="", ancestor=True)
        self.assertEqual(state, releases.PENDING)
        self.assertEqual(observed["version"], "-")
        self.assertEqual(candidate, {})
        state, observed, _, _, _ = self.observe(DELEGATED, head=NEW, tags="")
        self.assertEqual(state, releases.UNKNOWN)
        self.assertEqual(observed["version"], "v2.0")

    def test_installed_version_reuses_verified_tag_without_latest_request(self):
        with patch.object(releases, "guest", side_effect=lambda vmid, *args, **kw: responses(args)), \
                patch.object(releases, "latest") as latest:
            self.assertEqual(releases.installed_version("111", "independent-name", DELEGATED), "v1.0")
            latest.assert_not_called()

    def test_different_distribution_or_unrecognized_delegate_is_unknown(self):
        for kwargs in ({"os_release": "ID=alpine"}, {"local": LOCAL.replace("elif [ \"$1\" = \"update\" ]; then", "elif other_condition; then")},
                       {"local": LOCAL.replace("releases/latest", "releases/tags/v3.0")},
                       {"local": LOCAL.replace("org/project.git", "org/other.git")},
                       {"local": LOCAL.replace('if [ "$confirmed"', 'version=v3.0\n  if [ "$confirmed"')}):
            with self.subTest(kwargs=kwargs):
                state, observed, candidate, guest, latest = self.observe(DELEGATED, **kwargs)
                self.assertEqual(state, releases.UNKNOWN)
                self.assertEqual(observed["version"], "-")
                self.assertEqual(candidate, {})
                latest.assert_not_called()
                self.assertFalse(any("ls-remote" in call.args for call in guest.call_args_list))

    def test_report_matching_untagged_head_with_different_origin(self):
        for origin in ("https://github.com/old-owner/project.git",
                       "https://github.com/org/other.git", "ext::untrusted", ""):
            with self.subTest(origin=origin):
                state, observed, candidate, guest, _ = self.observe(
                    DELEGATED, report=True, head=NEW, tags="", origin=origin)
                self.assertEqual((state, observed["version"], candidate),
                                 (releases.CURRENT, "v2.0", {}))
                self.assertFalse(any("get-url" in call.args for call in guest.call_args_list))
                remote, = [call for call in guest.call_args_list if "ls-remote" in call.args]
                self.assertIn("https://github.com/org/project.git", remote.args)
                state, observed, candidate, _, _ = self.observe(
                    DELEGATED, head=NEW, tags="", origin=origin)
                self.assertEqual((state, observed["version"], candidate),
                                 (releases.UNKNOWN, "v2.0", {}))

    def test_different_origin_requires_remote_commit_evidence(self):
        origin = "https://github.com/old-owner/project.git"
        state, observed, candidate, _, _ = self.observe(
            DELEGATED, report=True, head=OLD, tags="v1.0", origin=origin)
        self.assertEqual((state, observed["version"], candidate),
                         (releases.PENDING, "v1.0", {"version": "v2.0"}))
        for tags in ("", "v1.0", "v2.0"):
            state, observed, candidate, _, _ = self.observe(
                DELEGATED, report=True, head="d" * 40, tags=tags, origin=origin)
            self.assertEqual((state, observed["version"], candidate),
                             (releases.UNKNOWN, "-", {}))
        with patch.object(releases, "guest", side_effect=lambda vmid, *args, **kw: responses(args, origin=origin)), \
                patch.object(releases, "latest") as latest:
            self.assertEqual(releases.installed_version("111", "independent-name", DELEGATED), "v1.0")
            latest.assert_not_called()

    def test_failed_or_ambiguous_remote_references_are_not_current(self):
        target = git_releases.GitTarget("/opt/example", "org/project", "v2.0")
        for bad in (f"{NEW}\trefs/tags/v2.0^{{}}", f"{NEW}\trefs/tags/v2.0\n{OLD}\trefs/tags/v2.0",
                    f"{NEW}\trefs/tags/v2.0\n{NEW}\trefs/heads/v2.0", "invalid"):
            with patch.object(releases, "guest", return_value=bad):
                with self.assertRaises(ValueError):
                    git_releases.remote_commit("111", target, "v2.0", releases.guest, unqualified=True)

    def test_verified_local_version_survives_failed_latest(self):
        observed = {}
        with patch.object(releases, "guest", side_effect=lambda vmid, *args, **kw: responses(args)), \
                patch.object(releases, "latest", side_effect=subprocess.TimeoutExpired("curl", 10)):
            with self.assertRaises(subprocess.TimeoutExpired):
                releases.inspect("111", "sample", observation=observed, script=DELEGATED)
        self.assertEqual(observed, {"kind": "probe", "version": "v1.0"})

    def test_ambiguous_marker_does_not_trigger_false_pending(self):
        definition = ('if check_for_gh_release "sample" "org/one"; then\n'
                      'if check_for_gh_release "Sample" "org/two"; then')
        observed, candidate = {}, {}
        with patch.object(releases, "marker") as marker, patch.object(releases, "latest") as latest:
            self.assertEqual(releases.inspect("111", "sample", observation=observed,
                                             script=definition, candidate=candidate), releases.UNKNOWN)
            self.assertEqual(observed, {"kind": "marker", "version": "-"})
            self.assertEqual(candidate, {})
            marker.assert_not_called()
            latest.assert_not_called()

    def test_unrecognized_git_commands_cannot_establish_noop(self):
        for script in (DIRECT.replace("refs/tags/v2.0", "main"),
                       DIRECT.replace("git -C", "printf '; git -C").replace("refs/tags/v2.0", "refs/tags/v2.0;'"),
                       DIRECT.replace("refs/tags/v2.0", "refs/tags/v2.0\n  git pull origin main")):
            with patch.object(releases, "guest") as guest:
                self.assertEqual(releases.inspect("111", "sample", script=script), releases.UNKNOWN)
                guest.assert_not_called()
