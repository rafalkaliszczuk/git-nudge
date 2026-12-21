import argparse
from importlib.metadata import version
import os
import sys
import logging
import datetime
from dotenv import load_dotenv
from git_nudge.providers.gitlab import GitLabProvider, GitLabScanError
from git_nudge.notifiers.slack import SlackDeliveryError, SlackNotifier

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("git-nudge")


def _build_parser():
    parser = argparse.ArgumentParser(
        description="Notify your team about stale GitLab merge requests."
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {version('git-nudge')}",
    )
    return parser


def validate_config() -> tuple[int, int]:
    """Validate required settings and return the numeric reminder settings."""
    required_vars = ["GITLAB_TOKEN", "GITLAB_PROJECT_ID", "SLACK_WEBHOOK_URL"]
    missing = [var for var in required_vars if not os.getenv(var, "").strip()]
    if missing:
        logger.error(f"Missing required environment variables: {', '.join(missing)}")
        sys.exit(1)

    numeric_settings = {
        "STALE_THRESHOLD_DAYS": ("2", 0),
        "REQUESTS_DISPLAY_LIMIT": ("5", 1),
    }
    parsed_settings = {}
    for name, (default, minimum) in numeric_settings.items():
        try:
            value = int(os.getenv(name, default))
        except ValueError:
            logger.error("Invalid configuration for %s: expected an integer.", name)
            sys.exit(1)

        if value < minimum:
            if name == "STALE_THRESHOLD_DAYS":
                requirement = "zero or greater"
            else:
                requirement = "at least one"
            logger.error("Invalid configuration for %s: must be %s.", name, requirement)
            sys.exit(1)

        parsed_settings[name] = value

    return (
        parsed_settings["STALE_THRESHOLD_DAYS"],
        parsed_settings["REQUESTS_DISPLAY_LIMIT"],
    )


def main():
    _build_parser().parse_args()

    load_dotenv()
    stale_threshold, requests_display_limit = validate_config()

    token = os.getenv("GITLAB_TOKEN")
    project_id = os.getenv("GITLAB_PROJECT_ID")

    api_url = os.getenv("GITLAB_API_URL", "https://gitlab.com/api/v4")

    logger.info(
        f"Starting GitNudge for project {project_id} (threshold: {stale_threshold} days)"
    )

    try:
        provider = GitLabProvider(
            token=token,
            api_url=api_url,
            project_id=project_id,
            stale_threshold=stale_threshold,
        )

        scan_cutoff = datetime.datetime.now(datetime.UTC)
        logger.info("Fetching stale Merge Requests from GitLab...")
        try:
            results = provider.get_stale_requests(scan_cutoff)
        except GitLabScanError as error:
            logger.error("%s", error)
            sys.exit(1)
        logger.info(f"Found {len(results)} stale requests.")

        if not results:
            logger.info("No stale MRs found. Nothing to notify.")
            return

        logger.info("Sending notifications to Slack...")
        notifier = SlackNotifier(webhook_url=os.getenv("SLACK_WEBHOOK_URL"))
        notifier.send_notifications(
            stale_threshold, requests_display_limit, results, scan_cutoff
        )

        logger.info("GitNudge process completed successfully.")

    except SlackDeliveryError as e:
        logger.error("%s", e)
        sys.exit(1)
    except Exception as e:
        logger.error(f"An unexpected error occurred: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
