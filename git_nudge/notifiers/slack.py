import requests
import logging
import datetime
from typing import List, Dict, Any, Optional
from git_nudge.providers.base import StaleRequest
from git_nudge.notifiers.base import BaseNotifier
from datetime import timedelta

logger = logging.getLogger(__name__)


class SlackDeliveryError(Exception):
    """A Slack delivery failure with diagnostics safe to log."""


def _as_utc(value: datetime.datetime) -> datetime.datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=datetime.UTC)
    return value.astimezone(datetime.UTC)


class SlackNotifier(BaseNotifier):
    def __init__(self, webhook_url: str):
        self.webhook_url = webhook_url
        self.request_timeout = 10
        self.repo_url = "https://github.com/rafalkaliszczuk/git-nudge"

    def send_notifications(
        self,
        stale_threshold: int,
        requests_display_limit: int,
        stale_requests: List[StaleRequest],
        scan_cutoff: Optional[datetime.datetime] = None,
    ) -> None:
        if not stale_requests:
            logger.info("No stale MRs found. Skipping.")
            return

        blocks = self._prepare_blocks(
            stale_threshold, requests_display_limit, stale_requests, scan_cutoff
        )

        try:
            response = requests.post(
                url=self.webhook_url,
                json={"blocks": blocks},
                timeout=self.request_timeout,
            )
        except requests.exceptions.Timeout:
            raise SlackDeliveryError(
                "Slack delivery outcome unknown (request timed out)."
            ) from None
        except requests.exceptions.RequestException:
            raise SlackDeliveryError(
                "Slack delivery failed (transport error)."
            ) from None

        if not 200 <= response.status_code < 300:
            raise SlackDeliveryError(
                f"Slack delivery failed (HTTP status {response.status_code})."
            )

        logger.info("Slack notification sent successfully.")

    def _prepare_blocks(
        self,
        stale_threshold: int,
        requests_display_limit: int,
        stale_requests: List[StaleRequest],
        scan_cutoff: Optional[datetime.datetime] = None,
    ) -> List[Dict[str, Any]]:
        total_count = len(stale_requests)

        sorted_requests = sorted(stale_requests, key=lambda x: _as_utc(x.updated_at))
        display_limit = min(max(requests_display_limit, 0), 24)
        stale_requests_to_display = sorted_requests[:display_limit]
        hidden_count = total_count - len(stale_requests_to_display)

        cutoff = _as_utc(scan_cutoff or datetime.datetime.now(datetime.UTC))
        stale_date = (cutoff - timedelta(days=stale_threshold)).strftime("%Y-%m-%d")
        base_url = "/".join(stale_requests[0].url.split("/")[:-1])
        noun = "request" if total_count == 1 else "requests"
        pronoun = "it" if total_count == 1 else "them"
        if stale_threshold == 0:
            all_mrs_url = f"{base_url}?state=opened"
            all_mrs_link_text = "Browse all open MRs in GitLab"
            header = f"found {total_count} open {noun}"
        else:
            all_mrs_url = f"{base_url}?state=opened&updated_before={stale_date}"
            all_mrs_link_text = f"Browse open MRs updated before {stale_date} in GitLab"
            header = (
                f"found {total_count} stale {noun} with no updates for "
                f"{stale_threshold}+ days"
            )

        blocks: List[Dict[str, Any]] = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"⏳ *GitNudge* {header}. \n"
                        f"_Please take a moment to review and unblock {pronoun}._"
                    ),
                },
            },
        ]

        for index, req in enumerate(stale_requests_to_display):
            assignees = ", ".join(req.assignees) if req.assignees else "None"
            updated_at = _as_utc(req.updated_at)
            formatted_date = updated_at.strftime("%Y-%m-%d %H:%M UTC")

            # Escape special characters for Slack mrkdwn
            safe_title = (
                req.title.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
            )

            blocks.append(
                {
                    "type": "context",
                    "elements": [
                        {
                            "type": "mrkdwn",
                            "text": (
                                f"*<{req.url}|{safe_title}>*\n"
                                f"👤 *Author:* {req.author}  |  📅 *Updated:* {formatted_date}  |  👀 *Assignees:* {assignees}"
                            ),
                        }
                    ],
                }
            )
            if index < len(stale_requests_to_display) - 1:
                blocks.append({"type": "divider"})

        if hidden_count:
            hidden_noun = "request" if hidden_count == 1 else "requests"
            hidden_verb = "is" if hidden_count == 1 else "are"
            blocks.append(
                {
                    "type": "context",
                    "elements": [
                        {
                            "type": "mrkdwn",
                            "text": f"📥 ... and *{hidden_count} more* {hidden_noun} {hidden_verb} waiting in the queue. <{all_mrs_url}|{all_mrs_link_text} →>",
                        }
                    ],
                }
            )

        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"🛡️ Powered by *<{self.repo_url}|GitNudge>*",
                    }
                ],
            }
        )

        return blocks
