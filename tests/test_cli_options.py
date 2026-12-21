import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest


CLI_ENTRY_POINT = Path(sys.executable).with_name("git-nudge")


def _run_cli(tmp_path, arguments, sitecustomize, credentials=None):
    site_directory = tmp_path / "site"
    site_directory.mkdir()
    (site_directory / "sitecustomize.py").write_text(sitecustomize)

    working_directory = tmp_path / "working-directory"
    working_directory.mkdir()

    environment = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(site_directory),
    }
    if credentials:
        environment.update(credentials)

    return subprocess.run(
        [str(CLI_ENTRY_POINT), *arguments],
        cwd=working_directory,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("arguments", "expected_output"),
    [
        (["--help"], "usage: git-nudge"),
        (["--version"], f"git-nudge {version('git-nudge')}"),
    ],
)
def test_help_and_version_exit_without_loading_delivery_settings(
    tmp_path, arguments, expected_output
):
    result = _run_cli(
        tmp_path,
        arguments,
        """
import sys
import dotenv
import requests

def forbidden(name):
    def call(*args, **kwargs):
        print(f"{name}_CALLED", file=sys.stderr)
        raise RuntimeError(f"{name} must not be called")
    return call

dotenv.load_dotenv = forbidden("LOAD_DOTENV")
requests.get = forbidden("HTTP")
requests.post = forbidden("HTTP")
""",
    )

    assert result.returncode == 0
    assert expected_output in result.stdout
    assert "LOAD_DOTENV_CALLED" not in result.stderr
    assert "HTTP_CALLED" not in result.stderr


@pytest.mark.parametrize("arguments", [["--versoin"], ["scan"]])
def test_unknown_options_and_subcommands_fail_before_loading_settings_or_http(
    tmp_path, arguments
):
    result = _run_cli(
        tmp_path,
        arguments,
        """
import sys
import dotenv
import requests

def forbidden(name):
    def call(*args, **kwargs):
        print(f"{name}_CALLED", file=sys.stderr)
        raise RuntimeError(f"{name} must not be called")
    return call

dotenv.load_dotenv = forbidden("LOAD_DOTENV")
requests.get = forbidden("HTTP")
requests.post = forbidden("HTTP")
""",
        credentials={
            "GITLAB_TOKEN": "synthetic-token",
            "GITLAB_PROJECT_ID": "12345",
            "GITLAB_API_URL": "https://gitlab.example.invalid/api/v4",
            "SLACK_WEBHOOK_URL": "https://hooks.slack.example.invalid/test",
        },
    )

    assert result.returncode == 2
    assert "usage: git-nudge" in result.stderr
    assert "unrecognized arguments:" in result.stderr
    assert "LOAD_DOTENV_CALLED" not in result.stderr
    assert "HTTP_CALLED" not in result.stderr


def test_no_arguments_keep_the_scheduled_environment_invocation(tmp_path):
    result = _run_cli(
        tmp_path,
        [],
        """
import os
import sys
import requests

def get(url, headers, params, timeout):
    expected_url = (
        f"{os.environ['GITLAB_API_URL']}/projects/"
        f"{os.environ['GITLAB_PROJECT_ID']}/merge_requests"
    )
    if url != expected_url or headers.get("PRIVATE-TOKEN") != os.environ["GITLAB_TOKEN"]:
        raise AssertionError("GitLab request did not use the configured environment")
    if timeout != (5, 15):
        raise AssertionError("GitLab request did not use finite connection and read timeouts")
    print("GITLAB_HTTP_STUB", file=sys.stderr)
    return type("Response", (), {"status_code": 200, "json": lambda self: []})()

requests.get = get
requests.post = lambda *args, **kwargs: (_ for _ in ()).throw(
    AssertionError("Slack must not be called when there are no stale requests")
)
""",
        credentials={
            "GITLAB_TOKEN": "synthetic-token",
            "GITLAB_PROJECT_ID": "12345",
            "GITLAB_API_URL": "https://gitlab.example.invalid/api/v4",
            "SLACK_WEBHOOK_URL": "https://hooks.slack.example.invalid/test",
        },
    )

    assert result.returncode == 0
    assert "GITLAB_HTTP_STUB" in result.stderr
    assert "No stale MRs found. Nothing to notify." in result.stderr
