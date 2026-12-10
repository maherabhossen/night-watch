"""Phase 9 integration tests for rules, facts, ledger, and session state."""

from copy import deepcopy

from ledger import LedgerCompilationError, process_event
from state import SESSIONS, create_session


CUSTOMER = {
    "id": "C-113",
    "segment": "SALARIED",
    "age_band": "26-35",
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
    "account_age_days": 1460,
    "last_active_days": 1,
}

R1_TEXT = (
    "If the customer's SIM was swapped 60 minutes ago or less, and it's a "
    "transfer to a payee they have never paid before, and on top of both of "
    "those either the amount is 50000 Taka or more or the account has already "
    "sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments "
    "or bill payments) in the 10 minutes before this one, then decline it as "
    "an account takeover, freeze the account, and don't check any further rules."
)
R2_R1_TEXT = (
    "Decline it as an account takeover and freeze the account when three "
    "things come together: the customer's latest SIM swap was 60 minutes ago "
    "or less, it's a transfer to a payee this customer has never paid before, "
    "and either the amount is at least 50000 Taka or this account already made "
    "at least 1 outgoing payment (a transfer, MFS cash-out, card payment or "
    "bill payment) in the 10 minutes before this one. Once that matches, don't "
    "check any further rules."
)
R2_R2_TEXT = (
    "If the customer has failed to log in 2 or more times in the 45 minutes "
    "before this event, and their SIM was swapped 60 minutes ago or less, "
    "hold it for the analysts as an account takeover, and keep checking the rest."
)


def expect(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def make_ruleset_r1():
    return {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": "R-ATO-02", "priority": 10, "enabled": True, "text": R1_TEXT}
        ],
    }


def make_ruleset_r2():
    return {
        "version": "R-2",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": "R-ATO-02", "priority": 10, "enabled": True, "text": R2_R1_TEXT},
            {"id": "R-ATO-03", "priority": 20, "enabled": True, "text": R2_R2_TEXT},
        ],
    }


def make_event(seq, event_type, ts, **fields):
    return {
        "session_id": "S-PHASE9",
        "seq": seq,
        "type": event_type,
        "ts": ts,
        "received_at": ts,
        **fields,
    }


def start_session(session_id, ruleset, hold_capacity=5, accounts=None):
    event = {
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
            "accounts": accounts or [
                {"account_id": "A-113", "customer_id": "C-113", "balance": 80000}
            ],
            "rules": deepcopy(ruleset),
        },
    }
    return create_session(event)


def send(session, event):
    return process_event(session, event)


def add_night0_history(session, include_rules_update=True):
    send(session, make_event(
        2, "LOGIN", "2026-12-10T22:40:00+06:00",
        customer=CUSTOMER, device_id="D-ff02", geo="Dhaka", success=False,
    ))
    send(session, make_event(
        3, "LOGIN", "2026-12-10T23:03:00+06:00",
        customer=CUSTOMER, device_id="D-ff02", geo="Dhaka", success=False,
    ))
    send(session, make_event(
        4, "SIM_SWAP", "2026-12-10T23:05:00+06:00", customer=CUSTOMER,
    ))
    if include_rules_update:
        send(session, make_event(
            5, "RULES_UPDATE", "2026-12-10T23:10:00+06:00", rules=make_ruleset_r2(),
        ))


def make_transfer(seq=6, amount=15000, rail="NPSB", payee="X-771", first_seen=None):
    return make_event(
        seq,
        "TRANSFER",
        "2026-12-10T23:20:00+06:00" if seq == 6 else "2026-12-10T23:22:00+06:00",
        customer=CUSTOMER,
        account_id="A-113",
        amount=amount,
        rail=rail,
        device_id="D-ff02",
        geo="Dhaka",
        counterparty={
            "account_id": payee,
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
            "first_seen": first_seen,
        },
        memo="invest bonus",
    )


def test_night0_live_rule_engine():
    session = start_session("S-P9-NIGHT0", make_ruleset_r1())
    add_night0_history(session)
    result = send(session, make_transfer())
    expect(result["decision"] == "HOLD", "Night 0 transfer is held by live R-2 rules")
    expect(result["reason_codes"] == ["ACCOUNT_TAKEOVER"], "Night 0 reason code is correct")
    expect(result["matched_rules"] == ["R-ATO-03"], "Night 0 matched rule is R-ATO-03")
    expect(result["facts"]["f.mins_since_sim_swap"] == 15, "Night 0 SIM-swap feature is 15 minutes")
    expect(result["facts"]["f.failed_logins_45m"] == 2, "Night 0 failed-login feature is 2")
    expect(result["balance_after"] == 65000, "Night 0 HOLD reserves 15000 Taka")
    expect(session.pending_holds[6]["status"] == "OPEN", "Night 0 pending hold is stored")


