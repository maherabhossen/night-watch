"""Phase 10 tests for ordering, gap timeout, and idempotent replay."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from time import monotonic, sleep

from ordering import (
    SequencingError,
    process_in_order,
    process_session_start_duplicate,
)
from state import SESSIONS, create_session


DEFAULT_RULESET = {
    "version": "ORDER-TEST",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [],
}


def expect(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def make_start(session_id, gap_timeout_ms=500):
    event = {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:30:00+06:00",
        "received_at": "2026-12-10T22:30:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 10000}
            ],
            "rules": deepcopy(DEFAULT_RULESET),
        },
    }
    session = create_session(event)
    return event, session


def make_event(session_id, seq, event_type="LOGIN", minute=None, **fields):
    minute = minute if minute is not None else 30 + seq
    timestamp = f"2026-12-10T22:{minute:02d}:00+06:00"
    event = {
        "session_id": session_id,
        "seq": seq,
        "type": event_type,
        "ts": timestamp,
        "received_at": timestamp,
    }
    if event_type == "LOGIN":
        event.update({
            "customer": {
                "id": "C-1",
                "segment": "GENERAL",
                "age_band": "26-35",
                "account_age_days": 100,
                "last_active_days": 1,
                "avg_monthly_out": 5000,
                "home_geo": "Rajshahi",
            },
            "device_id": "D-1",
            "geo": "Rajshahi",
            "success": True,
        })
    event.update(fields)
    return event


def expect_sequencing_error(call, status, code, message):
    try:
        call()
    except SequencingError as exc:
        expect(exc.status_code == status and exc.error_code == code, message)
    else:
        raise AssertionError(f"Expected {status} {code}: {message}")


def test_exact_duplicate_replays_response():
    start, session = make_start("S-ORDER-DUP")
    original_event = make_event("S-ORDER-DUP", 2)
    first = process_in_order(session, original_event)
    history_count = len(session.event_history)

    replay = process_in_order(session, deepcopy(original_event))
    expect(replay == first, "processed duplicate returns the exact original response")
    expect(len(session.event_history) == history_count, "duplicate does not add another history event")

    changed = deepcopy(original_event)
    changed["geo"] = "Dhaka"
    expect_sequencing_error(
        lambda: process_in_order(session, changed),
        409,
        "PAYLOAD_MISMATCH",
        "changed payload for a processed seq returns PAYLOAD_MISMATCH",
    )


def test_out_of_order_wave_is_processed_in_sequence():
    start, session = make_start("S-ORDER-WAVE", gap_timeout_ms=1000)
    event2 = make_event("S-ORDER-WAVE", 2, minute=32)
    event3 = make_event("S-ORDER-WAVE", 3, minute=33)
    event4 = make_event("S-ORDER-WAVE", 4, event_type="SIM_SWAP", minute=34)

    entered4 = Event()
    entered3 = Event()

    def send4():
        entered4.set()
        return process_in_order(session, event4)

    def send3():
        entered3.set()
        return process_in_order(session, event3)

    with ThreadPoolExecutor(max_workers=3) as pool:
        future4 = pool.submit(send4)
        entered4.wait(timeout=1)
        sleep(0.05)
        future3 = pool.submit(send3)
        entered3.wait(timeout=1)
        sleep(0.05)

        expect(not future4.done(), "higher seq waits while earlier seqs are missing")
        result2 = process_in_order(session, event2)
        result3 = future3.result(timeout=2)
        result4 = future4.result(timeout=2)

    expect(result2["decision"] == "ACK", "missing seq 2 is processed successfully")
    expect(result3["decision"] == "ACK", "buffered seq 3 is released after seq 2")
    expect(result4["decision"] == "ACK", "buffered seq 4 is released after seq 3")
    processed_seq = [event["seq"] for event in session.event_history]
    expect(processed_seq == [1, 2, 3, 4], "event history is stored strictly in seq order")


def test_gap_timeout_skips_missing_seq_and_late_event_is_stale():
    start, session = make_start("S-ORDER-GAP", gap_timeout_ms=120)
    event3 = make_event("S-ORDER-GAP", 3, minute=33)

    started = monotonic()
    response = process_in_order(session, event3)
    elapsed = monotonic() - started

    expect(response["decision"] == "ACK", "buffered event is processed after gap timeout")
    expect(elapsed >= 0.09, "gap timeout allows a missing event to arrive first")
    expect(session.next_expected_seq == 4, "sequence cursor advances after timed-out gap")

    event2 = make_event("S-ORDER-GAP", 2, minute=32)
    expect_sequencing_error(
        lambda: process_in_order(session, event2),
        409,
        "STALE_SEQ",
        "late event for a skipped sequence returns STALE_SEQ",
    )


def test_buffered_duplicate_and_mismatch():
    start, session = make_start("S-ORDER-BUFFER", gap_timeout_ms=1000)
    original_event = make_event("S-ORDER-BUFFER", 3, minute=33)
    changed_event = deepcopy(original_event)
    changed_event["geo"] = "Dhaka"

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(process_in_order, session, original_event)
        sleep(0.05)

        expect_sequencing_error(
            lambda: process_in_order(session, changed_event),
            409,
            "PAYLOAD_MISMATCH",
            "changed payload for a buffered seq returns PAYLOAD_MISMATCH",
        )

        event2 = make_event("S-ORDER-BUFFER", 2, minute=32)
        process_in_order(session, event2)
        first_result = first_future.result(timeout=2)

    expect(first_result["decision"] == "ACK", "original buffered event completes after missing seq arrives")
    expect(len([e for e in session.event_history if e["seq"] == 3]) == 1,
           "buffered seq is stored exactly once")


def test_same_buffered_payload_waits_for_original_response():
    start, session = make_start("S-ORDER-SHARED", gap_timeout_ms=1000)
    event3 = make_event("S-ORDER-SHARED", 3, minute=33)

    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(process_in_order, session, event3)
        sleep(0.04)
        duplicate = pool.submit(process_in_order, session, deepcopy(event3))
        sleep(0.04)
        process_in_order(session, make_event("S-ORDER-SHARED", 2, minute=32))
        first_result = first.result(timeout=2)
        duplicate_result = duplicate.result(timeout=2)

    expect(first_result == duplicate_result,
           "duplicate arriving while original is buffered receives the same response")
    expect(len([e for e in session.event_history if e["seq"] == 3]) == 1,
           "simultaneous duplicate is processed only once")


def test_failed_rules_update_consumes_its_turn_and_replays_422():
    start, session = make_start("S-ORDER-422")
    bad_update = {
        "session_id": "S-ORDER-422",
        "seq": 2,
        "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:32:00+06:00",
        "received_at": "2026-12-10T22:32:00+06:00",
        "rules": {
            "version": "BROKEN",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{
                "id": "BAD-1",
                "priority": 1,
                "enabled": True,
                "text": "This rule cannot be compiled.",
            }],
        },
    }

    first = process_in_order(session, bad_update)
    replay = process_in_order(session, deepcopy(bad_update))
    expect(first == {"error": "COMPILATION_FAILED"}, "failed rules update returns compilation error body")
    expect(replay == first, "failed rules update duplicate replays the same error body")
    expect(session.next_expected_seq == 3, "failed rules update still consumes seq 2")
    expect(session.active_ruleset["version"] == "ORDER-TEST", "failed update leaves prior ruleset active")


def test_session_start_duplicate_replay_and_mismatch():
    start, session = make_start("S-ORDER-START")
    replay = process_session_start_duplicate(session, deepcopy(start))
    expect(replay["decision"] == "ACK", "identical SESSION_START replays original ACK")

    changed = deepcopy(start)
    changed["config"]["accounts"][0]["balance"] = 9999
    expect_sequencing_error(
        lambda: process_session_start_duplicate(session, changed),
        409,
        "PAYLOAD_MISMATCH",
        "changed SESSION_START payload returns PAYLOAD_MISMATCH",
    )


def test_sessions_are_isolated():
    start_a, session_a = make_start("S-ORDER-ISOLATE-A")
    start_b, session_b = make_start("S-ORDER-ISOLATE-B")
    process_in_order(session_a, make_event("S-ORDER-ISOLATE-A", 2))
    expect(session_a.next_expected_seq == 3, "first session advances independently")
    expect(session_b.next_expected_seq == 2, "second session sequence cursor remains isolated")
    expect(not session_b.event_history or [e["seq"] for e in session_b.event_history] == [1],
           "first session events do not enter second session history")


def main():
    print("========================================")
    print("NIGHT WATCH PHASE 10 EVENT ORDERING")
    print("========================================\n")

    test_exact_duplicate_replays_response()
    test_out_of_order_wave_is_processed_in_sequence()
    test_gap_timeout_skips_missing_seq_and_late_event_is_stale()
    test_buffered_duplicate_and_mismatch()
    test_same_buffered_payload_waits_for_original_response()
    test_failed_rules_update_consumes_its_turn_and_replays_422()
    test_session_start_duplicate_replay_and_mismatch()
    test_sessions_are_isolated()

    print("\nALL PHASE 10 TESTS PASSED!")


if __name__ == "__main__":
    main()
