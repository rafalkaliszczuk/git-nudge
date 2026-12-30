"""Authenticate GitLab project webhooks and extract immutable MR observations."""

import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from hmac import compare_digest
from typing import Any, Literal, Never
from urllib.parse import urlsplit


class WebhookRejected(ValueError):
    """A fixed diagnostic safe to log without headers or payloads."""


@dataclass(frozen=True)
class GitLabEvent:
    gitlab_instance: str
    project_id: int
    mr_iid: int
    delivery_id: str
    kind: Literal["merge_request", "pipeline"]
    head_sha: str | None


def normalize_webhook(
    headers: Mapping[str, str],
    body: bytes,
    *,
    gitlab_instance: str,
    allowed_project_ids: Collection[int],
    secret: str,
) -> GitLabEvent | None:
    """Return one observation, or None for a pipeline with no MR association.

    The caller supplies trusted configuration and a size-limited request body.
    A pipeline SHA identifies the revision tested, which may differ from the
    current MR head. Arrival order does not imply freshness.
    """
    fields: dict[str, str] = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not name.isascii() or name.lower() in fields:
            raise WebhookRejected("Invalid webhook headers.")
        fields[name.lower()] = value

    token = fields.get("x-gitlab-token")
    if (
        not isinstance(secret, str)
        or not secret.strip()
        or not secret.isascii()
        or not isinstance(token, str)
        or not token.isascii()
        or not compare_digest(secret, token)
    ):
        raise WebhookRejected("Webhook authentication failed.")

    instance = _instance(gitlab_instance)
    if _instance(fields.get("x-gitlab-instance")) != instance:
        raise WebhookRejected("Unexpected GitLab instance.")
    delivery_id = _delivery_id(fields)
    payload = _decode(body)
    project_id = _positive_id(_object(payload.get("project")).get("id"))
    if (
        not all(type(i) is int and i > 0 for i in allowed_project_ids)
        or project_id not in allowed_project_ids
    ):
        raise WebhookRejected("Project is not allowed.")
    _check_project(payload, "project_id", project_id)

    attributes = _object(payload.get("object_attributes"))
    _check_project(attributes, "project_id", project_id)
    kind = payload.get("object_kind")
    hook = fields.get("x-gitlab-event")
    if kind == "merge_request" and hook == "Merge Request Hook":
        mr = attributes
        _check_project(mr, "target_project_id", project_id)
        if "target" in mr:
            _check_project(_object(mr["target"]), "id", project_id)
        commit = mr.get("last_commit")
        sha = None if commit is None else _object(commit).get("id")
    elif kind == "pipeline" and hook == "Pipeline Hook":
        if payload.get("merge_request") is None:
            return None
        mr = _object(payload["merge_request"])
        _check_project(mr, "project_id", project_id)
        # A fork pipeline can reference an MR belonging to another project.
        if _positive_id(mr.get("target_project_id")) != project_id:
            raise WebhookRejected("Conflicting webhook projects.")
        sha = attributes.get("sha")
    else:
        raise WebhookRejected("Unsupported or inconsistent webhook type.")

    return GitLabEvent(
        gitlab_instance=instance,
        project_id=project_id,
        mr_iid=_positive_id(mr.get("iid")),
        delivery_id=delivery_id,
        kind=kind,
        head_sha=_head_sha(sha),
    )


def _instance(value: str | None) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]+", value):
        raise WebhookRejected("Invalid GitLab instance.")
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
    except ValueError:
        raise WebhookRejected("Invalid GitLab instance.") from None
    if (
        url.scheme not in ("https", "http")
        or not host
        or port == 0
        or any(char in value for char in "?#\\%")
        or not re.fullmatch(r"[\w.:-]+", host)
        or any(part in (".", "..") for part in url.path.split("/"))
    ):
        raise WebhookRejected("Invalid GitLab instance.")
    authority = f"[{host}]" if ":" in host else host
    explicit_port = f":{port}" if port else ""
    if url.netloc.lower() != authority + explicit_port:
        raise WebhookRejected("Invalid GitLab instance.")
    if port != {"https": 443, "http": 80}[url.scheme]:
        authority += explicit_port
    return f"{url.scheme}://{authority}{url.path.rstrip('/')}"


def _delivery_id(headers: Mapping[str, str]) -> str:
    # GitLab sends the same retry-stable ID under both names during migration.
    ids = set()
    for name in ("webhook-id", "idempotency-key"):
        if name in headers:
            value = headers[name]
            if not isinstance(value, str) or not re.fullmatch(
                r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value.lower()
            ):
                raise WebhookRejected("Invalid delivery ID.")
            ids.add(value.lower())
    if len(ids) != 1:
        raise WebhookRejected("Missing or conflicting delivery ID.")
    return ids.pop()


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise WebhookRejected("Duplicate JSON fields.")
    return fields


def _reject_constant(_: str) -> Never:
    raise ValueError


def _decode(body: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=_unique_fields,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        raise WebhookRejected("Invalid webhook JSON.") from None
    return _object(payload)


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise WebhookRejected("Invalid webhook structure.")
    return value


def _positive_id(value: Any) -> int:
    if type(value) is not int or value < 1:
        raise WebhookRejected("Invalid project or merge request ID.")
    return value


def _check_project(obj: dict[str, Any], key: str, project_id: int) -> None:
    if key in obj and _positive_id(obj[key]) != project_id:
        raise WebhookRejected("Conflicting webhook projects.")


def _head_sha(value: Any) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", value)
        or not value.strip("0")
    ):
        raise WebhookRejected("Invalid commit SHA.")
    return value.lower()
