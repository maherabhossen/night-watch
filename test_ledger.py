
import json
import uuid

from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from state import create_session
from ledger import process_event


BASE_URL = "http://127.0.0.1:8000"


def new_id():
    return uuid.uuid4().hex[:8]


def send_json(payload):

    request = Request(
        f"{BASE_URL}/decide",
        data=json.dumps(payload).encode("utf-8"),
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


def customer():

    return {
        "id": "C-101",
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 1460,
        "last_active_days": 1,
        "avg_monthly_out": 30000,
        "home_geo": "Rajshahi"
    }


def make_start(
    session_id,
    default_decision="APPROVE",
    hold_capacity=5
):

    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:30:00+06:00",
        "received_at": "2026-12-10T22:30:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity,
            "gap_timeout_ms": 1500,
            "accounts": [
                {
                    "account_id": "A-101",
                    "customer_id": "C-101",
                    "balance": 80000
                },
                {
                    "account_id": "A-202",
                    "customer_id": "C-202",
                    "balance": 20000
                }
            ],
            "rules": {
                "version": "TEST-R1",
                "default": {
                    "decision": default_decision,
                    "reason": "NONE"
                },
                "rules": []
            }
        }
    }


def make_transfer(
    session_id,
    seq,
    amount,
    timestamp,
    rail="NPSB",
    receiver="X-771"
):

    return {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": timestamp,
        "received_at": timestamp,
        "customer": customer(),
        "account_id": "A-101",
        "amount": amount,
        "rail": rail,
        "device_id": "D-101",
        "geo": "Rajshahi",
        "counterparty": {
            "account_id": receiver,
            "bank": "Eastern Bank" if rail != "INTERNAL"
                    else "Byte City Bank",
            "name": "Test Recipient",
            "first_seen": None
        }
    }


def expect(condition, message):

    assert condition, message

    print(f"PASS: {message}")


def direct_session(session_id, default="APPROVE", capacity=5):

    event = make_start(
        session_id,
        default,
        capacity
    )

    return create_session(event)


def test_api_ledger():

    print("\n1. API BANKING LEDGER TESTS\n")

    session_id = "S-LEDGER-" + new_id()

    # Initialize a session
    status, body = send_json(
        make_start(session_id)
    )

    expect(
        status == 200 and body["decision"] == "ACK",
        "session initialization"
    )

    # --------------------------------
    # SALARY CREDIT
    # --------------------------------

    salary = {
        "session_id": session_id,
        "seq": 2,
        "type": "SALARY_CREDIT",
        "ts": "2026-12-10T22:35:00+06:00",
        "received_at": "2026-12-10T22:35:00+06:00",
        "customer": customer(),
        "account_id": "A-101",
        "amount": 5000,
        "source": "Test Employer"
    }

    status, body = send_json(salary)

    expect(
        status == 200
        and body["decision"] == "APPROVE"
        and body["balance_after"] == 85000,
        "salary credit increases balance to 85000"
    )

    # --------------------------------
    # REMITTANCE CREDIT
    # --------------------------------

    remittance = {
        "session_id": session_id,
        "seq": 3,
        "type": "REMITTANCE_IN",
        "ts": "2026-12-10T22:36:00+06:00",
        "received_at": "2026-12-10T22:36:00+06:00",
        "customer": customer(),
        "account_id": "A-101",
        "amount": 2000,
        "source_country": "SA"
    }

    status, body = send_json(remittance)

    expect(
        status == 200
        and body["balance_after"] == 87000,
        "remittance credit increases balance to 87000"
    )

    # --------------------------------
    # APPROVED TRANSFER
    # --------------------------------

    transfer = make_transfer(
        session_id,
        4,
        15000,
        "2026-12-10T22:40:00+06:00"
    )

    status, body = send_json(transfer)

    print("\nDEBUG: TRANSFER RESPONSE")
    print("HTTP STATUS:", status)
    print("RESPONSE BODY:", body)

    expect(
        status == 200
        and body["decision"] == "APPROVE"
        and body["balance_after"] == 72000,
        "approved transfer deducts 15000"
    )

    # --------------------------------
    # INSUFFICIENT FUNDS
    # --------------------------------

    bill = {
        "session_id": session_id,
        "seq": 5,
        "type": "BILL_PAY",
        "ts": "2026-12-10T22:41:00+06:00",
        "received_at": "2026-12-10T22:41:00+06:00",
        "customer": customer(),
        "account_id": "A-101",
        "amount": 90000,
        "biller_category": "ELECTRICITY"
    }

    status, body = send_json(bill)

    expect(
        status == 200
        and body["decision"] == "DECLINE"
        and body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
        and body["balance_after"] == 72000,
        "insufficient funds decline without changing balance"
    )

    # --------------------------------
    # APPROVED INTERNAL TRANSFER
    # --------------------------------

    internal_transfer = make_transfer(
        session_id,
        6,
        5000,
        "2026-12-10T22:42:00+06:00",
        rail="INTERNAL",
        receiver="A-202"
    )

    status, body = send_json(internal_transfer)

    expect(
        status == 200
        and body["decision"] == "APPROVE"
        and body["balance_after"] == 67000,
        "approved INTERNAL transfer deducts sender balance"
    )

    # --------------------------------
    # NON-MONEY EVENT
    # --------------------------------

    login = {
        "session_id": session_id,
        "seq": 7,
        "type": "LOGIN",
        "ts": "2026-12-10T22:43:00+06:00",
        "received_at": "2026-12-10T22:43:00+06:00",
        "customer": customer(),
        "device_id": "D-101",
        "geo": "Rajshahi",
        "success": True
    }

    status, body = send_json(login)

    expect(
        status == 200
        and body["decision"] == "ACK",
        "non-money event returns ACK"
    )


