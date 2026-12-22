from abc import ABC, abstractmethod
from git_nudge.reporting import ReportPlan


class BaseNotifier(ABC):
    @abstractmethod
    def send_notifications(self, plan: ReportPlan) -> None:
        pass
