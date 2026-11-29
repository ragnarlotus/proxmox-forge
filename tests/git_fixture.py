"""Create a real committed Git baseline for isolated public CLI tests."""
import subprocess


def commit_defaults(checkout):
    for args in (
        ("init", "-q"),
        ("add", "--", "forge.conf.default"),
        ("-c", "user.name=Forge CI", "-c", "user.email=forge-ci@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-qm", "test defaults"),
    ):
        subprocess.run(["git", "-C", str(checkout), *args], check=True,
                       capture_output=True, text=True)
