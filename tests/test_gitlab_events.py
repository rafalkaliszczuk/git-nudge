import json
from dataclasses import asdict

import pytest

from git_nudge.gitlab_events import WebhookRejected, normalize_webhook


INSTANCE = "https://gitlab.example.test/Team"
SECRET = "synthetic-token"
DELIVERY = "12345678-9abc-4def-8123-456789abcdef"
HEAD = "ab" * 20


@pytest.fixture
def headers():
    return {
        "X-Gitlab-Token": SECRET,
        "X-Gitlab-Instance": INSTANCE,
        "X-Gitlab-Event": "Merge Request Hook",
        "webhook-id": DELIVERY,
    }


@pytest.fixture
def mr():
    return {
        "object_kind": "merge_request",
        "project": {"id": 42},
        "object_attributes": {
            "id": 123,
            "iid": 7,
            "title": "Synthetic private text",
            "source_project_id": 88,
            "target_project_id": 42,
            "last_commit": {"id": HEAD.upper()},
            "oldrev": "e" * 40,
        },
    }


@pytest.fixture
def pipeline(headers):
    headers["X-Gitlab-Event"] = "Pipeline Hook"
    return {
        "object_kind": "pipeline",
        "project": {"id": 42},
        "object_attributes": {
            "iid": 99,
            "sha": "c" * 40,
            "ref": "refs/merge-requests/7/head",
        },
        "merge_request": {"iid": 7, "target_project_id": 42},
    }


def receive(headers, payload, *, projects=(42,), secret=SECRET, instance=INSTANCE):
    return normalize_webhook(
        headers,
        payload if isinstance(payload, bytes) else json.dumps(payload).encode(),
        gitlab_instance=instance,
        allowed_project_ids=projects,
        secret=secret,
    )


def test_authentication_precedes_parsing_and_never_logs_inputs(
    headers, mr, caplog, capsys
):
    headers["X-Gitlab-Token"] = "wrong-token"
    for payload in (b"not-json", mr):
        with pytest.raises(WebhookRejected, match="authentication") as error:
            receive(headers, payload)
        assert str(error.value) == "Webhook authentication failed."
    headers["X-Gitlab-Token"] = SECRET
    event = receive(headers, mr, instance="HTTPS://GitLab.example.test:443/Team/")
    assert asdict(event) == {
        "gitlab_instance": INSTANCE,
        "project_id": 42,
        "mr_iid": 7,
        "kind": "merge_request",
        "head_sha": HEAD,
        "delivery_id": DELIVERY,
    }
    with pytest.raises(WebhookRejected) as error:
        receive(headers, b'{"Synthetic private text":')
    assert "private" not in str(error.value)
    assert not caplog.records
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(
    "secret", ["", " ", None, "wrong-token", "é", "synthetic-token "]
)
def test_bad_token(headers, mr, secret):
    headers["X-Gitlab-Token"] = secret
    with pytest.raises(WebhookRejected):
        receive(headers, mr)
    if not secret or secret.isspace():
        with pytest.raises(WebhookRejected):
            receive(headers, mr, secret=secret)


@pytest.mark.parametrize(
    "name", ["X-Gitlab-Token", "X-Gitlab-Instance", "X-Gitlab-Event", "webhook-id"]
)
def test_missing_or_ambiguous_headers(headers, mr, name):
    headers[name.swapcase()] = headers[name]
    with pytest.raises(WebhookRejected):
        receive(headers, mr)
    del headers[name]
    assert receive(headers, mr).mr_iid == 7
    del headers[name.swapcase()]
    headers["X-Gitlab-Event-UUID"] = DELIVERY
    with pytest.raises(WebhookRejected):
        receive(headers, mr)


@pytest.mark.parametrize(
    "instance",
    [
        "https://other.example.test/Team",
        INSTANCE.lower(),
        INSTANCE + "?query",
        INSTANCE + "#fragment",
        "https://user:pass@gitlab.example.test/Team",
        "https://gitlab.example.test:broken/Team",
        "https://[broken",
        "gitlab.example.test",
        "https://gitlab.example.test/../Team",
        "https://gitlab.example.test/\nTeam",
    ],
)
def test_instance_must_match_trusted_base_url(headers, mr, instance):
    headers["X-Gitlab-Instance"] = instance
    with pytest.raises(WebhookRejected):
        receive(headers, mr)


@pytest.mark.parametrize("projects", [(), (88,), (True,), (42.0,), ("42",)])
def test_reject_unconfigured_projects_including_fork_source(headers, mr, projects):
    with pytest.raises(WebhookRejected):
        receive(headers, mr, projects=projects)


@pytest.mark.parametrize("bad", [True, False, 0, -1, 42.0, "42", None, [], {}])
def test_strict_ids(headers, mr, bad):
    mr["project"]["id"] = bad
    with pytest.raises(WebhookRejected):
        receive(headers, mr)
    mr["project"]["id"] = 42
    mr["object_attributes"]["iid"] = bad
    with pytest.raises(WebhookRejected):
        receive(headers, mr)


