import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from git_nudge.delivery_state import (
    DeliveryConflict,
    DeliveryKey,
    DeliveryStore,
    MessageRef,
    Resolution,
    WritePending,
)
from git_nudge.gitlab_events import GitLabEvent, normalize_webhook


KEY = DeliveryKey("T1", "https://gitlab.example", 42, 7)
ROOT = "1720000000.000001"
REPLY = "1720000000.000002"


@pytest.fixture
def path(tmp_path):
    return tmp_path / "deliveries.sqlite"


def receipt(write, ts):
    return MessageRef(
        write.attempt_id, write.key.workspace, write.channel, ts, write.thread_ts
    )


def test_restart_after_each_step_and_replay(path):
    root = DeliveryStore(path).reserve(KEY, "C1", "event-a", head_sha="a" * 40)
    assert root.thread_ts is None
    assert DeliveryStore(path).read(KEY).pending == root
    DeliveryStore(path).reconcile(root, receipt(root, ROOT))

    store = DeliveryStore(path)
    state = store.read(KEY)
    assert state.root_ts == ROOT
    assert state.pending is state.first_reply_ts is None
    assert not state.processed_ids

    reply = store.reserve(KEY, "C1", "event-a", head_sha="a" * 40)
    assert reply.thread_ts == ROOT
    store.reconcile(reply, receipt(reply, REPLY))

    restarted = DeliveryStore(path)
    assert restarted.reserve(KEY, "C1", "event-a") is None
    assert restarted.reserve(KEY, "C1", "event-b") is None
    state = restarted.read(KEY)
    assert (state.channel, state.root_ts, state.first_reply_ts) == ("C1", ROOT, REPLY)
    assert state.processed_ids == {"event-a", "event-b"}


@pytest.mark.parametrize("same_id", [True, False])
def test_concurrent_reservations_across_connections(path, same_id):
    count = 8
    barrier = Barrier(count)

    def reserve(i):
        barrier.wait(timeout=10)
        store = DeliveryStore(path)
        try:
            return store.reserve(KEY, "C1", "event" if same_id else str(i))
        except WritePending:
            return None

    with ThreadPoolExecutor(count) as pool:
        for thread_ts, ts in [(None, ROOT), (ROOT, REPLY)]:
            writes = [w for w in pool.map(reserve, range(count)) if w]
            assert len(writes) == 1
            write = writes[0]
            assert write.thread_ts == thread_ts
            DeliveryStore(path).reconcile(write, receipt(write, ts))

        assert all(w is None for w in pool.map(reserve, range(count)))
    expected = {"event"} if same_id else {str(i) for i in range(count)}
    assert DeliveryStore(path).read(KEY).processed_ids == expected


@pytest.mark.parametrize("is_reply", [False, True])
def test_unknown_write_blocks_all_retries_until_recovered(path, is_reply):
    store = DeliveryStore(path)
    if is_reply:
        root = store.reserve(KEY, "C1", "event")
        store.reconcile(root, receipt(root, ROOT))
    write = store.reserve(KEY, "C1", "event")
    store.reconcile(write, Resolution.UNKNOWN)

    restarted = DeliveryStore(path)
    for event in ("event", "other"):
        with pytest.raises(WritePending):
            restarted.reserve(KEY, "C1", event)
    state = restarted.read(KEY)
    assert not state.processed_ids
    assert state.pending == write
    ts = REPLY if is_reply else ROOT
    restarted.reconcile(state.pending, receipt(write, ts))
    next_write = restarted.reserve(KEY, "C1", "event")
    if is_reply:
        assert next_write is None
    else:
        assert next_write.thread_ts == ROOT


