import datetime

import pytest
import requests

from git_nudge.notifiers.slack import SlackDeliveryError, SlackNotifier
from git_nudge.providers.base import MergeRequest, MergeRequestId
from git_nudge.reporting import build_report_plan


REFERENCE_TIME = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)


def make_request(iid, title=None, url=None, updated_at=None):
    return MergeRequest(
        id=MergeRequestId("https://gitlab.invalid", 42, iid),
        title=title or f"Request {iid}",
        url=url or f"https://gitlab.invalid/group/project/-/merge_requests/{iid}",
        updated_at_utc=updated_at or datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC),
        author="reviewer",
        assignees=("reviewer1",),
    )


def make_plan(requests, threshold=2, display_limit=5):
    return build_report_plan(
        requests,
        reference_time_utc=REFERENCE_TIME,
        stale_threshold_days=threshold,
        display_limit=display_limit,
    )


def test_prepare_blocks_with_single_request():
    notifier = SlackNotifier(webhook_url="https://hooks.slack.invalid/synthetic")
    plan = make_plan([make_request(1, title="Fix bug #123")])

    blocks = notifier._prepare_blocks(plan)

    assert "found 1 stale request" in blocks[0]["text"]["text"]
    assert "Fix bug #123" in str(blocks)
    assert "reviewer" in str(blocks)


def test_prepare_blocks_respects_plan_display_limit():
    notifier = SlackNotifier(webhook_url="https://hooks.slack.invalid/synthetic")
    plan = make_plan([make_request(iid) for iid in range(1, 4)], display_limit=2)

    blocks = notifier._prepare_blocks(plan)

    more_text = [
        block for block in blocks if "and *1 more* request is waiting" in str(block)
    ]
    assert len(more_text) == 1


def test_prepare_blocks_escapes_special_characters():
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")
    request = make_request(1, title="Title <with> & characters")

    blocks = notifier._prepare_blocks(make_plan([request]))

    assert "Title &lt;with&gt; &amp; characters" in str(blocks)


@pytest.mark.parametrize("status_code", [400, 403, 429, 500])
def test_send_notifications_raises_safe_error_for_http_rejection(mocker, status_code):
    mock_response = mocker.Mock(status_code=status_code)
    mock_post = mocker.patch(
        "git_nudge.notifiers.slack.requests.post", return_value=mock_response
    )
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")

    with pytest.raises(SlackDeliveryError, match=f"HTTP status {status_code}"):
        notifier.send_notifications(make_plan([make_request(1)]))

    mock_post.assert_called_once()


def test_send_notifications_reports_timeout_as_unknown_without_retry(mocker):
    mock_post = mocker.patch(
        "git_nudge.notifiers.slack.requests.post",
        side_effect=requests.exceptions.Timeout(
            "timed out for https://hooks.slack.invalid/URL_SECRET RESPONSE_SECRET"
        ),
    )
    notifier = SlackNotifier("https://hooks.slack.invalid/URL_SECRET")

    with pytest.raises(SlackDeliveryError) as exc_info:
        notifier.send_notifications(make_plan([make_request(1)]))

    assert str(exc_info.value) == "Slack delivery outcome unknown (request timed out)."
    mock_post.assert_called_once()


def test_send_notifications_redacts_transport_exception_without_retry(mocker):
    mock_post = mocker.patch(
        "git_nudge.notifiers.slack.requests.post",
        side_effect=requests.exceptions.ConnectionError(
            "connection failed for https://hooks.slack.invalid/URL_SECRET RESPONSE_SECRET EXCEPTION_SECRET"
        ),
    )
    notifier = SlackNotifier("https://hooks.slack.invalid/URL_SECRET")

    with pytest.raises(SlackDeliveryError) as exc_info:
        notifier.send_notifications(make_plan([make_request(1)]))

    assert str(exc_info.value) == "Slack delivery failed (transport error)."
    mock_post.assert_called_once()


def test_send_notifications_accepts_confirmed_delivery(mocker):
    mock_response = mocker.Mock(status_code=200)
    mock_post = mocker.patch(
        "git_nudge.notifiers.slack.requests.post", return_value=mock_response
    )
    notifier = SlackNotifier("https://hooks.slack.invalid/SYNTHETIC_SECRET")

    notifier.send_notifications(make_plan([make_request(1)]))

    mock_post.assert_called_once()


def test_send_notifications_skips_if_plan_is_empty(mocker):
    mock_post = mocker.patch("git_nudge.notifiers.slack.requests.post")
    notifier = SlackNotifier("https://hooks.slack.invalid/synthetic")

    notifier.send_notifications(make_plan([]))

    mock_post.assert_not_called()
