
import re
import json
import unicodedata


class RuleCompilationError(Exception):
    pass


def normalize_text(text):
    if not isinstance(text, str):
        raise RuleCompilationError("Rule text must be a string.")

    text = unicodedata.normalize("NFC", text)
    text = text.replace("’", "'").replace("‘", "'")
    text = text.replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", text).strip()


# ---------------- OUTCOMES ----------------

REASONS = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
    "no fraud reason": "NONE",
}


def compile_outcome(text):
    decision_match = re.search(
        r"\b(approve|hold|decline)\s+it\b",
        text,
        re.IGNORECASE
    )

    if not decision_match:
        raise RuleCompilationError("Missing decision.")

    decision = decision_match.group(1).upper()

    reason = None

    for phrase, code in REASONS.items():
        pattern = (
            r"\b(?:as\s+(?:an?\s+)?|with\s+)"
            + re.escape(phrase)
            + r"\b"
        )

        if re.search(pattern, text, re.IGNORECASE):
            reason = code
            break

    if reason is None:
        raise RuleCompilationError("Missing fraud reason.")

    # Freeze is an independent action. Do not require the exact wording
    # "and freeze the account" because rule text may use commas or phrases
    # such as "freeze this account" / "freeze it".
    freeze_requested = bool(re.search(
        r"\bfreeze\b",
        text,
        re.IGNORECASE
    ))
    freeze_denied = bool(re.search(
        r"\b(?:do\s+not|don't|never)\s+freeze\b",
        text,
        re.IGNORECASE
    ))
    freeze = freeze_requested and not freeze_denied

    stop_true = bool(re.search(
        r"\b(?:don't|do not)\s+check\s+any\s+further\s+rules\b",
        text,
        re.IGNORECASE
    ))

    stop_false = bool(re.search(
        r"\bkeep\s+checking\s+the\s+rest\b",
        text,
        re.IGNORECASE
    ))

    if stop_true == stop_false:
        raise RuleCompilationError(
            "Missing or conflicting stop instruction."
        )

    return (
        {
            "decision": decision,
            "reason": reason,
            "freeze": freeze
        },
        stop_true,
        decision_match.start()
    )


# ---------------- CONDITION EXTRACTION ----------------

def extract_condition_text(text, decision_position):
    marker = re.search(r"\b(if|when)\b", text, re.IGNORECASE)

    if not marker:
        raise RuleCompilationError("Missing if/when condition.")

    start = marker.end()

    if decision_position > start:
        endings = []

        for pattern in (
            r"\bthen\b",
            r"\b(?:approve|hold|decline)\s+it\b"
        ):
            match = re.search(
                pattern,
                text[start:],
                re.IGNORECASE
            )

            if match:
                endings.append(match.start())

    else:
        endings = []

        for pattern in (
            r"\bonce\s+that\s+matches\b",
            r"\b(?:don't|do\s+not)\s+check\s+any\s+further\s+rules\b",
            r"\bkeep\s+checking\s+the\s+rest\b"
        ):
            match = re.search(
                pattern,
                text[start:],
                re.IGNORECASE
            )

            if match:
                endings.append(match.start())

    end = min(endings) if endings else len(text) - start

    condition = text[start:start + end].strip()

    condition = re.sub(
        r"^(?:three\s+things\s+come\s+together|"
        r"three\s+conditions\s+come\s+together|"
        r"all\s+of\s+these|any\s+one\s+of\s+these)\s*:\s*",
        "",
        condition,
        flags=re.IGNORECASE
    )

    return condition.strip(" ,.;:")


# ---------------- GROUP PARSING ----------------

def split_top_level(text, separator):
    parts = []
    start = 0
    depth = 0
    in_quotes = False
    i = 0

    while i < len(text):
        char = text[i]

        if in_quotes:
            if char == "\\":
                i += 2
                continue

            if char == '"':
                in_quotes = False

            i += 1
            continue

        if char == '"':
            in_quotes = True
            i += 1
            continue

        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)

        if depth == 0:

            if separator == "," and char == ",":
                parts.append(text[start:i].strip())
                start = i + 1
                i += 1
                continue

            if separator in ("and", "or"):
                match = re.match(
                    r"\b" + separator + r"\b",
                    text[i:],
                    re.IGNORECASE
                )

                if match:
                    before_ok = (
                        i == 0 or text[i - 1].isspace()
                    )

                    end = i + len(match.group())

                    after_ok = (
                        end == len(text)
                        or text[end].isspace()
                    )

                    following = text[end:].lstrip().lower()

                    if (
                        before_ok
                        and after_ok
                        and not (
                            separator == "or"
                            and (
                                following.startswith("more")
                                or following.startswith("less")
                            )
                        )
                    ):
                        parts.append(text[start:i].strip())
                        start = end
                        i = end
                        continue

        i += 1

    parts.append(text[start:].strip())

    return [part for part in parts if part]