def test_r1_decline_freeze_then_incoming_credit():
    session = start_session("S-P9-FREEZE", make_ruleset_r1())
    send(session, make_event(
        2, "SIM_SWAP", "2026-12-10T23:05:00+06:00", customer=CUSTOMER,
    ))
    result = send(session, make_transfer(seq=3, amount=50000))
    expect(result["decision"] == "DECLINE", "R-1 matching transfer is declined")
    expect(result["actions"] == [{"type": "FREEZE", "account_id": "A-113"}], "R-1 freeze action is returned")
    expect("A-113" in session.frozen_accounts, "source account is frozen")
    expect(result["balance_after"] == 80000, "declined transfer does not change balance")

    credit = make_event(
        4, "SALARY_CREDIT", "2026-12-10T23:23:00+06:00",
        customer=CUSTOMER, account_id="A-113", amount=2000, source="Employer",
    )
    credit_result = send(session, credit)
    expect(credit_result["decision"] == "APPROVE", "incoming credit is approved for frozen account")
    expect(credit_result["balance_after"] == 82000, "incoming credit increases frozen account balance")

    later = send(session, make_transfer(seq=5, amount=1000))
    expect(later["decision"] == "DECLINE", "later money-out from frozen account is declined")
    expect(later["reason_codes"] == ["ACCOUNT_FROZEN"], "frozen-account system reason is returned")


def test_hold_capacity_override():
    session = start_session("S-P9-CAPACITY", make_ruleset_r2(), hold_capacity=0)
    add_night0_history(session, include_rules_update=False)
    # Put the new ruleset in force for seq 6.
    send(session, make_event(
        5, "RULES_UPDATE", "2026-12-10T23:10:00+06:00", rules=make_ruleset_r2(),
    ))
    result = send(session, make_transfer())
    expect(result["decision"] == "APPROVE", "full hold capacity converts HOLD to APPROVE")
    expect(result["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"], "capacity system reason replaces rule reasons")
    expect(result["matched_rules"] == ["R-ATO-03"], "matched rule remains after capacity override")
    expect(result["balance_after"] == 65000, "capacity override debits approved transaction")
    expect(6 not in session.pending_holds, "capacity override does not create a hold")


def test_fraud_verdict_releases_hold_and_marks_payee():
    session = start_session("S-P9-FRAUD", make_ruleset_r2())
    add_night0_history(session, include_rules_update=False)
    held = send(session, make_transfer())
    expect(held["decision"] == "HOLD", "transfer is held before analyst verdict")

    verdict = make_event(
        7, "ANALYST_VERDICT", "2026-12-10T23:21:00+06:00",
        ref_seq=6, verdict="FRAUD",
    )
    send(session, verdict)
    expect(session.accounts["A-113"].balance == 80000, "FRAUD verdict releases sender's reserved money")
    expect(session.pending_holds[6]["status"] == "RELEASED", "FRAUD verdict resolves hold as RELEASED")
    expect("X-771" in session.confirmed_fraud_payees, "FRAUD verdict marks transfer payee as confirmed fraud")

    fraud_rules = {
        "version": "FRAUD-PAYEE",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{
            "id": "R-FRAUD-PAYEE",
            "priority": 1,
            "enabled": True,
            "text": "If the payee is a confirmed fraudster, decline it as an account takeover, and don't check any further rules.",
        }],
    }
    send(session, make_event(
        8, "RULES_UPDATE", "2026-12-10T23:22:00+06:00", rules=fraud_rules,
    ))
    next_transfer = make_transfer(seq=9, payee="X-771", first_seen="2026-01-01")
    next_transfer["ts"] = "2026-12-10T23:23:00+06:00"
    next_transfer["received_at"] = next_transfer["ts"]
    result = send(session, next_transfer)
    expect(result["decision"] == "DECLINE", "later payment to confirmed fraudulent payee is declined")
    expect(result["matched_rules"] == ["R-FRAUD-PAYEE"], "confirmed-fraud rule is matched")


