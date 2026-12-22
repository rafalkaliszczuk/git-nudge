import datetime

import requests

import git_nudge.main as main_module
from git_nudge.demo import (
    DEMO_MERGE_REQUESTS,
    DEMO_REFERENCE_TIME,
    build_demo_plan,
)
from git_nudge.notifiers.slack import SlackNotifier


def test_demo_uses_fixed_time_shared_plan_and_shared_slack_format():
    plan = build_demo_plan()

    assert plan.reference_time_utc == DEMO_REFERENCE_TIME
    assert plan.total_candidates == len(DEMO_MERGE_REQUESTS) == 3
    assert [item.title for item in plan.displayed] == [
        "Add deterministic invoice export",
        "Document the quarterly close checklist",
    ]
    assert [item.request.title for item in plan.excluded] == [
        "Improve payment retry handling"
    ]

    blocks = SlackNotifier(webhook_url="").format_report(plan)
    assert "found 2 stale requests" in blocks[0]["text"]["text"]
    assert "Add deterministic invoice export" in str(blocks)
    assert "2026-03-08 12:00 UTC" in str(blocks)


def test_demo_runs_with_credentials_without_loading_dotenv_or_http(mocker, capsys):
    mocker.patch("sys.argv", ["git-nudge", "demo"])
    mocker.patch(
        "git_nudge.main.os.environ",
        {
            "GITLAB_TOKEN": "synthetic-token",
            "GITLAB_PROJECT_ID": "4242",
            "SLACK_WEBHOOK_URL": "https://hooks.slack.invalid/synthetic",
        },
    )
    load_dotenv = mocker.patch("git_nudge.main.load_dotenv")
    get = mocker.patch.object(requests, "get")
    post = mocker.patch.object(requests, "post")

    main_module.main()

    output = capsys.readouterr().out
    assert "GitNudge demo" in output
    assert "bundled synthetic data" in output
    assert "Slack report preview:" in output
    assert "INCLUDED — Add deterministic invoice export" in output
    assert "INCLUDED — Document the quarterly close checklist" in output
    assert "RECENT — Improve payment retry handling" in output
    assert "on or before the 2-day cutoff" in output
    assert "after the 2-day cutoff" in output
    assert (
        datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC).isoformat() in output
    )
    load_dotenv.assert_not_called()
    get.assert_not_called()
    post.assert_not_called()