def split_either_group(text):
    text = re.sub(
        r"^either\s+",
        "",
        text,
        flags=re.IGNORECASE
    )

    for match in re.finditer(r"\bor\b", text, re.IGNORECASE):
        right = text[match.end():].lstrip()

        if re.match(
            r"(?:the|this|a|an|customer|their|account|"
            r"event|transaction|payee|merchant)\b",
            right,
            re.IGNORECASE
        ):
            return (
                text[:match.start()].strip(" ,"),
                text[match.end():].strip(" ,")
            )

    raise RuleCompilationError("Invalid either/or group.")


# ---------------- FACT KEYWORD TABLE ----------------

FACT_ALIASES = [
    ("txn.amount_pct_of_monthly_avg",
     r"the amount as a percentage of (?:the )?average monthly outgoing amount"),

    ("account.balance",
     r"(?:the )?(?:available )?balance(?: of this account)?"),

    ("txn.geo_is_home",
     r"whether (?:the )?transaction (?:was made|happened) at the customer's home location"),

    ("txn.hour",
     r"(?:the )?hour (?:on the clock )?in Dhaka"),

    ("event.customer.account_age_days",
     r"days since the customer's account was opened"),

    ("event.customer.last_active_days",
     r"days since the customer was last active before tonight"),

    ("event.customer.avg_monthly_out",
     r"(?:the )?average monthly outgoing amount"),

    ("event.customer.home_geo",
     r"(?:the )?customer's (?:usual )?(?:home )?(?:city|district|location)"),

    ("event.customer.age_band",
     r"(?:the )?customer's age band"),

    ("event.customer.segment",
     r"(?:the )?customer's segment"),

    ("event.customer.id",
     r"(?:the )?customer identifier"),

    ("event.amount",
     r"(?:the )?(?:transaction )?amount"),

    ("event.account_id",
     r"(?:the )?(?:source )?account identifier"),

    ("event.rail",
     r"(?:the )?transfer rail"),

    ("event.geo",
     r"(?:the )?transaction location"),

    ("event.device_id",
     r"(?:the )?device used"),

    ("event.memo",
     r"(?:the )?transaction memo"),

    ("event.counterparty.account_id",
     r"(?:the )?payee's account identifier"),

    ("event.counterparty.bank",
     r"(?:the )?payee's bank"),

    ("event.counterparty.name",
     r"(?:the )?payee's name"),

    ("event.agent_id",
     r"(?:the )?MFS agent"),

    ("event.card_id",
     r"(?:the )?card identifier"),

    ("event.merchant.id",
     r"(?:the )?merchant identifier"),

    ("event.merchant.category",
     r"(?:the )?merchant category"),

    ("event.merchant.country",
     r"(?:the )?merchant's country"),

    ("event.entry_mode",
     r"(?:the )?card entry mode"),

    ("event.biller_category",
     r"(?:the )?bill category"),

    ("event.source_country",
     r"(?:the )?remittance source country"),

    ("event.source",
     r"(?:the )?salary source"),

    ("event.success",
     r"(?:the )?login success"),

    ("event.old_device_id",
     r"(?:the )?old device identifier"),

    ("event.new_device_id",
     r"(?:the )?new device identifier"),

    ("event.method",
     r"(?:the )?password reset method"),

    ("event.ref_seq",
     r"(?:the )?referenced event sequence number"),

    ("event.verdict",
     r"(?:the )?analyst verdict"),

    ("counterparty.first_seen_days",
     r"days ago (?:the )?customer first paid this payee"),

    ("counterparty.mins_since_beneficiary_add",
     r"minutes since (?:the )?customer added this payee as a beneficiary"),
]


# ---------------- VALUE PARSING ----------------

def parse_scalar(value):
    value = value.strip(" .")

    if not value:
        raise RuleCompilationError("Missing comparison value.")

    if value.startswith('"'):
        try:
            result = json.loads(value)

            if isinstance(result, str):
                return result

        except (ValueError, json.JSONDecodeError):
            pass

        raise RuleCompilationError("Invalid quoted string.")

    if value.lower() == "true":
        return True

    if value.lower() == "false":
        return False

    if value.lower() == "null":
        return None

    if re.fullmatch(r"-?\d+", value):
        return int(value)

    enum_values = {
        "elderly customers": "ELDERLY",
        "student customers": "STUDENT",
        "salaried customers": "SALARIED",
        "business customers": "BUSINESS",
        "expat family customers": "EXPAT_FAMILY",
        "general customers": "GENERAL",
        "aged 60 or more": "60+",
        "sent by RTGS": "RTGS",
        "sent by NPSB": "NPSB",
        "sent by BEFTN": "BEFTN",
        "sent by INTERNAL": "INTERNAL",
        "online": "ONLINE",
        "at point of sale": "POS",
        "fraud": "FRAUD",
        "legit": "LEGIT",
    }

    if value.lower() in enum_values:
        return enum_values[value.lower()]

    if re.fullmatch(r"[A-Z][A-Z0-9_+-]*", value):
        return value

    raise RuleCompilationError(
        f"Cannot interpret value: {value}"
    )


