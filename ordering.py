"""Per-session event ordering, gap timeout, and idempotent response replay."""

from __future__ import annotations

import json
from copy import deepcopy
from time import monotonic
from typing import Any

from ledger import LedgerCompilationError, process_event
from state import NightSession


class SequencingError(Exception):
    def __init__(self, status_code: int, error_code: str):
        super().__init__(error_code)
        self.status_code = status_code
        self.error_code = error_code


def _payload_key(event: dict[str, Any]) -> str:
    """Canonical JSON form: ignores object-key order, preserves JSON value types."""
    return json.dumps(
        event,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _same_payload(first: dict[str, Any], second: dict[str, Any]) -> bool:
    return _payload_key(first) == _payload_key(second)


def _refresh_gap_timer(session: NightSession) -> None:
    """Start a fresh timer whenever the missing expected seq changes."""
    if not session.buffered_events:
        session.gap_expected_seq = None
        session.gap_started_at = None
        return

    lowest_buffered = min(session.buffered_events)
    if lowest_buffered <= session.next_expected_seq:
        session.gap_expected_seq = None
        session.gap_started_at = None
        return

    if session.gap_expected_seq != session.next_expected_seq:
        session.gap_expected_seq = session.next_expected_seq
        session.gap_started_at = monotonic()


def _drain_contiguous(session: NightSession) -> None:
    """Process every buffered event that is now next in sequence order."""
    condition = session.order_condition

    while session.next_expected_seq in session.buffered_events:
        seq = session.next_expected_seq
        event = session.buffered_events.pop(seq)

        try:
            response = process_event(session, event)
        except LedgerCompilationError as exc:
            # RULES_UPDATE compilation failures consume their sequence turn.
            response = {"error": exc.error_code}
            session.processed_events[seq] = deepcopy(event)
            session.processed_responses[seq] = deepcopy(response)
            # process_event stores/advances before raising. This fallback is
            # defensive in case that implementation detail changes later.
            if session.next_expected_seq <= seq:
                session.next_expected_seq = seq + 1

        condition.notify_all()

    _refresh_gap_timer(session)
    condition.notify_all()


def _give_up_missing_gap(session: NightSession) -> None:
    """Skip missing sequence slots when their configured gap timeout expires."""
    if not session.buffered_events:
        _refresh_gap_timer(session)
        return

    lowest_buffered = min(session.buffered_events)
    if lowest_buffered > session.next_expected_seq:
        # Missing sequence numbers are not stored. Moving the cursor makes
        # any later arrival for one of them a STALE_SEQ error.
        session.next_expected_seq = lowest_buffered

    session.gap_expected_seq = None
    session.gap_started_at = None
    _drain_contiguous(session)


def process_in_order(
    session: NightSession,
    event: dict[str, Any],
) -> dict[str, Any]:
    """Accept an event, wait for its turn, then return its exact stored response.

    The caller should run this synchronous function in a worker thread so that
    waiting for a gap never blocks FastAPI's asyncio event loop.
    """
    seq = event["seq"]
    condition = session.order_condition

    with condition:
        # Processed duplicate: either replay the exact response or reject a
        # different payload for the same sequence number.
        if seq in session.processed_events:
            original = session.processed_events[seq]
            if not _same_payload(original, event):
                raise SequencingError(409, "PAYLOAD_MISMATCH")
            return deepcopy(session.processed_responses[seq])

        if seq < session.next_expected_seq:
            raise SequencingError(409, "STALE_SEQ")

        # A duplicate can arrive while the original is still buffered.
        buffered = session.buffered_events.get(seq)
        if buffered is not None:
            if not _same_payload(buffered, event):
                raise SequencingError(409, "PAYLOAD_MISMATCH")
        else:
            session.buffered_events[seq] = deepcopy(event)

        _refresh_gap_timer(session)
        _drain_contiguous(session)

        while True:
            if seq in session.processed_events:
                return deepcopy(session.processed_responses[seq])

            if seq < session.next_expected_seq:
                raise SequencingError(409, "STALE_SEQ")

            # If this seq is still buffered, another lower event may arrive.
            _refresh_gap_timer(session)

            if session.gap_started_at is None:
                # This should only occur if another caller changed the cursor;
                # the next pass will either process or mark the seq stale.
                _drain_contiguous(session)
                continue

            timeout_seconds = max(0, session.gap_timeout_ms) / 1000.0
            elapsed = monotonic() - session.gap_started_at
            remaining = timeout_seconds - elapsed

            if remaining <= 0:
                _give_up_missing_gap(session)
                continue

            condition.wait(timeout=remaining)


def process_session_start_duplicate(
    session: NightSession,
    event: dict[str, Any],
) -> dict[str, Any]:
    """Replay SESSION_START's original ACK/422, or reject changed seq-1 data."""
    with session.order_condition:
        original = session.processed_events.get(1)
        if original is None:
            raise SequencingError(409, "STALE_SEQ")
        if not _same_payload(original, event):
            raise SequencingError(409, "PAYLOAD_MISMATCH")
        return deepcopy(session.processed_responses[1])
