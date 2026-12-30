"""Durable reservations for creating an MR's Slack root and first reply."""

import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4


class WritePending(RuntimeError):
    """A sender may still be active or its outcome may need reconciliation."""


class DeliveryConflict(RuntimeError):
    """The proposed transition conflicts with the saved mapping or attempt."""


def _identifier(value: str) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and not any(c.isspace() or not c.isprintable() for c in value)
    )


@dataclass(frozen=True)
class DeliveryKey:
    workspace: str
    gitlab_instance: str
    project_id: int
    mr_iid: int

    def __post_init__(self) -> None:
        if not _identifier(self.workspace) or not _identifier(self.gitlab_instance):
            raise ValueError("Invalid workspace or GitLab instance.")
        url = urlsplit(self.gitlab_instance)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username is not None
            or "?" in self.gitlab_instance
            or "#" in self.gitlab_instance
            or self.gitlab_instance.endswith("/")
        ):
            raise ValueError("Expected a normalized GitLab base URL.")
        for number in (self.project_id, self.mr_iid):
            if type(number) is not int or not 1 <= number <= 2**63 - 1:
                raise ValueError("Expected a positive project ID and MR IID.")


@dataclass(frozen=True)
class PendingWrite:
    key: DeliveryKey
    channel: str
    delivery_id: str
    head_sha: str | None
    attempt_id: str
    thread_ts: str | None  # None for the root, otherwise the confirmed root ts.


@dataclass(frozen=True)
class MessageRef:
    """One verified Slack result, correlated with a specific attempt."""

    attempt_id: str
    workspace: str
    channel: str
    ts: str
    thread_ts: str | None


class Resolution(Enum):
    UNKNOWN = "unknown"
    CONFIRMED_ABSENT = "confirmed_absent"


@dataclass(frozen=True)
class DeliveryState:
    channel: str
    root_ts: str | None
    first_reply_ts: str | None
    pending: PendingWrite | None
    processed_ids: frozenset[str]


def _pending(key: DeliveryKey, row: sqlite3.Row) -> PendingWrite | None:
    if row["attempt_id"] is None:
        return None
    return PendingWrite(
        key,
        row["channel"],
        row["delivery_id"],
        row["head_sha"],
        row["attempt_id"],
        row["root_ts"],
    )


def _lookup(db: sqlite3.Connection, key: DeliveryKey) -> sqlite3.Row | None:
    return db.execute(
        """SELECT * FROM threads
           WHERE workspace = ? AND gitlab_instance = ? AND project_id = ? AND mr_iid = ?""",
        astuple(key),
    ).fetchone()


def _mark_processed(db: sqlite3.Connection, thread_id: int, delivery_id: str) -> None:
    db.execute(
        "INSERT INTO processed(thread_id, delivery_id) VALUES (?, ?) "
        "ON CONFLICT(thread_id, delivery_id) DO NOTHING",
        (thread_id, delivery_id),
    )


