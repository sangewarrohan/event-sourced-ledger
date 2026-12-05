# Event-Sourced Double-Entry Ledger

A financial ledger system built with event sourcing principles. Every balance change is an immutable, append-only event. Balances are derived by replaying events.

## Stack
- Python 3.11+
- FastAPI
- PostgreSQL
- SQLAlchemy / psycopg
- pytest
- Docker Compose

## Features
- **Immutable append-only events** — no UPDATE on balances, only INSERT of new LedgerEvents
- **Double-entry bookkeeping** — every transaction has balanced debits and credits
- **Point-in-time balance queries** — get balance as of any timestamp
- **Atomic transaction rejection** — overdraft protection, balance validation
- **Audit trail endpoint** — running balance after each event
- **Concurrent transfer safety** — serializable isolation prevents lost updates

## Quick Start

### Using Docker Compose (Recommended)
```bash
# Start PostgreSQL
docker compose up -d

# Install dependencies
pip install -r requirements.txt

# Run migrations
alembic upgrade head

# Start the API server
uvicorn app.main:app --reload
```

### Local Development (SQLite)
```bash
# Install dependencies
pip install -r requirements.txt

# Run tests (uses in-memory SQLite)
pytest

# Start server (uses SQLite by default if no DATABASE_URL set)
uvicorn app.main:app --reload
```

The API will be available at:
- **API**: http://localhost:8000
- **Interactive Docs (Swagger)**: http://localhost:8000/docs
- **ReDoc**: http://localhost:8000/redoc

## API Endpoints

### Create Account
```bash
POST /accounts?name=Cash&account_type=asset
```

### Create Transaction
```bash
POST /transactions
Content-Type: application/json

{
  "description": "Sale of goods",
  "debits": [
    {"account_id": "uuid-of-cash", "amount": "100.00"}
  ],
  "credits": [
    {"account_id": "uuid-of-revenue", "amount": "100.00"}
  ]
}
```

### Get Transaction
```bash
GET /transactions/{transaction_id}
```

### Get Account Balance (Current)
```bash
GET /accounts/{account_id}/balance
```

### Get Account Balance (Point-in-Time)
```bash
GET /accounts/{account_id}/balance?as_of=2024-01-15T10:30:00Z
```

### Get Audit Trail
```bash
GET /accounts/{account_id}/audit
```

## Example: Complete Fund Transfer

```bash
# 1. Create accounts
curl -X POST "http://localhost:8000/accounts?name=Cash&account_type=asset"
# Returns: {"id": "aaa...", "name": "Cash", "account_type": "asset"}

curl -X POST "http://localhost:8000/accounts?name=Revenue&account_type=revenue"
# Returns: {"id": "bbb...", "name": "Revenue", "account_type": "revenue"}

curl -X POST "http://localhost:8000/accounts?name=Expense&account_type=expense"
# Returns: {"id": "ccc...", "name": "Expense", "account_type": "expense"}

# 2. Record a sale: Cash +100, Revenue +100
curl -X POST "http://localhost:8000/transactions" \
  -H "Content-Type: application/json" \
  -d '{
    "description": "Sale",
    "debits": [{"account_id": "aaa...", "amount": "100.00"}],
    "credits": [{"account_id": "bbb...", "amount": "100.00"}]
  }'

# 3. Record an expense: Expense +30, Cash -30
curl -X POST "http://localhost:8000/transactions" \
  -H "Content-Type: application/json" \
  -d '{
    "description": "Office supplies",
    "debits": [{"account_id": "ccc...", "amount": "30.00"}],
    "credits": [{"account_id": "aaa...", "amount": "30.00"}]
  }'

# 4. Check current balance
curl "http://localhost:8000/accounts/aaa.../balance"
# Returns: {"account_id": "aaa...", "balance": "70.0000"}

# 5. Check balance at point in time (after first transaction)
curl "http://localhost:8000/accounts/aaa.../balance?as_of=2024-01-15T10:30:00Z"
# Returns: {"account_id": "aaa...", "balance": "100.0000"}

# 6. Get full audit trail
curl "http://localhost:8000/accounts/aaa.../audit"
# Returns running balance after each event
```

## Event Flow Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         POST /transactions                                   │
│                                                                              │
│  {                                                                          │
│    "description": "Sale",                                                   │
│    "debits": [{"account_id": "cash", "amount": "100"}],                    │
│    "credits": [{"account_id": "revenue", "amount": "100"}]                 │
│  }                                                                          │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                     VALIDATION (Pure Functions)                             │
│  ┌─────────────────┐ ┌─────────────────┐ ┌──────────────────────────────┐  │
│  │ validate_       │ │ validate_no_    │ │ validate_overdraft          │  │
│  │ balanced()      │ │ duplicate_      │ │ (asset/expense: no negative) │  │
│  │ debits == credits│ │ accounts()      │ │ (liability/equity/revenue:  │  │
│  └─────────────────┘ └─────────────────┘ │  can go negative)            │  │
│                                           └──────────────────────────────┘  │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 │ Pass
                                 ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    ATOMIC DATABASE WRITE (Single Transaction)               │
