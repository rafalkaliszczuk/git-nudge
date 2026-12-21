from typing import Any, Dict, List
import datetime

import requests
from typing import Optional

from git_nudge.providers.base import BaseProvider, StaleRequest


class GitLabScanError(RuntimeError):
    """A safe summary of a failed or incomplete GitLab scan."""


class GitLabProvider(BaseProvider):
    CONNECT_TIMEOUT_SECONDS = 5
    READ_TIMEOUT_SECONDS = 15

    def __init__(self, token: str, api_url: str, project_id: str, stale_threshold: int):
        super().__init__(token, api_url, project_id, stale_threshold)

    def get_stale_requests(
        self, scan_cutoff: Optional[datetime.datetime] = None
    ) -> List[StaleRequest]:
        headers = {"PRIVATE-TOKEN": self.token}
        page = 1
        stale_mrs = []
        cutoff = scan_cutoff or datetime.datetime.now(datetime.UTC)
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=datetime.UTC)
        else:
            cutoff = cutoff.astimezone(datetime.UTC)
        stale_before = cutoff - datetime.timedelta(days=self.stale_threshold)

        while True:
            params: Dict[str, Any] = {
                "state": "opened",
                "per_page": 100,
                "page": page,
            }
            url = f"{self.api_url}/projects/{self.project_id}/merge_requests"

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
                merge_requests = response.json()
            except (ValueError, UnicodeDecodeError):
                raise GitLabScanError(
                    f"GitLab scan failed during JSON decoding on page {page} (HTTP {status_code})."
                ) from None

            if not isinstance(merge_requests, list):
                raise GitLabScanError(
                    f"GitLab scan failed during data validation on page {page} (HTTP {status_code})."
                )

            if not merge_requests:
                break

            page_stale_mrs = []
            for merge_request in merge_requests:
                try:
                    stale_request = self._parse_merge_request(merge_request)
                except (KeyError, TypeError, ValueError):
                    raise GitLabScanError(
                        f"GitLab scan failed during data validation on page {page} (HTTP {status_code})."
                    ) from None

                if (
                    self.stale_threshold == 0
                    or stale_request.updated_at <= stale_before
                ):
                    page_stale_mrs.append(stale_request)

            stale_mrs.extend(page_stale_mrs)
            page += 1

        return sorted(stale_mrs, key=lambda request: request.updated_at)

    @staticmethod
    def _parse_merge_request(merge_request: Any) -> StaleRequest:
        if not isinstance(merge_request, dict):
            raise ValueError

        title = merge_request.get("title")
        url = merge_request.get("web_url")
        updated_at_value = merge_request.get("updated_at")
        author = merge_request.get("author")
        assignees = merge_request.get("assignees")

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

        return StaleRequest(
            title=title,
            url=url,
            updated_at=updated_at.astimezone(datetime.UTC),
            author=author_username,
            assignees=assignee_usernames,
        )