def test_conflicting_project_references(headers, mr):
    mr["object_attributes"]["target"] = {"id": 42}
    for obj, key in [
        (mr, "project_id"),
        (mr["object_attributes"], "project_id"),
        (mr["object_attributes"]["target"], "id"),
        (mr["object_attributes"], "target_project_id"),
    ]:
        obj[key] = 88
        with pytest.raises(WebhookRejected):
            receive(headers, mr, projects=(42, 88))
        obj[key] = 42


def test_pipeline_target_must_be_explicit_and_match_project(headers, pipeline):
    for target in (88, None, "42"):
        pipeline["merge_request"]["target_project_id"] = target
        with pytest.raises(WebhookRejected):
            receive(headers, pipeline, projects=(42, 88))
    del pipeline["merge_request"]["target_project_id"]
    with pytest.raises(WebhookRejected):
        receive(headers, pipeline)


def test_unlinked_pipeline_never_guesses_from_ref_or_pipeline_iid(headers, pipeline):
    del pipeline["merge_request"]
    assert receive(headers, pipeline) is None
    pipeline["merge_request"] = None
    assert receive(headers, pipeline) is None
    with pytest.raises(WebhookRejected):
        receive(headers, pipeline, projects=(88,))
    pipeline["merge_request"] = {"target_project_id": 42}
    with pytest.raises(WebhookRejected):
        receive(headers, pipeline)


def test_retries_preserve_identity_across_header_versions(headers, mr):
    headers["Idempotency-Key"] = DELIVERY.upper()
    first = receive(headers, mr)
    del headers["webhook-id"]
    headers["X-Gitlab-Webhook-UUID"] = "different-attempt"
    assert receive(headers, mr) == first
    headers["webhook-id"] = "f" * 8 + DELIVERY[8:]
    with pytest.raises(WebhookRejected):
        receive(headers, mr)


@pytest.mark.parametrize("value", ["", "not-an-id", None, DELIVERY + "\n"])
def test_reject_invalid_delivery_id(headers, mr, value):
    headers["webhook-id"] = value
    with pytest.raises(WebhookRejected):
        receive(headers, mr)


def test_delayed_pipeline_does_not_replace_mr_head(headers, mr, pipeline):
    current_headers = {
        **headers,
        "X-Gitlab-Event": "Merge Request Hook",
        "webhook-id": "d" * 8 + DELIVERY[8:],
    }
    current = receive(current_headers, mr)
    delayed = receive(headers, pipeline)
    assert delayed.kind == "pipeline"
    assert delayed.delivery_id != current.delivery_id
    assert (delayed.gitlab_instance, delayed.project_id, delayed.mr_iid) == (
        INSTANCE,
        42,
        7,
    )
    assert delayed.head_sha == "c" * 40
    assert receive(current_headers, mr) == current
    assert current.head_sha == HEAD


def test_absent_head_is_unknown_and_never_uses_oldrev(headers, mr):
    del mr["object_attributes"]["last_commit"]
    assert receive(headers, mr).head_sha is None


def test_missing_pipeline_sha(headers, pipeline):
    del pipeline["object_attributes"]["sha"]
    assert receive(headers, pipeline).head_sha is None


def test_non_default_port_and_long_commit_id(headers, mr):
    headers["X-Gitlab-Instance"] = "https://[::1]:8443/"
    mr["object_attributes"]["last_commit"]["id"] = "A" * 64
    event = receive(headers, mr, instance="https://[::1]:8443")
    assert event.gitlab_instance == "https://[::1]:8443"
    assert event.head_sha == "a" * 64
    headers["X-Gitlab-Instance"] = "https://[::1]extra:8443/"
    with pytest.raises(WebhookRejected):
        receive(headers, mr, instance="https://[::1]:8443")


@pytest.mark.parametrize("value", [True, 123, "abcd", "g" * 40, "0" * 40, "a" * 41])
def test_reject_invalid_sha(headers, mr, value):
    mr["object_attributes"]["last_commit"]["id"] = value
    with pytest.raises(WebhookRejected):
        receive(headers, mr)


@pytest.mark.parametrize(
    "body", [b"\xff", b"{", b"[]", b"null", b'{"id":1,"id":2}', b'{"object_kind":{}}']
)
def test_invalid_json_or_shape(headers, body):
    with pytest.raises(WebhookRejected):
        receive(headers, body)


@pytest.mark.parametrize("extra", [b'"project":{"id":88}', b'"value":NaN'])
def test_ambiguous_or_non_json_fields_rejected(headers, mr, extra):
    body = b"{" + extra + b"," + json.dumps(mr).encode()[1:]
    with pytest.raises(WebhookRejected):
        receive(headers, body)


def test_wrong_or_unsupported_kind(headers, mr):
    headers["X-Gitlab-Event"] = "Pipeline Hook"
    with pytest.raises(WebhookRejected):
        receive(headers, mr)
    headers["X-Gitlab-Event"] = "Push Hook"
    mr["object_kind"] = "push"
    with pytest.raises(WebhookRejected):
        receive(headers, mr)