def test_confirmed_absence_retries_only_reply_and_fences_old_result(path):
    store = DeliveryStore(path)
    root = store.reserve(KEY, "C1", "event")
    store.reconcile(root, receipt(root, ROOT))
    failed = store.reserve(KEY, "C1", "event")
    store.reconcile(failed, Resolution.CONFIRMED_ABSENT)

    restarted = DeliveryStore(path)
    retry = restarted.reserve(KEY, "C1", "event")
    assert retry.thread_ts == ROOT
    assert retry.attempt_id != failed.attempt_id
    with pytest.raises(DeliveryConflict):
        restarted.reconcile(failed, receipt(failed, REPLY))
    with pytest.raises(DeliveryConflict):
        restarted.reconcile(failed, Resolution.CONFIRMED_ABSENT)
    assert restarted.read(KEY).pending == retry
    restarted.reconcile(retry, receipt(retry, REPLY))
    assert restarted.read(KEY).processed_ids == {"event"}


@pytest.mark.parametrize(
    "change",
    [
        {"channel": "C2"},
        {"workspace": "T2"},
        {"attempt_id": "unrelated"},
        {"thread_ts": "111.222"},
        {"thread_ts": None},
        {"ts": ROOT},
        {"ts": ""},
        {"ts": "not-a-timestamp"},
    ],
)
def test_unmatched_evidence_cannot_clear_pending_reply(path, change):
    store = DeliveryStore(path)
    root = store.reserve(KEY, "C1", "event")
    store.reconcile(root, receipt(root, ROOT))
    reply = store.reserve(KEY, "C1", "event")
    with pytest.raises(DeliveryConflict):
        store.reconcile(reply, replace(receipt(reply, REPLY), **change))
    assert store.read(KEY).pending == reply


@pytest.mark.parametrize(
    "other",
    [
        replace(KEY, workspace="T2"),
        replace(KEY, gitlab_instance="https://gitlab.example/subpath"),
        replace(KEY, project_id=43),
        replace(KEY, mr_iid=8),
    ],
)
def test_mapping_and_delivery_ids_are_scoped_to_the_entire_key(path, other):
    store = DeliveryStore(path)
    for ts in (ROOT, REPLY):
        write = store.reserve(KEY, "C1", "event")
        store.reconcile(write, receipt(write, ts))
    assert store.read(other) is None
    assert store.reserve(other, "C1", "event").thread_ts is None
    assert store.read(KEY).processed_ids == {"event"}
    assert not store.read(other).processed_ids
    with pytest.raises(DeliveryConflict):
        store.reserve(KEY, "C2", "another")


def test_crash_after_reservation_does_not_authorize_another_send(path):
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os
import sys
from git_nudge.delivery_state import DeliveryKey, DeliveryStore

key = DeliveryKey("T1", "https://gitlab.example", 42, 7)
DeliveryStore(sys.argv[1]).reserve(key, "C1", "event")
os._exit(17)
""",
            str(path),
        ],
        timeout=10,
    )
    assert process.returncode == 17
    restarted = DeliveryStore(path)
    with pytest.raises(WritePending):
        restarted.reserve(KEY, "C1", "event")
    pending = restarted.read(KEY).pending
    restarted.reconcile(pending, receipt(pending, ROOT))
    assert restarted.reserve(KEY, "C1", "event").thread_ts == ROOT


def test_failed_local_commit_keeps_pending_and_rolls_back_processed_id(path):
    store = DeliveryStore(path)
    root = store.reserve(KEY, "C1", "event")
    store.reconcile(root, receipt(root, ROOT))
    reply = store.reserve(KEY, "C1", "event")
    db = sqlite3.connect(path)
    try:
        db.execute("""CREATE TRIGGER fail_update BEFORE UPDATE ON threads
                      BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="write failed"):
            store.reconcile(reply, receipt(reply, REPLY))
        db.execute("DROP TRIGGER fail_update")
    finally:
        db.close()

    restarted = DeliveryStore(path)
    state = restarted.read(KEY)
    assert state.pending == reply
    assert not state.processed_ids
    assert state.first_reply_ts is None
    with pytest.raises(WritePending):
        restarted.reserve(KEY, "C1", "other")
    restarted.reconcile(reply, receipt(reply, REPLY))
    assert restarted.read(KEY).processed_ids == {"event"}


