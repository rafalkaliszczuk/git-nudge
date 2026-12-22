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


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, "SETTINGS:2:5"),
        ({"STALE_THRESHOLD_DAYS": "0", "REQUESTS_DISPLAY_LIMIT": "1"}, "SETTINGS:0:1"),
        ({"STALE_THRESHOLD_DAYS": "1", "REQUESTS_DISPLAY_LIMIT": "3"}, "SETTINGS:1:3"),
    ],
)
def test_installed_command_uses_numeric_environment_settings(
    tmp_path, settings, expected
):
    result = _run_cli(
        tmp_path,
        [],
        """
import datetime
import git_nudge.main as app
from git_nudge.providers.base import MergeRequest, MergeRequestId

class Provider:
    def __init__(self, token, api_url, project_id):
        pass

    def fetch_open_merge_requests(self):
        return [MergeRequest(
            MergeRequestId("https://gitlab.invalid", 123, 1),
            "Synthetic request",
            "https://gitlab.invalid/project/-/merge_requests/1",
            datetime.datetime(2020, 1, 1, tzinfo=datetime.UTC),
            "synthetic-author",
            (),
        )]

class Notifier:
    def __init__(self, webhook_url):
        pass

    def send_notifications(self, plan):
        print(f"SETTINGS:{plan.stale_threshold_days}:{plan.display_limit}")

app.GitLabProvider = Provider
app.SlackNotifier = Notifier
""",
        credentials={
            "GITLAB_TOKEN": "synthetic-token",
            "GITLAB_PROJECT_ID": "123",
            "SLACK_WEBHOOK_URL": "https://hooks.slack.invalid/synthetic",
            **settings,
        },
    )

    assert result.returncode == 0
    assert expected in result.stdout


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("GITLAB_TOKEN", " \t"),
        ("GITLAB_PROJECT_ID", " \t"),
        ("SLACK_WEBHOOK_URL", " \t"),
        ("STALE_THRESHOLD_DAYS", ""),
        ("STALE_THRESHOLD_DAYS", "SYNTHETIC_INVALID_VALUE"),
        ("STALE_THRESHOLD_DAYS", "-1"),
        ("REQUESTS_DISPLAY_LIMIT", ""),
        ("REQUESTS_DISPLAY_LIMIT", "SYNTHETIC_INVALID_VALUE"),
        ("REQUESTS_DISPLAY_LIMIT", "0"),
    ],
)
def test_installed_command_rejects_invalid_settings_before_http(
    tmp_path, setting, value
):
    result = _run_cli(
        tmp_path,
        [],
        """
import sys
import requests

def forbidden(*args, **kwargs):
    print("HTTP_CALLED", file=sys.stderr)
    raise RuntimeError("network call must not happen for invalid settings")

requests.get = forbidden
requests.post = forbidden
""",
        credentials={
            "GITLAB_TOKEN": "synthetic-token",
            "GITLAB_PROJECT_ID": "123",
            "SLACK_WEBHOOK_URL": "https://hooks.slack.invalid/synthetic",
            setting: value,
        },
    )

    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert setting in output
    assert "HTTP_CALLED" not in output
    assert not value or repr(value) not in output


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
