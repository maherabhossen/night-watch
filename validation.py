
from datetime import date, datetime
import re


class RequestValidationError(Exception):

    def __init__(self, error_code, status_code=400):
        super().__init__(error_code)
        self.error_code = error_code
        self.status_code = status_code


EVENT_TYPES = {
    "ANALYST_VERDICT",
    "BENEFICIARY_ADD",
    "BILL_PAY",
    "CARD_TXN",
    "DEVICE_CHANGE",
    "LOGIN",
    "MFS_CASHOUT",
    "PASSWORD_RESET",
    "REMITTANCE_IN",
    "RULES_UPDATE",
    "SALARY_CREDIT",
    "SESSION_END",
    "SESSION_START",
    "SIM_SWAP",
    "TRANSFER",
}

MONEY_EVENT_TYPES = {
    "BILL_PAY",
    "CARD_TXN",
    "MFS_CASHOUT",
    "REMITTANCE_IN",
    "SALARY_CREDIT",
    "TRANSFER",
}

CUSTOMER_SEGMENTS = {
    "STUDENT",
    "SALARIED",
    "BUSINESS",
    "ELDERLY",
    "EXPAT_FAMILY",
    "GENERAL",
}

AGE_BANDS = {
    "18-25",
    "26-35",
    "36-45",
    "46-59",
    "60+",
}

RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}

FRAUD_REASONS = {
    "NONE",
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
}

DECISIONS = {"APPROVE", "HOLD", "DECLINE"}

TIMESTAMP_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$"
)


# --------------------------------
# BASIC VALIDATION FUNCTIONS
# --------------------------------

def _required(obj, field):

    if field not in obj or obj[field] is None:
        raise RequestValidationError("MISSING_FIELD")

    return obj[field]


def _expect_object(obj, field):

    value = _required(obj, field)

    if not isinstance(value, dict):
        raise RequestValidationError("INVALID_FIELD")

    return value


def _expect_list(obj, field):

    value = _required(obj, field)

    if not isinstance(value, list):
        raise RequestValidationError("INVALID_FIELD")

    return value


def _expect_string(obj, field):

    value = _required(obj, field)

    if not isinstance(value, str):
        raise RequestValidationError("INVALID_FIELD")

    return value


def _expect_integer(obj, field, minimum=None):

    value = _required(obj, field)

    if isinstance(value, bool) or not isinstance(value, int):
        raise RequestValidationError("INVALID_FIELD")

    if minimum is not None and value < minimum:
        raise RequestValidationError("INVALID_FIELD")

    return value


def _expect_boolean(obj, field):

    value = _required(obj, field)

    if not isinstance(value, bool):
        raise RequestValidationError("INVALID_FIELD")

    return value


def _expect_enum(obj, field, allowed):

    value = _expect_string(obj, field)

    if value not in allowed:
        raise RequestValidationError("INVALID_FIELD")

    return value


def _parse_timestamp(value):

    if not isinstance(value, str):
        raise RequestValidationError("INVALID_FIELD")

    if not TIMESTAMP_PATTERN.fullmatch(value):
        raise RequestValidationError("INVALID_FIELD")

    try:
        return datetime.strptime(
            value,
            "%Y-%m-%dT%H:%M:%S+06:00"
        )

    except ValueError:
        raise RequestValidationError("INVALID_FIELD")


def _expect_timestamp(obj, field):

    return _parse_timestamp(
        _required(obj, field)
    )


# --------------------------------
# CUSTOMER VALIDATION
# --------------------------------

def _validate_customer(customer):

    _expect_string(customer, "id")

    _expect_enum(
        customer,
        "segment",
        CUSTOMER_SEGMENTS
    )

    _expect_enum(
        customer,
        "age_band",
        AGE_BANDS
    )

    _expect_integer(
        customer,
        "account_age_days",
        minimum=0
    )

    _expect_integer(
        customer,
        "last_active_days",
        minimum=0
    )

    _expect_integer(
        customer,
        "avg_monthly_out",
        minimum=0
    )

    _expect_string(customer, "home_geo")


