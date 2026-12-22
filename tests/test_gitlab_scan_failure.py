import logging
import sys

import pytest
import requests

from git_nudge.main import main


SENSITIVE_VALUES = (
    "SENSITIVE_TOKEN",
    "SENSITIVE_REQUEST_URL",
    "SENSITIVE_RESPONSE_BODY",
    "SENSITIVE_EXCEPTION_DETAIL",
    "SENSITIVE_MR_TITLE",
)


def _merge_request():
    return {
        "project_id": 42,
        "iid": 1,
        "title": "An old synthetic MR",
        "web_url": "https://gitlab.invalid/group/project/-/merge_requests/1",
        "updated_at": "2020-01-01T00:00:00Z",
        "author": {"username": "alice"},
        "assignees": [],
    }


def _response(mocker, status_code=200, payload=None):
    response = mocker.Mock(status_code=status_code)
    response.text = "SENSITIVE_RESPONSE_BODY"
    response.json.return_value = payload
    return response


def _configure_environment(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["git-nudge"])
    monkeypatch.setenv("GITLAB_TOKEN", "SENSITIVE_TOKEN")
    monkeypatch.setenv("GITLAB_PROJECT_ID", "42")
    monkeypatch.setenv(
        "GITLAB_API_URL",
        "https://gitlab.invalid/api/v4?SENSITIVE_REQUEST_URL",
    )
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.invalid/synthetic")


@pytest.mark.parametrize("status_code", [401, 403, 404, 429, 500])
def test_http_read_failures_exit_nonzero_without_post(
    mocker, monkeypatch, caplog, status_code
):
    _configure_environment(monkeypatch)
    mocker.patch("git_nudge.main.load_dotenv")
    mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        return_value=_response(mocker, status_code=status_code),
    )
    notifier = mocker.patch("git_nudge.main.SlackNotifier")

    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exc_info:
        main()

    assert exc_info.value.code == 1
    assert f"page 1 (HTTP {status_code})" in caplog.text
    assert "GitNudge process completed successfully" not in caplog.text
    assert all(value not in caplog.text for value in SENSITIVE_VALUES)
    assert "Traceback" not in caplog.text
    notifier.return_value.send_notifications.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        "connect_timeout",
        "timeout",
        "invalid_json",
        "null_page",
        "object_page",
        "malformed_mr",
        "second_page_http",
        "second_page_null",
        "second_page_object",
        "second_page_malformed_mr",
        "second_page_malformed_date",
    ],
)
def test_invalid_or_incomplete_read_exits_nonzero_without_partial_post(
    mocker, monkeypatch, caplog, failure
):
    _configure_environment(monkeypatch)
    mocker.patch("git_nudge.main.load_dotenv")
    first_page = _response(mocker, payload=[_merge_request()])
    malformed_mr = {"title": "SENSITIVE_MR_TITLE"}

    if failure == "connect_timeout":
        responses = [requests.exceptions.ConnectTimeout("SENSITIVE_EXCEPTION_DETAIL")]
        expected_page = 1
    elif failure == "timeout":
        responses = [requests.exceptions.ReadTimeout("SENSITIVE_EXCEPTION_DETAIL")]
        expected_page = 1
    elif failure == "invalid_json":
        invalid_json = _response(mocker)
        invalid_json.json.side_effect = ValueError("SENSITIVE_EXCEPTION_DETAIL")
        responses = [invalid_json]
        expected_page = 1
    elif failure == "null_page":
        responses = [_response(mocker, payload=None)]
        expected_page = 1
    elif failure == "object_page":
        responses = [_response(mocker, payload={})]
        expected_page = 1
    elif failure == "malformed_mr":
        responses = [_response(mocker, payload=[malformed_mr])]
        expected_page = 1
    elif failure == "second_page_http":
        responses = [first_page, _response(mocker, status_code=429)]
        expected_page = 2
    elif failure == "second_page_null":
        responses = [first_page, _response(mocker, payload=None)]
        expected_page = 2
    elif failure == "second_page_object":
        responses = [first_page, _response(mocker, payload={})]
        expected_page = 2
    elif failure == "second_page_malformed_date":
        malformed_date_mr = _merge_request()
        malformed_date_mr["updated_at"] = "not-a-date"
        responses = [first_page, _response(mocker, payload=[malformed_date_mr])]
        expected_page = 2
    else:
        responses = [first_page, _response(mocker, payload=[malformed_mr])]
        expected_page = 2

    get = mocker.patch("git_nudge.providers.gitlab.requests.get", side_effect=responses)
    notifier = mocker.patch("git_nudge.main.SlackNotifier")

    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exc_info:
        main()

    assert exc_info.value.code == 1
    assert f"page {expected_page}" in caplog.text
    assert "GitNudge process completed successfully" not in caplog.text
    assert all(value not in caplog.text for value in SENSITIVE_VALUES)
    assert "Traceback" not in caplog.text
    assert get.call_count == expected_page
    notifier.return_value.send_notifications.assert_not_called()


def test_conflicting_duplicate_ids_fail_report_planning_without_post(
    mocker, monkeypatch, caplog
):
    _configure_environment(monkeypatch)
    mocker.patch("git_nudge.main.load_dotenv")
    first = _merge_request()
    conflict = _merge_request()
    conflict["title"] = "A different payload with the same stable identity"
    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=[
            _response(mocker, payload=[first]),
            _response(mocker, payload=[conflict]),
            _response(mocker, payload=[]),
        ],
    )
    notifier = mocker.patch("git_nudge.main.SlackNotifier")

    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exc_info:
        main()

    assert exc_info.value.code == 1
    assert (
        "Report planning failed: The scan contains conflicting duplicate" in caplog.text
    )
    assert get.call_count == 3
    notifier.return_value.send_notifications.assert_not_called()
