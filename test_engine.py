"""Phase 6 tests for the Night Watch rule evaluation engine."""

from engine import (
    evaluate_condition,
    evaluate_leaf,
    evaluate_ruleset,
    get_fact_value,
    RuleEvaluationError,
)


def expect(condition, message):
    assert condition, message
    print(f"PASS: {message}")


def leaf(fact, op, value=None, include_value=True):
    result = {"fact": fact, "op": op}
    if include_value:
        result["value"] = value
    return result


def test_fact_lookup():
    facts = {
        "event.amount": 15000,
        "event": {"customer": {"segment": "SALARIED"}},
    }
    expect(get_fact_value(facts, "event.amount") == 15000, "flat dotted fact lookup")
    expect(get_fact_value(facts, "event.customer.segment") == "SALARIED", "nested fact lookup")
    expect(get_fact_value(facts, "event.missing") is not None, "missing fact uses internal sentinel")


def test_comparison_operators():
    facts = {
        "n": 10,
        "truth": True,
        "text": "Payment from Dhaka",
        "missing_null": None,
        "bangla": "cafe\u0301 এবং নগদ",  # decomposed e + accent for NFC check
    }

    expect(evaluate_condition(leaf("n", "eq", 10), facts), "eq numeric match")
    expect(not evaluate_condition(leaf("n", "eq", "10"), facts), "eq rejects different JSON types")
    expect(not evaluate_condition(leaf("truth", "eq", 1), facts), "eq treats booleans as distinct from numbers")
    expect(evaluate_condition(leaf("n", "neq", 11), facts), "neq numeric mismatch")
    expect(not evaluate_condition(leaf("n", "neq", "10"), facts), "neq rejects type mismatch")

    expect(evaluate_condition(leaf("n", "gt", 9), facts), "gt comparison")
    expect(evaluate_condition(leaf("n", "gte", 10), facts), "gte comparison")
    expect(evaluate_condition(leaf("n", "lt", 11), facts), "lt comparison")
    expect(evaluate_condition(leaf("n", "lte", 10), facts), "lte comparison")
    expect(not evaluate_condition(leaf("truth", "gte", 1), facts), "numeric operators reject booleans")

    expect(evaluate_condition(leaf("n", "in", [2, 10]), facts), "in finds a same-type element")
    expect(not evaluate_condition(leaf("n", "in", []), facts), "in with empty list is false")
    expect(evaluate_condition(leaf("n", "not_in", []), facts), "not_in with empty list is true")
    expect(evaluate_condition(leaf("n", "not_in", ["10"]), facts), "not_in treats differently typed elements as non-matches")

    expect(evaluate_condition(leaf("text", "contains_any", ["DHAKA"]), facts), "contains_any ignores case")
    expect(evaluate_condition(leaf("text", "contains_any", [""]), facts), "contains_any empty string matches a present string")
    expect(not evaluate_condition(leaf("n", "contains_any", ["10"]), facts), "contains_any rejects non-string facts")
    expect(evaluate_condition(leaf("bangla", "contains_any", ["caf\u00e9"]), facts), "contains_any applies Unicode NFC normalization")

    expect(evaluate_condition(leaf("not_present", "is_missing", include_value=False), facts), "is_missing matches absent fact")
    expect(evaluate_condition(leaf("missing_null", "is_missing", include_value=False), facts), "is_missing matches null fact")
    expect(not evaluate_condition(leaf("missing_null", "neq", 5), facts), "neq on null fact is false")


def test_condition_groups():
    facts = {"a": 4, "b": 8, "c": "YES"}
    expect(evaluate_condition({"all": []}, facts), "empty all is true")
    expect(not evaluate_condition({"any": []}, facts), "empty any is false")
    expect(
        evaluate_condition({"all": [leaf("a", "gte", 4), leaf("b", "eq", 8)]}, facts),
        "all requires every child",
    )
    expect(
        not evaluate_condition({"all": [leaf("a", "gte", 4), leaf("b", "eq", 7)]}, facts),
        "all fails when one child is false",
    )
    expect(
        evaluate_condition({"any": [leaf("a", "eq", 3), leaf("b", "eq", 8)]}, facts),
        "any requires at least one child",
    )
    expect(
        evaluate_condition({"not": leaf("c", "eq", "NO")}, facts),
        "not inverts a false child",
    )
    expect(
        evaluate_condition({"not": leaf("unknown", "neq", "X")}, facts),
        "not inverts false result from missing fact/type-safe comparison",
    )


