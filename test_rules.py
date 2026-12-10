
from rules import compile_ruleset, compile_rule, RuleCompilationError


def expect(condition, message):

    assert condition, message

    print(f"PASS: {message}")


# -----------------------------------------
# OFFICIAL NIGHT 0 RULE R-ATO-02 (R1)
# -----------------------------------------

RULE_R1 = (
    "If the customer's SIM was swapped 60 minutes ago or less, "
    "and it's a transfer to a payee they have never paid before, "
    "and on top of both of those either the amount is 50000 Taka "
    "or more or the account has already sent 1 or more outgoing "
    "payments (transfers, MFS cash-outs, card payments or bill "
    "payments) in the 10 minutes before this one, then decline "
    "it as an account takeover, freeze the account, and don't "
    "check any further rules."
)


RULES_R1 = {

    "version": "R-1",

    "default": {
        "decision": "APPROVE",
        "reason": "NONE"
    },

    "rules": [
        {
            "id": "R-ATO-02",
            "priority": 10,
            "enabled": True,
            "text": RULE_R1
        }
    ]
}


# -----------------------------------------
# OFFICIAL NIGHT 0 RULES (R2)
# -----------------------------------------

RULE_R2 = (
    "Decline it as an account takeover and freeze the account "
    "when three things come together: the customer's latest SIM "
    "swap was 60 minutes ago or less, it's a transfer to a payee "
    "this customer has never paid before, and either the amount "
    "is at least 50000 Taka or this account already made at least "
    "1 outgoing payment (a transfer, MFS cash-out, card payment "
    "or bill payment) in the 10 minutes before this one. "
    "Once that matches, don't check any further rules."
)


RULE_R2_SECOND = (
    "If the customer has failed to log in 2 or more times in the "
    "45 minutes before this event, and their SIM was swapped "
    "60 minutes ago or less, hold it for the analysts as an "
    "account takeover, and keep checking the rest."
)


RULES_R2 = {

    "version": "R-2",

    "default": {
        "decision": "APPROVE",
        "reason": "NONE"
    },

    "rules": [
        {
            "id": "R-ATO-02",
            "priority": 10,
            "enabled": True,
            "text": RULE_R2
        },
        {
            "id": "R-ATO-03",
            "priority": 20,
            "enabled": True,
            "text": RULE_R2_SECOND
        }
    ]
}


# -----------------------------------------
# TEST 1: R1 COMPILATION
# -----------------------------------------

def test_r1():

    print("\n1. TESTING NIGHT 0 R1\n")

    result = compile_ruleset(RULES_R1)

    rule = result["rules"][0]

    expected = {
        "all": [

            {
                "fact": "f.mins_since_sim_swap",
                "op": "lte",
                "value": 60
            },

            {
                "fact": "counterparty.is_new",
                "op": "eq",
                "value": True
            },

            {
                "any": [

                    {
                        "fact": "event.amount",
                        "op": "gte",
                        "value": 50000
                    },

                    {
                        "fact": "f.out_count_10m",
                        "op": "gte",
                        "value": 1
                    }
                ]
            }
        ]
    }

    expect(
        rule["when"] == expected,
        "R1 condition compilation"
    )

    expect(
        rule["then"]["decision"] == "DECLINE",
        "R1 decision"
    )

    expect(
        rule["then"]["reason"] == "ACCOUNT_TAKEOVER",
        "R1 fraud reason"
    )

    expect(
        rule["then"]["freeze"] is True,
        "R1 freeze instruction"
    )

    expect(
        rule["stop"] is True,
        "R1 stop instruction"
    )


# -----------------------------------------
# TEST 2: R2 COMPILATION
# -----------------------------------------

