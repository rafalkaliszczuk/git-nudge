import datetime
from itertools import permutations

import pytest

from git_nudge.providers.base import MergeRequest, MergeRequestId
from git_nudge.reporting import (
    ExclusionReason,
    ReportPlanError,
    build_report_plan,
)


REFERENCE_TIME = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)


def _request(
    project_id,
    iid,
    updated_at,
    *,
    instance="https://gitlab.invalid",
    title=None,
    is_draft=False,
):
    if isinstance(updated_at, str):
        updated_at = datetime.datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    return MergeRequest(
        id=MergeRequestId(instance, project_id, iid),
        title=title or f"MR {project_id}/{iid}",
        url=f"{instance}/project-{project_id}/-/merge_requests/{iid}",
        updated_at_utc=updated_at,
        author="reviewer",
        assignees=("assignee",),
        is_draft=is_draft,
    )


def test_boundary_totals_items_and_exclusion_reasons_use_one_fixed_clock():
    cutoff = datetime.datetime(2026, 3, 8, 12, 0, tzinfo=datetime.UTC)
    candidates = [
        _request(42, 1, cutoff + datetime.timedelta(seconds=1)),
        _request(42, 2, cutoff),
        _request(42, 3, cutoff - datetime.timedelta(seconds=1)),
    ]

    plan = build_report_plan(
        candidates,
        reference_time_utc=REFERENCE_TIME,
        stale_threshold_days=2,
        display_limit=1,
    )

    assert plan.reference_time_utc == REFERENCE_TIME
    assert plan.cutoff_utc == cutoff
    assert plan.total_candidates == 3
    assert plan.total_qualifying == 2
    assert plan.displayed_count == 1
    assert plan.hidden_count == 1
    assert plan.excluded_count == 1
    assert [request.id.iid for request in plan.displayed] == [3]
    assert [item.request.id.iid for item in plan.hidden] == [2]
    assert [item.reason.value for item in plan.hidden] == ["display_limit"]
    assert [(item.request.id.iid, item.reason) for item in plan.excluded] == [
        (1, ExclusionReason.UPDATED_AFTER_CUTOFF)
    ]


def test_equal_timestamps_sort_by_project_then_merge_request_number():
    timestamp = datetime.datetime(2026, 3, 1, 0, 0, tzinfo=datetime.UTC)
    candidates = [
        _request(20, 1, timestamp),
        _request(10, 9, timestamp),
        _request(10, 2, timestamp),
        _request(10, 1, timestamp),
    ]

    plans = [
        build_report_plan(
            list(order), reference_time_utc=REFERENCE_TIME, display_limit=5
        )
        for order in permutations(candidates)
    ]

    expected = [(10, 1), (10, 2), (10, 9), (20, 1)]
    assert all(
        [(request.id.project_id, request.id.iid) for request in plan.displayed]
        == expected
        for plan in plans
    )


def test_plan_normalizes_reference_and_candidate_offsets_to_utc():
    reference = datetime.datetime.fromisoformat("2026-03-10T14:00:00+02:00")
    updated = datetime.datetime.fromisoformat("2026-03-08T14:00:00+02:00")

    plan = build_report_plan([_request(42, 1, updated)], reference_time_utc=reference)

    assert plan.reference_time_utc == REFERENCE_TIME
    assert plan.cutoff_utc == datetime.datetime(2026, 3, 8, 12, 0, tzinfo=datetime.UTC)
    assert plan.displayed[0].updated_at_utc == plan.cutoff_utc
    assert plan.displayed[0].updated_at_utc.tzinfo is datetime.UTC


def test_zero_threshold_keeps_all_open_requests_including_future_updates():
    plan = build_report_plan(
        [
            _request(42, 1, REFERENCE_TIME + datetime.timedelta(minutes=1)),
            _request(42, 2, REFERENCE_TIME - datetime.timedelta(days=30)),
        ],
        reference_time_utc=REFERENCE_TIME,
        stale_threshold_days=0,
        display_limit=5,
    )

    assert plan.total_candidates == 2
    assert plan.total_qualifying == 2
    assert plan.displayed_count == 2
    assert plan.hidden_count == 0
    assert plan.excluded == ()
    assert plan.cutoff_utc == REFERENCE_TIME


def test_effective_display_limit_is_capped_and_can_be_zero():
    candidates = [
        _request(42, iid, REFERENCE_TIME - datetime.timedelta(days=3))
        for iid in range(1, 27)
    ]

    capped = build_report_plan(
        candidates, reference_time_utc=REFERENCE_TIME, display_limit=50
    )
    empty_display = build_report_plan(
        candidates, reference_time_utc=REFERENCE_TIME, display_limit=0
    )

    assert capped.display_limit == 24
    assert capped.displayed_count == 24
    assert capped.hidden_count == 2
    assert empty_display.display_limit == 0
    assert empty_display.displayed == ()
    assert empty_display.hidden_count == 26


