"""Integration layer for Night Watch's English rules, facts, and evaluator.

This module intentionally does not mutate balances or session state. It takes
an event plus its already-processed history, builds the dynamic facts read by
the live rules, evaluates those rules, and returns a normalized decision
result for the banking ledger to apply.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from engine import evaluate_ruleset
from facts import (
    FactBuildError,
    build_facts,
    collect_required_fact_names,
)
from rules import RuleCompilationError, compile_ruleset


class RulePipelineError(RuntimeError):
    """Raised when the rule/facts/evaluation pipeline cannot complete."""


def _looks_compiled(ruleset: Mapping[str, Any]) -> bool:
    """Recognize a ruleset already produced by compile_ruleset()."""
    rules = ruleset.get("rules")
    if not isinstance(rules, list):
        return False
    for rule in rules:
        if not isinstance(rule, Mapping):
            return False
        if rule.get("enabled") is False:
            continue
        if not {"when", "then", "stop"}.issubset(rule.keys()):
            return False
    return True


def prepare_ruleset(ruleset: Mapping[str, Any]) -> dict[str, Any]:
    """Compile an English ruleset, or return a compiled ruleset unchanged."""
    if not isinstance(ruleset, Mapping):
        raise RulePipelineError("Ruleset must be an object.")
    if _looks_compiled(ruleset):
        return dict(ruleset)
    try:
        return compile_ruleset(dict(ruleset))
    except RuleCompilationError as exc:
        raise RulePipelineError(f"Rule compilation failed: {exc}") from exc


def evaluate_event_rules(
    ruleset: Mapping[str, Any],
    event: Mapping[str, Any],
    history: Iterable[Mapping[str, Any]],
    account_balance: int | None = None,
    confirmed_fraud_payees: Iterable[Any] | None = None,
) -> dict[str, Any]:
    """Build the facts read by the rules and evaluate a single money-out event.

    Args:
        ruleset: Raw English ruleset or the compiled result of compile_ruleset.
        event: Current event. It must not already be in history.
        history: Earlier valid, non-duplicate events, in seq order.
        account_balance: Available account balance immediately before event.
        confirmed_fraud_payees: Payee account IDs confirmed by earlier FRAUD
            analyst verdicts.

    Returns:
        decision, reason_codes, matched_rules, freeze, and response_facts.
        The caller (ledger) remains responsible for hold capacity, freeze state,
        balance mutations, holds, and the final HTTP response.
    """
    if not isinstance(event, Mapping):
        raise RulePipelineError("Event must be an object.")

    try:
        compiled = prepare_ruleset(ruleset)
        required_names = collect_required_fact_names(compiled)
        dynamic_names = sorted(name for name in required_names if not name.startswith("event."))

        dynamic_facts = build_facts(
            event=event,
            history=history,
            account_balance=account_balance,
            confirmed_fraud_payees=confirmed_fraud_payees,
            requested_facts=dynamic_names,
        )

        # event.* facts are resolved by engine.get_fact_value() from this nested
        # object. Only dynamic built-in/feature facts go into response_facts.
        evaluation_facts: dict[str, Any] = {"event": dict(event)}
        evaluation_facts.update(dynamic_facts)

        result = evaluate_ruleset(compiled, evaluation_facts)

        return {
            "decision": result["decision"],
            "reason_codes": result["reason_codes"],
            "matched_rules": result["matched_rules"],
            "freeze": result["freeze"],
            "facts": dynamic_facts,
        }

    except (FactBuildError, RuleCompilationError) as exc:
        raise RulePipelineError(str(exc)) from exc
    except RulePipelineError:
        raise
    except Exception as exc:
        raise RulePipelineError(f"Rule pipeline failed: {exc}") from exc
