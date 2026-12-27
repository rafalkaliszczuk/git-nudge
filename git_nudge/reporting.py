"""Build immutable, deterministic reports from a complete provider scan."""

import datetime
from dataclasses import dataclass, replace
from enum import Enum
from typing import Sequence

from git_nudge.providers.base import MergeRequest, MergeRequestId


SLACK_MAX_DISPLAY_LIMIT = 24


class ReportPlanError(ValueError):
    """The scan data cannot produce a stable report plan."""


class ExclusionReason(str, Enum):
    UPDATED_AFTER_CUTOFF = "updated_after_cutoff"


class HiddenReason(str, Enum):
    DISPLAY_LIMIT = "display_limit"


@dataclass(frozen=True)
class ExcludedMergeRequest:
    request: MergeRequest
    reason: ExclusionReason


@dataclass(frozen=True)
class HiddenMergeRequest:
    request: MergeRequest
    reason: HiddenReason


@dataclass(frozen=True)
class ReportPlan:
    reference_time_utc: datetime.datetime
    cutoff_utc: datetime.datetime
    stale_threshold_days: int
    display_limit: int
    total_candidates: int
    total_qualifying: int
    displayed: tuple[MergeRequest, ...]
    hidden: tuple[HiddenMergeRequest, ...]
    excluded: tuple[ExcludedMergeRequest, ...]
    skipped_drafts: tuple[MergeRequest, ...] = ()

    @property
    def displayed_count(self) -> int:
        return len(self.displayed)

    @property
    def hidden_count(self) -> int:
        return len(self.hidden)

    @property
    def excluded_count(self) -> int:
        return len(self.excluded)

    @property
    def skipped_drafts_count(self) -> int:
        return len(self.skipped_drafts)

    @property
    def overflow_count(self) -> int:
        return self.hidden_count


def build_report_plan(
    candidates: Sequence[MergeRequest],
    *,
    reference_time_utc: datetime.datetime,
    stale_threshold_days: int = 2,
    display_limit: int = 5,
) -> ReportPlan:
    """Select and order one complete scan without I/O or clock reads."""
    reference_time = _as_utc(reference_time_utc, "reference time")
    if (
        not isinstance(stale_threshold_days, int)
        or isinstance(stale_threshold_days, bool)
        or stale_threshold_days < 0
    ):
        raise ReportPlanError("Stale threshold must be a non-negative integer.")
    if (
        not isinstance(display_limit, int)
        or isinstance(display_limit, bool)
        or display_limit < 0
    ):
        raise ReportPlanError("Display limit must be a non-negative integer.")

    cutoff = reference_time - datetime.timedelta(days=stale_threshold_days)
    unique: dict[MergeRequestId, MergeRequest] = {}
    for candidate in candidates:
        request = _normalize_request(candidate)
        existing = unique.get(request.id)
        if existing is None or request.updated_at_utc > existing.updated_at_utc:
            unique[request.id] = request
        elif request.updated_at_utc == existing.updated_at_utc and existing != request:
            raise ReportPlanError(
                "The scan contains conflicting duplicate merge requests with the same update time."
            )

    skipped_drafts = tuple(request for request in unique.values() if request.is_draft)
    active_requests = [request for request in unique.values() if not request.is_draft]
    ordered = sorted(active_requests, key=_display_order)
    if stale_threshold_days == 0:
        qualifying = ordered
        excluded: list[ExcludedMergeRequest] = []
    else:
        qualifying = [
            request for request in ordered if request.updated_at_utc <= cutoff
        ]
        excluded = [
            ExcludedMergeRequest(request, ExclusionReason.UPDATED_AFTER_CUTOFF)
            for request in ordered
            if request.updated_at_utc > cutoff
        ]

    effective_limit = min(display_limit, SLACK_MAX_DISPLAY_LIMIT)
    displayed = tuple(qualifying[:effective_limit])
    hidden = tuple(
        HiddenMergeRequest(request, HiddenReason.DISPLAY_LIMIT)
        for request in qualifying[effective_limit:]
    )

    return ReportPlan(
        reference_time_utc=reference_time,
        cutoff_utc=cutoff,
        stale_threshold_days=stale_threshold_days,
        display_limit=effective_limit,
        total_candidates=len(unique),
        total_qualifying=len(qualifying),
        displayed=displayed,
        hidden=hidden,
        excluded=tuple(excluded),
        skipped_drafts=tuple(sorted(skipped_drafts, key=_display_order)),
    )


def _display_order(request: MergeRequest) -> tuple[datetime.datetime, int, int, str]:
    return (
        request.updated_at_utc,
        request.id.project_id,
        request.id.iid,
        request.id.instance,
    )


def _normalize_request(request: MergeRequest) -> MergeRequest:
    if not isinstance(request, MergeRequest):
        raise ReportPlanError("The scan contains an invalid merge request.")
    if (
        not isinstance(request.id, MergeRequestId)
        or not isinstance(request.id.instance, str)
        or not request.id.instance
        or not isinstance(request.id.project_id, int)
        or isinstance(request.id.project_id, bool)
        or request.id.project_id < 1
        or not isinstance(request.id.iid, int)
        or isinstance(request.id.iid, bool)
        or request.id.iid < 1
    ):
        raise ReportPlanError(
            "The scan contains a merge request without a stable identity."
        )
    if (
        not isinstance(request.title, str)
        or not request.title
        or not isinstance(request.url, str)
        or not request.url
        or not isinstance(request.author, str)
        or not request.author
        or not isinstance(request.assignees, tuple)
        or any(
            not isinstance(assignee, str) or not assignee
            for assignee in request.assignees
        )
        or not isinstance(request.is_draft, bool)
    ):
        raise ReportPlanError("The scan contains an invalid merge request.")
    updated_at = _as_utc(request.updated_at_utc, "merge request update time")
    if request.updated_at_utc.tzinfo is datetime.UTC:
        return request
    return replace(request, updated_at_utc=updated_at)


def _as_utc(value: datetime.datetime, field: str) -> datetime.datetime:
    if not isinstance(value, datetime.datetime):
        raise ReportPlanError(f"The {field} must be a timezone-aware datetime.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ReportPlanError(f"The {field} must be a timezone-aware datetime.")
    return value.astimezone(datetime.UTC)
