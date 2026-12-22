import pytest
import os
import datetime
import subprocess
import sys
from pathlib import Path
import git_nudge.main as main_module
from git_nudge.main import validate_config
from git_nudge.providers.base import MergeRequest, MergeRequestId


def test_validate_config_exits_on_missing_env(mocker):
    mocker.patch.dict(os.environ, {}, clear=True)

    with pytest.raises(SystemExit) as excinfo:
        validate_config()

    assert excinfo.value.code == 1


def test_validate_config_passes_on_full_env(mocker):
    mocker.patch.dict(
        os.environ,
        {
            "GITLAB_TOKEN": "token",
            "GITLAB_PROJECT_ID": "123",
            "SLACK_WEBHOOK_URL": "http://slack",
        },
        clear=True,
    )

    assert validate_config() == (2, 5)


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("STALE_THRESHOLD_DAYS", ""),
        ("STALE_THRESHOLD_DAYS", "SYNTHETIC_INVALID_VALUE"),
        ("STALE_THRESHOLD_DAYS", "-1"),
        ("REQUESTS_DISPLAY_LIMIT", ""),
        ("REQUESTS_DISPLAY_LIMIT", "SYNTHETIC_INVALID_VALUE"),
        ("REQUESTS_DISPLAY_LIMIT", "0"),
    ],
)
def test_validate_config_rejects_invalid_numeric_settings_without_echoing_value(
    mocker, caplog, setting, value
):
    mocker.patch.dict(
        os.environ,
        {
            "GITLAB_TOKEN": "synthetic-token",
            "GITLAB_PROJECT_ID": "123",
            "SLACK_WEBHOOK_URL": "https://hooks.slack.invalid/synthetic",
            setting: value,
        },
        clear=True,
    )

    with pytest.raises(SystemExit) as excinfo:
        validate_config()

    assert excinfo.value.code == 1
    assert setting in caplog.text
    assert not value or repr(value) not in caplog.text


@pytest.mark.parametrize(
    "setting", ["GITLAB_TOKEN", "GITLAB_PROJECT_ID", "SLACK_WEBHOOK_URL"]
)
def test_validate_config_rejects_blank_required_settings(mocker, caplog, setting):
    mocker.patch.dict(
        os.environ,
        {
            "GITLAB_TOKEN": "synthetic-token",
            "GITLAB_PROJECT_ID": "123",
            "SLACK_WEBHOOK_URL": "https://hooks.slack.invalid/synthetic",
            setting: " \t",
        },
        clear=True,
    )

    with pytest.raises(SystemExit) as excinfo:
        validate_config()

    assert excinfo.value.code == 1
    assert setting in caplog.text


