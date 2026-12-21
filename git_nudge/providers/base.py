from abc import ABC, abstractmethod
import datetime
from dataclasses import dataclass
from typing import List, Optional


class BaseProvider(ABC):
    def __init__(self, token: str, api_url: str, project_id: str, stale_threshold: int):
        self.token = token
        self.api_url = api_url
        self.project_id = project_id
        self.stale_threshold = stale_threshold

    @abstractmethod
    def get_stale_requests(
        self, scan_cutoff: Optional[datetime.datetime] = None
    ) -> List["StaleRequest"]:
        pass


@dataclass
class StaleRequest:
    title: str
    url: str
    updated_at: datetime.datetime
    author: str
    assignees: List[str]
