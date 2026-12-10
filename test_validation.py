
import json
from copy import deepcopy

from urllib.error import HTTPError
from urllib.request import Request, urlopen


BASE_URL = "http://127.0.0.1:8000"


def send_json(payload):

    body = json.dumps(payload).encode("utf-8")

    request = Request(
        f"{BASE_URL}/decide",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urlopen(request, timeout=5) as response:
            return (
                response.status,
                json.loads(response.read().decode("utf-8"))
            )

    except HTTPError as error:
        return (
            error.code,
            json.loads(error.read().decode("utf-8"))
        )


def send_raw(raw_body):

    request = Request(
        f"{BASE_URL}/decide",
        data=raw_body,
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urlopen(request, timeout=5) as response:
            return (
                response.status,
                json.loads(response.read().decode("utf-8"))
            )

    except HTTPError as error:
        return (
            error.code,
            json.loads(error.read().decode("utf-8"))
        )


def expect_error(label, payload, expected_code, expected_status=400):

    status, body = send_json(payload)

    assert status == expected_status, (
        f"{label}: expected HTTP {expected_status}, got {status}: {body}"
    )

    assert body.get("error") == expected_code, (
        f"{label}: expected {expected_code}, got {body}"
    )

    print(f"PASS: {label}")


def base_session_start():

    return {
        "session_id": "S-VALIDATION-01",
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:30:00+06:00",
        "received_at": "2026-12-10T22:30:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [
                {
                    "account_id": "A-101",
                    "customer_id": "C-101",
                    "balance": 80000
                }
            ],
            "rules": {
                "version": "TEST-R1",
                "default": {
                    "decision": "APPROVE",
                    "reason": "NONE"
                },
                "rules": []
            }
        }
    }


def customer_block():

    return {
        "id": "C-101",
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 1460,
        "last_active_days": 1,
        "avg_monthly_out": 30000,
        "home_geo": "Rajshahi"
    }


def main():

    print("\nStarting Night Watch Validation Tests\n", flush=True)

    # 1. Valid SESSION_START
    status, body = send_json(base_session_start())

    assert status == 200, body
    assert body.get("decision") == "ACK", body

    print("PASS: valid SESSION_START")

    # 2. Valid LOGIN
    valid_login = {
        "session_id": "S-VALIDATION-01",
        "seq": 2,
        "type": "LOGIN",
        "ts": "2026-12-10T22:40:00+06:00",
        "received_at": "2026-12-10T22:40:02+06:00",
        "customer": customer_block(),
        "device_id": "D-101",
        "geo": "Rajshahi",
        "success": False
    }

    status, body = send_json(valid_login)

    assert status == 200, body
    assert body.get("received") is True, body

    print("PASS: valid LOGIN")

    # 3. Missing field
    missing_geo = deepcopy(valid_login)
    missing_geo["seq"] = 3
    del missing_geo["geo"]

    expect_error(
        "missing required field",
        missing_geo,
        "MISSING_FIELD"
    )

    # 4. Unknown event type
    unknown_type = deepcopy(valid_login)
    unknown_type["seq"] = 3
    unknown_type["type"] = "UNKNOWN_EVENT"

    expect_error(
        "unknown event type",
        unknown_type,
        "UNKNOWN_TYPE"
    )

    # 5. Invalid transaction amount
    invalid_amount = {
        "session_id": "S-VALIDATION-01",
        "seq": 3,
        "type": "BILL_PAY",
        "ts": "2026-12-10T22:45:00+06:00",
        "received_at": "2026-12-10T22:45:00+06:00",
        "customer": customer_block(),
        "account_id": "A-101",
        "amount": 0,
        "biller_category": "ELECTRICITY"
    }

    expect_error(
        "non-positive transaction amount",
        invalid_amount,
        "INVALID_FIELD"
    )

    # 6. Unknown session
    unknown_session = deepcopy(valid_login)
    unknown_session["session_id"] = "S-DOES-NOT-EXIST"
    unknown_session["seq"] = 3

    expect_error(
        "unknown session",
        unknown_session,
        "UNKNOWN_SESSION"
    )

    # 7. Unknown account
    unknown_account = {
        "session_id": "S-VALIDATION-01",
        "seq": 3,
        "type": "BILL_PAY",
        "ts": "2026-12-10T22:45:00+06:00",
        "received_at": "2026-12-10T22:45:00+06:00",
        "customer": customer_block(),
        "account_id": "A-404",
        "amount": 1000,
        "biller_category": "ELECTRICITY"
    }

    expect_error(
        "unknown account",
        unknown_account,
        "UNKNOWN_ACCOUNT"
    )

    # 8. Malformed JSON
    status, body = send_raw(b"{not valid json")

    assert status == 400, body
    assert body.get("error") == "MALFORMED_JSON", body

    print("PASS: malformed JSON")

    # 9. Invalid timestamp
    invalid_timestamp = deepcopy(valid_login)
    invalid_timestamp["seq"] = 3
    invalid_timestamp["ts"] = "10-12-2026 22:45"

    expect_error(
        "invalid timestamp",
        invalid_timestamp,
        "INVALID_FIELD"
    )

    print("\n--------------------------------")
    print("ALL PHASE 3 TESTS PASSED!")
    print("--------------------------------")


if __name__ == "__main__":
    main()
