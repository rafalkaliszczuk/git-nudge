import datetime

import pytest
import requests

from git_nudge.providers.gitlab import GitLabProvider, GitLabScanError


def _merge_request(iid, updated_at="2026-03-08T12:00:00Z", project_id=42):
    return {
        "project_id": project_id,
        "iid": iid,
        "title": f"MR {iid}",
        "web_url": f"https://gitlab.invalid/group/project/-/merge_requests/{iid}",
        "updated_at": updated_at,
        "author": {"username": "reviewer"},
        "assignees": [],
    }


def _response(mocker, payload, status_code=200):
    response = mocker.Mock(status_code=status_code)
    response.json.return_value = payload
    response.text = "SENSITIVE_RESPONSE_BODY"
    return response


def test_fetch_open_merge_requests_returns_all_items_without_selection(mocker):
    response = _response(
        mocker,
        [
            _merge_request(2, "2026-03-10T12:01:00Z"),
            _merge_request(1, "2026-03-01T12:00:00Z"),
        ],
    )
    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=[response, _response(mocker, [])],
    )

    results = GitLabProvider(
        "token", "https://gitlab.invalid/api/v4", "42"
    ).fetch_open_merge_requests()

    assert [request.id.iid for request in results] == [2, 1]
    assert [request.id.project_id for request in results] == [42, 42]
    assert results[0].updated_at_utc == datetime.datetime(
        2026, 3, 10, 12, 1, tzinfo=datetime.UTC
    )
    assert get.call_count == 2


def test_fetch_normalizes_offsets_and_uses_stable_identity(mocker):
    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=[
            _response(mocker, [_merge_request(17, "2026-03-08T14:00:00+02:00")]),
            _response(mocker, []),
        ],
    )

    request = GitLabProvider(
        "token", "https://gitlab.invalid/api/v4/", "42"
    ).fetch_open_merge_requests()[0]

    assert request.id.instance == "https://gitlab.invalid"
    assert (request.id.project_id, request.id.iid) == (42, 17)
    assert request.updated_at_utc == datetime.datetime(
        2026, 3, 8, 12, 0, tzinfo=datetime.UTC
    )
    get.assert_called_with(
        "https://gitlab.invalid/api/v4/projects/42/merge_requests",
        headers={"PRIVATE-TOKEN": "token"},
        params={"state": "opened", "per_page": 100, "page": 2},
        timeout=(5, 15),
    )


def test_fetch_marks_api_and_title_drafts(mocker):
    api_draft = _merge_request(1)
    api_draft["draft"] = True
    legacy_draft = _merge_request(2)
    legacy_draft["work_in_progress"] = True
    title_draft = _merge_request(3)
    title_draft["title"] = "WIP: follow up synthetic example"
    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=[
            _response(mocker, [api_draft, legacy_draft, title_draft]),
            _response(mocker, []),
        ],
    )

    results = GitLabProvider("token", "url", "42").fetch_open_merge_requests()

    assert [request.is_draft for request in results] == [True, True, True]
    assert get.call_count == 2


def test_fetch_paginates_without_reordering(mocker):
    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=[
            _response(mocker, [_merge_request(1), _merge_request(2)]),
            _response(mocker, [_merge_request(3)]),
            _response(mocker, []),
        ],
    )

    results = GitLabProvider("token", "url", "42").fetch_open_merge_requests()

    assert [request.id.iid for request in results] == [1, 2, 3]
    assert [call.kwargs["params"]["page"] for call in get.call_args_list] == [1, 2, 3]


@pytest.mark.parametrize("status_code", [401, 403, 404, 429, 500])
def test_fetch_fails_safely_for_http_status(mocker, status_code):
    get = mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        return_value=_response(mocker, None, status_code),
    )

    with pytest.raises(GitLabScanError) as exc_info:
        GitLabProvider(
            "SENSITIVE_TOKEN", "https://gitlab.invalid/api/v4", "42"
        ).fetch_open_merge_requests()

    assert str(exc_info.value) == (
        f"GitLab scan failed during request on page 1 (HTTP {status_code})."
    )
    assert "SENSITIVE" not in str(exc_info.value)
    get.assert_called_once()


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (
            requests.exceptions.ConnectTimeout("SENSITIVE_EXCEPTION_DETAIL"),
            "GitLab scan failed during connection on page 1 (timeout).",
        ),
        (
            requests.exceptions.ReadTimeout("SENSITIVE_EXCEPTION_DETAIL"),
            "GitLab scan failed during response read on page 1 (timeout).",
        ),
    ],
)
def test_fetch_fails_safely_on_timeout(mocker, exception, expected):
    mocker.patch("git_nudge.providers.gitlab.requests.get", side_effect=exception)

    with pytest.raises(GitLabScanError) as exc_info:
        GitLabProvider(
            "token", "https://gitlab.invalid/api/v4", "42"
        ).fetch_open_merge_requests()

    assert str(exc_info.value) == expected
    assert "SENSITIVE" not in str(exc_info.value)
    assert exc_info.value.__suppress_context__


@pytest.mark.parametrize("payload", [None, {}, {"merge_requests": []}, "not-a-list"])
def test_fetch_rejects_unexpected_page_type(mocker, payload):
    mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        return_value=_response(mocker, payload),
    )

    with pytest.raises(GitLabScanError, match=r"page 1 \(HTTP 200\)"):
        GitLabProvider("token", "url", "42").fetch_open_merge_requests()


def test_fetch_rejects_malformed_json(mocker):
    response = _response(mocker, None)
    response.json.side_effect = ValueError("SENSITIVE_JSON_DETAIL")
    mocker.patch("git_nudge.providers.gitlab.requests.get", return_value=response)

    with pytest.raises(GitLabScanError) as exc_info:
        GitLabProvider("token", "url", "42").fetch_open_merge_requests()

    assert str(exc_info.value) == (
        "GitLab scan failed during JSON decoding on page 1 (HTTP 200)."
    )
    assert "SENSITIVE" not in str(exc_info.value)


@pytest.mark.parametrize(
    "change",
    [
        {"project_id": None},
        {"iid": None},
        {"title": ""},
        {"updated_at": "not-a-date"},
        {"updated_at": "2026-12-21T12:00:00"},
        {"author": None},
        {"assignees": None},
        {"draft": "yes"},
        {"draft": None},
        {"work_in_progress": 1},
    ],
)
def test_fetch_rejects_malformed_merge_request(mocker, change):
    payload = _merge_request(1)
    payload.update(change)
    mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        return_value=_response(mocker, [payload]),
    )

    with pytest.raises(
        GitLabScanError, match=r"data validation on page 1 \(HTTP 200\)"
    ):
        GitLabProvider("token", "url", "42").fetch_open_merge_requests()


@pytest.mark.parametrize("payload", [None, {}])
def test_fetch_fails_on_invalid_second_page(mocker, payload):
    mocker.patch(
        "git_nudge.providers.gitlab.requests.get",
        side_effect=[
            _response(mocker, [_merge_request(1)]),
            _response(mocker, payload),
        ],
    )

    with pytest.raises(GitLabScanError) as exc_info:
        GitLabProvider("token", "url", "42").fetch_open_merge_requests()

    assert str(exc_info.value) == (
        "GitLab scan failed during data validation on page 2 (HTTP 200)."
    )
