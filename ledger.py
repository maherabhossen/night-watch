"""Banking ledger and event consequences for Night Watch."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any

from rule_pipeline import RulePipelineError, evaluate_event_rules, prepare_ruleset
from state import NightSession


INCOMING_EVENTS = {"SALARY_CREDIT", "REMITTANCE_IN"}
OUTGOING_EVENTS = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}


class LedgerCompilationError(RuntimeError):
    """A valid ruleset update could not be compiled (HTTP 422)."""

    status_code = 422
    error_code = "COMPILATION_FAILED"


def _remember_customer(session: NightSession, event: dict[str, Any]) -> None:
    customer = event.get("customer")
    if customer:
        customer_id = customer["id"]
        session.customer_profiles.setdefault(customer_id, deepcopy(customer))


def _store_event(
    session: NightSession,
    event: dict[str, Any],
    response: dict[str, Any],
) -> None:
    seq = event["seq"]
    session.event_history.append(deepcopy(event))
    session.processed_events[seq] = deepcopy(event)
    session.processed_responses[seq] = deepcopy(response)
    session.next_expected_seq = max(session.next_expected_seq, seq + 1)


def _record_ledger_entry(
    session: NightSession,
    event: dict[str, Any],
    decision: str,
    balance_after: int,
) -> None:
    session.ledger_entries.append(
        {
            "seq": event["seq"],
            "event_type": event["type"],
            "account_id": event.get("account_id"),
            "amount": event.get("amount"),
            "decision": decision,
            "balance_after": balance_after,
        }
    )


def _make_money_response(
    decision: str,
    reason_codes: list[str],
    balance_after: int,
    explanation: str,
    matched_rules: list[str] | None = None,
    actions: list[dict[str, Any]] | None = None,
    facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "decision": decision,
        "reason_codes": reason_codes or ["NONE"],
        "matched_rules": matched_rules or [],
        "actions": actions or [],
        "balance_after": balance_after,
        "facts": facts or {},
        "explanation": explanation,
    }


def _ack_response() -> dict[str, Any]:
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def _process_money_in(session: NightSession, event: dict[str, Any]) -> dict[str, Any]:
    account_id = event["account_id"]
    amount = event["amount"]
    account = session.accounts[account_id]

    # Incoming money is always credited, including to a frozen account.
    account.balance += amount
    response = _make_money_response(
        decision="APPROVE",
        reason_codes=["NONE"],
        balance_after=account.balance,
        explanation=(
            f"{event['type']} credited {amount} Taka to account {account_id}. "
            f"Available balance: {account.balance} Taka."
        ),
    )
    _record_ledger_entry(session, event, "APPROVE", account.balance)
    return response


def _get_event_hour(event: dict[str, Any]) -> str:
    timestamp = datetime.fromisoformat(event["ts"])
    return timestamp.strftime("%Y-%m-%dT%H")


def _default_rule_result(session: NightSession) -> dict[str, Any]:
    """Use the stated ruleset default after SESSION_START compilation failure."""
    default = session.active_ruleset.get("default", {})
    decision = default.get("decision", "APPROVE")
    reason = default.get("reason", "NONE")
    if decision not in {"APPROVE", "HOLD", "DECLINE"} or not isinstance(reason, str):
        decision, reason = "APPROVE", "NONE"
    return {
        "decision": decision,
        "reason_codes": [reason],
        "matched_rules": [],
        "freeze": False,
        "facts": {},
    }


def _process_money_out(session: NightSession, event: dict[str, Any]) -> dict[str, Any]:
    account_id = event["account_id"]
    amount = event["amount"]
    account = session.accounts[account_id]

    # Pipeline step 2: frozen account.
    if account_id in session.frozen_accounts:
        response = _make_money_response(
            decision="DECLINE",
            reason_codes=["ACCOUNT_FROZEN"],
            balance_after=account.balance,
            explanation=f"Transaction declined because account {account_id} is frozen.",
        )
        _record_ledger_entry(session, event, "DECLINE", account.balance)
        return response

    # Pipeline step 3: insufficient available funds.
    if account.balance < amount:
        response = _make_money_response(
            decision="DECLINE",
            reason_codes=["INSUFFICIENT_FUNDS"],
            balance_after=account.balance,
            explanation=(
                f"Transaction declined because available balance {account.balance} Taka "
                f"is lower than the requested amount {amount} Taka."
            ),
        )
        _record_ledger_entry(session, event, "DECLINE", account.balance)
        return response

    # Pipeline step 4: run the compiled English rules against current facts.
    if session.compiled_ruleset is None:
        rule_result = _default_rule_result(session)
    else:
        rule_result = evaluate_event_rules(
            ruleset=session.compiled_ruleset,
            event=event,
            history=session.event_history,
            account_balance=account.balance,
            confirmed_fraud_payees=session.confirmed_fraud_payees,
        )

    decision = rule_result["decision"]
    reason_codes = list(rule_result["reason_codes"])
    matched_rules = list(rule_result["matched_rules"])
    should_freeze = bool(rule_result["freeze"])
    facts = dict(rule_result["facts"])

    # Pipeline step 5: only final HOLD decisions consume hourly capacity.
    if decision == "HOLD":
        event_hour = _get_event_hour(event)
        used = session.hold_usage_by_hour.get(event_hour, 0)
        if used >= session.hold_capacity_per_hour:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
        else:
            session.hold_usage_by_hour[event_hour] = used + 1

    # Pipeline step 6: a final DECLINE freezes only when a matched DECLINE
    # rule requested it.
    actions: list[dict[str, Any]] = []
    if decision == "DECLINE" and should_freeze:
        session.frozen_accounts.add(account_id)
        actions.append({"type": "FREEZE", "account_id": account_id})

    # Pipeline step 7: apply the money effect.
    if decision == "APPROVE":
        account.balance -= amount
        if event["type"] == "TRANSFER" and event["rail"] == "INTERNAL":
            receiving_id = event["counterparty"]["account_id"]
            session.accounts[receiving_id].balance += amount

    elif decision == "HOLD":
        # Available balance is reduced immediately to reserve the amount.
        account.balance -= amount
        receiver_id = None
        if event["type"] == "TRANSFER" and event.get("rail") == "INTERNAL":
            receiver_id = event["counterparty"]["account_id"]
        session.pending_holds[event["seq"]] = {
            "account_id": account_id,
            "amount": amount,
            "event_type": event["type"],
            "counterparty_account_id": event.get("counterparty", {}).get("account_id"),
            "receiver_account_id": receiver_id,
            "status": "OPEN",
            "event": deepcopy(event),
        }

    balance_after = account.balance
    explanation_parts = [
        f"Transaction {event['seq']} received decision {decision}.",
        f"Reason codes: {', '.join(reason_codes) or 'NONE'}.",
    ]
    if matched_rules:
        explanation_parts.append(f"Matched rules: {', '.join(matched_rules)}.")
    if facts:
        fact_text = ", ".join(f"{key}={value!r}" for key, value in sorted(facts.items()))
        explanation_parts.append(f"Facts: {fact_text}.")
    explanation_parts.append(f"Available balance after processing: {balance_after} Taka.")

    response = _make_money_response(
        decision=decision,
        reason_codes=reason_codes,
        balance_after=balance_after,
        explanation=" ".join(explanation_parts),
        matched_rules=matched_rules,
        actions=actions,
        facts=facts,
    )
    _record_ledger_entry(session, event, decision, balance_after)
    return response


def _process_analyst_verdict(session: NightSession, event: dict[str, Any]) -> dict[str, Any]:
    ref_seq = event["ref_seq"]
    verdict = event["verdict"]

    # The first verdict on a referenced event is authoritative; repeats do
    # not release/capture money twice.
    if ref_seq in session.analyst_verdicts:
        return _ack_response()

    session.analyst_verdicts[ref_seq] = verdict
    referenced_event = session.processed_events.get(ref_seq)

    # A FRAUD verdict on a transfer confirms the payee regardless of whether
    # that transfer was approved, held, or declined.
    if verdict == "FRAUD" and referenced_event and referenced_event.get("type") == "TRANSFER":
        payee_id = referenced_event.get("counterparty", {}).get("account_id")
        if isinstance(payee_id, str):
            session.confirmed_fraud_payees.add(payee_id)

    hold = session.pending_holds.get(ref_seq)
    if not hold or hold.get("status") != "OPEN":
        return _ack_response()

    if verdict == "FRAUD":
        # Release the reservation back to the sender.
        session.accounts[hold["account_id"]].balance += hold["amount"]
        hold["status"] = "RELEASED"

    elif verdict == "LEGIT":
        # The amount is already reserved, so capturing requires no sender debit.
        hold["status"] = "CAPTURED"
        receiver_id = hold.get("receiver_account_id")
        if receiver_id:
            session.accounts[receiver_id].balance += hold["amount"]

    return _ack_response()


def process_event(session: NightSession, event: dict[str, Any]) -> dict[str, Any]:
    """Process one already-validated event in sequence order.

    Duplicate delivery and out-of-order buffering are intentionally handled in
    the later sequencing phase; callers in this phase must supply seq order.
    """
    with session.lock:
        event_type = event["type"]
        _remember_customer(session, event)
        compilation_error = False

        if event_type in INCOMING_EVENTS:
            response = _process_money_in(session, event)

        elif event_type in OUTGOING_EVENTS:
            response = _process_money_out(session, event)

        elif event_type == "RULES_UPDATE":
            try:
                compiled = prepare_ruleset(event["rules"])
            except RulePipelineError:
                # Failed updates take the seq's turn, but leave the previous
                # live ruleset unchanged.
                response = {"error": "COMPILATION_FAILED"}
                compilation_error = True
            else:
                session.active_ruleset = deepcopy(event["rules"])
                session.compiled_ruleset = compiled
                response = _ack_response()

        elif event_type == "ANALYST_VERDICT":
            response = _process_analyst_verdict(session, event)

        elif event_type == "SESSION_END":
            session.ended = True
            response = _ack_response()

        else:
            response = _ack_response()

        _store_event(session, event, response)

        if compilation_error:
            raise LedgerCompilationError(
                "The RULES_UPDATE English text could not be compiled."
            )

        return response
