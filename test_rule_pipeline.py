from rule_pipeline import evaluate_event_rules, prepare_ruleset


def expect(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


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

R2_TEXT_1 = (
    "Decline it as an account takeover and freeze the account when three "
    "things come together: the customer's latest SIM swap was 60 minutes ago "
    "or less, it's a transfer to a payee this customer has never paid before, "
    "and either the amount is at least 50000 Taka or this account already made "
    "at least 1 outgoing payment (a transfer, MFS cash-out, card payment or "
    "bill payment) in the 10 minutes before this one. Once that matches, don't "
    "check any further rules."
)

R2_TEXT_2 = (
    "If the customer has failed to log in 2 or more times in the 45 minutes "
    "before this event, and their SIM was swapped 60 minutes ago or less, "
    "hold it for the analysts as an account takeover, and keep checking the rest."
)


def make_event(seq, event_type, ts, **fields):
    return {
        "session_id": "S-014",
        "seq": seq,
        "type": event_type,
        "ts": ts,
        "received_at": ts,
        **fields,
    }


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
            {"id": "R-ATO-02", "priority": 10, "enabled": True, "text": R2_TEXT_1},
            {"id": "R-ATO-03", "priority": 20, "enabled": True, "text": R2_TEXT_2},
        ],
    }


def make_night0_history():
    return [
        make_event(
            2, "LOGIN", "2026-12-10T22:40:00+06:00",
            customer=CUSTOMER, device_id="D-ff02", geo="Dhaka", success=False,
        ),
        make_event(
            3, "LOGIN", "2026-12-10T23:03:00+06:00",
            customer=CUSTOMER, device_id="D-ff02", geo="Dhaka", success=False,
        ),
        make_event(4, "SIM_SWAP", "2026-12-10T23:05:00+06:00", customer=CUSTOMER),
    ]


def make_night0_transfer(amount=15000):
    return make_event(
        6,
        "TRANSFER",
        "2026-12-10T23:20:00+06:00",
        customer=CUSTOMER,
        account_id="A-113",
        rail="NPSB",
        device_id="D-ff02",
        geo="Dhaka",
        counterparty={
            "account_id": "X-771",
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
            "first_seen": None,
        },
        amount=amount,
        memo="invest bonus",
    )


def test_prepare_raw_and_compiled_ruleset():
    raw = make_ruleset_r2()
    compiled = prepare_ruleset(raw)
    expect(compiled["version"] == "R-2", "raw English ruleset is compiled")
    expect(prepare_ruleset(compiled) == compiled, "already compiled ruleset is accepted")


def test_night0_expected_hold():
    result = evaluate_event_rules(
        make_ruleset_r2(),
        make_night0_transfer(),
        make_night0_history(),
        account_balance=80000,
    )
    expect(result["decision"] == "HOLD", "Night 0 seq 6 decision is HOLD")
    expect(result["reason_codes"] == ["ACCOUNT_TAKEOVER"], "Night 0 reason code is ACCOUNT_TAKEOVER")
    expect(result["matched_rules"] == ["R-ATO-03"], "Night 0 matches only R-ATO-03")
    expect(result["freeze"] is False, "Night 0 HOLD does not freeze the account")
    expect(result["facts"]["f.mins_since_sim_swap"] == 15, "Night 0 SIM-swap feature is 15 minutes")
    expect(result["facts"]["counterparty.is_new"] is True, "Night 0 new-payee fact is true")
    expect(result["facts"]["f.out_count_10m"] == 0, "Night 0 outgoing count is zero")
    expect(result["facts"]["f.failed_logins_45m"] == 2, "Night 0 failed-login count is two")
    expect("event.amount" not in result["facts"], "event fields are not echoed in response facts")


def test_r1_declines_and_freezes():
    result = evaluate_event_rules(
        make_ruleset_r1(),
        make_night0_transfer(amount=50000),
        make_night0_history(),
        account_balance=80000,
    )
    expect(result["decision"] == "DECLINE", "R1 matching transfer is declined")
    expect(result["reason_codes"] == ["ACCOUNT_TAKEOVER"], "R1 reason code is ACCOUNT_TAKEOVER")
    expect(result["matched_rules"] == ["R-ATO-02"], "R1 rule ID is returned")
    expect(result["freeze"] is True, "R1 freeze instruction is carried through")


def test_non_matching_rules_use_default():
    event = make_night0_transfer(amount=15000)
    history = [
        make_event(4, "SIM_SWAP", "2026-12-10T20:00:00+06:00", customer=CUSTOMER)
    ]
    result = evaluate_event_rules(make_ruleset_r2(), event, history, account_balance=80000)
    expect(result["decision"] == "APPROVE", "no matching rules uses default decision")
    expect(result["reason_codes"] == ["NONE"], "default reason code is returned")
    expect(result["matched_rules"] == [], "default decision has no matched rules")
    expect(result["freeze"] is False, "default decision does not freeze account")


def test_history_does_not_count_current_event_twice():
    event = make_night0_transfer()
    history = make_night0_history() + [event]
    result = evaluate_event_rules(make_ruleset_r2(), event, history, account_balance=80000)
    expect(result["facts"]["f.failed_logins_45m"] == 2, "current event is not double-counted from history")


def test_only_rule_read_facts_are_returned():
    result = evaluate_event_rules(
        make_ruleset_r1(), make_night0_transfer(), make_night0_history(), account_balance=80000
    )
    expected = {
        "counterparty.is_new",
        "f.mins_since_sim_swap",
        "f.out_count_10m",
    }
    expect(set(result["facts"]) == expected, "only dynamic facts read by enabled rules are returned")


def main():
    print("====================================")
    print("NIGHT WATCH RULE PIPELINE INTEGRATION")
    print("====================================\n")
    test_prepare_raw_and_compiled_ruleset()
    print("\n1. NIGHT 0 R-2 INTEGRATION")
    test_night0_expected_hold()
    print("\n2. R-1 DECLINE/FREEZE INTEGRATION")
    test_r1_declines_and_freezes()
    print("\n3. DEFAULT AND HISTORY EDGE CASES")
    test_non_matching_rules_use_default()
    test_history_does_not_count_current_event_twice()
    test_only_rule_read_facts_are_returned()
    print("\nALL PHASE 8 TESTS PASSED!")


if __name__ == "__main__":
    main()
