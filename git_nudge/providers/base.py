from abc import ABC, abstractmethod
import datetime
from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True, order=True)
class MergeRequestId:
    """Stable identity for a GitLab merge request."""

    instance: str
    project_id: int
    iid: int


@dataclass(frozen=True)
class MergeRequest:
    """A validated open merge request returned by a provider scan."""

    id: MergeRequestId
    title: str
    url: str
    updated_at_utc: datetime.datetime
    author: str
    assignees: tuple[str, ...]
    is_draft: bool = False


class BaseProvider(ABC):
    def __init__(self, token: str, api_url: str, project_id: str):
        self.token = token
        self.api_url = api_url
        self.project_id = project_id

    @abstractmethod
    def fetch_open_merge_requests(self) -> Sequence[MergeRequest]:
        pass