def test_previously_bound_message_cannot_be_adopted_by_another_mr(path):
    store = DeliveryStore(path)
    root = store.reserve(KEY, "C1", "event")
    store.reconcile(root, receipt(root, ROOT))
    other = replace(KEY, mr_iid=8)
    attempt = store.reserve(other, "C1", "event")
    with pytest.raises(DeliveryConflict):
        store.reconcile(attempt, receipt(attempt, ROOT))
    assert store.read(other).pending == attempt


@pytest.mark.parametrize(
    "change",
    [
        {"workspace": ""},
        {"gitlab_instance": "https://user:pass@gitlab.example"},
        {"gitlab_instance": "https://gitlab.example?query"},
        {"gitlab_instance": "https://gitlab.example/"},
        {"project_id": True},
        {"mr_iid": 0},
    ],
)
def test_invalid_identity_is_rejected(change):
    with pytest.raises(ValueError):
        replace(KEY, **change)


def test_invalid_attempt_never_reserves_a_thread(path):
    with pytest.raises(ValueError):
        DeliveryStore(":memory:")
    store = DeliveryStore(path)
    for channel, event, sha in [
        ("", "event", None),
        ("C1", " ", None),
        ("C1", "e", ""),
    ]:
        with pytest.raises(ValueError):
            store.reserve(KEY, channel, event, head_sha=sha)
    assert store.read(KEY) is None


def test_normalized_gitlab_events_share_one_thread_across_retries(path):
    instance = "https://gitlab.example/Team"
    mr_id = "12345678-9abc-4def-8123-456789abcdef"
    pipeline_id = "22222222-9abc-4def-8123-456789abcdef"

    def receive(hook, payload, headers) -> GitLabEvent:
        event = normalize_webhook(
            {
                "X-Gitlab-Token": "synthetic-token",
                "X-Gitlab-Instance": "HTTPS://GitLab.example:443/Team/",
                "X-Gitlab-Event": hook,
                **headers,
            },
            json.dumps({"project": {"id": 42}, **payload}).encode(),
            gitlab_instance=instance,
            allowed_project_ids={42},
            secret="synthetic-token",
        )
        assert isinstance(event, GitLabEvent)
        return event

    def reserve(event: GitLabEvent):
        key = DeliveryKey("T1", event.gitlab_instance, event.project_id, event.mr_iid)
        return DeliveryStore(path).reserve(
            key, "C1", event.delivery_id, head_sha=event.head_sha
        )

    payload = {
        "object_kind": "merge_request",
        "object_attributes": {"id": 123, "iid": 7, "last_commit": {"id": "A" * 40}},
    }
    mr = receive("Merge Request Hook", payload, {"webhook-id": mr_id.upper()})
    retry = receive("Merge Request Hook", payload, {"Idempotency-Key": mr_id})
    pipeline = receive(
        "Pipeline Hook",
        {
            "object_kind": "pipeline",
            "object_attributes": {"iid": 99},
            "merge_request": {"iid": 7, "target_project_id": 42},
        },
        {"webhook-id": pipeline_id},
    )

    key = DeliveryKey("T1", instance, 42, 7)
    root = reserve(mr)
    assert root.key == key
    assert root.delivery_id == mr_id
    assert root.head_sha == "a" * 40
    with pytest.raises(WritePending):
        reserve(retry)
    DeliveryStore(path).reconcile(root, receipt(root, ROOT))
    reply = reserve(retry)
    assert reply.thread_ts == ROOT
    DeliveryStore(path).reconcile(reply, receipt(reply, REPLY))

    assert pipeline.head_sha is None
    for event in (mr, retry, pipeline, pipeline):
        assert reserve(event) is None
    state = DeliveryStore(path).read(key)
    assert (state.root_ts, state.first_reply_ts) == (ROOT, REPLY)
    assert state.processed_ids == {mr_id, pipeline_id}
