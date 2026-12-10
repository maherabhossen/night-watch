"""Phase 11 end-to-end tests for the real FastAPI app and Night 0 fixture.

Run from the project directory:
    python -u .\\test_api_e2e.py

Requires the project's real validation.py, the Night 0 JSON fixture, and httpx.
"""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import httpx

from main import app
from state import SESSIONS


FIXTURE_PATH = Path(__file__).with_name("Night_Watch_Night_0.json")
TEST_SESSION_ID = "S-014-PHASE11-E2E"


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def assert_response_matches_fixture(
    actual_status: int,
    actual_body: dict[str, Any],
    delivery: dict[str, Any],
) -> None:
    expected_status = delivery["status"]
    expected_body = delivery["body"]
    seq = delivery["event"]["seq"]

    expect(
        actual_status == expected_status,
        f"seq {seq}: HTTP status matches Night 0 fixture ({expected_status})",
    )

    # explanation is explicitly not scored by the problem statement. All
    # other response fields in the fixture are compared exactly.
    expected_scored = {
        key: value for key, value in expected_body.items()
        if key != "explanation"
    }
    actual_scored = {
        key: value for key, value in actual_body.items()
        if key != "explanation"
    }
    expect(
        actual_scored == expected_scored,
        f"seq {seq}: response fields match Night 0 fixture",
    )


async def post_json(
    client: httpx.AsyncClient,
    event: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    response = await client.post("/decide", json=event)
    try:
        body = response.json()
    except ValueError as exc:
        raise AssertionError(
            f"API returned non-JSON response for seq {event.get('seq')}: "
            f"HTTP {response.status_code}"
        ) from exc
    return response.status_code, body


async def run_night0() -> None:
    if not FIXTURE_PATH.exists():
        raise FileNotFoundError(
            f"Missing {FIXTURE_PATH.name}. Put the official Night 0 JSON file "
            "in the same folder as this test script."
        )

    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    deliveries = fixture["deliveries"]
    by_seq = {item["event"]["seq"]: item for item in deliveries}

    # Give the integration test its own isolated session ID.
    prepared: dict[int, dict[str, Any]] = {}
    for seq, delivery in by_seq.items():
        item = deepcopy(delivery)
        item["event"]["session_id"] = TEST_SESSION_ID
        prepared[seq] = item

    # This is a fresh process in normal use, but clearing the test namespace
    # makes repeated runs in one interpreter deterministic too.
    SESSIONS.pop(TEST_SESSION_ID, None)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://night-watch.test",
        timeout=8.0,
    ) as client:
        health = await client.get("/health")
        expect(health.status_code == 200, "GET /health returns HTTP 200")
        expect(health.json() == {"status": "ok"}, "GET /health returns status ok")

        # The fixture records ordinary seq deliveries and out-of-order waves.
        # When the first member of an OOO block is encountered, submit the
        # block in the exact delivery order specified by Night 0 (4 then 3).
        handled: set[int] = set()
        for delivery in deliveries:
            seq = delivery["event"]["seq"]
            if seq in handled:
                continue

            if delivery.get("wave") == "ooo":
                block_index = delivery["block"]
                wave_spec = fixture["waves"][block_index]
                delivery_order = wave_spec["order"]
                tasks: list[tuple[int, asyncio.Task[tuple[int, dict[str, Any]]]]] = []

                for position, wave_seq in enumerate(delivery_order):
                    wave_delivery = prepared[wave_seq]
                    task = asyncio.create_task(
                        post_json(client, wave_delivery["event"])
                    )
                    tasks.append((wave_seq, task))
                    if position < len(delivery_order) - 1:
                        # The fixture specifies a stagger of at most 100 ms.
                        await asyncio.sleep(0.04)

                for wave_seq, task in tasks:
                    status, body = await task
                    assert_response_matches_fixture(
                        status,
                        body,
                        prepared[wave_seq],
                    )
                    handled.add(wave_seq)
            else:
                status, body = await post_json(client, prepared[seq]["event"])
                assert_response_matches_fixture(status, body, prepared[seq])
                handled.add(seq)

                # After the rules update, replay the earlier LOGIN. The ruleset
                # has changed, but the stored original ACK must be returned.
                if seq == 5:
                    login_event = prepared[2]["event"]
                    replay_status, replay_body = await post_json(client, login_event)
                    expect(
                        replay_status == 200
                        and replay_body == prepared[2]["body"],
                        "duplicate LOGIN after RULES_UPDATE replays its original response",
                    )

                    changed_login = deepcopy(login_event)
                    changed_login["success"] = True
                    mismatch = await client.post("/decide", json=changed_login)
                    expect(
                        mismatch.status_code == 409
                        and mismatch.json() == {"error": "PAYLOAD_MISMATCH"},
                        "changed payload for an already processed seq returns PAYLOAD_MISMATCH",
                    )

                # Replay the money-out response and ensure it is byte-for-byte
                # equivalent at the JSON object level and has no second debit.
                if seq == 6:
                    transfer_event = prepared[6]["event"]
                    replay_status, replay_body = await post_json(client, transfer_event)
                    expect(
                        replay_status == 200 and replay_body == body,
                        "duplicate TRANSFER replays the exact original response",
                    )
                    changed_transfer = deepcopy(transfer_event)
                    changed_transfer["amount"] += 1
                    mismatch = await client.post("/decide", json=changed_transfer)
                    expect(
                        mismatch.status_code == 409
                        and mismatch.json() == {"error": "PAYLOAD_MISMATCH"},
                        "changed duplicate TRANSFER returns PAYLOAD_MISMATCH",
                    )

        expect(
            handled == set(by_seq),
            "all Night 0 deliveries were submitted exactly once as original events",
        )

    session = SESSIONS[TEST_SESSION_ID]
    processed_order = [event["seq"] for event in session.event_history]
    expect(
        processed_order == [1, 2, 3, 4, 5, 6, 7],
        "Night 0 history is stored in strict sequence order",
    )
    expect(
        session.accounts["A-113"].balance == 65000,
        "Night 0 final available balance is 65000 Taka",
    )
    expect(
        session.pending_holds[6]["status"] == "OPEN",
        "Night 0 seq 6 remains an open analyst hold",
    )


async def test_malformed_json() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://night-watch.test",
        timeout=8.0,
    ) as client:
        response = await client.post(
            "/decide",
            content=b"{not-json",
            headers={"content-type": "application/json"},
        )
        expect(
            response.status_code == 400
            and response.json() == {"error": "MALFORMED_JSON"},
            "malformed JSON returns HTTP 400 MALFORMED_JSON",
        )


async def main() -> None:
    print("========================================")
    print("NIGHT WATCH PHASE 11 API END-TO-END")
    print("========================================\n")

    await test_malformed_json()
    print("\n1. OFFICIAL NIGHT 0 THROUGH FASTAPI")
    await run_night0()
    print("\nALL PHASE 11 API TESTS PASSED!")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ModuleNotFoundError as exc:
        if exc.name == "httpx":
            raise SystemExit(
                "Missing test dependency. Install it with: python -m pip install httpx"
            ) from exc
        raise
