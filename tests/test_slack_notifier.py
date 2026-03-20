import datetime
import requests
from src.notifiers.slack import SlackNotifier
from src.providers.base import StaleRequest

def test_prepare_blocks_with_single_request():
    notifier = SlackNotifier(webhook_url="https://hooks.slack.com/services/test")
    
    stale_req = StaleRequest(
        title="Fix bug #123",
        url="https://gitlab.com/mr/1",
        updated_at=datetime.datetime(2026, 3, 10, 12, 0),
        author="jdoe",
        assignees=["reviewer1"]
    )
    
    blocks = notifier._prepare_blocks(
        stale_threshold=2, 
        requests_display_limit=5, 
        stale_requests=[stale_req]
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
        stale_threshold=2, 
        requests_display_limit=2, 
        stale_requests=requests
    )
    
    more_text = [b for b in blocks if "and *1 more* requests" in str(b)]
    assert len(more_text) == 1

def test_prepare_blocks_escapes_special_characters():
    notifier = SlackNotifier(webhook_url="http://test")
    stale_req = StaleRequest(
        title="Title <with> & characters",
        url="http://url",
        updated_at=datetime.datetime.now(),
        author="user",
        assignees=[]
    )
    
    blocks = notifier._prepare_blocks(2, 5, [stale_req])
    
    assert "Title &lt;with&gt; &amp; characters" in str(blocks)

def test_send_notifications_handles_error(mocker):

    mock_response = mocker.Mock()
    mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError("Forbidden")
    mocker.patch("src.notifiers.slack.requests.post", return_value=mock_response)
    
    notifier = SlackNotifier("http://test")
    req = StaleRequest("T", "U", datetime.datetime.now(), "A", [])
    
    # This should not raise an exception (it should be caught inside the class)
    notifier.send_notifications(2, 5, [req])

def test_send_notifications_skips_if_empty(mocker):
    mock_post = mocker.patch("src.notifiers.slack.requests.post")
    
    notifier = SlackNotifier("http://test")
    notifier.send_notifications(2, 5, [])
    
    mock_post.assert_not_called()