def test_legit_internal_hold_credits_recipient_once():
    session = start_session(
        "S-P9-LEGIT",
        make_ruleset_r2(),
        accounts=[
            {"account_id": "A-113", "customer_id": "C-113", "balance": 80000},
            {"account_id": "A-224", "customer_id": "C-224", "balance": 5000},
        ],
    )
    add_night0_history(session, include_rules_update=False)
    event = make_transfer(seq=5, rail="INTERNAL", payee="A-224")
    event["ts"] = "2026-12-10T23:20:00+06:00"
    event["received_at"] = event["ts"]
    result = send(session, event)
    expect(result["decision"] == "HOLD", "INTERNAL transfer is held by rule")
    expect(session.accounts["A-113"].balance == 65000, "held INTERNAL transfer reserves sender funds")
    expect(session.accounts["A-224"].balance == 5000, "held INTERNAL transfer does not credit recipient yet")

    send(session, make_event(
        6, "ANALYST_VERDICT", "2026-12-10T23:21:00+06:00",
        ref_seq=5, verdict="LEGIT",
    ))
    expect(session.accounts["A-113"].balance == 65000, "LEGIT verdict keeps sender reservation captured")
    expect(session.accounts["A-224"].balance == 20000, "LEGIT verdict credits INTERNAL recipient")
    # A repeated verdict has no second financial effect.
    send(session, make_event(
        7, "ANALYST_VERDICT", "2026-12-10T23:22:00+06:00",
        ref_seq=5, verdict="LEGIT",
    ))
    expect(session.accounts["A-224"].balance == 20000, "repeated LEGIT verdict does not credit twice")


def test_failed_rules_update_keeps_previous_rules():
    session = start_session("S-P9-FAILED-UPDATE", make_ruleset_r1())
    previous_compiled = deepcopy(session.compiled_ruleset)
    bad_ruleset = {
        "version": "BROKEN",
        "default": {"decision": "DECLINE", "reason": "NONE"},
        "rules": [{
            "id": "BROKEN-1", "priority": 1, "enabled": True,
            "text": "This text cannot be compiled.",
        }],
    }
    failed_update = make_event(
        2, "RULES_UPDATE", "2026-12-10T22:40:00+06:00", rules=bad_ruleset,
    )
    try:
        send(session, failed_update)
    except LedgerCompilationError as exc:
        expect(exc.status_code == 422, "failed RULES_UPDATE raises HTTP 422 signal")
        expect(exc.error_code == "COMPILATION_FAILED", "failed RULES_UPDATE error code is correct")
    else:
        raise AssertionError("failed RULES_UPDATE did not raise LedgerCompilationError")

    expect(session.active_ruleset["version"] == "R-1", "failed update leaves raw active ruleset unchanged")
    expect(session.compiled_ruleset == previous_compiled, "failed update leaves compiled ruleset unchanged")
    expect(session.processed_events[2]["type"] == "RULES_UPDATE", "failed update still consumes and stores its seq")
    expect(session.next_expected_seq == 3, "failed update advances next expected sequence")


def test_failed_session_start_still_creates_night():
    bad_ruleset = {
        "version": "BROKEN-START",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{
            "id": "BROKEN-START-1", "priority": 1, "enabled": True,
            "text": "No supported rule outcome here.",
        }],
    }
    session = start_session("S-P9-FAILED-START", bad_ruleset)
    expect(session.start_compilation_failed is True, "failed SESSION_START is recorded")
    expect(session.compiled_ruleset is None, "failed SESSION_START leaves no compiled rules")
    expect(session.session_id in SESSIONS, "night session still exists after compile failure")
    expect(session.processed_responses[1] == {"error": "COMPILATION_FAILED"}, "SESSION_START 422 is stored")

    # With no compiled rules, a later money-out uses the ruleset default.
    result = send(session, make_event(
        2, "TRANSFER", "2026-12-10T22:40:00+06:00",
        customer=CUSTOMER,
        account_id="A-113", amount=1000, rail="NPSB", device_id="D-ff02", geo="Dhaka",
        counterparty={"account_id": "X-1", "bank": "Other", "name": "Payee", "first_seen": None},
    ))
    expect(result["decision"] == "APPROVE", "post-failure money-out uses default decision")
    expect(result["balance_after"] == 79000, "default APPROVE applies the normal debit")


def main():
    print("========================================")
    print("NIGHT WATCH PHASE 9 LEDGER INTEGRATION")
    print("========================================\n")

    print("1. NIGHT 0 RULE ENGINE + LEDGER")
    test_night0_live_rule_engine()

    print("\n2. FREEZE AND MONEY-IN CONSEQUENCES")
    test_r1_decline_freeze_then_incoming_credit()

    print("\n3. HOLD CAPACITY")
    test_hold_capacity_override()

    print("\n4. ANALYST VERDICTS AND CONFIRMED FRAUD PAYEES")
    test_fraud_verdict_releases_hold_and_marks_payee()
    test_legit_internal_hold_credits_recipient_once()

    print("\n5. RULESET COMPILATION FAILURES")
    test_failed_rules_update_keeps_previous_rules()
    test_failed_session_start_still_creates_night()

    print("\nALL PHASE 9 TESTS PASSED!")


if __name__ == "__main__":
    main()
