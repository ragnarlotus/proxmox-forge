"""DET05: mechanism-based npm application and source-project evidence."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "lib/applications"), *sys.path]):
    import mechanisms
    import node_packages

    spec = importlib.util.spec_from_file_location(
        "forge_node_application_releases", ROOT / "lib/applications/releases.py")
    releases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(releases)


def body(*lines):
    return "update_script() {\n" + "\n".join(lines) + "\n}\n"


def installed(name="sample", version="1.2.3", **fields):
    return {"name": name, "version": version,
            "path": "/usr/local/lib/node_modules/" + name, **fields}


def listing(*rows):
    return json.dumps({"dependencies": {row["name"]: row for row in rows}})


def outdated(name="sample", current="1.2.3", wanted="2.0.0", **fields):
    return {name: {"current": current, "wanted": wanted, "latest": wanted,
                   "location": "/usr/local/lib/node_modules/" + name, **fields}}


def exit_one(data, stderr=""):
    return subprocess.CalledProcessError(1, ["npm", "outdated"], output=json.dumps(data), stderr=stderr)


NPM = body('header_info', 'NODE_VERSION="24" setup_nodejs',
           '$STD npm install -g sample@latest --force')
PROJECT = body("cd /opt/sample", "$STD pnpm install --force", "$STD pnpm build")
RELEASE_PROJECT = body('if check_for_gh_release "sample" "org/sample"; then',
                       "cd /opt/sample", "$STD pnpm install --force", "fi")


class NodeApplicationDetectionTests(unittest.TestCase):
    def inspect(self, script, responses, slug="sample", *, report=False):
        observed, candidate = {}, {}
        with patch.object(releases, "guest", side_effect=responses) as guest:
            result = releases.inspect("111", slug, observation=observed, script=script,
                                      candidate=candidate, report=report)
        return result, observed, candidate, guest.call_args_list

    def test_literal_global_npm_operations_and_real_exit_one_contract(self):
        for command in ("npm install -g sample@latest --force",
                        "$STD npm i --global sample",
                        "/usr/bin/npm -g update sample",
                        "npm install --global @org/sample@latest"):
            name = "@org/sample" if "@org" in command else "sample"
            with self.subTest(command=command):
                result, observed, candidate, calls = self.inspect(
                    body(command), [listing(installed(name)), exit_one(outdated(name))])
                self.assertEqual((result, observed, candidate), (
                    releases.PENDING, {"kind": "probe", "version": "1.2.3"}, {"version": "2.0.0"}))
                self.assertEqual(len(calls), 2)
                for call, operation in zip(calls, ("ls", "outdated")):
                    args = call.args
                    self.assertEqual(args[:3], ("111", "sh", "-c"))
                    self.assertIn("mktemp -d", args[3])
                    self.assertIn("--ignore-scripts", args[3])
                    self.assertIn('trap', args[3])
                    self.assertIn(operation, args)
                    self.assertEqual(args[-2:], ("--", name))
                    self.assertEqual(call.kwargs["timeout"], 55)
                self.assertIn("--offline", calls[0].args)
                self.assertNotIn("--offline", calls[1].args)

    def test_targeted_multiple_packages_reuse_one_listing_and_one_query(self):
        script = body("npm install -g sample@latest helper@latest")
        result, observed, candidate, calls = self.inspect(
            script, [listing(installed(), installed("helper", "3.0.0"), installed("extra")),
                     exit_one(outdated("helper", "3.0.0", "4.0.0"))])
        self.assertEqual(result, releases.PENDING)
        self.assertEqual(observed, {"kind": "probe", "version": "1.2.3"})
        self.assertEqual(candidate, {})
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[-1].args[-3:], ("--", "sample", "helper"))

    def test_failure_empty_current_downgrade_and_prerelease_stay_indeterminate(self):
        for response in ("{}", exit_one({"error": {"code": "E404"}}),
                         exit_one(outdated(), "npm error E404"),
                         exit_one(outdated(wanted="1.0.0")),
                         exit_one(outdated(wanted="2.0.0-rc.1")),
                         exit_one(outdated(current="1.0.0")),
                         exit_one(outdated(location="/other/node_modules/sample")),
                         exit_one(outdated(latest="3.0.0")),
                         exit_one(outdated("other")), "{broken",
                         subprocess.TimeoutExpired("npm", 55)):
            with self.subTest(response=response):
                result, observed, candidate, _ = self.inspect(NPM, [listing(installed()), response])
                self.assertEqual(result, releases.UNKNOWN)
                self.assertEqual(observed, {"kind": "probe", "version": "1.2.3"})
                self.assertEqual(candidate, {})

    def test_report_requires_explicit_registry_equality_not_empty_outdated(self):
        for response, expected in ((json.dumps("1.2.3"), releases.CURRENT),
                                   (json.dumps("2.0.0"), releases.UNKNOWN),
                                   ("[]", releases.UNKNOWN), ("null", releases.UNKNOWN),
                                   (subprocess.CalledProcessError(1, ["npm", "view"]), releases.UNKNOWN)):
            result, observed, candidate, calls = self.inspect(
                NPM, [listing(installed()), "{}", response], report=True)
            self.assertEqual((result, observed["version"], candidate),
                             (expected, "1.2.3", {}))
            self.assertEqual(calls[-1].args[-5:], ("view", "--json", "--", "sample@latest", "version"))
        result, _, _, calls = self.inspect(NPM, [listing(installed()), "{}"])
        self.assertEqual(result, releases.UNKNOWN)
        self.assertEqual(len(calls), 2)

    def test_report_compares_source_version_even_if_marker_is_missing(self):
        script = body('NODE_VERSION="24" setup_nodejs',
                      'if check_for_gh_release "sample" "org/sample"; then',
                      "cd /opt/sample", "npm ci", "fi")
        self.assertTrue(mechanisms.identify("sample", script).unsupported)
        for marker, remote, expected in (("1.2.3", "v1.2.3", releases.CURRENT),
                                        (ValueError("missing"), "v1.2.3", releases.CURRENT),
                                        (ValueError("missing"), "v2.0.0", releases.PENDING),
                                        ("pending", "v1.2.3", releases.UNKNOWN),
                                        ("1.2.3", ValueError("offline"), releases.UNKNOWN)):
            manifest = json.dumps({"name": "sample", "version": "1.2.3"})
            responses = [manifest] if isinstance(marker, ValueError) else []
            with patch.object(releases, "marker", side_effect=[marker]), \
                    patch.object(releases, "latest", side_effect=[remote]) as latest:
                result, observed, candidate, calls = self.inspect(script, responses, report=True)
                self.assertEqual(result, expected)
                self.assertEqual(observed["version"], "-" if marker == "pending" else "1.2.3")
                self.assertEqual(candidate, {"version": "v2.0.0"} if expected == releases.PENDING else {})
                self.assertEqual(len(calls), len(responses))
                self.assertEqual(latest.call_count, 0 if marker == "pending" else 1)
        with patch.object(releases, "marker", return_value="1.2.3"), \
                patch.object(releases, "latest", return_value="v1.2.3"):
            result, _, _, _ = self.inspect(script, [])
            self.assertEqual(result, releases.UNKNOWN)

    def test_installed_identity_and_registry_origin_are_verified(self):
        for row in (installed(name="other"), installed(invalid=True),
                    installed(path="/wrong/path"), installed(version="garbage")):
            result, observed, candidate, calls = self.inspect(NPM, [listing(row)])
            self.assertEqual((result, observed, candidate), (
                releases.UNKNOWN, {"kind": "probe", "version": "-"}, {}))
            self.assertEqual(len(calls), 1)
        for row in (installed(resolved="file:../../../src"), installed(resolved="git+https://example.test/x")):
            result, observed, candidate, calls = self.inspect(NPM, [listing(row)])
            self.assertEqual((result, observed, candidate), (
                releases.UNKNOWN, {"kind": "probe", "version": "1.2.3"}, {}))
            self.assertEqual(len(calls), 1)

    def test_unsupported_npm_paths_pins_sources_and_shell_context(self):
        for lines in (
                ("npm install -g sample@1.2.3",), ("npm install -g sample@next",),
                ("npm install -g sample@^1.0.0",), ("npm install -g https://example.test/sample.tgz",),
                ("npm install -g sample --registry https://example.test",),
                ("npm --prefix /opt/other install -g sample",), ("npm update -g",),
                ("npm update sample",), ("npm install -g \"$NAME\"",),
                ("npm install -g sample && systemctl restart sample",),
                ("npm install -g sample#not-a-comment",),
                ("export PATH=/opt/other/bin:$PATH", "npm install -g sample"),
                ("npm config set registry https://example.test", "npm install -g sample"),
                ("if test -x /usr/bin/other; then", "npm install -g sample", "fi"),
                ("npm install -g sample", "/opt/other/bin/npm install -g sample")):
            with self.subTest(lines=lines):
                script = body(*lines)
                self.assertFalse(mechanisms.identify("sample", script).node.targets)
                result, observed, candidate, calls = self.inspect(script, [])
                self.assertEqual(result, releases.UNKNOWN)
                self.assertEqual(candidate, {})
                self.assertEqual(calls, [])

    def test_primary_release_and_independent_npm_component(self):
        script = RELEASE_PROJECT.replace("\n}\n", "\nnpm update -g helper\n}\n")
        with patch.object(releases, "marker", return_value="1.2.3"), \
                patch.object(releases, "latest", return_value="v1.2.3"):
            result, observed, candidate, calls = self.inspect(
                script, [listing(installed("helper")), exit_one(outdated("helper"))])
        self.assertEqual((result, observed, candidate), (
            releases.PENDING, {"kind": "marker", "version": "1.2.3"}, {}))
        self.assertEqual(len(calls), 2)
        with patch.object(releases, "marker", return_value="1.2.3"), \
                patch.object(releases, "latest", return_value="v1.2.3"):
            result, _, _, calls = self.inspect(script, [listing(installed("helper")), "{}"])
            self.assertEqual(result, releases.UNKNOWN)
            self.assertEqual(len(calls), 2)

    def test_source_project_reads_own_manifest_not_registry_dependencies(self):
        manifest = json.dumps({"name": "@org/sample", "version": "1.2.3"})
        for script in (PROJECT, body("cd /opt/sample", "npm ci"), body("cd /opt/sample", "yarn install")):
            result, observed, candidate, calls = self.inspect(script, [manifest])
            self.assertEqual((result, observed, candidate), (
                releases.UNKNOWN, {"kind": "probe", "version": "1.2.3"}, {}))
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0].args, ("111", "head", "-c", "262145", "--", "/opt/sample/package.json"))
        for manifest in ('{"name":"dependency","version":"2.0.0"}',
                         '{"name":"sample","version":"bad"}',
                         '{"name":"sample","version":"1.0.0","version":"2.0.0"}'):
            _, observed, candidate, _ = self.inspect(PROJECT, [manifest])
            self.assertEqual(observed, {"kind": "probe", "version": "-"})
            self.assertEqual(candidate, {})
        ambiguous = PROJECT.replace("\n}\n", "\ncd /opt/other\nnpm ci\n}\n")
        _, observed, _, _ = self.inspect(ambiguous, [json.dumps({"name":"sample","version":"1.0.0"})] * 2)
        self.assertEqual(observed, {"kind": "probe", "version": "-"})

    def test_release_guard_manifest_only_fallback_and_no_pending_marker_override(self):
        manifest = json.dumps({"name": "sample", "version": "1.2.3"})
        with patch.object(releases, "marker", return_value="1.2.3"), \
                patch.object(releases, "latest", return_value="2.0.0"):
            result, observed, candidate, calls = self.inspect(RELEASE_PROJECT, [])
            self.assertEqual((result, observed, candidate), (
                releases.PENDING, {"kind": "marker", "version": "1.2.3"}, {"version": "2.0.0"}))
            self.assertEqual(calls, [])
        with patch.object(releases, "marker", side_effect=ValueError("missing")):
            result, observed, candidate, calls = self.inspect(RELEASE_PROJECT, [manifest])
            self.assertEqual((result, observed, candidate), (
                releases.UNKNOWN, {"kind": "probe", "version": "1.2.3"}, {}))
            with patch.object(releases, "guest", return_value=manifest) as guest:
                self.assertEqual(releases.installed_version("111", "sample", RELEASE_PROJECT), "1.2.3")
                self.assertEqual(guest.call_count, 1)
        with patch.object(releases, "marker", return_value="pending"):
            result, observed, candidate, calls = self.inspect(RELEASE_PROJECT, [])
            self.assertEqual((result, observed, candidate), (
                releases.UNKNOWN, {"kind": "marker", "version": "-"}, {}))
            self.assertEqual(calls, [])
            with self.assertRaises(ValueError):
                releases.installed_version("111", "sample", RELEASE_PROJECT)

    def test_project_paths_and_heredocs_are_not_guessed(self):
        for script in (
                body("cd /opt/sample", "cd \"$DIR\"", "npm ci"),
                body("cat <<EOF", "cd /opt/sample", "npm ci", "EOF"),
                body("cd /opt/sample", "npm install dependency"),
                body("cd /opt/sample", "yarn install --cwd=/opt/other"),
                body("cd /opt/sample", "if test -f /tmp/nope; then", "npm ci", "fi"),
                body("cd /opt/sample", "npm install -g dependency")):
            self.assertEqual(mechanisms.identify("sample", script).node.projects, ())

    def test_conflicting_python_and_npm_primary_identities_remain_unknown(self):
        script = body("pip install --upgrade sample", "npm install -g sample@latest")
        result, observed, candidate, calls = self.inspect(script, [
            json.dumps([{"name": "sample", "version": "1.0"}]),
            json.dumps([{"name": "sample", "version": "1.0", "latest_version": "2.0",
                         "latest_filetype": "wheel"}]),
            listing(installed()), exit_one(outdated())])
        self.assertEqual((result, observed, candidate), (
            releases.PENDING, {"kind": "probe", "version": "-"}, {}))
        self.assertEqual(len(calls), 4)

    def test_version_only_never_queries_registry(self):
        with patch.object(releases, "guest", return_value=listing(installed())) as guest:
            self.assertEqual(releases.installed_version("111", "sample", NPM), "1.2.3")
            self.assertEqual(guest.call_count, 1)
            self.assertIn("ls", guest.call_args.args)
            self.assertNotIn("outdated", guest.call_args.args)

    def test_cli_report_preserves_existing_observation_contract(self):
        with patch.object(sys, "argv", ["releases.py", "--report", "111", "sample"]), \
                patch.object(sys, "stdin", io.StringIO(NPM)), \
                patch.object(releases, "guest", side_effect=[listing(installed()), exit_one(outdated())]), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(releases.main(), releases.PENDING)
        self.assertEqual(output.getvalue(), "probe 1.2.3\ncandidate 2.0.0\n")


if __name__ == "__main__":
    unittest.main()
