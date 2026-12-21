import datetime

import pytest
import requests

from git_nudge.providers.gitlab import GitLabProvider, GitLabScanError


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


def test_get_stale_requests_uses_passed_utc_scan_cutoff(mocker):
    response = mocker.Mock(status_code=200)
    response.json.side_effect = [
        [
            {
                "title": "At the stale boundary",
                "web_url": "https://gitlab.example.test/group/project/-/merge_requests/1",
                "updated_at": "2026-03-08T14:00:00+02:00",
                "author": {"username": "reviewer"},
                "assignees": [],
            },
            {
                "title": "Just inside the threshold",
                "web_url": "https://gitlab.example.test/group/project/-/merge_requests/2",
                "updated_at": "2026-03-08T14:00:01+02:00",
                "author": {"username": "reviewer"},
                "assignees": [],
            },
        ],
        [],
    ]
    mocker.patch("git_nudge.providers.gitlab.requests.get", return_value=response)
    provider = GitLabProvider("token", "url", "id", 2)
    cutoff = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)

    results = provider.get_stale_requests(cutoff)

    assert [request.title for request in results] == ["At the stale boundary"]
    assert results[0].updated_at == datetime.datetime(
        2026, 3, 8, 12, 0, tzinfo=datetime.UTC
    )


def test_get_stale_requests_raises_safe_error_for_http_failure(mocker):
    mock_response = mocker.Mock()
    mock_response.status_code = 404
    mock_response.text = "SENSITIVE_RESPONSE_BODY"

    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get", return_value=mock_response
    )

    provider = GitLabProvider(
        "SENSITIVE_TOKEN", "https://gitlab.invalid/api/v4", "id", 5
    )

    with pytest.raises(GitLabScanError) as exc_info:
        provider.get_stale_requests()

    assert (
        str(exc_info.value) == "GitLab scan failed during request on page 1 (HTTP 404)."
    )
    assert "SENSITIVE" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    get.assert_called_once_with(
        "https://gitlab.invalid/api/v4/projects/id/merge_requests",
        headers={"PRIVATE-TOKEN": "SENSITIVE_TOKEN"},
        params={"state": "opened", "per_page": 100, "page": 1},
        timeout=(5, 15),
    )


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


@pytest.mark.parametrize("status_code", [401, 403, 404, 429, 500])
def test_get_stale_requests_fails_for_http_status(mocker, status_code):
    response = mocker.Mock(status_code=status_code)
    response.text = "SENSITIVE_RESPONSE_BODY"
    mocker.patch("git_nudge.providers.gitlab.requests.get", return_value=response)

    with pytest.raises(GitLabScanError, match=rf"page 1 \(HTTP {status_code}\)"):
        GitLabProvider(
            "token", "https://gitlab.invalid/api/v4", "42", 2
        ).get_stale_requests()


def test_get_stale_requests_fails_safely_on_timeout(mocker):
    mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=requests.exceptions.ReadTimeout("SENSITIVE_EXCEPTION_DETAIL"),
    )

    with pytest.raises(GitLabScanError) as exc_info:
        GitLabProvider(
            "token", "https://gitlab.invalid/api/v4", "42", 2
        ).get_stale_requests()

    assert str(exc_info.value) == (
        "GitLab scan failed during response read on page 1 (timeout)."
    )
    assert "SENSITIVE" not in str(exc_info.value)
    assert exc_info.value.__suppress_context__


def test_get_stale_requests_fails_safely_on_connection_timeout(mocker):
    mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=requests.exceptions.ConnectTimeout("SENSITIVE_EXCEPTION_DETAIL"),
    )

    with pytest.raises(GitLabScanError) as exc_info:
        GitLabProvider(
            "token", "https://gitlab.invalid/api/v4", "42", 2
        ).get_stale_requests()

    assert str(exc_info.value) == (
        "GitLab scan failed during connection on page 1 (timeout)."
    )
    assert "SENSITIVE" not in str(exc_info.value)
    assert exc_info.value.__suppress_context__


@pytest.mark.parametrize("payload", [None, {}, {"merge_requests": []}, "not-a-list"])
def test_get_stale_requests_rejects_unexpected_page_type(mocker, payload):
    response = mocker.Mock(status_code=200)
    response.json.return_value = payload
    mocker.patch("git_nudge.providers.gitlab.requests.get", return_value=response)

    with pytest.raises(GitLabScanError, match=r"page 1 \(HTTP 200\)"):
        GitLabProvider(
            "token", "https://gitlab.invalid/api/v4", "42", 2
        ).get_stale_requests()


def test_get_stale_requests_rejects_malformed_json(mocker):
    response = mocker.Mock(status_code=200)
    response.json.side_effect = ValueError("SENSITIVE_JSON_DETAIL")
    mocker.patch("git_nudge.providers.gitlab.requests.get", return_value=response)

    with pytest.raises(GitLabScanError) as exc_info:
        GitLabProvider(
            "token", "https://gitlab.invalid/api/v4", "42", 2
        ).get_stale_requests()

    assert (
        str(exc_info.value)
        == "GitLab scan failed during JSON decoding on page 1 (HTTP 200)."
    )
    assert "SENSITIVE" not in str(exc_info.value)


def test_get_stale_requests_rejects_malformed_required_fields(mocker):
    response = mocker.Mock(status_code=200)
    response.json.return_value = [{"title": "SENSITIVE_MR_TITLE"}]
    mocker.patch("git_nudge.providers.gitlab.requests.get", return_value=response)

    with pytest.raises(GitLabScanError) as exc_info:
        GitLabProvider(
            "token", "https://gitlab.invalid/api/v4", "42", 2
        ).get_stale_requests()

    assert (
        str(exc_info.value)
        == "GitLab scan failed during data validation on page 1 (HTTP 200)."
    )
    assert "SENSITIVE" not in str(exc_info.value)


@pytest.mark.parametrize("updated_at", [None, "not-a-date", "2026-12-21T12:00:00"])
def test_get_stale_requests_rejects_invalid_or_timezone_naive_dates(mocker, updated_at):
    response = mocker.Mock(status_code=200)
    response.json.return_value = [
        {
            "title": "Synthetic MR",
            "web_url": "https://gitlab.invalid/group/project/-/merge_requests/1",
            "updated_at": updated_at,
            "author": {"username": "alice"},
            "assignees": [],
        }
    ]
    mocker.patch("git_nudge.providers.gitlab.requests.get", return_value=response)

    with pytest.raises(
        GitLabScanError, match=r"data validation on page 1 \(HTTP 200\)"
    ):
        GitLabProvider(
            "token", "https://gitlab.invalid/api/v4", "42", 2
        ).get_stale_requests()


@pytest.mark.parametrize("payload", [None, {}])
def test_get_stale_requests_fails_on_invalid_second_page(mocker, payload):
    first_page = mocker.Mock(status_code=200)
    first_page.json.return_value = [
        {
            "title": "MR 1",
            "web_url": "https://gitlab.invalid/mr/1",
            "updated_at": (
                datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=10)
            ).isoformat(),
            "author": {"username": "alice"},
            "assignees": [],
        }
    ]
    second_page = mocker.Mock(status_code=200)
    second_page.json.return_value = payload
    mocker.patch(
        "git_nudge.providers.gitlab.requests.get", side_effect=[first_page, second_page]
    )

    with pytest.raises(GitLabScanError) as exc_info:
        GitLabProvider(
            "token", "https://gitlab.invalid/api/v4", "42", 2
        ).get_stale_requests()

    assert (
        str(exc_info.value)
        == "GitLab scan failed during data validation on page 2 (HTTP 200)."
    )