def test_ruleset_order_stop_and_aggregation():
    ruleset = {
        "version": "ENGINE-TEST",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "A-HOLD",
                "priority": 10,
                "enabled": True,
                "when": leaf("flag", "eq", True),
                "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
                "stop": False,
            },
            {
                "id": "Z-DECLINE",
                "priority": 10,
                "enabled": True,
                "when": leaf("flag", "eq", True),
                "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
                "stop": True,
            },
            {
                "id": "B-DISABLED",
                "priority": 1,
                "enabled": False,
                "when": leaf("flag", "eq", True),
                "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True},
                "stop": True,
            },
            {
                "id": "C-AFTER-STOP",
                "priority": 20,
                "enabled": True,
                "when": leaf("flag", "eq", True),
                "then": {"decision": "APPROVE", "reason": "NONE"},
                "stop": False,
            },
        ],
    }

    result = evaluate_ruleset(ruleset, {"flag": True})
    expect(result["matched_rules"] == ["A-HOLD", "Z-DECLINE"], "rules sorted by priority then id; disabled and post-stop rules skipped")
    expect(result["decision"] == "DECLINE", "last matching rule before stop supplies final decision")
    expect(result["reason_codes"] == ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"], "reason codes preserve matching order")
    expect(result["freeze"] is True, "matching decline rule requests freeze")


def test_stop_only_applies_when_rule_matches():
    ruleset = {
        "version": "STOP-TEST",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-1",
                "priority": 1,
                "enabled": True,
                "when": leaf("amount", "gt", 1000),
                "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True},
                "stop": True,
            },
            {
                "id": "R-2",
                "priority": 2,
                "enabled": True,
                "when": leaf("amount", "gte", 100),
                "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
                "stop": False,
            },
        ],
    }
    result = evaluate_ruleset(ruleset, {"amount": 500})
    expect(result["matched_rules"] == ["R-2"], "non-matching stop rule does not stop evaluation")
    expect(result["decision"] == "HOLD", "matching later rule is applied")
    expect(result["freeze"] is False, "non-matching decline rule cannot freeze")


def test_default_and_freeze_guard():
    no_match = {
        "version": "DEFAULT-TEST",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-1",
                "priority": 1,
                "enabled": True,
                "when": leaf("amount", "gt", 1000),
                "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True},
                "stop": True,
            }
        ],
    }
    result = evaluate_ruleset(no_match, {"amount": 100})
    expect(result["decision"] == "APPROVE", "ruleset default used when no rule matches")
    expect(result["reason_codes"] == ["NONE"], "default reason returned when no rule matches")
    expect(result["matched_rules"] == [], "no matched rules returns empty list")
    expect(result["freeze"] is False, "default decision never triggers rule freeze")

    decline_then_approve = {
        "version": "FREEZE-GUARD",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-1",
                "priority": 1,
                "enabled": True,
                "when": leaf("flag", "eq", True),
                "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True},
                "stop": False,
            },
            {
                "id": "R-2",
                "priority": 2,
                "enabled": True,
                "when": leaf("flag", "eq", True),
                "then": {"decision": "APPROVE", "reason": "NONE"},
                "stop": True,
            },
        ],
    }
    result = evaluate_ruleset(decline_then_approve, {"flag": True})
    expect(result["decision"] == "APPROVE", "later matching rule can replace earlier decision")
    expect(result["freeze"] is False, "freeze is suppressed when final decision is not DECLINE")


def main():
    print("\n====================================")
    print("NIGHT WATCH RULE EVALUATION ENGINE")
    print("====================================\n")

    print("1. TESTING FACT LOOKUP")
    test_fact_lookup()

    print("\n2. TESTING COMPARISON OPERATORS")
    test_comparison_operators()

    print("\n3. TESTING CONDITION GROUPS")
    test_condition_groups()

    print("\n4. TESTING RULE ORDER, STOP AND MULTIPLE MATCHES")
    test_ruleset_order_stop_and_aggregation()

    print("\n5. TESTING STOP BEHAVIOR")
    test_stop_only_applies_when_rule_matches()

    print("\n6. TESTING DEFAULT DECISION AND FREEZE")
    test_default_and_freeze_guard()

    print("\nALL PHASE 6 TESTS PASSED!")


if __name__ == "__main__":
    main()