@pytest.mark.parametrize(
    ("failure_mode", "status_code", "expected_exit_code", "expected_detail"),
    [
        ("rejection", 403, 1, "HTTP status 403"),
        ("timeout", 200, 1, "outcome unknown"),
        ("transport", 200, 1, "transport error"),
        ("success", 200, 0, "completed successfully"),
    ],
)
def test_main_reports_slack_delivery_without_leaking_diagnostics(
    failure_mode, status_code, expected_exit_code, expected_detail
):
    webhook_url = "https://hooks.slack.invalid/SYNTHETIC_URL_SECRET"
    response_secret = "SYNTHETIC_RESPONSE_SECRET"
    exception_secret = "SYNTHETIC_EXCEPTION_SECRET"
    script = r"""
import datetime
import os
import requests
from unittest.mock import patch
from git_nudge import main
from git_nudge.providers.base import MergeRequest, MergeRequestId

class Provider:
    def __init__(self, **kwargs):
        pass

    def fetch_open_merge_requests(self):
        return [MergeRequest(
            MergeRequestId("https://gitlab.invalid", 123, 1),
            "Example",
            "https://gitlab.invalid/project/-/merge_requests/1",
            datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
            "bot",
            (),
        )]

class Response:
    status_code = int(os.environ["HTTP_STATUS"])
    url = os.environ["SLACK_WEBHOOK_URL"]
    text = os.environ["RESPONSE_SECRET"]

    def raise_for_status(self):
        raise requests.HTTPError(f"403 for {self.url}: {self.text}", response=self)

calls = []
def fake_post(url, **kwargs):
    calls.append(url)
    if len(calls) > 1:
        raise RuntimeError("Slack POST retried")
    if os.environ["FAILURE_MODE"] == "timeout":
        raise requests.Timeout(f"{url} {os.environ['RESPONSE_SECRET']} {os.environ['EXCEPTION_SECRET']}")
    if os.environ["FAILURE_MODE"] == "transport":
        raise requests.ConnectionError(f"{url} {os.environ['RESPONSE_SECRET']} {os.environ['EXCEPTION_SECRET']}")
    return Response()

with patch.object(main, "load_dotenv"), patch.object(main, "GitLabProvider", Provider), patch("git_nudge.notifiers.slack.requests.post", fake_post):
    main.main()
"""
    project_dir = Path(__file__).resolve().parents[1]
    process_env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONNOUSERSITE": "1",
        "GITLAB_TOKEN": "SYNTHETIC_GITLAB_TOKEN",
        "GITLAB_PROJECT_ID": "123",
        "SLACK_WEBHOOK_URL": webhook_url,
        "RESPONSE_SECRET": response_secret,
        "EXCEPTION_SECRET": exception_secret,
        "FAILURE_MODE": failure_mode,
        "HTTP_STATUS": str(status_code),
    }

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project_dir,
        env=process_env,
        capture_output=True,
        text=True,
        check=False,
    )

    output = result.stdout + result.stderr
    assert result.returncode == expected_exit_code
    assert "Slack" in output
    assert expected_detail in output
    if expected_exit_code:
        assert "completed successfully" not in output
    assert "Traceback" not in output
    assert webhook_url not in output
    assert response_secret not in output
    assert exception_secret not in output


def test_main_builds_one_plan_from_one_reference_time_and_delivers_same_plan(mocker):
    cutoff = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)
    datetime_module = mocker.Mock()
    datetime_module.UTC = datetime.UTC
    datetime_module.datetime.now.return_value = cutoff
    provider = mocker.Mock()
    provider.fetch_open_merge_requests.return_value = [
        MergeRequest(
            MergeRequestId("https://gitlab.invalid", 123, 1),
            "Synthetic request",
            "https://gitlab.invalid/project/-/merge_requests/1",
            datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC),
            "reviewer",
            (),
        )
    ]
    notifier = mocker.Mock()

    mocker.patch("git_nudge.main.load_dotenv")
    mocker.patch("sys.argv", ["git-nudge"])
    mocker.patch.dict(
        os.environ,
        {
            "GITLAB_TOKEN": "synthetic-token",
            "GITLAB_PROJECT_ID": "123",
            "SLACK_WEBHOOK_URL": "https://hooks.slack.com/services/test",
        },
        clear=True,
    )
    mocker.patch("git_nudge.main.datetime", datetime_module)
    mocker.patch("git_nudge.main.GitLabProvider", return_value=provider)
    mocker.patch("git_nudge.main.SlackNotifier", return_value=notifier)
    planner = mocker.spy(main_module, "build_report_plan")

    main_module.main()

    provider.fetch_open_merge_requests.assert_called_once_with()
    datetime_module.datetime.now.assert_called_once_with(datetime.UTC)
    notifier.send_notifications.assert_called_once()
    plan = notifier.send_notifications.call_args.args[0]
    planner.assert_called_once_with(
        provider.fetch_open_merge_requests.return_value,
        reference_time_utc=cutoff,
        stale_threshold_days=2,
        display_limit=5,
    )
    assert plan is planner.spy_return
    assert plan.reference_time_utc == cutoff
    assert plan.cutoff_utc == cutoff - datetime.timedelta(days=2)
