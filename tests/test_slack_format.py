import datetime

import pytest

from git_nudge.notifiers.slack import SlackNotifier
from git_nudge.providers.base import MergeRequest, MergeRequestId
from git_nudge.reporting import build_report_plan


REFERENCE_TIME = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)


def make_requests(count):
    return [
        MergeRequest(
            id=MergeRequestId("https://gitlab.example.test", 42, index),
            title=f"Request {index}",
            url=f"https://gitlab.example.test/group/project/-/merge_requests/{index}",
            updated_at_utc=datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC),
            author="reviewer",
            assignees=(),
        )
        for index in range(1, count + 1)
    ]


def make_plan(total, display_limit, threshold=2, reference_time=REFERENCE_TIME):
    return build_report_plan(
        make_requests(total),
        reference_time_utc=reference_time,
        stale_threshold_days=threshold,
        display_limit=display_limit,
    )


def visible_request_titles(blocks):
    return [
        text.split("|", 1)[1].split(">", 1)[0]
        for block in blocks
        if block["type"] == "context"
        and "merge_requests/" in (text := block["elements"][0]["text"])
    ]


@pytest.mark.parametrize(
    ("total", "display_limit", "expected_visible", "expected_hidden"),
    [
        (23, 25, 23, 0),
        (24, 25, 24, 0),
        (25, 25, 24, 1),
        (23, 22, 22, 1),
        (24, 23, 23, 1),
        (25, 24, 24, 1),
    ],
)
def test_prepare_blocks_respects_slack_block_budget(
    total, display_limit, expected_visible, expected_hidden
):
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")

    blocks = notifier._prepare_blocks(make_plan(total, display_limit))

    assert len(blocks) <= 50
    assert len(visible_request_titles(blocks)) == expected_visible
    overflow_blocks = [block for block in blocks if "more*" in str(block)]
    assert len(overflow_blocks) == bool(expected_hidden)
    if expected_hidden:
        assert f"*{expected_hidden} more* request" in str(overflow_blocks[0])


@pytest.mark.parametrize(
    ("total", "display_limit", "expected_visible", "hidden_copy"),
    [
        (4, 3, 3, "*1 more* request is waiting"),
        (5, 3, 3, "*2 more* requests are waiting"),
    ],
)
def test_prepare_blocks_respects_display_limit_and_counts_hidden_once(
    total, display_limit, expected_visible, hidden_copy
):
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")

    blocks = notifier._prepare_blocks(make_plan(total, display_limit))
    text = str(blocks)

    assert len(visible_request_titles(blocks)) == expected_visible
    assert text.count("more*") == 1
    assert hidden_copy in text


@pytest.mark.parametrize(
    ("total", "header_copy", "pronoun_copy"),
    [
        (1, "found 1 stale request", "unblock it."),
        (2, "found 2 stale requests", "unblock them."),
    ],
)
def test_prepare_blocks_uses_singular_and_plural_copy(total, header_copy, pronoun_copy):
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")

    blocks = notifier._prepare_blocks(make_plan(total, 5))

    assert header_copy in blocks[0]["text"]["text"]
    assert pronoun_copy in blocks[0]["text"]["text"]


def test_prepare_blocks_converts_offset_timestamp_to_utc():
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")
    request = make_requests(1)[0]
    request = MergeRequest(
        id=request.id,
        title=request.title,
        url=request.url,
        updated_at_utc=datetime.datetime.fromisoformat("2026-03-10T14:00:00+02:00"),
        author=request.author,
        assignees=request.assignees,
    )
    plan = build_report_plan(
        [request],
        reference_time_utc=datetime.datetime(2026, 3, 12, 12, 0, tzinfo=datetime.UTC),
    )

    blocks = notifier._prepare_blocks(plan)

    assert "Updated:* 2026-03-10 12:00 UTC" in str(blocks)


def test_prepare_blocks_uses_plan_cutoff_in_gitlab_list_link():
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")

    blocks = notifier._prepare_blocks(make_plan(2, 1))

    overflow_text = str(blocks)
    assert "updated_before=2026-03-08" in overflow_text
    assert "Browse open MRs updated before 2026-03-08 in GitLab" in overflow_text


def test_prepare_blocks_for_zero_threshold_links_to_all_open_merge_requests():
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")

    blocks = notifier._prepare_blocks(make_plan(2, 1, threshold=0))

    message = str(blocks)
    assert "found 2 open requests" in message
    assert "?state=opened" in message
    assert "updated_before=" not in message
    assert "Browse all open MRs in GitLab" in message


def test_prepare_blocks_preserves_plan_display_order():
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")
    requests = make_requests(3)
    plan = build_report_plan(
        requests, reference_time_utc=REFERENCE_TIME, display_limit=3
    )
    reordered_plan = plan.__class__(
        reference_time_utc=plan.reference_time_utc,
        cutoff_utc=plan.cutoff_utc,
        stale_threshold_days=plan.stale_threshold_days,
        display_limit=plan.display_limit,
        total_candidates=plan.total_candidates,
        total_qualifying=plan.total_qualifying,
        displayed=tuple(reversed(plan.displayed)),
        hidden=plan.hidden,
        excluded=plan.excluded,
    )

    blocks = notifier._prepare_blocks(reordered_plan)

    assert visible_request_titles(blocks) == [
        request.title for request in reversed(plan.displayed)
    ]