def test_identical_duplicate_is_collapsed_but_conflicting_duplicate_is_rejected():
    request = _request(42, 1, REFERENCE_TIME - datetime.timedelta(days=3))
    plan = build_report_plan([request, request], reference_time_utc=REFERENCE_TIME)

    assert plan.total_candidates == 1
    assert plan.total_qualifying == 1
    assert len(plan.displayed) == 1

    conflicting = _request(
        42,
        1,
        REFERENCE_TIME - datetime.timedelta(days=3),
        title="Different payload for the same stable ID",
    )
    with pytest.raises(ReportPlanError, match="same update time"):
        build_report_plan([request, conflicting], reference_time_utc=REFERENCE_TIME)


def test_drafts_are_skipped_before_the_display_limit():
    stale = REFERENCE_TIME - datetime.timedelta(days=3)
    drafts = [
        _request(iid, iid, stale, title=f"Draft: MR {iid}", is_draft=True)
        for iid in range(1, 6)
    ]
    eligible = [_request(iid, iid, stale) for iid in range(6, 9)]

    plan = build_report_plan(
        drafts + eligible,
        reference_time_utc=REFERENCE_TIME,
        display_limit=5,
    )

    assert plan.total_candidates == 8
    assert plan.total_qualifying == 3
    assert [request.id.iid for request in plan.displayed] == [6, 7, 8]
    assert plan.skipped_drafts_count == 5
    assert plan.overflow_count == 0


def test_all_draft_input_has_no_eligible_or_displayed_requests():
    stale = REFERENCE_TIME - datetime.timedelta(days=3)
    candidates = [
        _request(iid, iid, stale, title=f"Draft: MR {iid}", is_draft=True)
        for iid in range(1, 6)
    ]

    plan = build_report_plan(candidates, reference_time_utc=REFERENCE_TIME)

    assert plan.total_candidates == 5
    assert plan.total_qualifying == 0
    assert plan.displayed == ()
    assert plan.skipped_drafts_count == 5
    assert plan.overflow_count == 0


def test_overlapping_pages_keep_latest_duplicate_before_age_filter_in_any_order():
    older = _request(
        42,
        7,
        REFERENCE_TIME - datetime.timedelta(days=4),
        title="Older page copy",
    )
    newer = _request(
        42,
        7,
        REFERENCE_TIME - datetime.timedelta(hours=1),
        title="Newer page copy",
    )

    for candidates in ([older, newer], [newer, older]):
        plan = build_report_plan(candidates, reference_time_utc=REFERENCE_TIME)

        assert plan.total_candidates == 1
        assert plan.total_qualifying == 0
        assert plan.displayed == ()
        assert [item.request.title for item in plan.excluded] == ["Newer page copy"]


def test_latest_stale_duplicate_wins_across_overlapping_page_order():
    older = _request(
        42,
        7,
        REFERENCE_TIME - datetime.timedelta(days=5),
        title="Older page copy",
    )
    latest = _request(
        42,
        7,
        REFERENCE_TIME - datetime.timedelta(days=4),
        title="Latest page copy",
    )

    for candidates in ([older, latest], [latest, older]):
        plan = build_report_plan(candidates, reference_time_utc=REFERENCE_TIME)

        assert plan.total_candidates == 1
        assert plan.total_qualifying == 1
        assert [request.title for request in plan.displayed] == ["Latest page copy"]


def test_duplicate_identity_includes_gitlab_instance_project_and_iid():
    timestamp = REFERENCE_TIME - datetime.timedelta(days=3)
    candidates = [
        _request(42, 7, timestamp, instance="https://gitlab-one.invalid"),
        _request(42, 7, timestamp, instance="https://gitlab-two.invalid"),
        _request(84, 7, timestamp, instance="https://gitlab-one.invalid"),
    ]

    plan = build_report_plan(candidates, reference_time_utc=REFERENCE_TIME)

    assert plan.total_candidates == 3
    assert plan.total_qualifying == 3
    assert plan.displayed_count == 3


@pytest.mark.parametrize(
    "reference",
    [
        datetime.datetime(2026, 3, 10, 12, 0),
        None,
    ],
)
def test_plan_rejects_missing_or_naive_reference_time(reference):
    with pytest.raises(ReportPlanError, match="reference time"):
        build_report_plan([], reference_time_utc=reference)


def test_empty_plan_has_zeroed_counts_and_immutable_collections():
    plan = build_report_plan([], reference_time_utc=REFERENCE_TIME)

    assert plan.total_candidates == 0
    assert plan.total_qualifying == 0
    assert plan.displayed == ()
    assert plan.hidden == ()
    assert plan.excluded == ()
