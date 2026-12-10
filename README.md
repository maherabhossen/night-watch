# Night Watch — Banking Fraud Detection API

**BYTE CITY | AI Hackathon — RUET CSE Fest 2K27**  
**Mission 01 · Night Watch**

Night Watch is a FastAPI-based banking fraud decision service. It receives simulated banking events, restores their correct sequence, maintains each simulated night's account state, evaluates a live ruleset written in natural English, applies the banking ledger rules, and returns a decision synchronously over HTTP.

> **Project type:** Backend API service. There is no frontend homepage. The root path `/` is not an application page; use `/health`, `/decide`, or `/docs` instead.  
> **Use:** Educational hackathon simulation using synthetic data only. This project is not intended for real banking or production financial decisions.

---

## Contents

- [Live deployment](#live-deployment)
- [What the service does](#what-the-service-does)
- [Architecture](#architecture)
- [API contract](#api-contract)
- [Event types](#event-types)
- [Event ordering and idempotency](#event-ordering-and-idempotency)
- [Rule engine](#rule-engine)
- [Banking ledger](#banking-ledger)
- [Project structure](#project-structure)
- [Run locally](#run-locally)
- [Test the project](#test-the-project)
- [Deploy on Render](#deploy-on-render)
- [Known implementation and hosting limitations](#known-implementation-and-hosting-limitations)

---

## Live deployment

| Item | Value |
|---|---|
| Public API base URL | https://night-watch-api-y4fe.onrender.com |
| Health endpoint | https://night-watch-api-y4fe.onrender.com/health |
| Interactive API documentation | https://night-watch-api-y4fe.onrender.com/docs |
| OpenAPI schema | https://night-watch-api-y4fe.onrender.com/openapi.json |
| Main decision endpoint | `POST https://night-watch-api-y4fe.onrender.com/decide` |
| Hosting provider | Render |
| Application framework | FastAPI |
| ASGI server | Uvicorn |

The root URL does not provide a website because the project is an API-only service.

---

## What the service does

Each `session_id` represents one independent simulated banking night. The service keeps the state of that night, including accounts, balances, processed events, holds, frozen accounts, analyst verdicts, confirmed fraudulent payees, and event history.

For every accepted event, Night Watch:

1. Validates the JSON payload and its event-specific fields.
2. Identifies the correct session.
3. places the event in its sequence position, buffering out-of-order events when necessary.
4. Replays the original response for an identical duplicate, or rejects a changed payload using a conflict response.
5. Updates the session history and builds the facts needed by the active ruleset.
6. Compiles and evaluates the live natural-language rules where the event requires a money decision.
7. Applies the banking rules for credits, debits, holds, freezes, and analyst verdicts.
8. Returns the corresponding JSON response directly to the caller.

Different sessions are isolated from one another. Events from one simulated night must not change another night's balances, history, or rules.

## Architecture

```text
HTTP request
    |
    v
FastAPI endpoint (main.py)
    |
    +--> JSON parsing and request validation (validation.py)
    |
    +--> Session lookup / creation (state.py)
    |
    +--> Sequence ordering, buffering and duplicate handling (ordering.py)
    |
    +--> Event and ledger processing (ledger.py)
              |
              +--> Natural-language rule compiler (rules.py)
              |
              +--> Rule evaluator (engine.py)
              |
              +--> History and feature calculation (facts.py)
              |
              +--> Rule/fact integration (rule_pipeline.py)
    |
    v
JSON response
```

### Main processing layers

- **API layer:** exposes the health and decision endpoints and converts malformed requests or processing errors into JSON HTTP responses.
- **Validation layer:** checks the event envelope, event type, field types, and session/account references before processing.
- **Session layer:** keeps separate state for every simulated night.
- **Ordering layer:** serializes each night's events by `seq`, handles duplicates, and releases buffered events when missing sequence numbers arrive.
- **Rule layer:** translates the risk desk's English rules into a structured representation and evaluates them against event facts.
- **Ledger layer:** applies the final decision to balances, holds, freezes, and internal transfers.

---

## API contract

The grader-facing interface consists of two endpoints.

### `GET /health`

Returns HTTP `200` when the service is responding.

**Response**

```json
{
  "status": "ok"
}
```

### `POST /decide`

Receives one banking event as a JSON object and returns one JSON decision or an error response. All event types use this endpoint; the `type` field identifies the event.

**Common event envelope**

```json
{
  "session_id": "S-014",
  "seq": 1,
  "type": "SESSION_START",
  "ts": "2026-12-10T22:30:00+06:00",
  "received_at": "2026-12-10T22:30:00+06:00"
}
```

The event-specific data is added to this envelope. For example, `SESSION_START` includes `config`, a `RULES_UPDATE` includes `rules`, and a `TRANSFER` includes customer, account, amount, rail, and counterparty information.

**Timestamp convention:** timestamps use ISO 8601 with the Bangladesh offset (`+06:00`). `ts` represents when the event happened. `received_at` represents when the bank's server received it and can be delayed by network delivery.

### `SESSION_START` configuration

The first event of a night has `seq: 1` and `type: "SESSION_START"`. Its `config` contains:

- `night_start` and `night_end`
- `hold_capacity_per_hour`
- `gap_timeout_ms`
- `accounts`: opening account records containing `account_id`, `customer_id`, and `balance`
- `rules`: the initial ruleset

**Illustrative ruleset shape**

```json
{
  "version": "R-1",
  "default": {
    "decision": "APPROVE",
    "reason": "NONE"
  },
  "rules": [
    {
      "id": "R-ATO-02",
      "priority": 10,
      "enabled": true,
      "text": "If the transaction matches the risk conditions, decline it as an account takeover and freeze the account."
    }
  ]
}
```

The text shown above is illustrative. Rule wording must follow the official Night Watch Rule Language conventions and keyword table.

### Successful response shape

A response may contain the following fields, depending on the event and processing path:

```json
{
  "decision": "HOLD",
  "reason_codes": [
    "ACCOUNT_TAKEOVER"
  ],
  "matched_rules": [
    "R-ATO-03"
  ],
  "actions": [],
  "balance_after": 65000,
  "facts": {
    "counterparty.is_new": true,
    "f.out_count_10m": 0
  },
  "explanation": "Human-readable explanation of the decision."
}
```

This is an illustrative money-out response. The exact decision, reason codes, matched rules, facts, balance, and explanation depend on the event and active ruleset.

Response fields:

| Field | Meaning |
|---|---|
| `decision` | `APPROVE`, `HOLD`, `DECLINE`, or `ACK`, as appropriate for the event |
| `reason_codes` | Ordered rule reason codes or a system reason code |
| `matched_rules` | Rule IDs in evaluation order |
| `actions` | Actions such as a `FREEZE` action; otherwise an empty array |
| `balance_after` | Available balance after a money event |
| `facts` | Values of the built-in facts and features read by enabled rules |
| `explanation` | Human-readable explanation for money-event decisions |

Non-money events normally return:

```json
{
  "decision": "ACK",
  "reason_codes": ["NONE"],
  "matched_rules": [],
  "actions": []
}
```

### Error responses

Errors are JSON objects with an `error` code. Important examples:

| HTTP status | Error | Meaning |
|---|---|---|
| `400` | `MALFORMED_JSON` | Request body is not valid JSON |
| `409` | `PAYLOAD_MISMATCH` | A sequence number was already received with a different payload |
| `409` | `STALE_SEQ` | Event arrived for a sequence slot that has already been skipped |
| `422` | `COMPILATION_FAILED` | A ruleset could not be compiled during `SESSION_START` or `RULES_UPDATE` |

Other validation errors use the error codes returned by the validation layer.

---

## Event types

The service handles the event types used by the Night Watch contract:

| Event type | Purpose |
|---|---|
| `SESSION_START` | Creates a new simulated night, opening accounts, configuration, and initial ruleset |
| `SESSION_END` | Ends the simulated night |
| `RULES_UPDATE` | Replaces the active ruleset with a new complete ruleset |
| `LOGIN` | Records a customer login attempt |
| `SIM_SWAP` | Records a SIM change |
| `DEVICE_CHANGE` | Records a device change |
| `PASSWORD_RESET` | Records a password reset |
| `BENEFICIARY_ADD` | Records a newly added beneficiary |
| `TRANSFER` | Records a transfer, including external or internal rails |
| `MFS_CASHOUT` | Records a mobile financial service cash-out |
| `CARD_TXN` | Records a card transaction |
| `BILL_PAY` | Records a bill payment |
| `SALARY_CREDIT` | Credits incoming salary funds |
| `REMITTANCE_IN` | Credits incoming remittance funds |
| `ANALYST_VERDICT` | Applies an analyst's `FRAUD` or `LEGIT` verdict to an earlier event |

The required fields for each event type are checked by the request-validation layer. The official Night 0 fixture provides complete sample deliveries.

---

## Event ordering and idempotency

Events within a night have sequence numbers `1 ... N`. `SESSION_START` is sequence 1. Events can arrive out of order, more than once, or after a missing sequence slot has timed out.

The ordering layer implements these behaviors:

- **In-order event:** processed when its sequence number is the next expected number.
- **Out-of-order event:** buffered until preceding sequence numbers arrive.
- **Gap timeout:** after the session's configured `gap_timeout_ms`, a missing sequence slot is skipped and the next buffered event can be processed.
- **Late event for a skipped slot:** rejected with `409 STALE_SEQ`.
- **Identical duplicate:** returns the exact response stored for the original event; it does not repeat the financial effect.
- **Changed duplicate:** returns `409 PAYLOAD_MISMATCH`.
- **Concurrent requests:** synchronization is applied per session so one night's sequence and ledger state are protected while other sessions remain independent.

The ordering wait runs in a worker thread so a request waiting for a missing sequence does not block FastAPI's asynchronous event loop.

---

## Rule engine

The risk desk supplies rules in natural English. A ruleset has a version, a default decision, and a list of rules. Each rule includes an ID, priority, enabled flag, and English text.

### Compilation and evaluation

1. The rule compiler parses the natural-language rule text into structured conditions and outcomes.
2. The fact builder determines which facts and historical features are required by enabled rules.
3. The fact builder calculates those values from the current event and earlier events in the same session.
4. The evaluator applies the compiled conditions and produces a normalized decision.
5. The ledger applies hold-capacity and freeze consequences before changing the account balance.

### Rule ordering

- Lower numeric priority is evaluated first.
- Rules with the same priority are ordered by rule ID in ascending code-point order.
- Disabled rules are skipped.
- Rules can combine conditions using `all`, `any`, and `not`.
- The compiled evaluator supports the contract's comparison and membership operators, including `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `contains_any`, and `is_missing`.
- Stop behavior is applied when a matching rule specifies that no further rules should be checked.

The rule compiler and fact builder follow the companion Night Watch Rule Language specification. The keyword table in that specification defines which event fields, built-in facts, and historical features can be referenced.

### Facts and history

Facts are built using the current event, the session's earlier event history, the available account balance immediately before the event, and confirmed-fraud payees learned from analyst verdicts.

Examples include:

- `account.balance`
- `txn.hour`
- `txn.geo_is_home`
- `txn.amount_pct_of_monthly_avg`
- `counterparty.is_new`
- `counterparty.confirmed_fraud`
- Historical feature families such as `f.out_count_{N}m`

Only facts required by enabled rules are included in the response's `facts` object. Missing values are represented according to the rule-language contract.

### Ruleset updates and compilation failures

`RULES_UPDATE` replaces the complete active ruleset for subsequent events. A new ruleset is compiled before it becomes active.

If compilation fails:

- the API returns `422` with `COMPILATION_FAILED`;
- the previous valid ruleset remains active;
- the failed event still consumes its sequence number and its response is stored for duplicate replay.

A failed initial ruleset compilation at `SESSION_START` is also reported as `COMPILATION_FAILED`.

---

## Banking ledger

The ledger applies the decision pipeline to every valid, new money event.

### Money coming in

`SALARY_CREDIT` and `REMITTANCE_IN` are incoming money events. They are credited immediately and return `APPROVE` with reason `NONE`. Incoming money is credited even if the account is frozen.

### Money going out

For a money-out event, the pipeline is:

1. **Frozen account:** decline with `ACCOUNT_FROZEN`.
2. **Insufficient funds:** decline with `INSUFFICIENT_FUNDS` when available balance is lower than the requested amount.
3. **Rule engine:** evaluate the active compiled ruleset.
4. **Hold capacity:** if the decision is `HOLD` but the hourly analyst capacity has already been used, convert it to `APPROVE` with `HOLD_CAPACITY_EXCEEDED`.
5. **Freeze action:** if the final decision is `DECLINE` and a matched rule requested a freeze, freeze the account and return a `FREEZE` action.
6. **Apply and record:** debit approved transactions, reserve held transactions, leave declined transactions unchanged, set `balance_after`, and store the response.

Only final `HOLD` decisions consume the hourly capacity. Capacity is tracked by the hour of the event in Bangladesh time.

### Holds and analyst verdicts

- `HOLD` reserves the transaction amount immediately, reducing the sender's available balance.
- A `FRAUD` verdict on an open hold releases the reserved amount back to the sender.
- A `LEGIT` verdict captures the reserved amount.
- For an `INTERNAL` transfer, the recipient account is credited when the transfer is approved or when an open hold is later resolved as `LEGIT`.
- A `FRAUD` verdict on a transfer marks its counterparty as a confirmed fraud payee, including when the original transfer was not held.
- Repeated verdicts do not apply the financial effect more than once.

### Account freezes

A freeze lasts for the rest of that simulated night. Later money-out events from the frozen account are declined. Incoming credits are not blocked by a freeze.

---

## Project structure

The primary application modules are:

| File | Responsibility |
|---|---|
| `main.py` | FastAPI app, `/health`, `/decide`, JSON parsing, request-to-response handling |
| `validation.py` | Event-envelope and event-specific request validation |
| `state.py` | Session data structures, account state, and shared in-process session registry |
| `ordering.py` | Sequence buffering, gap timeout, duplicate replay, stale-sequence and payload-mismatch handling |
| `ledger.py` | Event dispatch, money pipeline, balances, holds, freezes, verdicts, and ledger history |
| `rules.py` | Natural-language ruleset compiler |
| `engine.py` | Structured condition evaluation, rule priority, matching, and stop behavior |
| `facts.py` | Built-in facts, historical feature calculation, and required-fact collection |
| `rule_pipeline.py` | Connects rule compilation, fact construction, and rule evaluation |

Test and fixture files used during development include:

| File | Purpose |
|---|---|
| `Night_Watch_Night_0.json` | Official practice-night event deliveries and expected responses |
| `test_validation.py` | Request validation checks |
| `test_engine.py` | Rule evaluator checks |
| `test_facts.py` | Built-in facts and historical feature checks |
| `test_rule_pipeline.py` | Rule compilation, facts, and evaluation integration |
| `test_ledger_integration.py` | Ledger, balances, holds, freezes, verdicts, and ruleset update integration |
| `test_ordering.py` | Out-of-order delivery, duplicate, gap timeout, and session isolation checks |
| `test_api_e2e.py` | Full FastAPI integration against the official Night 0 fixture |
| `test_concurrency.py` | Concurrent requests and session isolation stress test |
| `test_live_api.py` | HTTPS smoke and Night 0 fixture test against the deployed Render API |

Keep the official fixture in the same directory as tests that read it.

---

## Run locally

### Requirements

- Python 3
- `pip`
- The dependencies listed in `requirements.txt`

### Windows PowerShell

From the repository root:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Some test scripts use `httpx`. If it is not already included in the project's dependencies, install it for local testing:

```powershell
pip install httpx
```

### Start the API

```powershell
uvicorn main:app --reload
```

The local API will be available at:

- `http://127.0.0.1:8000/health`
- `http://127.0.0.1:8000/docs`
- `http://127.0.0.1:8000/decide`

### Quick health check

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

Expected response:

```text
status
------
ok
```

### Send an event

Use the interactive documentation at `http://127.0.0.1:8000/docs` to send a `POST /decide` request. The request must contain a valid event envelope and all fields required for the selected event type.

For a full sequence of realistic event examples, use `Night_Watch_Night_0.json`.

---

## Test the project

Run the available test scripts from the repository root. For example:

```powershell
python -u .\test_engine.py
python -u .\test_facts.py
python -u .\test_rule_pipeline.py
python -u .\test_ledger_integration.py
python -u .\test_ordering.py
python -u .\test_api_e2e.py
python -u .\test_concurrency.py
```

Run `test_validation.py` as well when it is present in the repository.

The end-to-end test requires `Night_Watch_Night_0.json` beside the test script and the project's real `validation.py`.

### Live HTTPS test

With the service deployed, `test_live_api.py` sends the official Night 0 fixture to the public Render URL. It checks health, malformed JSON handling, fixture responses, out-of-order delivery, duplicate replay, and changed-duplicate errors.

```powershell
python -u .\test_live_api.py
```

The live test creates a fresh session ID so it does not reuse a previous run's session.

### Verification completed

During development, the staged validation, rule engine, facts, rule pipeline, ledger integration, ordering, end-to-end, and concurrency test suites were reported passing. The live HTTPS test against the Render deployment also completed with all test cases passing.

The Night 0 end-to-end scenario checks the expected sequence handling and the final available balance of `65,000` Taka after its held transfer event.

---

## Deploy on Render

The service is deployed as a Render **Web Service** connected to the GitHub repository.

| Render setting | Value |
|---|---|
| Runtime | Python 3 |
| Build command | `pip install -r requirements.txt` |
| Start command | `uvicorn main:app --host 0.0.0.0 --port $PORT` |
| Health check path | `/health` |

Render's FastAPI deployment guide uses the same Uvicorn host and port pattern:  
https://render.com/docs/deploy-fastapi

### Render Free-plan note

The current public instance uses Render's Free compute plan. Render documents that Free web services spin down after 15 minutes without inbound traffic and can take about a minute to wake up. This cold start can exceed an API request timeout such as the hackathon's 8-second `/decide` limit. Render may also restart Free services, and their local filesystem is ephemeral.

For evaluation that requires consistently fast responses and uninterrupted availability, use a hosting plan that does not spin down and verify the service remains available for the full evaluation period.

Reference: https://render.com/docs/free

---

## Known implementation and hosting limitations

1. **In-memory session state:** session data is held in the Python process, not in a persistent database. A process restart or redeploy clears active sessions and their in-memory event history.
2. **Single-process assumption:** because sessions are held in process memory, this deployment should run as one application process and one service instance. Multiple independent workers or instances would not automatically share the same session state.
3. **Render Free cold starts:** the free web service can sleep after inactivity and take about a minute to wake up. This can conflict with strict per-request time limits.
4. **No frontend:** the application is an API backend. Use `/docs` for interactive API exploration.
5. **Synthetic data only:** all banking entities and events are part of a fictional simulation.

---

## Mission summary

Night Watch brings together event validation, per-night state management, sequence ordering, idempotent request handling, natural-language rule compilation, history-based feature calculation, deterministic rule evaluation, and banking ledger consequences in one synchronous HTTPS API.

**Live API:** https://night-watch-api-y4fe.onrender.com  
**Interactive docs:** https://night-watch-api-y4fe.onrender.com/docs
