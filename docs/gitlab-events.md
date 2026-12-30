# GitLab event intake

`git_nudge.gitlab_events.normalize_webhook` authenticates a GitLab project
webhook and extracts an immutable MR observation. It runs offline. It starts
no server, makes no requests, stores no deliveries and leaves the CLI unchanged.

## Try a synthetic delivery

```python
import json

from git_nudge.gitlab_events import normalize_webhook

headers = {
    "X-Gitlab-Token": "synthetic-token",
    "X-Gitlab-Instance": "https://gitlab.example.test",
    "X-Gitlab-Event": "Merge Request Hook",
    "webhook-id": "12345678-9abc-4def-8123-456789abcdef",
}
body = json.dumps({
    "object_kind": "merge_request",
    "project": {"id": 42},
    "object_attributes": {
        "target_project_id": 42,
        "iid": 7,
        "last_commit": {"id": "a" * 40},
    },
}).encode()
event = normalize_webhook(
    headers, body,
    gitlab_instance="https://gitlab.example.test/",
    allowed_project_ids={42},
    secret="synthetic-token",
)
assert event is not None
assert (event.project_id, event.mr_iid) == (42, 7)
assert event.head_sha == "a" * 40
```

## Trust boundary

- Supply the expected instance, positive integer project IDs and a nonblank
  ASCII secret from trusted configuration. Use a separate secret per trust
  boundary. Anyone with the secret can claim any project on its allowlist.
- The caller must enforce TLS, limit request size, reject repeated headers
  before converting them to a string mapping and supply the UTF-8 JSON body
  as bytes. The function checks `X-Gitlab-Token` with a constant-time comparison
  before parsing the body. Signature-only webhooks are unsupported.
- Use the instance base URL without `/api/v4`. The required
  `X-Gitlab-Instance` must match after lowercasing scheme and host, removing
  the default port and trimming trailing slashes. Preserve installation path
  case. Use ASCII HTTP(S) URLs without credentials, escapes, query or fragment.
- `WebhookRejected` signals authentication, allowlist or validation failure.
  Log only the fixed exception message. Keep headers, bodies and traceback
  locals out of diagnostics. The module emits no logs.

## Event fields and replay

The [delivery headers](https://docs.gitlab.com/user/project/integrations/webhooks/#delivery-headers)
and [event payloads](https://docs.gitlab.com/user/project/integrations/webhook_events/)
determine the following fields.

| Field | Source |
| --- | --- |
| `gitlab_instance` | Normalized configured base URL |
| `project_id` | Allowlisted `project.id`, a positive integer |
| `mr_iid` | Positive integer from `object_attributes.iid` for MR hooks or `merge_request.iid` for pipelines |
| `delivery_id` | Lowercase UUID from `webhook-id` or `Idempotency-Key`. Both must agree if present. |
| `kind` | `merge_request` or `pipeline`, consistent with `X-Gitlab-Event` |
| `head_sha` | Lowercase full commit ID (40 or 64 hex digits), or `None` if missing or null |

MR hooks use `object_attributes.last_commit.id`. A fork source is allowed
when the target matches the configured project. Pipeline hooks use
`object_attributes.sha` and require `merge_request.target_project_id` to equal
the pipeline project. Cross-project pipelines are rejected. An absent or null
`merge_request` returns `None` after authentication and project checks.
Branch names, URLs and pipeline IIDs never establish MR identity.

A retry produces the same observation. Store processed delivery IDs with the
workspace and MR identity in the consuming service. Events can arrive out of
order. A pipeline SHA describes the tested revision, which may be an older
commit or a temporary merge result. Verify it against the current MR head
before using CI results. Never advance the current head based on arrival order.

Run `python -m pytest -q tests/test_gitlab_events.py` for offline coverage.
