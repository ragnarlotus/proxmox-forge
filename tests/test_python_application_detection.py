"""Mechanism-based pip and uv discovery, with no updater execution."""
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
    import python_packages

    spec = importlib.util.spec_from_file_location(
        "forge_python_application_releases", ROOT / "lib/applications/releases.py")
    releases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(releases)


def body(*lines):
    return "update_script() {\n" + "\n".join(lines) + "\n}\n"


def record(name="sample", version="1.0", **fields):
    return {"name": name, "version": version, **fields}


def listing(*items):
    return json.dumps(items)


def outdated(name="sample", version="1.0", latest="2.0"):
    return record(name, version, latest_version=latest, latest_filetype="wheel")


PIP = body("header_info", "/opt/sample/.venv/bin/python -m pip install --upgrade sample[extra]")
UV_PIP = body('VENV_PATH="/opt/sample/.venv"',
              '$STD uv pip install --python "$VENV_PATH/bin/python" --upgrade sample dep')
TOOL = body(
    "header_info",
    'if [[ -d /opt/legacy ]]; then',
    '  $STD uv tool install --python 3.12 sample-tool[all]',
    '  cat <<EOF >/etc/systemd/system/sample.service',
    '  uv tool install unrelated',
    'EOF',
    '  exit 0',
    'fi',
    'if [[ -x /usr/bin/helper ]]; then',
    '  if check_for_gh_release "helper" "org/helper"; then',
    '    echo updating',
    '  fi',
    'fi',
    'PYTHON_VERSION="3.12" setup_uv',
    'WITH_ARGS=()',
    'if [[ -x /opt/tools/sample-tool/bin/python ]]; then',
    '  while IFS= read -r pkg; do',
    '    WITH_ARGS+=(--with "$pkg")',
    '  done < <(uv pip list --format freeze | cut -d= -f1)',
    'fi',
    'updated=0',
    'for attempt in 1 2; do',
    '  $STD uv tool install --force --python 3.12 "${WITH_ARGS[@]}" sample-tool[all] && { updated=1; break; }',
    '  sleep 10',
    'done',
    '((updated)) || $STD uv tool install --force --python 3.12 "${WITH_ARGS[@]}" sample-tool[all]',
    'systemctl restart sample',
)
RECEIPT = '[tool]\nrequirements = [{ name = "sample-tool", extras = ["all"] }]\n'


def tool_guest(vmid, *args, **kwargs):
    if args[:2] == ("sh", "-c"):
        return "/usr/local/bin/uv"
    if args[:3] == ("/usr/local/bin/uv", "tool", "dir"):
        return "/opt/tool-store"
    if args[:2] == ("head", "-c"):
        assert args[-1] == "/opt/tool-store/sample-tool/uv-receipt.toml"
        return RECEIPT
    if args[0] == "/opt/tool-store/sample-tool/bin/python":
        assert args[1:5] == ("-I", "-S", "-B", "-c")
        return "3.12.8"
    if args[0] == "env" and "list" in args:
        assert "/opt/tool-store/sample-tool/bin/python" in args
        if "--outdated" in args:
            return listing(outdated("sample-tool"))
        return listing(record("sample-tool"), record("dependency", "4.0"))
    raise AssertionError(f"Unexpected guest command: {args}")


