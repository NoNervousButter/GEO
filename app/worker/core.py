"""Single-process worker for queued local mock runs."""

from __future__ import annotations

import json
import hashlib
import time
from datetime import datetime, timedelta, timezone
from threading import Event, Thread
from typing import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.acquisition import AcquisitionAdapter, CollectionResult
from app.domain import CollectionStatus, new_id, utc_now
from app.models import EvidenceArtifact, MonitorScopeVersion, RequestAttempt, Run, RunItem
from app.persistence import read_session, write_session


class StaleLeaseError(RuntimeError):
    """The worker lost ownership before it attempted a state transition."""


class CollectionDeadlineExceeded(RuntimeError):
    """The adapter did not return before the worker's bounded wait."""

    def __init__(self, message: str, *, error_code: str) -> None:
        super().__init__(message)
        self.error_code = error_code


def _expiry(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Worker:
    def __init__(
        self,
        factory: sessionmaker[Session],
        adapter: AcquisitionAdapter,
        *,
        lease_seconds: int = 300,
        collection_timeout_seconds: float = 120.0,
        run_timeout_seconds: float | None = 900.0,
    ) -> None:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        if collection_timeout_seconds <= 0:
            raise ValueError("collection_timeout_seconds must be positive")
        if run_timeout_seconds is not None and run_timeout_seconds <= 0:
            raise ValueError("run_timeout_seconds must be positive")
        self.factory = factory
        self.adapter = adapter
        self.lease_seconds = lease_seconds
        self.collection_timeout_seconds = collection_timeout_seconds
        self.run_timeout_seconds = run_timeout_seconds

    def run_once(self) -> bool:
        claimed = self._claim_run()
        if claimed is None:
            return False
        run_id, lease_token = claimed
        run_deadline = (
            time.monotonic() + self.run_timeout_seconds
            if self.run_timeout_seconds is not None
            else None
        )
        while True:
            remaining = (
                run_deadline - time.monotonic()
                if run_deadline is not None
                else None
            )
            if remaining is not None and remaining <= 0:
                self._fail_run_without_item(run_id, lease_token)
                return True
            item = self._claim_item(run_id, lease_token)
            if item is None:
                self._finish_run(run_id, lease_token)
                return True
            item_id, question_id, question_text, scope = item
            request_timeout = self.collection_timeout_seconds
            deadline_code = "COLLECTION_DEADLINE_EXCEEDED"
            if remaining is not None and remaining < request_timeout:
                request_timeout = remaining
                deadline_code = "RUN_DEADLINE_EXCEEDED"
            try:
                result = self._collect_with_deadline(
                    run_id=run_id,
                    lease_token=lease_token,
                    scope=scope,
                    question_id=question_id,
                    question_text=question_text,
                    timeout_seconds=request_timeout,
                    deadline_code=deadline_code,
                )
            except CollectionDeadlineExceeded as exc:
                self._fail_run_after_deadline(run_id, lease_token, item_id, error_code=exc.error_code)
                return True
            except Exception as exc:
                self._complete_item(
                    run_id,
                    lease_token,
                    item_id,
                    result=None,
                    error=exc,
                )
            else:
                self._complete_item(run_id, lease_token, item_id, result=result, error=None)

    def _collect_with_deadline(
        self,
        *,
        run_id: str,
        lease_token: str,
        scope: Mapping[str, object],
        question_id: str,
        question_text: str,
        timeout_seconds: float,
        deadline_code: str,
    ) -> CollectionResult:
        outcome: list[tuple[CollectionResult | None, Exception | None]] = []
        heartbeat_stop = Event()

        def invoke() -> None:
            try:
                outcome.append(
                    (
                        self.adapter.collect(
                            scope=scope,
                            question_id=question_id,
                            question_text=question_text,
                        ),
                        None,
                    )
                )
            except Exception as exc:  # adapter failures are converted at the public item boundary
                outcome.append((None, exc))

        heartbeat = Thread(
            target=self._maintain_lease,
            args=(run_id, lease_token, heartbeat_stop),
            name=f"geo-heartbeat-{run_id}",
            daemon=True,
        )
        request = Thread(target=invoke, name=f"geo-collect-{question_id}", daemon=True)
        heartbeat.start()
        request.start()
        try:
            request.join(timeout_seconds)
            if request.is_alive():
                kind = "run" if deadline_code == "RUN_DEADLINE_EXCEEDED" else "collection"
                raise CollectionDeadlineExceeded(
                    f"{kind} exceeded {timeout_seconds:g}s deadline",
                    error_code=deadline_code,
                )
            result, error = outcome[0]
            if error is not None:
                raise error
            if result is None:
                raise RuntimeError("successful collection has no result")
            return result
        finally:
            heartbeat_stop.set()
            heartbeat.join(timeout=1.0)

    def _maintain_lease(self, run_id: str, lease_token: str, stop_event: Event) -> None:
        interval = max(min(self.lease_seconds / 3, 5.0), 0.05)
        while not stop_event.wait(interval):
            try:
                self._heartbeat(run_id, lease_token)
            except StaleLeaseError:
                return
            except Exception:
                # A transient SQLite lock must not end lease maintenance; the next
                # interval can still refresh the lease before it expires.
                continue

    def _heartbeat(self, run_id: str, lease_token: str) -> None:
        now = utc_now()
        with write_session(self.factory) as session:
            run = session.get(Run, run_id)
            if run is None or not self._owns_lease(run, lease_token, now):
                raise StaleLeaseError("worker lease is no longer active")
            run.heartbeat_at = now
            run.lease_expires_at = _expiry(self.lease_seconds)
            session.flush()

    def run_forever(self, *, stop_event: Event | None = None, poll_seconds: float = 0.5) -> None:
        if poll_seconds < 0:
            raise ValueError("poll_seconds must be non-negative")
        stop_event = stop_event or Event()
        while not stop_event.is_set():
            if not self.run_once():
                stop_event.wait(poll_seconds)

    def _claim_run(self) -> tuple[str, str] | None:
        now = utc_now()
        token = new_id("lease")
        with write_session(self.factory) as session:
            run = session.scalar(
                select(Run)
                .where(
                    (Run.status == "QUEUED")
                    | ((Run.status == "RUNNING") & (Run.lease_expires_at < now))
                )
                .order_by(Run.initiated_at, Run.id)
                .limit(1)
            )
            if run is None:
                return None
            if run.status == "RUNNING":
                self._abandon_expired_run(session, run.id, now)
            run.status = "RUNNING"
            run.started_at = run.started_at or now
            run.lease_token = token
            run.lease_expires_at = _expiry(self.lease_seconds)
            run.heartbeat_at = now
            session.flush()
            return run.id, token

    @staticmethod
    def _abandon_expired_run(session: Session, run_id: str, now: str) -> None:
        """Close every uncompleted item after a lease expires.

        A request may have been sent when a worker disappeared, so its
        outcome is unknown.  It is recorded as failed; questions never sent
        by that worker are explicitly NOT_EXECUTED and are not silently
        collected by a later worker.
        """
        items = list(session.scalars(select(RunItem).where(RunItem.run_id == run_id)))
        for item in items:
            if item.collection_status == CollectionStatus.RUNNING:
                attempt = session.scalar(
                    select(RequestAttempt)
                    .where(RequestAttempt.run_item_id == item.id, RequestAttempt.attempt_no == item.attempt_count)
                )
                if attempt and attempt.status == "STARTED":
                    attempt.status = "ABANDONED"
                    attempt.finished_at = now
                    attempt.error_category = "UNKNOWN_OUTCOME"
                    attempt.error_code = "WORKER_LEASE_EXPIRED"
                    attempt.error_message = "worker lease expired before collection completed"
                item.collection_status = CollectionStatus.FAILED
                item.terminal_at = now
                item.error_code = "WORKER_LEASE_EXPIRED"
                item.error_message = "worker lease expired before collection completed"
            elif item.collection_status == CollectionStatus.PENDING:
                item.collection_status = CollectionStatus.NOT_EXECUTED
                item.terminal_at = now
                item.error_code = "WORKER_LEASE_EXPIRED"
                item.error_message = "worker lease expired before question was sent"

    @staticmethod
    def _owns_lease(run: Run, lease_token: str, now: str) -> bool:
        return (
            run.status == "RUNNING"
            and run.lease_token == lease_token
            and bool(run.lease_expires_at)
            and run.lease_expires_at >= now
        )

    def _claim_item(self, run_id: str, lease_token: str) -> tuple[str, str, str, Mapping[str, object]] | None:
        now = utc_now()
        with write_session(self.factory) as session:
            run = session.get(Run, run_id)
            if run is None or not self._owns_lease(run, lease_token, now):
                raise StaleLeaseError("worker lease is no longer active")
            item = session.scalar(
                select(RunItem)
                .where(RunItem.run_id == run_id, RunItem.collection_status == CollectionStatus.PENDING)
                .order_by(RunItem.ordinal)
                .limit(1)
            )
            if item is None:
                return None
            item.collection_status = CollectionStatus.RUNNING
            item.attempt_count += 1
            attempt = RequestAttempt(
                id=new_id("attempt"),
                run_item_id=item.id,
                attempt_no=item.attempt_count,
                status="STARTED",
                started_at=now,
                finished_at=None,
                provider_request_id=None,
                error_category=None,
                error_code=None,
                error_message=None,
                response_metadata_json="{}",
                usage_json=None,
                observed_cost_micros=None,
            )
            session.add(attempt)
            scope = json.loads(run.scope_snapshot_json)
            session.flush()
            return item.id, item.question_id, item.question_text_snapshot, scope

    def _complete_item(
        self,
        run_id: str,
        lease_token: str,
        item_id: str,
        *,
        result: CollectionResult | None,
        error: Exception | None,
    ) -> None:
        now = utc_now()
        with write_session(self.factory) as session:
            run = session.get(Run, run_id)
            if run is None or not self._owns_lease(run, lease_token, now):
                raise StaleLeaseError("worker lease is no longer active")
            item = session.get(RunItem, item_id)
            if item is None or item.run_id != run_id or item.collection_status != CollectionStatus.RUNNING:
                raise StaleLeaseError("run item is no longer owned by worker")
            attempt = session.scalar(
                select(RequestAttempt)
                .where(RequestAttempt.run_item_id == item.id, RequestAttempt.attempt_no == item.attempt_count)
            )
            if attempt is None:
                raise StaleLeaseError("request attempt is missing")
            attempt.finished_at = now
            if error is not None:
                attempt.status = "FAILED"
                attempt.error_category = "ADAPTER_ERROR"
                attempt.error_code = "MOCK_COLLECTION_FAILED"
                attempt.error_message = str(error)
                item.collection_status = CollectionStatus.FAILED
                item.error_code = "MOCK_COLLECTION_FAILED"
                item.error_message = str(error)
            else:
                if result is None:
                    raise RuntimeError("successful collection has no result")
                attempt.status = "SUCCEEDED"
                attempt.provider_request_id = result.provider_request_id or None
                attempt.response_metadata_json = json.dumps(result.response_metadata or {}, ensure_ascii=False, sort_keys=True)
                attempt.usage_json = json.dumps(result.usage, ensure_ascii=False, sort_keys=True) if result.usage is not None else None
                item.collection_status = CollectionStatus.CAPTURED_REVIEWABLE if result.reviewable else CollectionStatus.CAPTURED_UNREVIEWABLE
                item.collected_at = now
                if not result.reviewable:
                    item.error_code = "EVIDENCE_UNREVIEWABLE"
                    item.error_message = result.limitation_note
                session.add(
                    EvidenceArtifact(
                        id=new_id("evidence"),
                        run_item_id=item.id,
                        attempt_id=attempt.id,
                        is_primary=1,
                        storage_mode="INLINE" if result.reviewable else "REDACTED",
                        media_type="text/plain" if result.reviewable else None,
                        content_text=result.content if result.reviewable else None,
                        locator=result.locator if result.reviewable else None,
                        content_sha256=hashlib.sha256(result.content.encode("utf-8")).hexdigest() if result.reviewable else None,
                        byte_size=len(result.content.encode("utf-8")) if result.reviewable else None,
                        captured_at=now,
                        reviewability_at_capture="REVIEWABLE" if result.reviewable else "UNREVIEWABLE",
                        current_availability="AVAILABLE",
                        expires_at=None,
                        unavailable_at=None,
                        limitation_note=result.limitation_note or None,
                        retention_policy_snapshot_json="{}",
                    )
                )
            item.terminal_at = now
            run.heartbeat_at = now
            run.lease_expires_at = _expiry(self.lease_seconds)
            session.flush()

    def _fail_run_after_deadline(
        self,
        run_id: str,
        lease_token: str,
        item_id: str,
        *,
        error_code: str,
    ) -> None:
        now = utc_now()
        with write_session(self.factory) as session:
            run = session.get(Run, run_id)
            if run is None or not self._owns_lease(run, lease_token, now):
                raise StaleLeaseError("worker lease is no longer active")
            item = session.get(RunItem, item_id)
            if item is None or item.run_id != run_id or item.collection_status != CollectionStatus.RUNNING:
                raise StaleLeaseError("run item is no longer owned by worker")
            attempt = session.scalar(
                select(RequestAttempt)
                .where(RequestAttempt.run_item_id == item.id, RequestAttempt.attempt_no == item.attempt_count)
            )
            if attempt is None:
                raise StaleLeaseError("request attempt is missing")
            attempt.status = "ABANDONED"
            attempt.finished_at = now
            attempt.error_category = "UNKNOWN_OUTCOME"
            attempt.error_code = error_code
            attempt.error_message = (
                "run exceeded its configured deadline"
                if error_code == "RUN_DEADLINE_EXCEEDED"
                else f"collection exceeded {self.collection_timeout_seconds:g}s deadline"
            )
            item.collection_status = CollectionStatus.FAILED
            item.terminal_at = now
            item.error_code = error_code
            item.error_message = attempt.error_message
            pending = session.scalars(
                select(RunItem).where(
                    RunItem.run_id == run_id,
                    RunItem.collection_status == CollectionStatus.PENDING,
                )
            )
            for pending_item in pending:
                pending_item.collection_status = CollectionStatus.NOT_EXECUTED
                pending_item.terminal_at = now
                pending_item.error_code = error_code
                pending_item.error_message = "not sent after another question exceeded its deadline"
            items = list(session.scalars(select(RunItem).where(RunItem.run_id == run_id)))
            reviewable = sum(item.collection_status == CollectionStatus.CAPTURED_REVIEWABLE for item in items)
            run.status = (
                "SUCCESS"
                if reviewable == len(items)
                else ("PARTIAL_SUCCESS" if reviewable else "FAILED")
            )
            run.finished_at = now
            run.lease_token = None
            run.lease_expires_at = None
            run.heartbeat_at = now
            run.failure_summary = item.error_message
            session.flush()

    def _fail_run_without_item(self, run_id: str, lease_token: str) -> None:
        now = utc_now()
        with write_session(self.factory) as session:
            run = session.get(Run, run_id)
            if run is None or not self._owns_lease(run, lease_token, now):
                raise StaleLeaseError("worker lease is no longer active")
            items = list(session.scalars(select(RunItem).where(RunItem.run_id == run_id)))
            for item in items:
                if item.collection_status == CollectionStatus.PENDING:
                    item.collection_status = CollectionStatus.NOT_EXECUTED
                    item.terminal_at = now
                    item.error_code = "RUN_DEADLINE_EXCEEDED"
                    item.error_message = "not sent before the run deadline"
            reviewable = sum(item.collection_status == CollectionStatus.CAPTURED_REVIEWABLE for item in items)
            run.status = (
                "SUCCESS"
                if reviewable == len(items)
                else ("PARTIAL_SUCCESS" if reviewable else "FAILED")
            )
            run.finished_at = now
            run.lease_token = None
            run.lease_expires_at = None
            run.heartbeat_at = now
            run.failure_summary = "; ".join(item.error_message for item in items if item.error_message) or None
            session.flush()

    def _finish_run(self, run_id: str, lease_token: str) -> None:
        now = utc_now()
        with write_session(self.factory) as session:
            run = session.get(Run, run_id)
            if run is None or not self._owns_lease(run, lease_token, now):
                raise StaleLeaseError("worker lease is no longer active")
            items = list(session.scalars(select(RunItem).where(RunItem.run_id == run_id)))
            if any(item.collection_status in {CollectionStatus.PENDING, CollectionStatus.RUNNING} for item in items):
                return
            reviewable = sum(item.collection_status == CollectionStatus.CAPTURED_REVIEWABLE for item in items)
            run.status = "SUCCESS" if reviewable == len(items) else ("PARTIAL_SUCCESS" if reviewable else "FAILED")
            run.finished_at = now
            run.lease_token = None
            run.lease_expires_at = None
            run.heartbeat_at = now
            failures = [item.error_message for item in items if item.error_message]
            run.failure_summary = "; ".join(failures) if failures else None
            session.flush()


__all__ = ["CollectionDeadlineExceeded", "StaleLeaseError", "Worker"]
