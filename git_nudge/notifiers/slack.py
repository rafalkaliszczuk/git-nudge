import requests
import logging
from typing import List, Dict, Any
from git_nudge.providers.base import StaleRequest
from git_nudge.notifiers.base import BaseNotifier
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


class SlackDeliveryError(Exception):
    """A Slack delivery failure with diagnostics safe to log."""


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
    ) -> None:
        if not stale_requests:
            logger.info("No stale MRs found. Skipping.")
            return

        blocks = self._prepare_blocks(
            stale_threshold, requests_display_limit, stale_requests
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
    ) -> List[Dict[str, Any]]:
        total_count = len(stale_requests)

        sorted_requests = sorted(stale_requests, key=lambda x: x.updated_at)
        stale_requests_to_display = sorted_requests[:requests_display_limit]

        stale_date = (datetime.now() - timedelta(days=stale_threshold)).strftime(
            "%Y-%m-%d"
        )
        base_url = "/".join(stale_requests[0].url.split("/")[:-1])
        all_mrs_url = f"{base_url}?state=opened&updated_before={stale_date}"

        noun = "request" if total_count == 1 else "requests"
        pronoun = "it" if total_count == 1 else "them"

        blocks: List[Dict[str, Any]] = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"⏳ *GitNudge* found {total_count} stale {noun} with no updates for {stale_threshold}+ days. \n"
                        f"_Please take a moment to review and unblock {pronoun}._"
                    ),
                },
            },
            {"type": "divider"},
        ]

        for req in stale_requests_to_display:
            assignees = ", ".join(req.assignees) if req.assignees else "None"
            formatted_date = req.updated_at.strftime("%Y-%m-%d %H:%M UTC")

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
            blocks.append({"type": "divider"})

        if total_count > requests_display_limit:
            blocks.append(
                {
                    "type": "context",
                    "elements": [
                        {
                            "type": "mrkdwn",
                            "text": f"📥 ... and *{total_count - requests_display_limit} more* requests are waiting in the queue. <{all_mrs_url}|View all stale MRs on GitLab →>",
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
