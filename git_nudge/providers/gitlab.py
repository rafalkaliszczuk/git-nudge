from git_nudge.providers.base import BaseProvider, StaleRequest
from typing import List, Dict, Any
import datetime
import requests


class GitLabProvider(BaseProvider):
    def __init__(self, token: str, api_url: str, project_id: str, stale_threshold: int):
        super().__init__(token, api_url, project_id, stale_threshold)

    def get_stale_requests(self) -> List[StaleRequest]:
        headers = {"PRIVATE-TOKEN": self.token}
        page = 1
        stale_mrs = []
        now = datetime.datetime.now(datetime.UTC)

        while True:
            params: Dict[str, Any] = {
                "state": "opened",
                "per_page": 100,
                "page": page,
            }
            url = f"{self.api_url}/projects/{self.project_id}/merge_requests"
            response = requests.get(url, headers=headers, params=params)

            if response.status_code != 200:
                print("Error fetching MRs:", response.text)
                return []

            mrs = response.json()
            if not mrs:
                break

            for mr in mrs:
                last_update = datetime.datetime.fromisoformat(mr["updated_at"])

                if (now - last_update).days >= self.stale_threshold:
                    stale_mrs.append(
                        StaleRequest(
                            title=mr["title"],
                            url=mr["web_url"],
                            updated_at=last_update,
                            author=mr["author"]["username"],
                            assignees=[
                                assignee["username"] for assignee in mr["assignees"]
                            ]
                            if mr["assignees"]
                            else [],
                        )
                    )

            page += 1

        return sorted(stale_mrs, key=lambda x: x.updated_at)