def extract_quoted_values(text):
    return [
        json.loads(match.group())
        for match in re.finditer(
            r'"(?:\\.|[^"\\])*"',
            text
        )
    ]


# ---------------- COMPARISON PARSING ----------------

def parse_comparison(fact, suffix):
    suffix = suffix.strip(" ,.;:")
    lower = suffix.lower()

    if re.search(r"\b(?:is|was)\s+missing\s+or\s+null\b", lower):
        return {
            "fact": fact,
            "op": "is_missing"
        }

    if "contains any of these" in lower:
        return {
            "fact": fact,
            "op": "contains_any",
            "value": extract_quoted_values(suffix)
        }

    list_match = re.search(
        r"\b(?:is|was)\s+(one|none)\s+of\b",
        lower
    )

    if list_match:
        return {
            "fact": fact,
            "op": (
                "in" if list_match.group(1) == "one"
                else "not_in"
            ),
            "value": extract_quoted_values(suffix)
        }

    comparisons = [
        (r"\bat least\s+(-?\d+)", "gte"),
        (r"\bno more than\s+(-?\d+)", "lte"),
        (r"\bmore than\s+(-?\d+)", "gt"),
        (r"\bless than\s+(-?\d+)", "lt"),
        (r"\b(-?\d+)\s+minutes?\s+ago\s+or\s+more\b", "gte"),
        (r"\b(-?\d+)\s+minutes?\s+ago\s+or\s+less\b", "lte"),
        # Numeric thresholds may include a currency unit before "or more/less".
        (r"\b(-?\d+)\s*(?:(?:taka|takas|tk|bdt)\s+)?or\s+more\b", "gte"),
        (r"\b(-?\d+)\s*(?:(?:taka|takas|tk|bdt)\s+)?or\s+less\b", "lte"),
    ]

    for pattern, operator in comparisons:
        match = re.search(pattern, lower)

        if match:
            return {
                "fact": fact,
                "op": operator,
                "value": int(match.group(1))
            }

    inequality = re.search(
        r"\b(?:is|was)\s+(?:not equal to|something other than)\s+(.+)",
        suffix,
        re.IGNORECASE
    )

    if inequality:
        return {
            "fact": fact,
            "op": "neq",
            "value": parse_scalar(inequality.group(1))
        }

    equality = re.search(
        r"\b(?:is|was|equals|equal to)\s+(.+)",
        suffix,
        re.IGNORECASE
    )

    if equality:
        return {
            "fact": fact,
            "op": "eq",
            "value": parse_scalar(equality.group(1))
        }

    raise RuleCompilationError(
        f"Cannot parse comparison for {fact}: {suffix}"
    )


# ---------------- INDIVIDUAL CONDITIONS ----------------

