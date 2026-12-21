import datetime

import pytest

from git_nudge.notifiers.slack import SlackNotifier
from git_nudge.providers.base import StaleRequest


def make_requests(count):
    return [
        StaleRequest(
            title=f"Request {index}",
            url=f"https://gitlab.example.test/group/project/-/merge_requests/{index}",
            updated_at=datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC),
            author="reviewer",
            assignees=[],
        )
        for index in range(count)
    ]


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
    notifier = SlackNotifier("https://hooks.slack.com/services/test")

    blocks = notifier._prepare_blocks(2, display_limit, make_requests(total))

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
    notifier = SlackNotifier("https://hooks.slack.com/services/test")

    blocks = notifier._prepare_blocks(2, display_limit, make_requests(total))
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
    notifier = SlackNotifier("https://hooks.slack.com/services/test")

    blocks = notifier._prepare_blocks(2, 5, make_requests(total))

    assert header_copy in blocks[0]["text"]["text"]
    assert pronoun_copy in blocks[0]["text"]["text"]


def test_prepare_blocks_converts_offset_timestamp_to_utc():
    notifier = SlackNotifier("https://hooks.slack.com/services/test")
    request = make_requests(1)[0]
    request.updated_at = datetime.datetime.fromisoformat("2026-03-10T14:00:00+02:00")

    blocks = notifier._prepare_blocks(2, 5, [request])

    assert "Updated:* 2026-03-10 12:00 UTC" in str(blocks)


def test_prepare_blocks_uses_scan_cutoff_in_gitlab_list_link():
    notifier = SlackNotifier("https://hooks.slack.com/services/test")
    scan_cutoff = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)

    blocks = notifier._prepare_blocks(2, 1, make_requests(2), scan_cutoff)

    overflow_text = str(blocks)
    assert "updated_before=2026-03-08" in overflow_text
    assert "Browse open MRs updated before 2026-03-08 in GitLab" in overflow_text


def test_prepare_blocks_for_zero_threshold_links_to_all_open_merge_requests():
    notifier = SlackNotifier("https://hooks.slack.com/services/test")
    scan_cutoff = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)

    blocks = notifier._prepare_blocks(0, 1, make_requests(2), scan_cutoff)

    message = str(blocks)
    assert "found 2 open requests" in message
    assert "?state=opened" in message
    assert "updated_before=" not in message
    assert "Browse all open MRs in GitLab" in message