# --------------------------------
# COUNTERPARTY VALIDATION
# --------------------------------

def _validate_counterparty(counterparty):

    _expect_string(counterparty, "account_id")
    _expect_string(counterparty, "bank")
    _expect_string(counterparty, "name")

    # IMPORTANT:
    # first_seen MUST exist as a key,
    # but its value is allowed to be null.

    if "first_seen" not in counterparty:
        raise RequestValidationError("MISSING_FIELD")

    first_seen = counterparty["first_seen"]

    if first_seen is None:
        return

    if not isinstance(first_seen, str):
        raise RequestValidationError("INVALID_FIELD")

    try:

        parsed = date.fromisoformat(first_seen)

        if parsed.isoformat() != first_seen:
            raise ValueError

    except ValueError:

        raise RequestValidationError("INVALID_FIELD")


# --------------------------------
# BENEFICIARY VALIDATION
# --------------------------------

def _validate_beneficiary(beneficiary):

    _expect_string(beneficiary, "account_id")
    _expect_string(beneficiary, "bank")
    _expect_string(beneficiary, "name")


# --------------------------------
# MERCHANT VALIDATION
# --------------------------------

def _validate_merchant(merchant):

    _expect_string(merchant, "id")
    _expect_string(merchant, "category")
    _expect_string(merchant, "country")


# --------------------------------
# RULESET VALIDATION
# --------------------------------

def _validate_ruleset(ruleset):

    _expect_string(ruleset, "version")

    default = _expect_object(
        ruleset,
        "default"
    )

    _expect_enum(
        default,
        "decision",
        DECISIONS
    )

    _expect_enum(
        default,
        "reason",
        FRAUD_REASONS
    )

    rules = _expect_list(
        ruleset,
        "rules"
    )

    for rule in rules:

        if not isinstance(rule, dict):
            raise RequestValidationError("INVALID_FIELD")

        _expect_string(rule, "id")
        _expect_integer(rule, "priority")
        _expect_boolean(rule, "enabled")
        _expect_string(rule, "text")


# --------------------------------
# SESSION CONFIGURATION
# --------------------------------

def _validate_session_config(config):

    night_start = _expect_timestamp(
        config,
        "night_start"
    )

    night_end = _expect_timestamp(
        config,
        "night_end"
    )

    if night_end <= night_start:
        raise RequestValidationError("INVALID_FIELD")

    _expect_integer(
        config,
        "hold_capacity_per_hour",
        minimum=0
    )

    _expect_integer(
        config,
        "gap_timeout_ms",
        minimum=0
    )

    accounts = _expect_list(
        config,
        "accounts"
    )

    seen_account_ids = set()
    seen_customer_ids = set()

    for account in accounts:

        if not isinstance(account, dict):
            raise RequestValidationError("INVALID_FIELD")

        account_id = _expect_string(
            account,
            "account_id"
        )

        customer_id = _expect_string(
            account,
            "customer_id"
        )

        _expect_integer(
            account,
            "balance",
            minimum=0
        )

        if account_id in seen_account_ids:
            raise RequestValidationError("INVALID_FIELD")

        if customer_id in seen_customer_ids:
            raise RequestValidationError("INVALID_FIELD")

        seen_account_ids.add(account_id)
        seen_customer_ids.add(customer_id)

    rules = _expect_object(
        config,
        "rules"
    )

    _validate_ruleset(rules)


# --------------------------------
# OPTIONAL MEMO
# --------------------------------

def _validate_optional_memo(event):

    if "memo" in event and event["memo"] is not None:

        if not isinstance(event["memo"], str):
            raise RequestValidationError("INVALID_FIELD")


# --------------------------------
# EVENT-SPECIFIC VALIDATION
# --------------------------------

