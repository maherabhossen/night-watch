"""Night Watch fact builder.

Builds built-in facts and historical features defined by the official
Night Watch Rule Language keyword table.

`history` must contain valid, non-duplicate events already processed in
this night, in sequence order, and must NOT include `event` itself.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping


# The contest timestamps are always Bangladesh time (UTC+06:00). Using a
# fixed offset avoids requiring an external timezone database on Windows.
DHAKA = timezone(timedelta(hours=6), "Asia/Dhaka")
MONEY_OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_TYPES = MONEY_OUT_TYPES | {"SALARY_CREDIT", "REMITTANCE_IN"}

_MISSING = object()


class FactBuildError(ValueError):
    """Raised when the current event/history cannot be used to build facts."""


def _get_path(obj: Any, path: str) -> Any:
    """Read a dotted path from nested dictionaries; null and absent both miss."""
    value = obj
    for part in path.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return _MISSING
        value = value[part]
    if value is None:
        return _MISSING
    return value


def event_field(event: Mapping[str, Any], path: str) -> Any:
    """Return an event.* value, or None when it is absent/null."""
    if not path.startswith("event."):
        return None
    value = _get_path(event, path[len("event."):])
    return None if value is _MISSING else value


def _parse_timestamp(event: Mapping[str, Any]) -> datetime:
    raw = event.get("ts")
    if not isinstance(raw, str):
        raise FactBuildError("Event is missing a valid 'ts' timestamp.")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise FactBuildError(f"Invalid event timestamp: {raw}") from exc
    if parsed.tzinfo is None:
        raise FactBuildError("Event timestamp must include a timezone.")
    return parsed.astimezone(DHAKA)


def _same_typed_value(left: Any, right: Any) -> bool:
    """JSON-style equality where values of different Python types differ."""
    return type(left) is type(right) and left == right


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_number(value: Any) -> bool:
    # The specification says numeric facts are whole numbers; bool is not numeric.
    return type(value) is int


def _in_window(past: Mapping[str, Any], current_ts: datetime, minutes: int) -> bool:
    try:
        past_ts = _parse_timestamp(past)
    except FactBuildError:
        return False
    lower = current_ts - timedelta(minutes=minutes)
    return lower <= past_ts <= current_ts


def _passes_filter(event: Mapping[str, Any], filter_spec: tuple[str, str, Any] | None) -> bool:
    if filter_spec is None:
        return True
    path, operator, expected = filter_spec
    value = _get_path(event, path)
    if operator == "eq":
        return value is not _MISSING and _same_typed_value(value, expected)
    if operator == "gte":
        return _is_number(value) and value >= expected
    if operator == "lte":
        return _is_number(value) and value <= expected
    if operator == "missing_or_null":
        return value is _MISSING
    return False


# Each entry is a direct transcription of the feature keyword table.
# group: event field shared with the current event.
# target: value aggregated for distinct_count/latest/max/sum.
# window: inclusive minutes before the current event; None means no window.
# include_current: whether the current event is included when it qualifies.
# filter: optional (dotted path, operator, expected value).
FEATURE_SPECS: dict[str, dict[str, Any]] = {}


def _add_feature(
    name: str,
    mode: str,
    event_types: tuple[str, ...],
    group: str,
    window: int | None = None,
    include_current: bool = False,
    target: str | None = None,
    filter_spec: tuple[str, str, Any] | None = None,
) -> None:
    FEATURE_SPECS[name] = {
        "mode": mode,
        "event_types": frozenset(event_types),
        "group": group,
        "window": window,
        "include_current": include_current,
        "target": target,
        "filter": filter_spec,
    }


OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

_add_feature("f.agents_90m", "distinct_count", ("MFS_CASHOUT",), "account_id", 90, True, "agent_id")
_add_feature("f.bills_20m", "count", ("BILL_PAY",), "account_id", 20)
_add_feature("f.card_30m", "count", ("CARD_TXN",), "card_id", 30)
_add_feature("f.card_cnt_5m", "count", ("CARD_TXN",), "card_id", 5)
_add_feature("f.card_count_10m", "count", ("CARD_TXN",), "card_id", 10)
_add_feature("f.card_max_120m", "max", ("CARD_TXN",), "card_id", 120, True, "amount")
_add_feature("f.card_max_30m", "max", ("CARD_TXN",), "card_id", 30, False, "amount")
_add_feature("f.card_txn_15m", "count", ("CARD_TXN",), "card_id", 15)
_add_feature("f.cash_count_60m", "count", ("MFS_CASHOUT",), "customer.id", 60)
_add_feature("f.cash_max_45m", "max", ("MFS_CASHOUT",), "account_id", 45, False, "amount")
_add_feature("f.cashouts_10m", "count", ("MFS_CASHOUT",), "account_id", 10)
_add_feature("f.cp_senders_30m", "distinct_count", ("TRANSFER",), "counterparty.account_id", 30, True, "account_id")
_add_feature("f.cust_amt_60m", "sum", ("TRANSFER", "LOGIN"), "customer.id", 60, False, "amount")
_add_feature("f.dev_big_60m", "count", ("TRANSFER", "MFS_CASHOUT"), "device_id", 60, False, None, ("amount", "gte", 10000))
_add_feature("f.dev_fail_30m", "count", ("LOGIN",), "device_id", 30, False, None, ("success", "eq", False))
_add_feature("f.dev_people_60m", "distinct_count", ("LOGIN", "TRANSFER"), "device_id", 60, False, "customer.id")
_add_feature("f.devices_60m", "distinct_count", ("LOGIN",), "customer.id", 60, False, "device_id")
_add_feature("f.failed_25m", "count", ("LOGIN",), "customer.id", 25, False, None, ("success", "eq", False))
for _window in (20, 30, 45, 60):
    _add_feature(
        f"f.failed_logins_{_window}m", "count", ("LOGIN",), "customer.id", _window,
        False, None, ("success", "eq", False)
    )
_add_feature("f.last_memo", "latest", ("TRANSFER",), "account_id", None, False, "memo")
_add_feature("f.last_out_memo", "latest", ("TRANSFER", "MFS_CASHOUT"), "account_id", None, False, "memo")
_add_feature("f.last_reset_method", "latest", ("PASSWORD_RESET",), "customer.id", None, False, "method")
_add_feature("f.mins_since_device_change", "minutes_since", ("DEVICE_CHANGE",), "customer.id")
_add_feature("f.mins_since_fail", "minutes_since", ("LOGIN",), "customer.id", None, False, None, ("success", "eq", False))
_add_feature("f.mins_since_login", "minutes_since", ("LOGIN",), "customer.id", None, False, None, ("success", "eq", True))
_add_feature("f.mins_since_out", "minutes_since", OUT, "account_id")
_add_feature("f.mins_since_reset", "minutes_since", ("PASSWORD_RESET",), "customer.id")
_add_feature("f.mins_since_sim_swap", "minutes_since", ("SIM_SWAP",), "customer.id")
_add_feature("f.new_device", "latest", ("DEVICE_CHANGE",), "customer.id", None, False, "new_device_id")
_add_feature("f.out_cnt_60m", "count", OUT, "account_id", 60)
for _window in (10, 15, 20, 25, 30):
    _add_feature(f"f.out_count_{_window}m", "count", OUT, "account_id", _window)
_add_feature("f.out_new_sum_90m", "sum", ("TRANSFER",), "account_id", 90, False, "amount", ("counterparty.first_seen", "missing_or_null", None))
_add_feature("f.out_sum_30m_inc", "sum", OUT, "account_id", 30, True, "amount")
for _window in (15, 30, 60, 90):
    _add_feature(f"f.out_sum_{_window}m", "sum", OUT, "account_id", _window, False, "amount")
_add_feature("f.payers_60m", "distinct_count", ("TRANSFER",), "counterparty.account_id", 60, False, "account_id")
_add_feature("f.senders_15m", "distinct_count", ("TRANSFER",), "counterparty.account_id", 15, True, "account_id")
_add_feature("f.senders_to_cp_60m", "distinct_count", ("TRANSFER",), "counterparty.account_id", 60, True, "account_id")
_add_feature("f.small_card_10m", "count", ("CARD_TXN",), "card_id", 10, False, None, ("amount", "lte", 100))
_add_feature("f.tr_max_60m", "max", ("TRANSFER",), "account_id", 60, False, "amount")

BUILTIN_FACT_NAMES = {
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}


def _customer_id(event: Mapping[str, Any]) -> Any:
    value = _get_path(event, "customer.id")
    return None if value is _MISSING else value


def _find_latest_history(
    history: list[Mapping[str, Any]],
    current_event: Mapping[str, Any],
    current_ts: datetime,
    event_types: frozenset[str],
    group_path: str,
    group_value: Any,
    filter_spec: tuple[str, str, Any] | None,
) -> Mapping[str, Any] | None:
    matches: list[tuple[datetime, int, Mapping[str, Any]]] = []
    current_seq = current_event.get("seq")
    for item in history:
        if item.get("seq") == current_seq:
            continue
        if item.get("type") not in event_types:
            continue
        value = _get_path(item, group_path)
        if value is _MISSING or not _same_typed_value(value, group_value):
            continue
        if not _passes_filter(item, filter_spec):
            continue
        try:
            item_ts = _parse_timestamp(item)
        except FactBuildError:
            continue
        if item_ts < current_ts:
            matches.append((item_ts, int(item.get("seq", 0)), item))
    if not matches:
        return None
    return max(matches, key=lambda x: (x[0], x[1]))[2]


def _compute_feature(
    name: str,
    event: Mapping[str, Any],
    history: list[Mapping[str, Any]],
    current_ts: datetime,
) -> Any:
    spec = FEATURE_SPECS[name]
    group_value = _get_path(event, spec["group"])
    if group_value is _MISSING:
        return None

    event_types = spec["event_types"]
    window = spec["window"]
    filter_spec = spec["filter"]
    candidates: list[Mapping[str, Any]] = []

    for past in history:
        if past.get("seq") == event.get("seq"):
            continue
        if past.get("type") not in event_types:
            continue
        past_group = _get_path(past, spec["group"])
        if past_group is _MISSING or not _same_typed_value(past_group, group_value):
            continue
        if not _passes_filter(past, filter_spec):
            continue
        try:
            past_ts = _parse_timestamp(past)
        except FactBuildError:
            continue
        if past_ts >= current_ts:
            continue
        if window is not None and not (current_ts - timedelta(minutes=window) <= past_ts <= current_ts):
            continue
        candidates.append(past)

    # Some official features explicitly count/include the current event.
    if spec["include_current"] and event.get("type") in event_types and _passes_filter(event, filter_spec):
        candidates.append(event)

    mode = spec["mode"]
    target = spec["target"]

    if mode == "count":
        return len(candidates)

    if mode == "sum":
        total = 0
        for item in candidates:
            value = _get_path(item, target)
            if _is_number(value):
                total += value
        return total

    if mode == "max":
        values = []
        for item in candidates:
            value = _get_path(item, target)
            if _is_number(value):
                values.append(value)
        return max(values) if values else None

    if mode == "distinct_count":
        values: list[Any] = []
        for item in candidates:
            value = _get_path(item, target)
            if value is _MISSING:
                continue
            if not any(_same_typed_value(value, existing) for existing in values):
                values.append(value)
        return len(values)

    if mode in {"latest", "minutes_since"}:
        latest = _find_latest_history(
            history, event, current_ts, event_types, spec["group"], group_value, filter_spec
        )
        if latest is None:
            return None
        if mode == "latest":
            value = _get_path(latest, target)
            return None if value is _MISSING else value
        latest_ts = _parse_timestamp(latest)
        return int((current_ts - latest_ts).total_seconds() // 60)

    raise FactBuildError(f"Unsupported feature calculation mode: {mode}")


def _compute_builtin(
    name: str,
    event: Mapping[str, Any],
    history: list[Mapping[str, Any]],
    current_ts: datetime,
    account_balance: int | None,
    confirmed_fraud_payees: set[Any],
) -> Any:
    event_type = event.get("type")
    is_money_out = event_type in MONEY_OUT_TYPES

    if name == "account.balance":
        return account_balance if is_money_out else None

    if name == "txn.hour":
        return current_ts.hour if is_money_out else None

    if name == "txn.geo_is_home":
        if not is_money_out:
            return None
        geo = _get_path(event, "geo")
        home_geo = _get_path(event, "customer.home_geo")
        if geo is _MISSING or home_geo is _MISSING:
            return None
        return _same_typed_value(geo, home_geo)

    if name == "txn.amount_pct_of_monthly_avg":
        if not is_money_out:
            return None
        amount = _get_path(event, "amount")
        average = _get_path(event, "customer.avg_monthly_out")
        if not _is_number(amount) or not _is_number(average):
            return None
        return (amount * 100) // max(1, average)

    if name.startswith("counterparty."):
        if event_type != "TRANSFER":
            return None
        first_seen = _get_path(event, "counterparty.first_seen")
        if name == "counterparty.is_new":
            return first_seen is _MISSING
        if name == "counterparty.first_seen_days":
            if first_seen is _MISSING:
                return None
            try:
                first_seen_date = date.fromisoformat(first_seen)
            except (TypeError, ValueError):
                return None
            return (current_ts.date() - first_seen_date).days
        if name == "counterparty.confirmed_fraud":
            payee = _get_path(event, "counterparty.account_id")
            if payee is _MISSING:
                return None
            return any(_same_typed_value(payee, known) for known in confirmed_fraud_payees)
        if name == "counterparty.mins_since_beneficiary_add":
            payee = _get_path(event, "counterparty.account_id")
            customer = _customer_id(event)
            if payee is _MISSING or customer is None:
                return None
            latest_ts: datetime | None = None
            latest_seq = -1
            for past in history:
                if past.get("type") != "BENEFICIARY_ADD":
                    continue
                past_customer = _customer_id(past)
                beneficiary_account = _get_path(past, "beneficiary.account_id")
                if past_customer is None or not _same_typed_value(past_customer, customer):
                    continue
                if beneficiary_account is _MISSING or not _same_typed_value(beneficiary_account, payee):
                    continue
                try:
                    past_ts = _parse_timestamp(past)
                except FactBuildError:
                    continue
                if past_ts < current_ts and (latest_ts is None or (past_ts, int(past.get("seq", 0))) > (latest_ts, latest_seq)):
                    latest_ts = past_ts
                    latest_seq = int(past.get("seq", 0))
            if latest_ts is None:
                return None
            return int((current_ts - latest_ts).total_seconds() // 60)

    return None


def build_facts(
    event: Mapping[str, Any],
    history: Iterable[Mapping[str, Any]],
    account_balance: int | None = None,
    confirmed_fraud_payees: Iterable[Any] | None = None,
    requested_facts: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Calculate requested built-in facts/features for one current event.

    Args:
        event: Current event dictionary.
        history: Earlier valid, non-duplicate events in this night, in seq order.
                Do not include the current event here.
        account_balance: Available balance immediately before this event.
        confirmed_fraud_payees: Payee account IDs confirmed by earlier FRAUD
                analyst verdicts. Defaults to an empty set.
        requested_facts: Exact dynamic keywords read by enabled rules. Pass only
                built-in/feature names here; event.* fields are read directly
                from the current event by the rule engine. If omitted, every
                built-in fact and every feature is calculated.

    Missing/inapplicable facts are returned as None. Unknown keywords are also
    returned as None when explicitly requested, as required by the rules spec.
    """
    if not isinstance(event, Mapping):
        raise FactBuildError("Current event must be an object.")
    if not isinstance(history, Iterable) or isinstance(history, (str, bytes, Mapping)):
        raise FactBuildError("History must be a list/iterable of event objects.")

    history_list = list(history)
    for item in history_list:
        if not isinstance(item, Mapping):
            raise FactBuildError("Every history item must be an event object.")

    current_ts = _parse_timestamp(event)
    fraud_payees = set(confirmed_fraud_payees or [])

    names = set(BUILTIN_FACT_NAMES) | set(FEATURE_SPECS)
    if requested_facts is not None:
        requested = list(requested_facts)
        names = {name for name in requested if isinstance(name, str) and not name.startswith("event.")}

    result: dict[str, Any] = {}
    for name in sorted(names):
        if name in FEATURE_SPECS:
            result[name] = _compute_feature(name, event, history_list, current_ts)
        elif name in BUILTIN_FACT_NAMES:
            result[name] = _compute_builtin(
                name, event, history_list, current_ts, account_balance, fraud_payees
            )
        else:
            result[name] = None
    return result