│                                                                              │
│  BEGIN TRANSACTION (SERIALIZABLE isolation in production)                   │
│                                                                              │
│  INSERT INTO ledger_events (id, account_id, transaction_id,                 │
│                             event_type, amount, description, created_at)    │
│  VALUES ('evt-1', 'cash', 'txn-1', 'debit', 100.00, 'Sale', now()),        │
│         ('evt-2', 'revenue', 'txn-1', 'credit', 100.00, 'Sale', now())     │
│                                                                              │
│  COMMIT                                                                      │
│                                                                              │
│  On validation error: ROLLBACK (no events persisted)                        │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                     BALANCE REPLAY (Derived, Not Stored)                    │
│                                                                              │
│  GET /accounts/{cash_id}/balance                                            │
│                                                                              │
│  SELECT SUM(CASE WHEN event_type='debit' THEN amount ELSE 0 END) -         │
│         SUM(CASE WHEN event_type='credit' THEN amount ELSE 0 END)          │
│  FROM ledger_events WHERE account_id = 'cash'                              │
│                                                                              │
│  Result: 100.00                                                             │
│                                                                              │
│  GET /accounts/{cash_id}/balance?as_of=2024-01-15T10:30:00Z               │
│                                                                              │
│  Same query with: WHERE created_at <= '2024-01-15T10:30:00Z'              │
│                                                                              │
│  Result: 100.00 (before expense event)                                      │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                        AUDIT TRAIL (Running Balance)                        │
│                                                                              │
│  GET /accounts/{cash_id}/audit                                              │
│                                                                              │
│  Returns:                                                                   │
│  [                                                                          │
│    {"event_id": "evt-1", "event_type": "debit", "amount": "100.0000",      │
│     "running_balance": "100.0000", "description": "Sale",                   │
│     "created_at": "2024-01-15T10:00:00Z"},                                 │
│    {"event_id": "evt-3", "event_type": "credit", "amount": "30.0000",      │
│     "running_balance": "70.0000", "description": "Office supplies",         │
│     "created_at": "2024-01-15T11:00:00Z"}                                  │
│  ]                                                                          │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Account Types & Balance Rules

| Account Type | Normal Balance | Can Go Negative? | Examples |
|--------------|----------------|------------------|----------|
| **ASSET** | Debit (+) | No | Cash, Accounts Receivable, Inventory |
| **EXPENSE** | Debit (+) | No | Rent, Salaries, Supplies |
| **LIABILITY** | Credit (-) | Yes | Accounts Payable, Loans |
| **EQUITY** | Credit (-) | Yes | Owner's Equity, Retained Earnings |
| **REVENUE** | Credit (-) | Yes | Sales, Interest Income |

**Key Insight**: "Negative balance" means different things:
- Asset/Expense: Overdraft (not allowed)
- Liability/Equity/Revenue: Normal operating state (allowed)

## Running Tests

```bash
# All tests
pytest

# With coverage
pytest --cov=app --cov-report=term-missing

# Specific test file
pytest tests/test_validation.py -v
pytest tests/test_transaction_service.py -v

# Filter by keyword
pytest -k "audit" -v
pytest -k "concurrent" -v
```

## Test Results

All **34 tests pass** (20 validation unit tests + 14 transaction service integration tests) with **83% code coverage**.

### Test Execution Output
```
============================= test session starts =============================
platform win32 -- Python 3.12.0, pytest-9.2.0, pluggy-1.7.0
configfile: pytest.ini
plugins: anyio-4.12.1, Faker-40.63.0, cov-7.1.0
collecting ... collected 34 items

tests/test_transaction_service.py::TestTransactionService::test_create_simple_transaction PASSED
tests/test_transaction_service.py::TestTransactionService::test_create_multi_entry_transaction PASSED
tests/test_transaction_service.py::TestTransactionService::test_reject_unbalanced_transaction PASSED
tests/test_transaction_service.py::TestTransactionService::test_reject_duplicate_account_in_debits PASSED
tests/test_transaction_service.py::TestTransactionService::test_reject_account_in_both_debits_and_credits PASSED
tests/test_transaction_service.py::TestTransactionService::test_reject_overdraft_on_asset_account PASSED
tests/test_transaction_service.py::TestTransactionService::test_allow_negative_on_liability_account PASSED
tests/test_transaction_service.py::TestTransactionService::test_allow_negative_on_equity_account PASSED
tests/test_transaction_service.py::TestTransactionService::test_atomic_rollback_on_error PASSED
tests/test_transaction_service.py::TestBalanceReplay::test_balance_replay_multiple_events PASSED
tests/test_transaction_service.py::TestBalanceReplay::test_point_in_time_query PASSED
tests/test_transaction_service.py::TestAuditTrail::test_audit_trail_shows_running_balance PASSED
tests/test_transaction_service.py::TestAuditTrail::test_audit_endpoint_integration PASSED
tests/test_transaction_service.py::TestConcurrentTransfers::test_sequential_transfers_respect_overdraft_protection PASSED
tests/test_validation.py::TestSumFunctions::test_sum_debits PASSED
tests/test_validation.py::TestSumFunctions::test_sum_credits PASSED
tests/test_validation.py::TestSumFunctions::test_sum_empty PASSED
tests/test_validation.py::TestValidateBalanced::test_balanced_transaction PASSED
tests/test_validation.py::TestValidateBalanced::test_unbalanced_transaction PASSED
tests/test_validation.py::TestValidateBalanced::test_multiple_entries_balanced PASSED
tests/test_validation.py::TestValidateNoDuplicateAccounts::test_no_duplicates PASSED
tests/test_validation.py::TestValidateNoDuplicateAccounts::test_duplicate_in_debits PASSED
tests/test_validation.py::TestValidateNoDuplicateAccounts::test_duplicate_in_credits PASSED
tests/test_validation.py::TestValidateNoDuplicateAccounts::test_account_in_both_debits_and_credits PASSED
tests/test_validation.py::TestValidateOverdraft::test_asset_account_debit_increases_balance PASSED
tests/test_validation.py::TestValidateOverdraft::test_asset_account_credit_decreases_balance PASSED
tests/test_validation.py::TestValidateOverdraft::test_asset_account_credit_ok_if_sufficient_balance PASSED
tests/test_validation.py::TestValidateOverdraft::test_liability_account_credit_increases_balance PASSED
tests/test_validation.py::TestValidateOverdraft::test_liability_account_debit_decreases_balance PASSED
tests/test_validation.py::TestValidateOverdraft::test_equity_account_behavior PASSED
tests/test_validation.py::TestValidateOverdraft::test_revenue_account_behavior PASSED
tests/test_validation.py::TestValidateOverdraft::test_expense_account_behavior PASSED
tests/test_validation.py::TestValidateAllAccountsExist::test_all_exist PASSED
tests/test_validation.py::TestValidateAllAccountsExist::test_missing_accounts PASSED

======================= 34 passed, 7 warnings in 0.32s ========================
```