def compile_leaf(text):
    text = text.strip(" ,.;:")

    # New payee
    if (
        re.search(r"\btransfer\b", text, re.I)
        and re.search(r"\bpayee\b", text, re.I)
        and re.search(r"\bnever paid before\b", text, re.I)
    ):
        return {
            "fact": "counterparty.is_new",
            "op": "eq",
            "value": True
        }

    # Confirmed fraudulent payee
    if re.search(
        r"\bpayee\b.*\bconfirmed\b.*\bfraudster\b",
        text,
        re.I
    ):
        return {
            "fact": "counterparty.confirmed_fraud",
            "op": "eq",
            "value": True
        }

    # SIM swap time
    sim_match = re.search(
        r"(?:customer's|their)\s+(?:latest\s+)?SIM"
        r"(?:\s+card)?(?:\s+swap|\s+was\s+swapped)?",
        text,
        re.I
    )

    if sim_match:
        return parse_comparison(
            "f.mins_since_sim_swap",
            text[sim_match.end():]
        )

    # Failed login count
    failed_match = re.search(
        r"(?:the\s+)?customer\s+has\s+failed\s+to\s+log\s+in\s+"
        r"(?:(?:at\s+least)\s+)?(\d+)"
        r"(?:\s+or\s+more)?\s+times\s+in\s+the\s+"
        r"(\d+)\s+minutes?\s+before\s+this\s+event",
        text,
        re.I
    )

    if failed_match:
        threshold = int(failed_match.group(1))
        window = int(failed_match.group(2))

        if window not in {20, 30, 45, 60}:
            raise RuleCompilationError(
                f"Unsupported failed-login window: {window}"
            )

        return {
            "fact": f"f.failed_logins_{window}m",
            "op": "gte",
            "value": threshold
        }

    # Outgoing payment count
    outgoing_match = re.search(
        r"(?:the|this)\s+account\s+"
        r"(?:has\s+)?(?:already\s+)?(?:sent|made)\s+"
        r"(?:(?:at\s+least)\s+)?(\d+)"
        r"(?:\s+or\s+more)?\s+"
        r"outgoing\s+payments?\s*"
        r"\([^)]*\)\s+"
        r"in\s+the\s+(\d+)\s+minutes?\s+before\s+this\s+one",
        text,
        re.I
    )

    if outgoing_match:
        threshold = int(outgoing_match.group(1))
        window = int(outgoing_match.group(2))

        if window not in {10, 15, 20, 25, 30}:
            raise RuleCompilationError(
                f"Unsupported outgoing-payment window: {window}"
            )

        return {
            "fact": f"f.out_count_{window}m",
            "op": "gte",
            "value": threshold
        }

    # General keyword matching
    for fact, pattern in FACT_ALIASES:
        match = re.search(pattern, text, re.I)

        if match:
            return parse_comparison(
                fact,
                text[match.end():]
            )

    raise RuleCompilationError(
        f"Unrecognized condition: {text}"
    )


# ---------------- GROUP CONDITIONS ----------------

def compile_condition(text):
    text = text.strip(" ,.;:")

    # Remove spoken list connectors at the beginning.
    text = re.sub(
        r"^(?:and|or)\s+",
        "",
        text,
        flags=re.I
    ).strip()

    if re.search(r"one of an empty list of values", text, re.I):
        return {"any": []}

    if re.search(r"all of an empty list of conditions", text, re.I):
        return {"all": []}

    text = re.sub(
        r"^(?:three\s+things\s+come\s+together|"
        r"three\s+conditions\s+come\s+together|"
        r"all\s+of\s+these|any\s+one\s+of\s+these)\s*:\s*",
        "",
        text,
        flags=re.I
    ).strip()

    # NOT
    not_match = re.match(
        r"^(?:it\s+is\s+not\s+the\s+case\s+that|"
        r"it\s+is\s+not\s+true\s+that)\s+",
        text,
        re.I
    )

    if not_match:
        return {
            "not": compile_condition(text[not_match.end():])
        }

    # Remove descriptive phrase before an OR group.
    text = re.sub(
        r"^on\s+top\s+of\s+both\s+of\s+those\s+",
        "",
        text,
        flags=re.I
    ).strip()

    # EITHER / OR
    if re.match(r"^either\b", text, re.I):
        left, right = split_either_group(text)

        return {
            "any": [
                compile_condition(left),
                compile_condition(right)
            ]
        }

    text = re.sub(r"^both\s+", "", text, flags=re.I).strip()

    # Comma-separated spoken list
    parts = split_top_level(text, ",")

    if len(parts) > 1:
        return {
            "all": [
                compile_condition(part)
                for part in parts
            ]
        }

    # AND
    parts = split_top_level(text, "and")

    if len(parts) > 1:
        return {
            "all": [
                compile_condition(part)
                for part in parts
            ]
        }

    return compile_leaf(text)


# ---------------- SINGLE RULE ----------------

def compile_rule(rule):
    if not rule.get("enabled", False):
        return {
            "id": rule["id"],
            "priority": rule["priority"],
            "enabled": False
        }

    text = normalize_text(rule["text"])

    outcome, stop, decision_position = compile_outcome(text)

    condition_text = extract_condition_text(
        text,
        decision_position
    )

    condition = compile_condition(condition_text)

    return {
        "id": rule["id"],
        "priority": rule["priority"],
        "enabled": True,
        "when": condition,
        "then": outcome,
        "stop": stop
    }


# ---------------- COMPLETE RULESET ----------------

def compile_ruleset(ruleset):
    if not isinstance(ruleset, dict):
        raise RuleCompilationError("Invalid ruleset.")

    try:
        compiled = [
            compile_rule(rule)
            for rule in ruleset["rules"]
        ]

        compiled.sort(
            key=lambda item: (
                item["priority"],
                item["id"]
            )
        )

        return {
            "version": ruleset["version"],
            "default": ruleset["default"],
            "rules": compiled
        }

    except RuleCompilationError:
        raise

    except Exception as error:
        raise RuleCompilationError(
            f"Rule compilation failed: {error}"
        ) from error