class PythonApplicationDetectionTests(unittest.TestCase):
    def test_pip_literal_distribution_uses_actual_environment_and_manager(self):
        for command in ("/opt/sample/.venv/bin/python -m pip", "python3 -m pip", "pip3",
                        "/opt/sample/.venv/bin/pip"):
            script = body(command + " install --upgrade Sample[all]")

            with patch.object(releases, "guest", side_effect=[
                    listing(record("SAMPLE"), record("dependency", "4.0")),
                    listing(outdated("sample"))]) as guest:
                version_observation = releases.inspect("111", "sample", script=script)
                self.assertEqual(version_observation.status, releases.PENDING)
                self.assertEqual(version_observation.installed, "1.0")
                self.assertEqual(version_observation.candidate, "2.0")
                self.assertEqual(guest.call_count, 2)
                for call in guest.call_args_list:
                    self.assertIn(command.split()[0], call.args)
                    self.assertIn("--no-cache-dir", call.args)
                    self.assertIn("list", call.args)
                    self.assertNotIn("install", call.args)
                self.assertEqual(guest.call_args.args[-3:], ("--outdated", "--exclude", "dependency"))

    def test_uv_pip_multiple_distributions_reuse_exact_environment(self):
        evidence = mechanisms.identify("sample", UV_PIP)
        self.assertEqual(evidence.python.primary.package, "sample")
        self.assertFalse(evidence.requires_apt)

        with patch.object(releases, "guest", side_effect=[
                "/usr/local/bin/uv",
                listing(record(), record("dep"), record("unrelated")),
                listing(outdated("dep"), outdated())]) as guest:
            version_observation = releases.inspect("111", "sample", script=UV_PIP)
            self.assertEqual(version_observation.status, releases.PENDING)
            self.assertEqual(version_observation.candidate, "2.0")
            self.assertEqual(version_observation.installed, "1.0")
            self.assertEqual(guest.call_count, 3)
            self.assertIn("/opt/sample/.venv/bin/python", guest.call_args.args)
            self.assertEqual(guest.call_args.args[-3:], ("--outdated", "--exclude", "unrelated"))

    def test_uv_tool_with_retry_and_optional_release_uses_tool_identity(self):
        evidence = mechanisms.identify("sampletool", TOOL)
        self.assertEqual(len(evidence.python.targets), 1)
        self.assertEqual(evidence.python.primary.package, "sample-tool")
        self.assertIsNone(evidence.primary_marker)
        for marker_version in ("1.0", "0.9"):
            with patch.object(releases, "guest", side_effect=tool_guest) as guest, \
                    patch.object(releases, "marker", return_value=marker_version), \
                    patch.object(releases, "latest", return_value="1.0"):

                version_observation = releases.inspect("111", "sampletool", script=TOOL)
                self.assertEqual(version_observation.status, releases.PENDING)
                self.assertEqual(version_observation.installed, "1.0")
                self.assertEqual(version_observation.candidate, "2.0")
                self.assertEqual(sum("list" in call.args for call in guest.call_args_list), 2)
                self.assertNotIn("install", guest.call_args.args)
                self.assertIn("--no-python-downloads", guest.call_args.args)

    def test_uv_missing_preserves_installed_metadata_without_installing_manager(self):
        with patch.object(releases, "guest", side_effect=[
                "missing", "/root/.local/share/uv/tools", RECEIPT, listing(record("sample-tool"))]) as guest, \
                patch.object(releases, "marker", side_effect=ValueError("not installed")):
            version_observation = releases.inspect("111", "sampletool", script=TOOL)
            self.assertEqual(version_observation.status, releases.UNKNOWN)
            self.assertEqual(version_observation.installed, "1.0")
            self.assertEqual(version_observation.candidate, "-")
            self.assertEqual(guest.call_args.args[1:6], ("/root/.local/share/uv/tools/sample-tool/bin/python",
                                                       "-I", "-S", "-B", "-c"))
            self.assertIn("importlib.metadata", guest.call_args.args[-1])
            self.assertEqual(guest.call_count, 4)

    def test_installed_version_only_never_queries_registry(self):
        with patch.object(releases, "guest", side_effect=tool_guest) as guest, \
                patch.object(releases, "latest") as latest, patch.object(releases, "marker") as marker:
            self.assertEqual(releases.installed_version("111", "sampletool", TOOL), "1.0")
            self.assertEqual(guest.call_count, 4)
            self.assertIn("--offline", guest.call_args.args)
            self.assertNotIn("--outdated", guest.call_args.args)
            latest.assert_not_called()
            marker.assert_not_called()

    def test_empty_failed_and_malformed_candidate_retains_installed_version(self):
        for result in ("[]", "broken", listing(outdated(version="0.9")),
                       listing(outdated(name="unrelated")), listing(outdated(latest="1.0")),
                       listing(record(latest_version="2.0")),
                       subprocess.CalledProcessError(1, ["pip"])):
            with self.subTest(result=result), patch.object(releases, "guest",
                    side_effect=[listing(record()), result, "[]"]):

                version_observation = releases.inspect("111", "sample", script=PIP)
                self.assertEqual(version_observation.status, releases.UNKNOWN)
                self.assertEqual(version_observation.installed, "1.0")
                self.assertEqual(version_observation.candidate, "-")

    def test_confirms_pip_equality_only_with_affirmative_index_evidence(self):
        for result, expected in ((listing(record()), releases.CURRENT),
                                 ("[]", releases.UNKNOWN),
                                 (listing(record(version="0.9")), releases.UNKNOWN),
                                 (listing(record(name="unrelated")), releases.UNKNOWN),
                                 (subprocess.CalledProcessError(1, ["pip"]), releases.UNKNOWN)):

            with patch.object(releases, "guest", side_effect=[listing(record()), "[]", result]) as guest:
                version_observation = releases.inspect("111", "sample", script=PIP)
                self.assertEqual(version_observation.status, expected)
                self.assertEqual(version_observation.installed, "1.0")
                self.assertEqual(version_observation.candidate, "-")
                self.assertIn("--uptodate", guest.call_args.args)
    def assert_uv_resolver(self, call, package, interpreter):
        self.assertEqual(call.args[:6], ("111", "sh", "-c",
                         'package=$1; shift; printf "%s\\n" "$package" | "$@"', "_", package))
        self.assertEqual(call.args[6:], (
            "env", "UV_KEYRING_PROVIDER=disabled", "/usr/local/bin/uv", "pip", "compile",
            "--python", interpreter, "--no-python-downloads", "--no-cache",
            "--color", "never", "-", "--no-deps", "--no-build", "--no-header", "--no-annotate"))
        self.assertEqual(call.kwargs, {"timeout": 90})

    def test_uv_pip_requires_one_matching_resolved_pin(self):
        for response, expected in (
                ("sample==1.0", releases.CURRENT),
                ("SAMPLE==1.0", releases.CURRENT),
                ("sample==2.0", releases.UNKNOWN),
                ("sample==0.9", releases.UNKNOWN),
                ("another==1.0", releases.UNKNOWN),
                ("sample==1.0\nother==2.0", releases.UNKNOWN),
                ("sample==1.0\nsample==1.0", releases.UNKNOWN),
                ("sample @ https://example.invalid/sample.whl", releases.UNKNOWN),
                ("sample==garbage", releases.UNKNOWN),
                ("", releases.UNKNOWN),
                (subprocess.CalledProcessError(1, ["uv", "pip", "compile"]), releases.UNKNOWN),
                (subprocess.TimeoutExpired("uv", 90), releases.UNKNOWN)):
            with self.subTest(response=response), patch.object(releases, "guest", side_effect=[
                    "/usr/local/bin/uv", listing(record()), "[]", response]) as guest:
                result = releases.inspect("111", "sample", script=UV_PIP)
                self.assertEqual(result, releases.VersionObservation(
                    expected, "1.0", "1.0" if expected == releases.CURRENT else "-"))
                self.assertEqual(guest.call_count, 4)
                self.assert_uv_resolver(guest.call_args, "sample", "/opt/sample/.venv/bin/python")

    def test_uv_tool_current_uses_verified_tool_receipt_and_interpreter(self):
        receipt = ('[tool]\nrequirements = ['
                   '{name="sample-tool", extras=["all"]}, {name="dependency"}]\n'
                   'python="3.12"\n')
        script = body("uv tool install --force --python 3.12 sample-tool[all]")
        with patch.object(releases, "guest", side_effect=[
                "/usr/local/bin/uv", "/opt/tool-store", receipt, "3.12.16",
                listing(record("sample-tool", "1.2.3"), record("dependency", "4.0")),
                "[]", "sample-tool==1.2.3"]) as guest:
            result = releases.inspect("111", "sampletool", script=script)
            self.assertEqual(result, releases.VersionObservation(releases.CURRENT, "1.2.3", "1.2.3"))
            self.assertEqual(guest.call_count, 7)
            self.assertEqual(guest.call_args_list[-2].args[-3:], ("--outdated", "--exclude", "dependency"))
            self.assert_uv_resolver(guest.call_args, "sample-tool", "/opt/tool-store/sample-tool/bin/python")

    def test_uv_secondary_pending_does_not_override_primary_equality(self):
        for response, available in (("sample==1.0", "1.0"), ("sample==2.0", "-"),
                                    (subprocess.TimeoutExpired("uv", 90), "-")):
            with self.subTest(response=response), patch.object(releases, "guest", side_effect=[
                    "/usr/local/bin/uv", listing(record(), record("dep")),
                    listing(outdated("dep")), response]) as guest:
                result = releases.inspect("111", "sample", script=UV_PIP)
                self.assertEqual(result, releases.VersionObservation(releases.PENDING, "1.0", available))
                self.assertEqual(result.candidate, "-")
                self.assertEqual(guest.call_count, 4)

    def test_uv_resolver_not_used_for_failed_or_conflicting_outdated_metadata(self):
        for response in ("broken", listing(outdated("other")), listing(outdated(version="0.9")),
                         subprocess.CalledProcessError(1, ["uv", "pip", "list"])):
            with self.subTest(response=response), patch.object(releases, "guest", side_effect=[
                    "/usr/local/bin/uv", listing(record()), response]) as guest:
                result = releases.inspect("111", "sample", script=UV_PIP)
                self.assertEqual(result, releases.VersionObservation(installed="1.0"))
                self.assertEqual(guest.call_count, 3)
                self.assertIn("--outdated", guest.call_args.args)
        with patch.object(releases, "guest", side_effect=[
                "/usr/local/bin/uv", listing(record(editable_project_location="/opt/src"))]) as guest:
            result = releases.inspect("111", "sample", script=UV_PIP)
            self.assertEqual(result, releases.VersionObservation(installed="1.0"))
            self.assertEqual(guest.call_count, 2)

    def test_unverified_and_ambiguous_installed_metadata_is_unknown(self):
        for output in (listing(record("other")), listing(record("sample"), record("SAMPLE")),
                       listing(record(version="not-a-version")), "{}", listing(record(editable_project_location="/opt/src"))):
            with self.subTest(output=output), patch.object(releases, "guest", return_value=output) as guest:
                self.assertEqual(releases.inspect("111", "sample", script=PIP).status, releases.UNKNOWN)
                guest.assert_called_once()

    def test_pins_sources_activation_and_ambiguous_environments_are_not_guessed(self):
        for script in (
                body("pip install -U sample==2.0"),
                body("pip install -U -r /opt/requirements.txt"),
                body("pip install -U sample --index-url https://example.invalid/simple"),
                body("export PIP_INDEX_URL=https://example.invalid/simple", "pip install -U sample"),
                body("source /opt/sample/.venv/bin/activate", "pip install -U sample"),
                body("uv pip install --upgrade sample"),
                body("uv pip install --python /bin/sh --upgrade sample"),
                body('if condition; then', 'VENV_PATH="/opt/sample"', 'fi',
                     'uv pip install --python "$VENV_PATH/bin/python" --upgrade sample'),
                body('echo "', 'pip install -U sample', '"'),
                body("uv sync --upgrade"),
                body("/opt/a/bin/python -m pip install -U sample", "/opt/b/bin/python -m pip install -U sample"),
                TOOL.replace('WITH_ARGS=()', 'WITH_ARGS=()\nWITH_ARGS=(--index https://example.invalid)'),
                TOOL.replace('((updated)) ||', '((other)) ||'),
        ):
            with self.subTest(script=script), patch.object(releases, "guest") as guest, \
                    patch.object(releases, "marker", side_effect=ValueError("not installed")):
                evidence = mechanisms.identify("sample", script)
                self.assertTrue(evidence.unsupported)
                self.assertIsNone(evidence.python.primary)
                self.assertEqual(releases.inspect("111", "sample", script=script).status, releases.UNKNOWN)
                guest.assert_not_called()

    def test_release_guard_dependency_is_not_independent_application_update(self):
        script = body('if check_for_gh_release "sample" "org/project"; then',
                      "uv pip install --python /opt/sample/.venv/bin/python -U dependency", "fi")
        self.assertFalse(mechanisms.identify("sample", script).python.detected)
        with patch.object(releases, "marker", return_value="1.0"), \
                patch.object(releases, "latest", return_value="1.0"), patch.object(releases, "guest") as guest:
            self.assertEqual(releases.inspect("111", "sample", script=script).status, releases.CURRENT)
            guest.assert_not_called()

    def test_exact_primary_marker_is_not_replaced_by_python_dependency(self):
        script = body('if check_for_gh_release "sample" "org/project"; then', "echo update", "fi",
                      "pip install -U dependency")

        with patch.object(releases, "guest", side_effect=[
                listing(record("dependency")), listing(outdated("dependency"))]), \
                patch.object(releases, "marker", return_value="3.0"), \
                patch.object(releases, "latest", return_value="3.0"):
            version_observation = releases.inspect("111", "sample", script=script)
            self.assertEqual(version_observation.status, releases.PENDING)
            self.assertEqual(version_observation.installed, "3.0")
            self.assertEqual(version_observation.candidate, "-")

    def test_tool_receipt_constraints_and_python_mismatch_cannot_authorize_candidate(self):
        simple = body("uv tool upgrade sample-tool")
        for receipt in ('[tool]\nrequirements = [{name="sample-tool", specifier="==1.0"}]\n',
                        RECEIPT + 'constraints = [{name="dependency", specifier="==1.0"}]\n',
                        RECEIPT + '[tool.options]\nno-index = true\n'):
            with patch.object(releases, "guest", side_effect=[
                    "/usr/local/bin/uv", "/opt/tool-store", receipt,
                    listing(record("sample-tool"))]) as guest:

                version_observation = releases.inspect("111", "sampletool", script=simple)
                self.assertEqual(version_observation.status, releases.UNKNOWN)
                self.assertEqual(version_observation.installed, "1.0")
                self.assertNotIn("--outdated", guest.call_args.args)
        with patch.object(releases, "guest", side_effect=[
                "/usr/local/bin/uv", "/opt/tool-store", RECEIPT, "3.13.4",
                listing(record("sample-tool"))]) as guest:

            version_observation = releases.inspect("111", "sampletool", script=body("uv tool install --force --python 3.12 sample-tool"))
            self.assertEqual(version_observation.status, releases.UNKNOWN)
            self.assertEqual(version_observation.installed, "1.0")
            self.assertNotIn("--outdated", guest.call_args.args)

    def test_cli_availability_and_version_only_preserve_existing_observation_contract(self):
        with patch.object(sys, "argv", ["releases.py", "111", "sample"]), \
                patch.object(sys, "stdin", io.StringIO(PIP)), \
                patch.object(releases, "guest", side_effect=[listing(record()), listing(outdated())]), \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(releases.main(), releases.PENDING)
            self.assertEqual(stdout.getvalue(), "probe 1.0\navailable 2.0\n")
        with patch.object(sys, "argv", ["releases.py", "--installed-version", "111", "sample"]), \
                patch.object(sys, "stdin", io.StringIO(PIP)), \
                patch.object(releases, "guest", return_value=listing(record())) as guest, \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(releases.main(), releases.PENDING)
            self.assertEqual(stdout.getvalue(), "1.0\n")
            guest.assert_called_once()
