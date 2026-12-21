import datetime
import requests
import pytest
from git_nudge.notifiers.slack import SlackNotifier
from git_nudge.notifiers.slack import SlackDeliveryError
from git_nudge.providers.base import StaleRequest


def test_prepare_blocks_with_single_request():
    notifier = SlackNotifier(webhook_url="https://hooks.slack.com/services/test")

    stale_req = StaleRequest(
        title="Fix bug #123",
        url="https://gitlab.com/mr/1",
        updated_at=datetime.datetime(2026, 3, 10, 12, 0),
        author="jdoe",
        assignees=["reviewer1"],
    )

    blocks = notifier._prepare_blocks(
        stale_threshold=2, requests_display_limit=5, stale_requests=[stale_req]
    )

    assert "found 1 stale request" in blocks[0]["text"]["text"]
    assert "Fix bug #123" in str(blocks)
    assert "jdoe" in str(blocks)


def test_prepare_blocks_respects_requests_display_limit():
    notifier = SlackNotifier(webhook_url="https://hooks.slack.com/services/test")

    requests = [
        StaleRequest(f"Title {i}", f"url/{i}", datetime.datetime.now(), "auth", [])
        for i in range(3)
    ]

    blocks = notifier._prepare_blocks(
        stale_threshold=2, requests_display_limit=2, stale_requests=requests
    )

    more_text = [b for b in blocks if "and *1 more* request is waiting" in str(b)]
    assert len(more_text) == 1


def test_prepare_blocks_escapes_special_characters():
    notifier = SlackNotifier(webhook_url="http://test")
    stale_req = StaleRequest(
        title="Title <with> & characters",
        url="http://url",
        updated_at=datetime.datetime.now(),
        author="user",
        assignees=[],
    )

    blocks = notifier._prepare_blocks(2, 5, [stale_req])

    assert "Title &lt;with&gt; &amp; characters" in str(blocks)


@pytest.mark.parametrize("status_code", [400, 403, 429, 500])
def test_send_notifications_raises_safe_error_for_http_rejection(mocker, status_code):
    mock_response = mocker.Mock(status_code=status_code)
    mock_post = mocker.patch(
        "git_nudge.notifiers.slack.requests.post", return_value=mock_response
    )

    notifier = SlackNotifier("http://test")
    req = StaleRequest("T", "U", datetime.datetime.now(), "A", [])

    with pytest.raises(SlackDeliveryError, match=f"HTTP status {status_code}"):
        notifier.send_notifications(2, 5, [req])

    mock_post.assert_called_once()


def test_send_notifications_reports_timeout_as_unknown_without_retry(mocker):
    mock_post = mocker.patch(
        "git_nudge.notifiers.slack.requests.post",
        side_effect=requests.exceptions.Timeout(
            "timed out for https://hooks.slack.invalid/URL_SECRET RESPONSE_SECRET"
        ),
    )
    notifier = SlackNotifier("https://hooks.slack.invalid/URL_SECRET")
    req = StaleRequest("T", "U", datetime.datetime.now(), "A", [])

    with pytest.raises(SlackDeliveryError) as exc_info:
        notifier.send_notifications(2, 5, [req])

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
    req = StaleRequest("T", "U", datetime.datetime.now(), "A", [])

    with pytest.raises(SlackDeliveryError) as exc_info:
        notifier.send_notifications(2, 5, [req])

    assert str(exc_info.value) == "Slack delivery failed (transport error)."
    mock_post.assert_called_once()


def test_send_notifications_accepts_confirmed_delivery(mocker):
    mock_response = mocker.Mock(status_code=200)
    mock_post = mocker.patch(
        "git_nudge.notifiers.slack.requests.post", return_value=mock_response
    )
    notifier = SlackNotifier("https://hooks.slack.invalid/SYNTHETIC_SECRET")
    req = StaleRequest("T", "U", datetime.datetime.now(), "A", [])

    notifier.send_notifications(2, 5, [req])

    mock_post.assert_called_once()


def test_send_notifications_skips_if_empty(mocker):
    mock_post = mocker.patch("git_nudge.notifiers.slack.requests.post")

    notifier = SlackNotifier("http://test")
    notifier.send_notifications(2, 5, [])

    mock_post.assert_not_called()
