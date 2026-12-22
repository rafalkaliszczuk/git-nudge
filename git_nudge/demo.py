"""Deterministic offline demo data and output for GitNudge."""

import datetime

from git_nudge.notifiers.slack import SlackNotifier
from git_nudge.providers.base import MergeRequest, MergeRequestId
from git_nudge.reporting import ReportPlan, build_report_plan


DEMO_REFERENCE_TIME = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)
DEMO_STALE_THRESHOLD_DAYS = 2
DEMO_DISPLAY_LIMIT = 3

DEMO_MERGE_REQUESTS = (
    MergeRequest(
        MergeRequestId("https://gitlab.example.invalid", 4242, 17),
        "Add deterministic invoice export",
        "https://gitlab.example.invalid/samples/ledger/-/merge_requests/17",
        datetime.datetime(2026, 3, 7, 9, 30, tzinfo=datetime.UTC),
        "alex-sample",
        ("sam-sample",),
    ),
    MergeRequest(
        MergeRequestId("https://gitlab.example.invalid", 4242, 18),
        "Document the quarterly close checklist",
        "https://gitlab.example.invalid/samples/ledger/-/merge_requests/18",
        datetime.datetime(2026, 3, 8, 12, 0, tzinfo=datetime.UTC),
        "casey-sample",
        (),
    ),
    MergeRequest(
        MergeRequestId("https://gitlab.example.invalid", 4242, 19),
        "Improve payment retry handling",
        "https://gitlab.example.invalid/samples/ledger/-/merge_requests/19",
        datetime.datetime(2026, 3, 9, 14, 15, tzinfo=datetime.UTC),
        "jordan-sample",
        ("taylor-sample",),
    ),
)


def build_demo_plan() -> ReportPlan:
    """Build the bundled report with a fixed clock and normal report planner."""
    return build_report_plan(
        DEMO_MERGE_REQUESTS,
        reference_time_utc=DEMO_REFERENCE_TIME,
        stale_threshold_days=DEMO_STALE_THRESHOLD_DAYS,
        display_limit=DEMO_DISPLAY_LIMIT,
    )


def run_demo() -> None:
    """Print the normal Slack report format and explain every selection."""
    plan = build_demo_plan()
    blocks = SlackNotifier(webhook_url="").format_report(plan)

    print("GitNudge demo — bundled synthetic data; no API or Slack delivery")
    print(f"Reference time: {plan.reference_time_utc.isoformat()}")
    print(f"Stale cutoff: {plan.cutoff_utc.isoformat()}")
    print("\nSlack report preview:")
    for block in blocks:
        if block["type"] == "section":
            print(block["text"]["text"])
        elif block["type"] == "context":
            print(block["elements"][0]["text"])

    print("\nDecision details:")
    for request in plan.displayed:
        print(
            f"INCLUDED — {request.title}: last updated "
            f"{request.updated_at_utc.isoformat()}, on or before the "
            f"{plan.stale_threshold_days}-day cutoff."
        )
    for excluded in plan.excluded:
        request = excluded.request
        print(
            f"RECENT — {request.title}: last updated "
            f"{request.updated_at_utc.isoformat()}, after the "
            f"{plan.stale_threshold_days}-day cutoff."
        )