def test_hold_capacity():

    print("\n2. HOLD CAPACITY TESTS\n")

    session_id = "S-HOLD-" + new_id()

    status, body = send_json(
        make_start(
            session_id,
            default_decision="HOLD",
            hold_capacity=1
        )
    )

    expect(
        status == 200,
        "hold test session initialized"
    )

    # First hold uses the only available slot.
    first = make_transfer(
        session_id,
        2,
        1000,
        "2026-12-10T22:35:00+06:00"
    )

    status, body = send_json(first)

    expect(
        status == 200
        and body["decision"] == "HOLD"
        and body["balance_after"] == 79000,
        "first HOLD reserves 1000 Taka"
    )

    # The next HOLD in the same hour exceeds capacity.
    second = make_transfer(
        session_id,
        3,
        2000,
        "2026-12-10T22:36:00+06:00"
    )

    status, body = send_json(second)

    expect(
        status == 200
        and body["decision"] == "APPROVE"
        and body["reason_codes"] == [
            "HOLD_CAPACITY_EXCEEDED"
        ]
        and body["balance_after"] == 77000,
        "excess HOLD becomes APPROVE"
    )


def test_frozen_account():

    print("\n3. FROZEN ACCOUNT TESTS\n")

    session = direct_session(
        "S-FROZEN-" + new_id()
    )

    # Freeze the source account for this test.
    session.frozen_accounts.add("A-101")

    transfer = make_transfer(
        session.session_id,
        2,
        1000,
        "2026-12-10T22:35:00+06:00"
    )

    response = process_event(session, transfer)

    expect(
        response["decision"] == "DECLINE"
        and response["reason_codes"] == ["ACCOUNT_FROZEN"]
        and response["balance_after"] == 80000,
        "frozen account rejects outgoing payment"
    )

    # Incoming money must still be allowed.
    salary = {
        "session_id": session.session_id,
        "seq": 3,
        "type": "SALARY_CREDIT",
        "ts": "2026-12-10T22:36:00+06:00",
        "received_at": "2026-12-10T22:36:00+06:00",
        "customer": customer(),
        "account_id": "A-101",
        "amount": 5000,
        "source": "Test Employer"
    }

    response = process_event(session, salary)

    expect(
        response["decision"] == "APPROVE"
        and response["balance_after"] == 85000,
        "frozen account still receives incoming money"
    )


def test_internal_receiver_credit():

    print("\n4. INTERNAL TRANSFER TESTS\n")

    session = direct_session(
        "S-INTERNAL-" + new_id()
    )

    transfer = make_transfer(
        session.session_id,
        2,
        5000,
        "2026-12-10T22:35:00+06:00",
        rail="INTERNAL",
        receiver="A-202"
    )

    response = process_event(session, transfer)

    sender_balance = session.accounts["A-101"].balance

    receiver_balance = session.accounts["A-202"].balance

    expect(
        sender_balance == 75000,
        "INTERNAL transfer deducts sender balance"
    )

    expect(
        receiver_balance == 25000,
        "INTERNAL transfer credits receiver balance"
    )


def main():

    print("\n================================")
    print("NIGHT WATCH BANKING LEDGER TESTS")
    print("================================")

    try:

        test_api_ledger()

        test_hold_capacity()

        test_frozen_account()

        test_internal_receiver_credit()

    except URLError as error:

        print("\nCould not connect to Night Watch.")

        print(
            "Make sure the FastAPI server is running."
        )

        raise error

    print("\n================================")
    print("ALL PHASE 4 TESTS PASSED!")
    print("================================")


if __name__ == "__main__":
    main()
