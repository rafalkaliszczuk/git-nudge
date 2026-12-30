import datetime
import re
import sys
from types import SimpleNamespace

import pytest
import requests

import git_nudge.main as app
from git_nudge.providers.base import MergeRequest, MergeRequestId


def _request(iid, updated_at):
    return MergeRequest(
        id=MergeRequestId("https://gitlab.invalid", 42, iid),
        title=f"SENSITIVE_MR_TITLE_{iid}",
        url=f"https://gitlab.invalid/group/project/-/merge_requests/{iid}",
        updated_at_utc=updated_at,
        author=f"SENSITIVE_AUTHOR_{iid}",
        assignees=(f"SENSITIVE_ASSIGNEE_{iid}",),
    )


def _configure(monkeypatch, arguments, webhook_configured):
    monkeypatch.setattr(sys, "argv", ["git-nudge", *arguments])
    monkeypatch.setattr(app, "load_dotenv", lambda: None)
    monkeypatch.setenv("GITLAB_TOKEN", "SENSITIVE_TOKEN")
    monkeypatch.setenv("GITLAB_PROJECT_ID", "42")
    monkeypatch.setenv("GITLAB_API_URL", "https://gitlab.invalid/api/v4")
    monkeypatch.setenv("STALE_THRESHOLD_DAYS", "2")
    monkeypatch.setenv("REQUESTS_DISPLAY_LIMIT", "1")
    if webhook_configured:
        monkeypatch.setenv(
            "SLACK_WEBHOOK_URL", "https://hooks.slack.invalid/SENSITIVE_WEBHOOK"
        )
    else:
        monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)


@pytest.mark.parametrize("webhook_configured", [False, True])
@pytest.mark.parametrize("read_result", ["empty", "failed"])
def test_dry_run_posts_nothing_for_empty_and_failed_reads(
    mocker, monkeypatch, capsys, caplog, webhook_configured, read_result
):
    _configure(monkeypatch, ["--dry-run"], webhook_configured)
    if read_result == "empty":
        response = mocker.Mock(status_code=200)
        response.json.return_value = []
        get = mocker.patch(
            "git_nudge.providers.gitlab.requests.get", return_value=response
        )
    else:
        get = mocker.patch(
            "git_nudge.providers.gitlab.requests.get",
            side_effect=requests.exceptions.ReadTimeout("SENSITIVE_READ_FAILURE"),
        )
    post = mocker.patch("git_nudge.notifiers.slack.requests.post")

    if read_result == "failed":
        with pytest.raises(SystemExit) as exc_info:
            app.main()
        assert exc_info.value.code == 1
        assert (
            "GitLab scan failed during response read on page 1 (timeout)."
            in caplog.text
        )
        assert "SENSITIVE_READ_FAILURE" not in caplog.text
    else:
        app.main()
        assert (
            "Totals: scanned=0, included=0, displayed=0, skipped_drafts=0, "
            "overflow=0, excluded_recent=0" in capsys.readouterr().out
        )

    get.assert_called_once()
    post.assert_not_called()


def test_dry_run_matches_the_delivery_plan_for_the_same_scan_input(monkeypatch, capsys):
    frozen_time = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)

    class FrozenDateTime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return (
                frozen_time.astimezone(tz) if tz else frozen_time.replace(tzinfo=None)
            )

    candidates = [
        _request(1, datetime.datetime(2026, 3, 7, 12, 0, tzinfo=datetime.UTC)),
        _request(2, datetime.datetime(2026, 3, 8, 12, 0, tzinfo=datetime.UTC)),
        _request(3, datetime.datetime(2026, 3, 9, 12, 0, tzinfo=datetime.UTC)),
    ]

    class Provider:
        def __init__(self, token, api_url, project_id):
            pass

        def fetch_open_merge_requests(self):
            return candidates

    delivered_plans = []

    class FakeNotifier:
        def __init__(self, webhook_url):
            pass

        def send_notifications(self, plan):
            delivered_plans.append(plan)

    monkeypatch.setattr(
        app, "datetime", SimpleNamespace(UTC=datetime.UTC, datetime=FrozenDateTime)
    )
    monkeypatch.setattr(app, "GitLabProvider", Provider)
    monkeypatch.setattr(app, "SlackNotifier", FakeNotifier)
    monkeypatch.setattr(app, "load_dotenv", lambda: None)
    monkeypatch.setenv("GITLAB_TOKEN", "SENSITIVE_TOKEN")
    monkeypatch.setenv("GITLAB_PROJECT_ID", "42")
    monkeypatch.setenv(
        "SLACK_WEBHOOK_URL", "https://hooks.slack.invalid/SENSITIVE_WEBHOOK"
    )
    monkeypatch.setenv("STALE_THRESHOLD_DAYS", "2")
    monkeypatch.setenv("REQUESTS_DISPLAY_LIMIT", "1")

    monkeypatch.setattr(sys, "argv", ["git-nudge", "scan", "--dry-run"])
    app.main()
    preview = capsys.readouterr().out

    monkeypatch.setattr(sys, "argv", ["git-nudge"])
    app.main()

    assert len(delivered_plans) == 1
    plan = delivered_plans[0]
    selected_ids = [request.id.iid for request in plan.displayed]
    truncated_ids = [item.request.id.iid for item in plan.hidden]
    excluded_ids = [item.request.id.iid for item in plan.excluded]
    preview_selected_ids = [
        int(iid) for iid in re.findall(r"#\d+ Included: project 42, MR !(\d+)", preview)
    ]
    preview_truncated_ids = [
        int(iid)
        for iid in re.findall(r"#\d+ Truncated: project 42, MR !(\d+)", preview)
    ]
    preview_excluded_ids = [
        int(iid) for iid in re.findall(r"#\d+ Excluded: project 42, MR !(\d+)", preview)
    ]

    assert preview_selected_ids == selected_ids == [1]
    assert preview_truncated_ids == truncated_ids == [2]
    assert preview_excluded_ids == excluded_ids == [3]
    assert "reason: updated at or before cutoff" in preview
    assert "reason: display limit" in preview
    assert "reason: updated after cutoff" in preview
    assert (
        "Totals: "
        f"scanned={plan.total_candidates}, "
        f"included={plan.total_qualifying}, "
        f"displayed={plan.displayed_count}, "
        f"skipped_drafts={plan.skipped_drafts_count}, "
        f"overflow={plan.overflow_count}, "
        f"excluded_recent={plan.excluded_count}"
    ) in preview
