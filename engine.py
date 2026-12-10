"""Night Watch compiled-rule evaluation engine.

This module evaluates the JSON-like rules produced by rules.compile_ruleset().
It deliberately does not compile English or build event-history features; those
are handled by other modules/phases.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from typing import Any


_MISSING = object()


class RuleEvaluationError(Exception):
    """Raised when the compiled ruleset has an invalid outer structure."""


def _is_json_integer(value: Any) -> bool:
    """True for Python integers, but not booleans (bool subclasses int)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _same_json_type(left: Any, right: Any) -> bool:
    """Compare JSON values only when their JSON/Python types are identical."""
    return type(left) is type(right)


def _typed_equal(left: Any, right: Any) -> bool:
    return _same_json_type(left, right) and left == right


def get_fact_value(facts: Mapping[str, Any], fact_name: str) -> Any:
    """Read a fact from either a flat dotted-key map or nested dictionaries.

    Both forms are accepted:
        {"event.amount": 15000}
        {"event": {"amount": 15000}}

    A present key whose value is None is returned as None. An absent key
    returns the internal missing sentinel.
    """
    if not isinstance(facts, Mapping) or not isinstance(fact_name, str):
        return _MISSING

    # Prefer an exact dotted key, which is the facts-object representation
    # used by the contest response schema.
    if fact_name in facts:
        return facts[fact_name]

    current: Any = facts
    for part in fact_name.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return _MISSING
        current = current[part]

    return current


def evaluate_leaf(condition: dict[str, Any], facts: Mapping[str, Any]) -> bool:
    """Evaluate one {fact, op, value} condition using strict JSON semantics."""
    fact_name = condition.get("fact")
    operator = condition.get("op")

    if not isinstance(fact_name, str) or not isinstance(operator, str):
        return False

    actual = get_fact_value(facts, fact_name)

    if operator == "is_missing":
        return actual is _MISSING or actual is None

    # Every other operator is false for missing or null facts.
    if actual is _MISSING or actual is None:
        return False

    expected = condition.get("value", _MISSING)
    if expected is _MISSING:
        return False

    if operator == "eq":
        return _typed_equal(actual, expected)

    if operator == "neq":
        # A type mismatch is false, not true. A surrounding NOT can invert it.
        return _same_json_type(actual, expected) and actual != expected

    if operator in {"gt", "gte", "lt", "lte"}:
        if not _is_json_integer(actual) or not _is_json_integer(expected):
            return False
        if operator == "gt":
            return actual > expected
        if operator == "gte":
            return actual >= expected
        if operator == "lt":
            return actual < expected
        return actual <= expected

    if operator in {"in", "not_in"}:
        if not isinstance(expected, list):
            return False
        found = any(_typed_equal(actual, item) for item in expected)
        return found if operator == "in" else not found

    if operator == "contains_any":
        if not isinstance(actual, str) or not isinstance(expected, list):
            return False
        if not all(isinstance(item, str) for item in expected):
            return False
        normalized_actual = unicodedata.normalize("NFC", actual).lower()
        normalized_values = [
            unicodedata.normalize("NFC", item).lower()
            for item in expected
        ]
        return any(item in normalized_actual for item in normalized_values)

    # Unknown operators never match.
    return False


def evaluate_condition(condition: Any, facts: Mapping[str, Any]) -> bool:
    """Evaluate a complete condition tree. Invalid nodes safely evaluate false."""
    if not isinstance(condition, dict):
        return False

    if "fact" in condition:
        # Leaf nodes contain fact/op/value (is_missing may omit value).
        if set(condition.keys()) not in (
            {"fact", "op", "value"},
            {"fact", "op"},
        ):
            return False
        return evaluate_leaf(condition, facts)

    # Composite nodes contain exactly one operator key.
    if len(condition) != 1:
        return False

    if "all" in condition:
        children = condition["all"]
        if not isinstance(children, list):
            return False
        # all([]) is true by the rule-language definition.
        return all(evaluate_condition(child, facts) for child in children)

    if "any" in condition:
        children = condition["any"]
        if not isinstance(children, list):
            return False
        # any([]) is false by the rule-language definition.
        return any(evaluate_condition(child, facts) for child in children)

    if "not" in condition:
        return not evaluate_condition(condition["not"], facts)

    return False