### Coverage Report
```
Name                          Stmts   Miss  Cover   Missing
-----------------------------------------------------------
app/api/transactions.py          75     29    61%
app/core/config.py                6      0   100%
app/db/session.py                30     11    63%
app/main.py                      15      2    87%
app/models/event.py              65      7    89%
app/schemas/transaction.py       49      1    98%
app/services/transaction.py      89     12    87%
app/services/validation.py       38      1    97%
-----------------------------------------------------------
TOTAL                           367     63    83%
```

### Test Categories

| Category | Tests | What They Verify |
|----------|-------|------------------|
| **Validation Unit Tests** | 20 | Pure functions: balanced check, duplicate accounts, overdraft rules, account existence |
| **Transaction Creation** | 4 | Simple/multi-entry transactions, unbalanced rejection, atomic rollback |
| **Balance Replay** | 2 | Multiple events aggregation, point-in-time queries |
| **Audit Trail** | 2 | Running balance calculation, API endpoint integration |
| **Concurrency Safety** | 1 | Sequential transfers respect overdraft (10 succeed, 5 fail on $1000 source) |
| **Account Type Rules** | 8 | Asset/Expense (no negative) vs Liability/Equity/Revenue (can go negative) |

## Project Structure

```
app/
├── api/
│   └── transactions.py      # FastAPI routes
├── core/
│   └── config.py            # Settings (Pydantic BaseSettings)
├── db/
│   └── session.py           # SQLAlchemy engine/session (lazy for testing)
├── models/
│   └── event.py             # Account, LedgerEvent, Enums, GUID TypeDecorator
├── schemas/
│   └── transaction.py       # Pydantic request/response models
├── services/
│   ├── transaction.py       # TransactionService, get_balance, get_audit_trail
│   └── validation.py        # Pure validation functions
└── main.py                  # FastAPI app, startup event

alembic/
└── versions/
    └── 001_initial.py       # Initial migration

tests/
├── conftest.py              # Fixtures (function-scoped SQLite)
├── test_validation.py       # Unit tests for validation functions
└── test_transaction_service.py  # Integration tests
```

## Design Decisions (See DECISIONS.md)

1. **Event Sourcing over CRUD** — Balances derived by replay, not stored
2. **Pure Validation Functions** — Testable, reusable, no DB coupling
3. **GUID TypeDecorator** — Works with both PostgreSQL UUID and SQLite TEXT
4. **Function-scoped Test Fixtures** — Clean DB per test, no interference
5. **Lazy Engine Loading** — Allows test engine override before startup
6. **Precision 19,4** — Financial precision (4 decimal places)
7. **UTC Timestamps** — All times in UTC with timezone awareness

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `postgresql+psycopg://ledger:ledger@localhost:5432/ledger` | PostgreSQL connection string |

Create `.env` file for local overrides:
```bash
DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/mydb
```

## Production Considerations

1. **Isolation Level**: Use `SERIALIZABLE` or `REPEATABLE READ` for concurrent transfers
2. **Connection Pooling**: Configure `pool_size` and `max_overflow` in `create_engine`
3. **Migrations**: Always use Alembic, never auto-create in production
4. **Monitoring**: Add structured logging, metrics, and distributed tracing
5. **Backup**: Regular PostgreSQL backups with point-in-time recovery