def _validate_event_specific_fields(event, event_type):

    if event_type == "SESSION_START":

        _validate_session_config(
            _expect_object(event, "config")
        )

        return

    if event_type == "SESSION_END":
        return

    if event_type == "RULES_UPDATE":

        _validate_ruleset(
            _expect_object(event, "rules")
        )

        return

    if event_type == "ANALYST_VERDICT":

        ref_seq = _expect_integer(
            event,
            "ref_seq",
            minimum=1
        )

        if ref_seq >= event["seq"]:
            raise RequestValidationError("INVALID_FIELD")

        _expect_enum(
            event,
            "verdict",
            VERDICTS
        )

        return

    customer = _expect_object(
        event,
        "customer"
    )

    _validate_customer(customer)

    if event_type == "BENEFICIARY_ADD":

        _validate_beneficiary(
            _expect_object(event, "beneficiary")
        )

    elif event_type == "BILL_PAY":

        _expect_string(event, "account_id")

        _expect_integer(event, "amount", minimum=1)

        _expect_string(event, "biller_category")

    elif event_type == "CARD_TXN":

        _expect_string(event, "account_id")

        _expect_integer(event, "amount", minimum=1)

        _expect_string(event, "card_id")

        _validate_merchant(
            _expect_object(event, "merchant")
        )

        _expect_enum(
            event,
            "entry_mode",
            ENTRY_MODES
        )

    elif event_type == "DEVICE_CHANGE":

        _expect_string(event, "old_device_id")
        _expect_string(event, "new_device_id")

    elif event_type == "LOGIN":

        _expect_string(event, "device_id")
        _expect_string(event, "geo")
        _expect_boolean(event, "success")

    elif event_type == "MFS_CASHOUT":

        _expect_string(event, "account_id")

        _expect_integer(event, "amount", minimum=1)

        _expect_string(event, "agent_id")
        _expect_string(event, "geo")

        _validate_optional_memo(event)

    elif event_type == "PASSWORD_RESET":

        _expect_string(event, "device_id")
        _expect_string(event, "method")

    elif event_type == "REMITTANCE_IN":

        _expect_string(event, "account_id")

        _expect_integer(event, "amount", minimum=1)

        _expect_string(event, "source_country")

    elif event_type == "SALARY_CREDIT":

        _expect_string(event, "account_id")

        _expect_integer(event, "amount", minimum=1)

        _expect_string(event, "source")

    elif event_type == "SIM_SWAP":

        pass

    elif event_type == "TRANSFER":

        _expect_string(event, "account_id")

        _expect_integer(event, "amount", minimum=1)

        _expect_enum(
            event,
            "rail",
            RAILS
        )

        _expect_string(event, "device_id")
        _expect_string(event, "geo")

        _validate_counterparty(
            _expect_object(event, "counterparty")
        )

        _validate_optional_memo(event)


# --------------------------------
# MAIN VALIDATION FUNCTION
# --------------------------------

def validate_event(event, sessions):

    if not isinstance(event, dict):
        raise RequestValidationError("MALFORMED_JSON")

    session_id = _expect_string(
        event,
        "session_id"
    )

    seq = _expect_integer(
        event,
        "seq",
        minimum=1
    )

    event_type = _expect_string(
        event,
        "type"
    )

    ts = _expect_timestamp(event, "ts")

    received_at = _expect_timestamp(
        event,
        "received_at"
    )

    if received_at < ts:
        raise RequestValidationError("INVALID_FIELD")

    if event_type not in EVENT_TYPES:
        raise RequestValidationError("UNKNOWN_TYPE")

    _validate_event_specific_fields(
        event,
        event_type
    )

    if event_type == "SESSION_START":
        return

    session = sessions.get(session_id)

    if session is None:
        raise RequestValidationError("UNKNOWN_SESSION")

    if event_type in MONEY_EVENT_TYPES:

        account_id = event["account_id"]

        if account_id not in session.accounts:
            raise RequestValidationError("UNKNOWN_ACCOUNT")

    if (
        event_type == "TRANSFER"
        and event["rail"] == "INTERNAL"
    ):

        receiving_account = (
            event["counterparty"]["account_id"]
        )

        if receiving_account not in session.accounts:
            raise RequestValidationError("UNKNOWN_ACCOUNT")
