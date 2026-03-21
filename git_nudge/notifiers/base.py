from abc import ABC, abstractmethod
from typing import List
from git_nudge.providers.base import StaleRequest


class BaseNotifier(ABC):
    @abstractmethod
    def send_notifications(
        self,
        stale_threshold: int,
        requests_display_limit: int,
        stale_requests: List[StaleRequest],
    ):
        pass
