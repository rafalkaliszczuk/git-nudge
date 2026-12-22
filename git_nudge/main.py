import argparse
from importlib.metadata import version
import os
import sys
import logging
import datetime
from dotenv import load_dotenv
from git_nudge.providers.gitlab import GitLabProvider, GitLabScanError
from git_nudge.notifiers.slack import SlackDeliveryError, SlackNotifier
from git_nudge.reporting import ReportPlanError, build_report_plan

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("git-nudge")


def _build_parser():
    parser = argparse.ArgumentParser(
        description="Notify your team about stale GitLab merge requests."
    )
    parser.add_argument(
        "command",
        nargs="?",
        help="run the offline demo with bundled synthetic data",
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
    parser = _build_parser()
    args = parser.parse_args()

    if args.command not in (None, "demo"):
        parser.error(f"unrecognized arguments: {args.command}")

    if args.command == "demo":
        from git_nudge.demo import run_demo

        run_demo()
        return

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
        )

        reference_time_utc = datetime.datetime.now(datetime.UTC)
        logger.info("Fetching open Merge Requests from GitLab...")
        try:
            candidates = provider.fetch_open_merge_requests()
        except GitLabScanError as error:
            logger.error("%s", error)
            sys.exit(1)
        try:
            plan = build_report_plan(
                candidates,
                reference_time_utc=reference_time_utc,
                stale_threshold_days=stale_threshold,
                display_limit=requests_display_limit,
            )
        except ReportPlanError as error:
            logger.error("Report planning failed: %s", error)
            sys.exit(1)
        logger.info("Found %s stale requests.", plan.total_qualifying)

        if not plan.total_qualifying:
            logger.info("No stale MRs found. Nothing to notify.")
            return

        logger.info("Sending notifications to Slack...")
        notifier = SlackNotifier(webhook_url=os.getenv("SLACK_WEBHOOK_URL"))
        notifier.send_notifications(plan)

        logger.info("GitNudge process completed successfully.")

    except SlackDeliveryError as e:
        logger.error("%s", e)
        sys.exit(1)
    except Exception as e:
        logger.error(f"An unexpected error occurred: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