class DeliveryStore:
    """Share one persistent local file across all senders on the same host."""

    def __init__(self, path: str | Path):
        if not str(path) or str(path) == ":memory:":
            raise ValueError("A persistent database path is required.")
        self._path = Path(path).absolute()
        with self._transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS threads (
                    id INTEGER PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    gitlab_instance TEXT NOT NULL,
                    project_id INTEGER NOT NULL,
                    mr_iid INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    root_ts TEXT,
                    first_reply_ts TEXT,
                    attempt_id TEXT UNIQUE,
                    delivery_id TEXT,
                    head_sha TEXT,
                    UNIQUE (workspace, gitlab_instance, project_id, mr_iid),
                    CHECK (first_reply_ts IS NULL OR root_ts IS NOT NULL),
                    CHECK ((attempt_id IS NULL) = (delivery_id IS NULL)),
                    CHECK (attempt_id IS NULL OR first_reply_ts IS NULL)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS processed (
                    thread_id INTEGER NOT NULL REFERENCES threads(id),
                    delivery_id TEXT NOT NULL,
                    PRIMARY KEY (thread_id, delivery_id)
                )
            """)

    @contextmanager
    def _transaction(self, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = FULL")
            with db:
                # Take the writer lock before checking state, including on first use.
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    def read(self, key: DeliveryKey) -> DeliveryState | None:
        """Read a consistent snapshot. A saved attempt never authorizes a send."""
        with self._transaction(write=False) as db:
            row = _lookup(db, key)
            if row is None:
                return None
            ids = db.execute(
                "SELECT delivery_id FROM processed WHERE thread_id = ?", (row["id"],)
            )
            return DeliveryState(
                row["channel"],
                row["root_ts"],
                row["first_reply_ts"],
                _pending(key, row),
                frozenset(item[0] for item in ids),
            )

    def reserve(
        self,
        key: DeliveryKey,
        channel: str,
        delivery_id: str,
        *,
        head_sha: str | None = None,
    ) -> PendingWrite | None:
        """Reserve the next missing message, or record a completed delivery."""
        if not _identifier(channel) or not _identifier(delivery_id):
            raise ValueError("Invalid channel or delivery ID.")
        if head_sha is not None and not _identifier(head_sha):
            raise ValueError("Invalid head SHA.")
        with self._transaction() as db:
            db.execute(
                """INSERT INTO threads(workspace, gitlab_instance, project_id, mr_iid, channel)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(workspace, gitlab_instance, project_id, mr_iid) DO NOTHING""",
                (*astuple(key), channel),
            )
            row = _lookup(db, key)
            assert row is not None
            if row["channel"] != channel:
                raise DeliveryConflict("Channel differs from the original mapping.")
            if row["attempt_id"] is not None:
                raise WritePending("Resolve the pending write before retrying.")
            if row["first_reply_ts"] is not None:
                _mark_processed(db, row["id"], delivery_id)
                return None

            attempt_id = uuid4().hex
            db.execute(
                """UPDATE threads SET attempt_id = ?, delivery_id = ?, head_sha = ?
                   WHERE id = ?""",
                (attempt_id, delivery_id, head_sha, row["id"]),
            )
            return PendingWrite(
                key, channel, delivery_id, head_sha, attempt_id, row["root_ts"]
            )

    def reconcile(self, write: PendingWrite, result: MessageRef | Resolution) -> None:
        """Apply verified evidence for the current attempt, leaving uncertainty intact."""
        with self._transaction() as db:
            row = _lookup(db, write.key)
            if row is None or _pending(write.key, row) != write:
                raise DeliveryConflict("Attempt is no longer pending.")
            if result is Resolution.UNKNOWN:
                return
            root, reply = row["root_ts"], row["first_reply_ts"]
            if isinstance(result, MessageRef):
                if (
                    result.attempt_id != write.attempt_id
                    or result.workspace != write.key.workspace
                    or result.channel != write.channel
                    or result.thread_ts != write.thread_ts
                    or not isinstance(result.ts, str)
                    or not re.fullmatch(r"[0-9]+\.[0-9]+", result.ts)
                ):
                    raise DeliveryConflict("Message does not match the pending write.")
                if db.execute(
                    """SELECT 1 FROM threads WHERE workspace = ? AND channel = ?
                       AND (root_ts = ? OR first_reply_ts = ?)""",
                    (result.workspace, result.channel, result.ts, result.ts),
                ).fetchone():
                    raise DeliveryConflict("Message is already bound to a thread.")
                if root is None:
                    root = result.ts
                else:
                    reply = result.ts
                    _mark_processed(db, row["id"], write.delivery_id)
            elif result is not Resolution.CONFIRMED_ABSENT:
                raise DeliveryConflict("Unrecognized write result.")

            db.execute(
                """UPDATE threads SET root_ts = ?, first_reply_ts = ?,
                   attempt_id = NULL, delivery_id = NULL, head_sha = NULL WHERE id = ?""",
                (root, reply, row["id"]),
            )