def _rule_sort_key(rule: dict[str, Any]) -> tuple[int, str]:
    priority = rule.get("priority")
    rule_id = rule.get("id")

    if not _is_json_integer(priority) or not isinstance(rule_id, str):
        raise RuleEvaluationError("A compiled rule has an invalid priority or id.")

    # Python string ordering is Unicode code-point order.
    return priority, rule_id


def evaluate_ruleset(
    ruleset: dict[str, Any],
    facts: Mapping[str, Any],
) -> dict[str, Any]:
    """Evaluate enabled rules and return the decision summary.

    Rules are evaluated by ascending priority, then ascending rule id. Every
    matching rule is recorded. A matching rule replaces the current outcome;
    evaluation stops after a matching rule with stop=True. If no rule matches,
    the ruleset default is used.

    `freeze` is true only when the final decision is DECLINE and at least one
    matched DECLINE rule requested a freeze.
    """
    if not isinstance(ruleset, dict):
        raise RuleEvaluationError("Ruleset must be an object.")

    rules = ruleset.get("rules")
    default = ruleset.get("default")

    if not isinstance(rules, list) or not isinstance(default, dict):
        raise RuleEvaluationError("Ruleset must contain rules[] and default{}.")

    if not isinstance(facts, Mapping):
        facts = {}

    ordered_rules = sorted(rules, key=_rule_sort_key)

    matched_rules: list[str] = []
    matched_reasons: list[str] = []
    matched_outcomes: list[dict[str, Any]] = []

    for rule in ordered_rules:
        if not isinstance(rule, dict):
            raise RuleEvaluationError("Each compiled rule must be an object.")

        # Disabled rules are skipped completely, including their conditions.
        if rule.get("enabled", True) is False:
            continue

        condition = rule.get("when")
        if not evaluate_condition(condition, facts):
            continue

        rule_id = rule.get("id")
        outcome = rule.get("then")

        if not isinstance(rule_id, str) or not isinstance(outcome, dict):
            raise RuleEvaluationError("A matched rule has an invalid id or outcome.")

        decision = outcome.get("decision")
        reason = outcome.get("reason")
        if decision not in {"APPROVE", "HOLD", "DECLINE"}:
            raise RuleEvaluationError(f"Rule {rule_id} has an invalid decision.")
        if not isinstance(reason, str):
            raise RuleEvaluationError(f"Rule {rule_id} has an invalid reason.")

        matched_rules.append(rule_id)
        matched_reasons.append(reason)
        matched_outcomes.append(outcome)

        if rule.get("stop") is True:
            break

    if matched_outcomes:
        # A later matching rule supersedes the earlier outcome unless an
        # earlier matching rule stopped evaluation.
        final_outcome = matched_outcomes[-1]
        final_decision = final_outcome["decision"]
        reason_codes = matched_reasons
        should_freeze = (
            final_decision == "DECLINE"
            and any(
                outcome.get("decision") == "DECLINE"
                and outcome.get("freeze") is True
                for outcome in matched_outcomes
            )
        )
    else:
        final_decision = default.get("decision")
        default_reason = default.get("reason")
        if final_decision not in {"APPROVE", "HOLD", "DECLINE"}:
            raise RuleEvaluationError("Ruleset default has an invalid decision.")
        if not isinstance(default_reason, str):
            raise RuleEvaluationError("Ruleset default has an invalid reason.")
        reason_codes = [default_reason]
        should_freeze = False

    return {
        "decision": final_decision,
        "reason_codes": reason_codes or ["NONE"],
        "matched_rules": matched_rules,
        "freeze": should_freeze,
    }