def test_r2():

    print("\n2. TESTING NIGHT 0 R2\n")

    result = compile_ruleset(RULES_R2)

    rule1 = result["rules"][0]
    rule2 = result["rules"][1]

    expect(
        rule1["when"]["all"][0] == {
            "fact": "f.mins_since_sim_swap",
            "op": "lte",
            "value": 60
        },
        "R2 SIM-swap condition"
    )

    expect(
        rule1["when"]["all"][1] == {
            "fact": "counterparty.is_new",
            "op": "eq",
            "value": True
        },
        "R2 new-payee condition"
    )

    expect(
        rule1["when"]["all"][2]["any"][0] == {
            "fact": "event.amount",
            "op": "gte",
            "value": 50000
        },
        "R2 amount condition"
    )

    expect(
        rule1["when"]["all"][2]["any"][1] == {
            "fact": "f.out_count_10m",
            "op": "gte",
            "value": 1
        },
        "R2 outgoing-payment condition"
    )

    expect(
        rule1["then"]["decision"] == "DECLINE",
        "R2 first rule decision"
    )

    expect(
        rule1["then"]["freeze"] is True,
        "R2 first rule freeze"
    )

    expect(
        rule1["stop"] is True,
        "R2 first rule stop"
    )

    # Second rule

    second_expected = {
        "all": [

            {
                "fact": "f.failed_logins_45m",
                "op": "gte",
                "value": 2
            },

            {
                "fact": "f.mins_since_sim_swap",
                "op": "lte",
                "value": 60
            }
        ]
    }

    expect(
        rule2["when"] == second_expected,
        "R2 failed-login and SIM-swap conditions"
    )

    expect(
        rule2["then"]["decision"] == "HOLD",
        "R2 second rule decision"
    )

    expect(
        rule2["then"]["reason"] == "ACCOUNT_TAKEOVER",
        "R2 second rule fraud reason"
    )

    expect(
        rule2["stop"] is False,
        "R2 second rule continues evaluation"
    )


# -----------------------------------------
# TEST 3: RULE PRIORITY
# -----------------------------------------

def test_priority():

    print("\n3. TESTING RULE PRIORITY\n")

    ruleset = {

        "version": "PRIORITY-TEST",

        "default": {
            "decision": "APPROVE",
            "reason": "NONE"
        },

        "rules": [

            {
                "id": "RULE-B",
                "priority": 20,
                "enabled": False,
                "text": "This rule is intentionally disabled."
            },

            {
                "id": "RULE-A",
                "priority": 10,
                "enabled": False,
                "text": "This rule is intentionally disabled."
            }
        ]
    }

    result = compile_ruleset(ruleset)

    expect(
        result["rules"][0]["id"] == "RULE-A",
        "Lower priority number comes first"
    )

    expect(
        result["rules"][1]["id"] == "RULE-B",
        "Higher priority number comes later"
    )


# -----------------------------------------
# TEST 4: NUMERIC COMPARISON
# -----------------------------------------

def test_numeric_comparison():

    print("\n4. TESTING NUMERIC COMPARISON\n")

    rule = {

        "id": "NUMERIC-01",

        "priority": 1,

        "enabled": True,

        "text": (
            "If the amount is more than 10000 Taka, "
            "hold it as card testing, and keep checking the rest."
        )
    }

    result = compile_rule(rule)

    expect(
        result["when"] == {
            "fact": "event.amount",
            "op": "gt",
            "value": 10000
        },
        "Greater-than comparison"
    )

    expect(
        result["then"]["decision"] == "HOLD",
        "Numeric rule decision"
    )

    expect(
        result["then"]["reason"] == "CARD_TESTING",
        "Numeric rule fraud reason"
    )

    expect(
        result["stop"] is False,
        "Numeric rule continue instruction"
    )


# -----------------------------------------
# TEST 5: COMPILATION ERROR HANDLING
# -----------------------------------------

def test_compilation_error():

    print("\n5. TESTING COMPILATION ERROR\n")

    invalid_rule = {

        "id": "INVALID-01",

        "priority": 1,

        "enabled": True,

        "text": "This sentence does not follow the rule language."
    }

    try:

        compile_rule(invalid_rule)

    except RuleCompilationError:

        print(
            "PASS: unsupported rule rejected safely"
        )

        return

    raise AssertionError(
        "Unsupported rule should have raised RuleCompilationError."
    )


# -----------------------------------------
# RUN ALL TESTS
# -----------------------------------------

def main():

    print("\n====================================")
    print("NIGHT WATCH ENGLISH RULE COMPILER")
    print("====================================")

    test_r1()

    test_r2()

    test_priority()

    test_numeric_comparison()

    test_compilation_error()

    print("\n====================================")
    print("ALL PHASE 5 TESTS PASSED!")
    print("====================================")


if __name__ == "__main__":
    main()
