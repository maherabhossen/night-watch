from facts import (
    BUILTIN_FACT_NAMES,
    FEATURE_SPECS,
    FactBuildError,
    build_facts,
    collect_required_fact_names,
    event_field,
    supported_fact_names,
)


def expect(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def make_event(seq, event_type, ts, **fields):
    return {
        "session_id": "S-TEST",
        "seq": seq,
        "type": event_type,
        "ts": ts,
        "received_at": ts,
        **fields,
    }


def make_customer(customer_id="C-1", home_geo="Rajshahi", avg_monthly_out=30000):
    return {
        "id": customer_id,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 1000,
        "last_active_days": 1,
        "avg_monthly_out": avg_monthly_out,
        "home_geo": home_geo,
    }


def build_history():
    c1 = make_customer()
    return [
        make_event(1, "SIM_SWAP", "2026-12-10T22:00:00+06:00", customer=c1),
        make_event(2, "DEVICE_CHANGE", "2026-12-10T22:20:00+06:00", customer=c1,
                   old_device_id="D-old", new_device_id="D-new"),
        make_event(3, "PASSWORD_RESET", "2026-12-10T22:30:00+06:00", customer=c1,
                   device_id="D-1", method="CALL_CENTER"),
        make_event(4, "BENEFICIARY_ADD", "2026-12-10T22:35:00+06:00", customer=c1,
                   beneficiary={"account_id": "X-1", "bank": "Other Bank", "name": "Payee"}),
        make_event(5, "LOGIN", "2026-12-10T22:40:00+06:00", customer=c1,
                   device_id="D-1", geo="Rajshahi", success=True),
        make_event(6, "LOGIN", "2026-12-10T22:42:00+06:00", customer=c1,
                   device_id="D-2", geo="Rajshahi", success=True),
        make_event(7, "TRANSFER", "2026-12-10T22:45:00+06:00", customer=c1,
                   account_id="A-1", amount=12000, rail="NPSB", device_id="D-1", geo="Rajshahi",
                   counterparty={"account_id": "X-3", "bank": "Other", "name": "Old", "first_seen": "2026-12-01"},
                   memo="older transfer memo"),
        make_event(8, "LOGIN", "2026-12-10T22:50:00+06:00", customer=c1,
                   device_id="D-1", geo="Rajshahi", success=False),
        make_event(9, "TRANSFER", "2026-12-10T22:55:00+06:00", customer=c1,
                   account_id="A-1", amount=500, rail="NPSB", device_id="D-1", geo="Rajshahi",
                   counterparty={"account_id": "X-2", "bank": "Other", "name": "New", "first_seen": None},
                   memo="latest transfer memo"),
        make_event(10, "MFS_CASHOUT", "2026-12-10T22:56:00+06:00", customer=c1,
                   account_id="A-1", amount=200, agent_id="AG-1", device_id="D-1", geo="Rajshahi",
                   memo="latest outgoing memo"),
        make_event(11, "TRANSFER", "2026-12-10T22:57:00+06:00", customer=make_customer("C-2"),
                   account_id="A-2", amount=300, rail="NPSB", device_id="D-2", geo="Dhaka",
                   counterparty={"account_id": "X-1", "bank": "Other", "name": "Payee", "first_seen": "2026-12-01"}),
        make_event(12, "BILL_PAY", "2026-12-10T22:58:00+06:00", customer=c1,
                   account_id="A-1", amount=100, biller_category="ELECTRICITY"),
        make_event(13, "CARD_TXN", "2026-12-10T22:59:00+06:00", customer=c1,
                   account_id="A-1", amount=50, card_id="CARD-1",
                   merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="POS"),
    ]


def current_transfer():
    return make_event(
        14,
        "TRANSFER",
        "2026-12-10T23:00:00+06:00",
        customer=make_customer(),
        account_id="A-1",
        amount=15000,
        rail="NPSB",
        device_id="D-1",
        geo="Rajshahi",
        counterparty={"account_id": "X-1", "bank": "Other Bank", "name": "Payee", "first_seen": None},
        memo="current transfer",
    )


def test_catalog_complete():
    expected_features = {
        "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m",
        "f.card_count_10m", "f.card_max_120m", "f.card_max_30m", "f.card_txn_15m",
        "f.cash_count_60m", "f.cash_max_45m", "f.cashouts_10m", "f.cp_senders_30m",
        "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
        "f.devices_60m", "f.failed_25m", "f.failed_logins_20m", "f.failed_logins_30m",
        "f.failed_logins_45m", "f.failed_logins_60m", "f.last_memo", "f.last_out_memo",
        "f.last_reset_method", "f.mins_since_device_change", "f.mins_since_fail",
        "f.mins_since_login", "f.mins_since_out", "f.mins_since_reset",
        "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m", "f.out_count_10m",
        "f.out_count_15m", "f.out_count_20m", "f.out_count_25m", "f.out_count_30m",
        "f.out_new_sum_90m", "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_30m_inc",
        "f.out_sum_60m", "f.out_sum_90m", "f.payers_60m", "f.senders_15m",
        "f.senders_to_cp_60m", "f.small_card_10m", "f.tr_max_60m",
    }
    expect(set(FEATURE_SPECS) == expected_features, "all 49 official history features are registered")
    expect(len(BUILTIN_FACT_NAMES) == 8, "all 8 official built-in facts are registered")


def test_builtins_and_main_features():
    event = current_transfer()
    facts = build_facts(
        event,
        build_history(),
        account_balance=42000,
        confirmed_fraud_payees={"X-1"},
    )

    checks = {
        "account.balance": 42000,
        "txn.hour": 23,
        "txn.geo_is_home": True,
        "txn.amount_pct_of_monthly_avg": 50,
        "counterparty.is_new": True,
        "counterparty.first_seen_days": None,
        "counterparty.confirmed_fraud": True,
        "counterparty.mins_since_beneficiary_add": 25,
        "f.agents_90m": 1,
        "f.bills_20m": 1,
        "f.card_30m": None,
        "f.card_cnt_5m": None,
        "f.card_count_10m": None,
        "f.card_txn_15m": None,
        "f.cash_count_60m": 1,
        "f.cash_max_45m": 200,
        "f.cashouts_10m": 1,
        "f.cp_senders_30m": 2,
        "f.cust_amt_60m": 12500,
        "f.dev_big_60m": 1,
        "f.dev_fail_30m": 1,
        "f.dev_people_60m": 1,
        "f.devices_60m": 2,
        "f.failed_25m": 1,
        "f.failed_logins_20m": 1,
        "f.failed_logins_30m": 1,
        "f.failed_logins_45m": 1,
        "f.failed_logins_60m": 1,
        "f.last_memo": "latest transfer memo",
        "f.last_out_memo": "latest outgoing memo",
        "f.last_reset_method": "CALL_CENTER",
        "f.mins_since_device_change": 40,
        "f.mins_since_fail": 10,
        "f.mins_since_login": 18,
        "f.mins_since_out": 1,
        "f.mins_since_reset": 30,
        "f.mins_since_sim_swap": 60,
        "f.new_device": "D-new",
        "f.out_cnt_60m": 5,
        "f.out_count_10m": 4,
        "f.out_count_15m": 5,
        "f.out_count_20m": 5,
        "f.out_count_25m": 5,
        "f.out_count_30m": 5,
        "f.out_new_sum_90m": 500,
        "f.out_sum_15m": 12850,
        "f.out_sum_30m": 12850,
        "f.out_sum_30m_inc": 27850,
        "f.out_sum_60m": 12850,
        "f.out_sum_90m": 12850,
        "f.payers_60m": 1,
        "f.senders_15m": 2,
        "f.senders_to_cp_60m": 2,
        "f.small_card_10m": None,
        "f.tr_max_60m": 12000,
    }
    for name, expected in checks.items():
        expect(facts[name] == expected, f"{name} = {expected!r}")


def test_current_event_inclusion_for_card_max():
    history = [
        make_event(1, "CARD_TXN", "2026-12-10T22:58:00+06:00", customer=make_customer(),
                   account_id="A-1", amount=40, card_id="CARD-1"),
    ]
    current = make_event(2, "CARD_TXN", "2026-12-10T23:00:00+06:00", customer=make_customer(),
                         account_id="A-1", amount=80, card_id="CARD-1")
    facts = build_facts(current, history, requested_facts=[
        "f.card_max_120m", "f.card_max_30m", "f.small_card_10m", "f.card_count_10m"
    ])
    expect(facts["f.card_max_120m"] == 80, "card_max_120m includes the current card transaction")
    expect(facts["f.card_max_30m"] == 40, "card_max_30m excludes the current card transaction")
    expect(facts["f.small_card_10m"] == 1, "small_card_10m excludes the current card transaction")
    expect(facts["f.card_count_10m"] == 1, "card_count_10m excludes the current card transaction")


def test_current_event_inclusion_for_agents():
    history = [
        make_event(1, "MFS_CASHOUT", "2026-12-10T22:55:00+06:00", customer=make_customer(),
                   account_id="A-1", amount=100, agent_id="AG-1"),
    ]
    current = make_event(2, "MFS_CASHOUT", "2026-12-10T23:00:00+06:00", customer=make_customer(),
                         account_id="A-1", amount=100, agent_id="AG-2")
    facts = build_facts(current, history, requested_facts=["f.agents_90m"])
    expect(facts["f.agents_90m"] == 2, "agents_90m includes the current cash-out agent")


def test_missing_group_key_and_unknown_fact():
    current = make_event(1, "LOGIN", "2026-12-10T23:00:00+06:00", customer=make_customer(),
                         device_id="D-1", success=False)
    facts = build_facts(current, [], requested_facts=[
        "f.out_count_10m", "f.devices_60m", "f.this_feature_does_not_exist", "event.amount"
    ])
    expect(facts["f.out_count_10m"] is None, "feature is missing when current event lacks its grouping key")
    expect(facts["f.devices_60m"] == 0, "customer-grouped feature returns zero when no events qualify")
    expect(facts["f.this_feature_does_not_exist"] is None, "unknown feature resolves as missing")
    expect("event.amount" not in facts, "event.* fields are not copied into dynamic facts")


def test_window_boundary_is_inclusive():
    history = [
        make_event(1, "LOGIN", "2026-12-10T22:40:00+06:00", customer=make_customer(),
                   device_id="D-1", success=False),
        make_event(2, "LOGIN", "2026-12-10T22:39:59+06:00", customer=make_customer(),
                   device_id="D-1", success=False),
    ]
    current = make_event(3, "TRANSFER", "2026-12-10T23:00:00+06:00", customer=make_customer(),
                         account_id="A-1", amount=50, rail="NPSB", device_id="D-1", geo="Rajshahi",
                         counterparty={"account_id": "X-1", "bank": "Other", "name": "Payee", "first_seen": None})
    facts = build_facts(current, history, requested_facts=["f.failed_logins_20m"])
    expect(facts["f.failed_logins_20m"] == 1, "feature window includes its exact lower boundary")


def test_memo_missing_on_latest_event_does_not_fall_back():
    history = [
        make_event(1, "TRANSFER", "2026-12-10T22:40:00+06:00", customer=make_customer(),
                   account_id="A-1", amount=10, memo="older memo"),
        make_event(2, "TRANSFER", "2026-12-10T22:50:00+06:00", customer=make_customer(),
                   account_id="A-1", amount=10),
    ]
    current = make_event(3, "TRANSFER", "2026-12-10T23:00:00+06:00", customer=make_customer(),
                         account_id="A-1", amount=20,
                         counterparty={"account_id": "X-1", "bank": "Other", "name": "Payee", "first_seen": None})
    facts = build_facts(current, history, requested_facts=["f.last_memo"])
    expect(facts["f.last_memo"] is None, "last_memo is missing when the latest transfer has no memo")



def test_collect_required_fact_names():
    compiled = {
        "rules": [
            {"enabled": True, "when": {"all": [
                {"fact": "event.amount", "op": "gte", "value": 100},
                {"not": {"fact": "f.failed_logins_45m", "op": "gte", "value": 2}},
                {"any": [
                    {"fact": "txn.hour", "op": "eq", "value": 23},
                    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                ]},
            ]}},
            {"enabled": False, "when": {"fact": "f.card_count_10m", "op": "gt", "value": 0}},
        ]
    }
    found = collect_required_fact_names(compiled)
    expected = {"event.amount", "f.failed_logins_45m", "txn.hour", "f.mins_since_sim_swap"}
    expect(found == expected, "required-fact collector walks nested groups and skips disabled rules")
    event = current_transfer()
    dynamic = build_facts(event, build_history(), requested_facts=found)
    expect("event.amount" not in dynamic, "dynamic fact builder leaves event.* values to the evaluator")
    expect(dynamic["f.failed_logins_45m"] == 1, "requested dynamic feature is included")


def test_event_field_helper_and_bad_timestamp():
    event = make_event(1, "LOGIN", "2026-12-10T23:00:00+06:00", customer=make_customer(),
                       device_id="D-1", success=True)
    expect(event_field(event, "event.customer.id") == "C-1", "event field resolver reads dotted paths")
    expect(event_field(event, "event.amount") is None, "event field resolver returns None for absent paths")
    bad = {**event, "ts": "not-a-date"}
    try:
        build_facts(bad, [])
    except FactBuildError:
        print("PASS: malformed current timestamp is rejected")
    else:
        raise AssertionError("malformed current timestamp should raise FactBuildError")


def main():
    print("====================================")
    print("NIGHT WATCH FACT BUILDER")
    print("====================================\n")
    test_catalog_complete()
    print()
    test_builtins_and_main_features()
    print()
    test_current_event_inclusion_for_card_max()
    test_current_event_inclusion_for_agents()
    test_missing_group_key_and_unknown_fact()
    test_window_boundary_is_inclusive()
    test_memo_missing_on_latest_event_does_not_fall_back()
    test_collect_required_fact_names()
    test_event_field_helper_and_bad_timestamp()
    print("\nALL PHASE 7 TESTS PASSED!")


if __name__ == "__main__":
    main()
