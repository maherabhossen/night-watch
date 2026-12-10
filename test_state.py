
from state import create_session


def make_event(session_id, account_id, balance):

    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",

        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,

            "accounts": [
                {
                    "account_id": account_id,
                    "customer_id": "C-" + session_id,
                    "balance": balance
                }
            ],

            "rules": {
                "version": "TEST-R1",
                "default": {
                    "decision": "APPROVE",
                    "reason": "NONE"
                },
                "rules": []
            }
        }
    }


# Create two independent sessions
night_a = create_session(
    make_event("S-TEST-A", "A-101", 80000)
)

night_b = create_session(
    make_event("S-TEST-B", "A-202", 25000)
)


# Check initial balances
assert night_a.accounts["A-101"].balance == 80000
assert night_b.accounts["A-202"].balance == 25000


# Change the first session's balance
night_a.accounts["A-101"].balance -= 10000


# The second session must remain unaffected
assert night_a.accounts["A-101"].balance == 70000
assert night_b.accounts["A-202"].balance == 25000

print("All session isolation tests passed!")
