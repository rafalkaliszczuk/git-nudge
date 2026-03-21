import datetime
from git_nudge.providers.gitlab import GitLabProvider


def test_get_stale_requests_filters_correctly(mocker):
    now = datetime.datetime.now(datetime.UTC)
    old_date = (now - datetime.timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    new_date = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    mrs_page_1 = [
        {
            "title": "Stale MR",
            "web_url": "http://gitlab/1",
            "updated_at": old_date,
            "author": {"username": "bob"},
            "assignees": [],
        },
        {
            "title": "Fresh MR",
            "web_url": "http://gitlab/2",
            "updated_at": new_date,
            "author": {"username": "alice"},
            "assignees": [],
        },
    ]

    mock_resp_1 = mocker.Mock()
    mock_resp_1.status_code = 200
    mock_resp_1.json.return_value = mrs_page_1

    mock_resp_2 = mocker.Mock()
    mock_resp_2.status_code = 200
    mock_resp_2.json.return_value = []  # Empty list to break the while loop

    mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=[mock_resp_1, mock_resp_2],
    )

    provider = GitLabProvider(
        token="test_token",
        api_url="http://test_api",
        project_id="123",
        stale_threshold=5,
    )

    results = provider.get_stale_requests()

    assert len(results) == 1
    assert results[0].title == "Stale MR"


def test_get_stale_requests_handles_error(mocker):
    mock_response = mocker.Mock()
    mock_response.status_code = 404
    mock_response.text = "Not Found"

    mocker.patch("git_nudge.providers.gitlab.requests.get", return_value=mock_response)

    provider = GitLabProvider("token", "url", "id", 5)
    results = provider.get_stale_requests()

    assert results == []


def test_get_stale_requests_pagination(mocker):
    now = datetime.datetime.now(datetime.UTC)
    stale_date = (now - datetime.timedelta(days=10)).isoformat()

    def create_mr(id):
        return {
            "title": f"MR {id}",
            "web_url": f"http://gitlab/{id}",
            "updated_at": stale_date,
            "author": {"username": "user"},
            "assignees": [],
        }

    # Page 1: 2 MRs, Page 2: 1 MR, Page 3: Empty
    resp1 = mocker.Mock(status_code=200)
    resp1.json.return_value = [create_mr(1), create_mr(2)]

    resp2 = mocker.Mock(status_code=200)
    resp2.json.return_value = [create_mr(3)]

    resp3 = mocker.Mock(status_code=200)
    resp3.json.return_value = []

    mocker.patch(
        "git_nudge.providers.gitlab.requests.get", side_effect=[resp1, resp2, resp3]
    )

    provider = GitLabProvider("token", "url", "id", 5)
    results = provider.get_stale_requests()

    # Check if all 3 MRs were collected
    assert len(results) == 3
    assert [r.title for r in results] == ["MR 1", "MR 2", "MR 3"]
