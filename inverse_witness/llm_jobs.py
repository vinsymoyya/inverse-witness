"""SQLite task reservations and typed, attributable provider attempt metrics."""

from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import sqlite3
from time import perf_counter

from .exact import canonical_hash
from .llm_tool import MAX_RESPONSE_BYTES, check_claim, fallback_for, get_evidence, prepare


@dataclass(frozen=True)
class Attempt:
    """Adapter result. Only explicit pre-execution rejections may be retried."""

    status: str  # ok, retryable_rejection, terminal_rejection, uncertain
    response: str | None = None
    cost_microusd: int | None = None
    latency_ms: int | None = None


class Ledger:
    """One durable reservation per attempt. A crash leaves an unresolved reservation.

    The adapter should honor the supplied attempt ID if it supports idempotency.
    A dispatched attempt with unknown outcome is never automatically re-dispatched.
    """

    def __init__(self, database):
        self.database = str(database)
        with closing(self._connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS task (
                    id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS attempt (
                    task_id TEXT NOT NULL REFERENCES task(id),
                    number INTEGER NOT NULL,
                    result TEXT,
                    PRIMARY KEY (task_id, number)
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES task(id),
                    rating TEXT NOT NULL
                );
            """)

    def record_feedback(self, feedback_id, task_id, rating):
        """Idempotent user rating. Call after authenticating the user in the host app."""
        if not feedback_id or rating not in {"helpful", "incorrect", "unavailable"}:
            raise ValueError("Invalid feedback ID or rating")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO feedback VALUES (?, ?, ?)", (feedback_id, task_id, rating))
            row = db.execute("SELECT task_id, rating FROM feedback WHERE id = ?", (feedback_id,)).fetchone()
            if row != (task_id, rating):
                raise ValueError("Feedback ID already bound to another event")

    def feedback_counts(self):
        with closing(self._connect()) as db:
            return dict(db.execute("SELECT rating, COUNT(*) FROM feedback GROUP BY rating"))

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def run(self, task_id, request, invoke, *, adapter_id, max_attempts=3):
        if not task_id or not adapter_id or type(max_attempts) is not int or not 1 <= max_attempts <= 10:
            raise ValueError("Invalid task ID, adapter identity, or attempt budget")
        fingerprint = canonical_hash([request, adapter_id, max_attempts])
        while True:
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT OR IGNORE INTO task VALUES (?, ?)", (task_id, fingerprint))
                saved = db.execute("SELECT fingerprint FROM task WHERE id = ?", (task_id,)).fetchone()
                if saved[0] != fingerprint:
                    raise ValueError("Task ID already bound to different request or adapter")
                rows = db.execute(
                    "SELECT result FROM attempt WHERE task_id = ? ORDER BY number", (task_id,)
                ).fetchall()
                attempts = [json.loads(row[0]) if row[0] is not None else {"status": "pending"} for row in rows]
                if attempts and attempts[-1]["status"] != "retryable_rejection":
                    return attempts
                if len(attempts) >= max_attempts:
                    return attempts
                number = len(attempts) + 1
                db.execute("INSERT INTO attempt VALUES (?, ?, NULL)", (task_id, number))
            started = perf_counter()
            try:
                result = invoke(deepcopy(request), canonical_hash([task_id, fingerprint, number]), number)
                if not isinstance(result, Attempt):
                    raise TypeError("Expected Attempt")
                record = asdict(result)
                if result.status not in {"ok", "retryable_rejection", "terminal_rejection", "uncertain"}:
                    raise ValueError("Invalid attempt status")
                for field in ("cost_microusd", "latency_ms"):
                    value = record[field]
                    if value is not None and (type(value) is not int or value < 0):
                        raise ValueError("Invalid attempt telemetry")
                if result.status == "ok":
                    if not isinstance(result.response, str) or len(result.response.encode("utf-8")) > MAX_RESPONSE_BYTES:
                        record.update(status="terminal_rejection", response=None)
                else:
                    record["response"] = None
            except Exception:
                record = asdict(Attempt("uncertain"))
            if record["latency_ms"] is None:
                record["latency_ms"] = round((perf_counter() - started) * 1000)
            with closing(self._connect()) as db, db:
                db.execute("UPDATE attempt SET result = ? WHERE task_id = ? AND number = ?",
                           (json.dumps(record), task_id, number))


def run_claim_job(ledger, task_id, directory, case_id, question, invoke, *, adapter_id, max_attempts=3):
    """Retrieve, dispatch with a durable task ID, verify, and return an audited claim."""
    request = prepare(get_evidence(directory, case_id), question)
    attempts = ledger.run(task_id, request, invoke, adapter_id=adapter_id, max_attempts=max_attempts)
    last = attempts[-1]
    result = (check_claim(request, last["response"]) if last["status"] == "ok"
              else {"status": "withheld", "reason": last["status"]})
    return dict(fallback_for(request, result), task_id=task_id,
                attempts=[{k: v for k, v in attempt.items() if k != "response"} for attempt in attempts])
