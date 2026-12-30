from typing import Any, Dict, List
import datetime

import requests

from git_nudge.providers.base import BaseProvider, MergeRequest, MergeRequestId


class GitLabScanError(RuntimeError):
    """A safe summary of a failed or incomplete GitLab scan."""


class GitLabProvider(BaseProvider):
    CONNECT_TIMEOUT_SECONDS = 5
    READ_TIMEOUT_SECONDS = 15

    def __init__(self, token: str, api_url: str, project_id: str):
        super().__init__(token, api_url, project_id)

    def fetch_open_merge_requests(self) -> List[MergeRequest]:
        headers = {"PRIVATE-TOKEN": self.token}
        page = 1
        all_merge_requests = []

        while True:
            params: Dict[str, Any] = {
                "state": "opened",
                "per_page": 100,
                "page": page,
            }
            url = (
                f"{self.api_url.rstrip('/')}/projects/{self.project_id}/merge_requests"
            )

            try:
                response = requests.get(
                    url,
                    headers=headers,
                    params=params,
                    timeout=(self.CONNECT_TIMEOUT_SECONDS, self.READ_TIMEOUT_SECONDS),
                )
            except requests.exceptions.ConnectTimeout:
                raise GitLabScanError(
                    f"GitLab scan failed during connection on page {page} (timeout)."
                ) from None
            except requests.exceptions.ReadTimeout:
                raise GitLabScanError(
                    f"GitLab scan failed during response read on page {page} (timeout)."
                ) from None
            except requests.exceptions.Timeout:
                raise GitLabScanError(
                    f"GitLab scan failed during request on page {page} (timeout)."
                ) from None
            except requests.exceptions.RequestException:
                raise GitLabScanError(
                    f"GitLab scan failed during request on page {page}."
                ) from None

            status_code = response.status_code
            if status_code != 200:
                raise GitLabScanError(
                    f"GitLab scan failed during request on page {page} (HTTP {status_code})."
                )

            try:
                page_payload = response.json()
            except (ValueError, UnicodeDecodeError):
                raise GitLabScanError(
                    f"GitLab scan failed during JSON decoding on page {page} (HTTP {status_code})."
                ) from None

            if not isinstance(page_payload, list):
                raise GitLabScanError(
                    f"GitLab scan failed during data validation on page {page} (HTTP {status_code})."
                )

            if not page_payload:
                break

            page_merge_requests = []
            for merge_request in page_payload:
                try:
                    request = self._parse_merge_request(merge_request)
                except (KeyError, TypeError, ValueError):
                    raise GitLabScanError(
                        f"GitLab scan failed during data validation on page {page} (HTTP {status_code})."
                    ) from None
                page_merge_requests.append(request)

            all_merge_requests.extend(page_merge_requests)
            page += 1

        return all_merge_requests

    def _parse_merge_request(self, merge_request: Any) -> MergeRequest:
        if not isinstance(merge_request, dict):
            raise ValueError

        project_id = merge_request.get("project_id")
        iid = merge_request.get("iid")
        title = merge_request.get("title")
        url = merge_request.get("web_url")
        updated_at_value = merge_request.get("updated_at")
        author = merge_request.get("author")
        assignees = merge_request.get("assignees")
        draft_value = merge_request.get("draft")
        work_in_progress_value = merge_request.get("work_in_progress")

        if (
            not isinstance(project_id, int)
            or isinstance(project_id, bool)
            or project_id < 1
        ):
            raise ValueError
        if not isinstance(iid, int) or isinstance(iid, bool) or iid < 1:
            raise ValueError
        if not isinstance(title, str) or not title:
            raise ValueError
        if not isinstance(url, str) or not url:
            raise ValueError
        if not isinstance(updated_at_value, str) or not updated_at_value:
            raise ValueError
        if not isinstance(author, dict):
            raise ValueError
        author_username = author.get("username")
        if not isinstance(author_username, str) or not author_username:
            raise ValueError
        if not isinstance(assignees, list):
            raise ValueError
        if "draft" in merge_request and not isinstance(draft_value, bool):
            raise ValueError
        if "work_in_progress" in merge_request and not isinstance(
            work_in_progress_value, bool
        ):
            raise ValueError

        try:
            updated_at = datetime.datetime.fromisoformat(updated_at_value)
        except ValueError:
            raise ValueError from None
        if updated_at.tzinfo is None or updated_at.utcoffset() is None:
            raise ValueError

        assignee_usernames = []
        for assignee in assignees:
            if not isinstance(assignee, dict):
                raise ValueError
            username = assignee.get("username")
            if not isinstance(username, str) or not username:
                raise ValueError
            assignee_usernames.append(username)

        return MergeRequest(
            id=MergeRequestId(
                instance=self._instance_identity(), project_id=project_id, iid=iid
            ),
            title=title,
            url=url,
            updated_at_utc=updated_at.astimezone(datetime.UTC),
            author=author_username,
            assignees=tuple(assignee_usernames),
            is_draft=(
                draft_value is True
                or work_in_progress_value is True
                or title.casefold().startswith(("draft:", "wip:"))
            ),
        )

    def _instance_identity(self) -> str:
        api_url = self.api_url.rstrip("/")
        if api_url.endswith("/api/v4"):
            return api_url[: -len("/api/v4")]
        return api_url
