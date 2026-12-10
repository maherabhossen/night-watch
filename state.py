"""Per-night state for the Night Watch service."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from threading import Condition, Lock
from typing import Any

from rule_pipeline import RulePipelineError, prepare_ruleset


@dataclass
class AccountState:
    customer_id: str
    balance: int


@dataclass
class NightSession:
    session_id: str
    night_start: str
    night_end: str
    hold_capacity_per_hour: int
    gap_timeout_ms: int
    accounts: dict[str, AccountState]

    # Raw ruleset is retained for default decisions and audit/debugging.
    active_ruleset: dict[str, Any]
    compiled_ruleset: dict[str, Any] | None = None
    start_compilation_failed: bool = False

    customer_profiles: dict[str, dict[str, Any]] = field(default_factory=dict)
    event_history: list[dict[str, Any]] = field(default_factory=list)
    frozen_accounts: set[str] = field(default_factory=set)
    pending_holds: dict[int, dict[str, Any]] = field(default_factory=dict)
    hold_usage_by_hour: dict[str, int] = field(default_factory=dict)
    processed_events: dict[int, dict[str, Any]] = field(default_factory=dict)
    processed_responses: dict[int, dict[str, Any]] = field(default_factory=dict)
    ledger_entries: list[dict[str, Any]] = field(default_factory=list)
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    analyst_verdicts: dict[int, str] = field(default_factory=dict)

    # The next sequence that has not been processed or explicitly skipped.
    next_expected_seq: int = 2
    ended: bool = False

    # Out-of-order delivery state. order_condition is separate from lock:
    # ordering may wait while ledger processing takes the ordinary session lock.
    buffered_events: dict[int, dict[str, Any]] = field(default_factory=dict)
    gap_expected_seq: int | None = None
    gap_started_at: float | None = None
    order_condition: Any = field(default_factory=Condition, repr=False)
    lock: Any = field(default_factory=Lock, repr=False)


SESSIONS: dict[str, NightSession] = {}
SESSIONS_LOCK = Lock()


def create_session(event: dict[str, Any]) -> NightSession:
    """Create and store a session, even when its initial rules fail compilation."""
    session_id = event["session_id"]
    config = event["config"]

    with SESSIONS_LOCK:
        if session_id in SESSIONS:
            return SESSIONS[session_id]

        accounts: dict[str, AccountState] = {}
        for account in config["accounts"]:
            account_id = account["account_id"]
            accounts[account_id] = AccountState(
                customer_id=account["customer_id"],
                balance=account["balance"],
            )

        raw_ruleset = deepcopy(config["rules"])
        compiled_ruleset = None
        compilation_failed = False
        try:
            compiled_ruleset = prepare_ruleset(raw_ruleset)
        except RulePipelineError:
            compilation_failed = True

        session = NightSession(
            session_id=session_id,
            night_start=config["night_start"],
            night_end=config["night_end"],
            hold_capacity_per_hour=config["hold_capacity_per_hour"],
            gap_timeout_ms=config["gap_timeout_ms"],
            accounts=accounts,
            active_ruleset=raw_ruleset,
            compiled_ruleset=compiled_ruleset,
            start_compilation_failed=compilation_failed,
        )

        start_response = (
            {"error": "COMPILATION_FAILED"}
            if compilation_failed
            else {
                "decision": "ACK",
                "reason_codes": ["NONE"],
                "matched_rules": [],
                "actions": [],
            }
        )

        session.event_history.append(deepcopy(event))
        session.processed_events[1] = deepcopy(event)
        session.processed_responses[1] = deepcopy(start_response)
        session.next_expected_seq = 2

        SESSIONS[session_id] = session
        print(
            f"Session {session_id} initialized with {len(accounts)} account(s)."
        )
        return session