def supported_fact_names() -> set[str]:
    """Return all dynamic fact/feature names implemented by this module."""
    return set(BUILTIN_FACT_NAMES) | set(FEATURE_SPECS)


def collect_required_fact_names(compiled_ruleset: Mapping[str, Any]) -> set[str]:
    """Collect every fact keyword read by enabled rules in a compiled ruleset.

    The return value includes event.* paths for the evaluator. Pass this set to
    build_facts(); build_facts intentionally omits event.* because those values
    are read directly from the current event and must not be echoed in the
    response's `facts` object.
    """
    if not isinstance(compiled_ruleset, Mapping):
        raise FactBuildError("Compiled ruleset must be an object.")

    found: set[str] = set()

    def visit(condition: Any) -> None:
        if not isinstance(condition, Mapping):
            return
        fact_name = condition.get("fact")
        if isinstance(fact_name, str):
            found.add(fact_name)
            return
        for group_name in ("all", "any"):
            children = condition.get(group_name)
            if isinstance(children, list):
                for child in children:
                    visit(child)
        if "not" in condition:
            visit(condition["not"])

    rules = compiled_ruleset.get("rules", [])
    if not isinstance(rules, list):
        raise FactBuildError("Compiled ruleset 'rules' must be a list.")
    for rule in rules:
        if isinstance(rule, Mapping) and rule.get("enabled") is not False:
            visit(rule.get("when"))
    return found
