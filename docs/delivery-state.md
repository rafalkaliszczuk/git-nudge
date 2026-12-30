# Delivery state

`git_nudge.delivery_state.DeliveryStore` coordinates creation of one Slack
root and its first reply. It has no network client. The scan CLI and incoming
webhook notifier do not use this store.

## Storage and identity

Give all workers on one host the same persistent SQLite file in a private,
writable directory outside the checkout. The constructor creates the file
and tables on first use. Protect the file, journal and backups as operational
data. Losing the file or restoring stale state can cause duplicate posts.
Stop senders and verify Slack references before resuming after data loss.
Separate replicas with independent disks cannot coordinate through this store.

Use the Slack workspace ID and the normalized GitLab base URL, numeric project
ID and MR IID as the key. Use the same canonical spelling every time, including
any installation path. The first reservation pins the channel ID. Changing
channels raises `DeliveryConflict`. Preserve Slack timestamps as exact strings.

Each reservation uses a short SQLite write transaction. Only the worker that
receives a **new** reservation may send, once, after the transaction commits.
No database lock spans the external call. A pending attempt stores the
delivery ID, optional head SHA and a unique attempt ID. The SHA is context for
recovery and does not determine event ordering. The store keeps processed
delivery IDs per key without expiry. They cover creation of this pair only.
Edits and reminders need their own delivery handling.

## Offline example

This example simulates two confirmed writes. A real adapter must verify the
external result and associate it with the original attempt.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from git_nudge.delivery_state import DeliveryKey, DeliveryStore, MessageRef

key = DeliveryKey("T1", "https://gitlab.example", 42, 7)
with TemporaryDirectory() as directory:
    store = DeliveryStore(Path(directory) / "state.sqlite")
    for ts in ("1720000000.000001", "1720000000.000002"):
        write = store.reserve(key, "C1", "event-a", head_sha="a" * 40)
        assert write is not None
        found = MessageRef(write.attempt_id, "T1", "C1", ts, write.thread_ts)
        store.reconcile(write, found)

    assert store.reserve(key, "C1", "event-a") is None
    assert store.read(key).processed_ids == {"event-a"}
```

A reservation with `thread_ts=None` creates the root. Confirming it saves the
root without marking the delivery processed. Reserve again for the reply,
using its `thread_ts` as the parent. Confirming the reply saves its timestamp
and the delivery ID atomically. If the pair already exists, `reserve` records
the delivery ID idempotently and returns `None`. A competing delivery that
encounters `WritePending` must defer and recheck its own ID later.

## Recovery

Disable automatic retries of external creates. After a timeout, lost response,
process exit or database error, inspect `store.read(key)`. A stored
`pending` value can only be used to reconcile. Never resend from a snapshot.
Allow a live sender to finish before intervening. There is no lease timeout.

Use `store.reconcile(pending, result)` with one of these outcomes.

| Evidence | Result | Effect |
| --- | --- | --- |
| Exactly one verified message from this attempt | `MessageRef` | Adopt the timestamp and continue from the saved step. |
| Sender stopped and definitive proof the write did not and cannot take effect | `Resolution.CONFIRMED_ABSENT` | Release only this attempt. Reserve again before sending. |
| Anything else, including multiple matches or incomplete history | `Resolution.UNKNOWN` | Keep the reservation and block further creates for this key. |

The adapter must verify authorship and correlate the exact attempt, for
example through a durable external marker. A matching title, an empty search
or elapsed time alone cannot establish the outcome. Leave the attempt pending
if reliable evidence is unavailable. The store checks the attempt, workspace,
channel, parent and conflicting local references. Stale or conflicting results
raise `DeliveryConflict` without changing state. SQLite errors propagate.
If a local confirmation fails, recover the original result before retrying.
This protocol cannot guarantee exactly-once delivery across Slack and SQLite.
