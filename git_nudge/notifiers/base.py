from abc import ABC, abstractmethod
import datetime
from typing import List, Optional
from git_nudge.providers.base import StaleRequest


class BaseNotifier(ABC):
    @abstractmethod
    def send_notifications(
        self,
        stale_threshold: int,
        requests_display_limit: int,
        stale_requests: List[StaleRequest],
        scan_cutoff: Optional[datetime.datetime] = None,
    ):
        pass
