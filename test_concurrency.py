"""Night Watch Phase 12: concurrency, balance safety, and session isolation.

Run from the project folder:
    python -u .\\test_concurrency.py

Requires the project's existing main.py, validation.py, and other modules,
plus httpx (python -m pip install httpx).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any

import httpx

from main import app
from state import SESSIONS


BASE_TIME = datetime.fromisoformat("2026-12-10T22:30:00+06:00")
CUSTOMER = {
    "id": "C-LOAD-001",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 1200,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
}


def timestamp_for_seq(seq: int) -> str:
    return (BASE_TIME + timedelta(seconds=seq - 1)).isoformat(timespec="seconds")


def make_ruleset() -> dict[str, Any]:
    return {
        "version": "PHASE-12-EMPTY",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [],
    }


def make_session_start(
    session_id: str,
    account_id: str,
    opening_balance: int,
) -> dict[str, Any]:
    ts = timestamp_for_seq(1)
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": ts,
        "received_at": ts,
        "config": {
            "night_start": ts,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [
                {
                    "account_id": account_id,
                    "customer_id": CUSTOMER["id"],
                    "balance": opening_balance,
                }
            ],
            "rules": make_ruleset(),
        },
    }


def make_bill_payment(
    session_id: str,
    account_id: str,
    seq: int,
    amount: int,
) -> dict[str, Any]:
    ts = timestamp_for_seq(seq)
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "BILL_PAY",
        "ts": ts,
        "received_at": ts,
        "customer": dict(CUSTOMER),
        "account_id": account_id,
        "amount": amount,
        "biller_category": "ELECTRICITY",
    }


async def post_json(
    client: httpx.AsyncClient,
    event: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    response = await asyncio.wait_for(
        client.post("/decide", json=event),
        timeout=8.0,
    )
    try:
        body = response.json()
    except ValueError as exc:
        raise AssertionError(
            f"seq={event['seq']} returned non-JSON response: {response.text[:300]}"
        ) from exc
    return response.status_code, body


async def test_thirty_concurrent_debits(client: httpx.AsyncClient) -> None:
    """Thirty same-account debits must serialize without overspending."""
    session_id = "PHASE12-LOAD-30"
    account_id = "A-PHASE12-LOAD"
    SESSIONS.pop(session_id, None)

    status, body = await post_json(
        client,
        make_session_start(session_id, account_id, opening_balance=10_000),
    )
    assert status == 200 and body.get("decision") == "ACK", (status, body)

    events = [
        make_bill_payment(session_id, account_id, seq, amount=1_000)
        for seq in range(2, 32)
    ]

    # Deliver the highest sequence first, then release the other 29 together.
    # This exercises both gap buffering and concurrent same-account updates.
    highest_task = asyncio.create_task(post_json(client, events[-1]))
    await asyncio.sleep(0.05)
    other_results = await asyncio.gather(
        *(post_json(client, event) for event in events[:-1])
    )
    highest_result = await highest_task

    results_by_seq = {
        event["seq"]: result
        for event, result in zip(events[:-1], other_results)
    }
    results_by_seq[events[-1]["seq"]] = highest_result

    approved = 0
    insufficient = 0
    for seq in range(2, 32):
        status, body = results_by_seq[seq]
        assert status == 200, f"seq={seq}: expected HTTP 200, got {status}: {body}"

        if seq <= 11:
            expected_balance = 10_000 - ((seq - 1) * 1_000)
            assert body.get("decision") == "APPROVE", (seq, body)
            assert body.get("reason_codes") == ["NONE"], (seq, body)
            approved += 1
        else:
            expected_balance = 0
            assert body.get("decision") == "DECLINE", (seq, body)
            assert body.get("reason_codes") == ["INSUFFICIENT_FUNDS"], (seq, body)
            insufficient += 1

        assert body.get("balance_after") == expected_balance, (seq, body)

    session = SESSIONS[session_id]
    assert session.accounts[account_id].balance == 0
    assert session.next_expected_seq == 32
    assert sorted(session.processed_events) == list(range(1, 32))
    assert not session.buffered_events
    assert approved == 10 and insufficient == 20

    print("PASS: 30 concurrent same-account requests were processed in seq order.")
    print("PASS: no overdraft; 10 APPROVE, 20 INSUFFICIENT_FUNDS, final balance 0.")


async def test_session_isolation(client: httpx.AsyncClient) -> None:
    """Identical account IDs in different nights must never share balances."""
    account_id = "A-PHASE12-SHARED-ID"
    balances = {
        "PHASE12-ISOLATION-A": 5_000,
        "PHASE12-ISOLATION-B": 8_000,
        "PHASE12-ISOLATION-C": 12_000,
    }

    starts = []
    for session_id, balance in balances.items():
        SESSIONS.pop(session_id, None)
        starts.append(
            post_json(
                client,
                make_session_start(session_id, account_id, balance),
            )
        )

    start_results = await asyncio.gather(*starts)
    for result in start_results:
        status, body = result
        assert status == 200 and body.get("decision") == "ACK", (status, body)

    payments = [
        post_json(
            client,
            make_bill_payment(session_id, account_id, seq=2, amount=1_000),
        )
        for session_id in balances
    ]
    payment_results = await asyncio.gather(*payments)

    for (session_id, opening_balance), (status, body) in zip(
        balances.items(), payment_results
    ):
        assert status == 200, (session_id, status, body)
        assert body.get("decision") == "APPROVE", (session_id, body)
        assert body.get("balance_after") == opening_balance - 1_000, (
            session_id,
            body,
        )
        assert SESSIONS[session_id].accounts[account_id].balance == opening_balance - 1_000

    print("PASS: three simultaneous nights kept their balances fully isolated.")


async def main() -> None:
    print("=" * 52)
    print("NIGHT WATCH PHASE 12 CONCURRENCY STRESS TEST")
    print("=" * 52)

    transport = httpx.ASGITransport(app=app)
    timeout = httpx.Timeout(8.0)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://night-watch.test",
        timeout=timeout,
    ) as client:
        await test_thirty_concurrent_debits(client)
        await test_session_isolation(client)

    print("\nPHASE 12 RESULT: ALL TESTS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
