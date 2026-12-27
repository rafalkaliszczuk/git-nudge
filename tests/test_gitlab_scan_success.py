import datetime
import sys

import pytest

from git_nudge.main import main
from git_nudge.providers.gitlab import GitLabProvider
from git_nudge.reporting import build_report_plan


def _merge_request(number):
    return {
        "project_id": 42,
        "iid": number,
        "title": f"MR {number}",
        "web_url": f"https://gitlab.invalid/group/project/-/merge_requests/{number}",
        "updated_at": "2020-01-01T00:00:00Z",
        "author": {"username": "alice"},
        "assignees": [],
    }


def _response(mocker, payload):
    response = mocker.Mock(status_code=200)
    response.json.return_value = payload
    return response


def _configure_environment(monkeypatch, api_url="https://gitlab.invalid/api/v4"):
    monkeypatch.setattr(sys, "argv", ["git-nudge"])
    monkeypatch.setenv("GITLAB_TOKEN", "synthetic-token")
    monkeypatch.setenv("GITLAB_PROJECT_ID", "42")
    monkeypatch.setenv("GITLAB_API_URL", api_url)
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.invalid/synthetic")
    monkeypatch.delenv("STALE_THRESHOLD_DAYS", raising=False)
    monkeypatch.delenv("REQUESTS_DISPLAY_LIMIT", raising=False)


def test_empty_gitlab_scan_exits_successfully_without_post(mocker, monkeypatch):
    _configure_environment(monkeypatch)
    mocker.patch("git_nudge.main.load_dotenv")
    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get", return_value=_response(mocker, [])
    )
    notifier = mocker.patch("git_nudge.main.SlackNotifier")

    assert main() is None

    get.assert_called_once()
    assert get.call_args.kwargs["timeout"] == (5, 15)
    assert get.call_args.kwargs["params"]["page"] == 1
    notifier.return_value.send_notifications.assert_not_called()


def test_101_item_gitlab_scan_completes_and_posts_once(mocker, monkeypatch):
    _configure_environment(monkeypatch)
    mocker.patch("git_nudge.main.load_dotenv")
    responses = [
        _response(mocker, [_merge_request(number) for number in range(1, 101)]),
        _response(mocker, [_merge_request(101)]),
        _response(mocker, []),
    ]
    get = mocker.patch("git_nudge.providers.gitlab.requests.get", side_effect=responses)
    notifier = mocker.patch("git_nudge.main.SlackNotifier")

    assert main() is None

    assert [call.kwargs["params"]["page"] for call in get.call_args_list] == [1, 2, 3]
    assert all(call.kwargs["timeout"] == (5, 15) for call in get.call_args_list)
    notifier.return_value.send_notifications.assert_called_once()
    plan = notifier.return_value.send_notifications.call_args.args[0]
    assert plan.total_candidates == 101
    assert plan.total_qualifying == 101
    assert plan.displayed_count == 5
    assert [request.title for request in plan.displayed] == [
        f"MR {number}" for number in range(1, 6)
    ]
    assert plan.hidden_count == 96


def test_overlapping_pages_are_deduplicated_before_age_filter(mocker):
    older_copy = _merge_request(7)
    older_copy["title"] = "Older synthetic page copy"
    older_copy["updated_at"] = "2026-03-01T12:00:00Z"
    newer_copy = _merge_request(7)
    newer_copy["title"] = "Newer synthetic page copy"
    newer_copy["updated_at"] = "2026-03-09T12:00:00Z"
    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=[
            _response(mocker, [older_copy]),
            _response(mocker, [newer_copy]),
            _response(mocker, []),
        ],
    )

    candidates = GitLabProvider(
        token="synthetic-token",
        api_url="https://gitlab.invalid/api/v4",
        project_id="42",
    ).fetch_open_merge_requests()
    plan = build_report_plan(
        candidates,
        reference_time_utc=datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC),
        stale_threshold_days=2,
    )

    assert len(candidates) == 2
    assert [call.kwargs["params"]["page"] for call in get.call_args_list] == [1, 2, 3]
    assert plan.total_candidates == 1
    assert plan.total_qualifying == 0
    assert plan.displayed == ()
    assert [item.request.title for item in plan.excluded] == [
        "Newer synthetic page copy"
    ]


@pytest.mark.parametrize(
    ("threshold", "expected_count"),
    [(0, 4), (1, 2), (2, 1)],
)
def test_stale_threshold_includes_the_expected_open_requests(
    mocker, threshold, expected_count
):
    cutoff = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)
    update_times = [
        cutoff + datetime.timedelta(minutes=1),
        cutoff - datetime.timedelta(hours=12),
        cutoff - datetime.timedelta(days=1),
        cutoff - datetime.timedelta(days=2),
    ]
    payload = []
    for number, updated_at in enumerate(update_times, start=1):
        merge_request = _merge_request(number)
        merge_request["updated_at"] = updated_at.isoformat()
        payload.append(merge_request)

    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=[_response(mocker, payload), _response(mocker, [])],
    )
    provider = GitLabProvider(
        token="synthetic-token",
        api_url="https://gitlab.invalid/api/v4",
        project_id="42",
    )

    results = provider.fetch_open_merge_requests()
    plan = build_report_plan(
        results, reference_time_utc=cutoff, stale_threshold_days=threshold
    )

    assert len(results) == 4
    assert plan.total_qualifying == expected_count
    assert get.call_args_list[0].kwargs["params"]["state"] == "opened"
