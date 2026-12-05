# Interview Preparation Guide

**Event-Sourced Double-Entry Ledger** — Technical Walkthrough & Quiz

---

## Part 1: Codebase Walkthrough (5 min)

### Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           REQUEST FLOW                                       │
└─────────────────────────────────────────────────────────────────────────────┘

POST /transactions
       │
       ▼
┌──────────────────┐
│ transactions.py  │  ← FastAPI route (schema validation)
│ (api/routes)     │
└────────┬─────────┘
         │
         ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    TransactionService.create_transaction()                  │
│  (app/services/transaction.py)                                              │
│                                                                              │
│  1. Validate balanced (debits == credits)          ← Pure function          │
│  2. Validate no duplicate accounts                  ← Pure function          │
│  3. Validate all accounts exist                     ← DB lookup             │
│  4. Validate overdraft (per account type)           ← Pure function + DB    │
│  5. Create LedgerEvent rows (debit + credit)        ← ORM insert            │
│  6. flush() — validates FKs, assigns IDs            ← No commit yet!        │
│  7. Return transaction_id                           ← Caller commits        │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Key Files

| File | Purpose |
|------|---------|
| `app/models/event.py` | SQLAlchemy models: `Account`, `LedgerEvent`, `AccountType`, `EventType`, `GUID` TypeDecorator |
| `app/services/validation.py` | Pure validation functions (no DB) |
| `app/services/transaction.py` | `TransactionService`, `get_balance()`, `get_audit_trail()` |
| `app/api/transactions.py` | FastAPI routes: POST/GET transactions, GET balance/audit, POST accounts |
| `app/db/session.py` | Lazy engine, test override via `set_test_engine()` |
| `app/main.py` | FastAPI app, startup creates tables |
| `alembic/versions/001_initial.py` | Initial migration |

---

## Part 2: How a Fund Transfer Works (3 min)

### Scenario: Transfer $100 from Cash (Asset) → Revenue

**Accounts:**
- Cash (ASSET, normal debit balance)
- Revenue (REVENUE, normal credit balance)

**Request:**
```json
POST /transactions
{
  "description": "Sale",
  "debits": [{"account_id": "cash-uuid", "amount": "100.00"}],
  "credits": [{"account_id": "revenue-uuid", "amount": "100.00"}]
}
```

**Step-by-step:**

1. **Route receives request** → Pydantic validates schema
2. **TransactionService.create_transaction()** called
3. **Validation (pure functions):**
   - `validate_balanced([100], [100])` ✓
   - `validate_no_duplicate_accounts()` ✓
   - `validate_all_accounts_exist()` — DB lookup ✓
   - `validate_overdraft()` — Cash is ASSET (debit-normal), we're crediting it → would decrease balance. Current balance = 0. **Would this fail?** YES if we tried to credit more than balance. Here we're debiting cash (increasing), so overdraft check passes.
4. **Create events:**
   ```python
   LedgerEvent(account_id=cash, transaction_id=txn_id, 
               event_type=DEBIT, amount=100.00)
   LedgerEvent(account_id=revenue, transaction_id=txn_id,
               event_type=CREDIT, amount=100.00)
   ```
5. **db.flush()** — validates foreign keys, assigns UUIDs
6. **Return transaction_id** — caller (FastAPI) commits via dependency

**Result in DB:**
```
ledger_events:
| id        | account_id   | transaction_id | event_type | amount  | created_at          |
|-----------|--------------|----------------|------------|---------|---------------------|
| evt-1     | cash-uuid    | txn-uuid       | debit      | 100.00  | 2024-01-15 10:00:00 |
| evt-2     | revenue-uuid | txn-uuid       | credit     | 100.00  | 2024-01-15 10:00:00 |
```

**Balance Calculation (replay):**
- Cash: `SUM(debits) - SUM(credits) = 100 - 0 = 100` (debit-normal → positive = asset owned)
- Revenue: `SUM(credits) - SUM(debits) = 100 - 0 = 100` (credit-normal → positive = revenue earned)

---

## Part 3: 10-Question Quiz

### Q1: Event Sourcing Fundamentals
**Why store LedgerEvents instead of updating an `Account.balance` column?**

<details>
<summary>Answer</summary>

- **Immutable audit trail** — every change is recorded, nothing is lost
- **Point-in-time queries** — filter by `created_at` to get historical balance
- **No lost updates** — events only INSERT, never UPDATE
- **Regulatory compliance** — financial systems require complete history
- **Reproducibility** — balance is derived: `SUM(debits) - SUM(credits)`, always consistent
</details>

---

### Q2: Double-Entry Validation
**Where is "debits == credits" enforced? What happens if it fails?**

<details>
<summary>Answer</summary>

**Enforced in:** `app/services/validation.py` → `validate_balanced()` pure function.

**Called from:** `TransactionService.create_transaction()` before any DB write.

**On failure:** Raises `ValueError("Unbalanced transaction: debits=X != credits=Y")`. Transaction is rejected, no events persisted, DB transaction rolls back.
</details>

---

### Q3: Account Types & Overdraft
**Which account types CAN go negative? Which CANNOT? Why?**

<details>
<summary>Answer</summary>

| Can Go Negative (Credit-Normal) | Cannot Go Negative (Debit-Normal) |
|----------------------------------|-----------------------------------|
| LIABILITY (payables, loans)      | ASSET (cash, receivables)         |
| EQUITY (owner's equity)          | EXPENSE (rent, salaries)          |
| REVENUE (sales)                  |                                   |

**Why:** 
- Debit-normal = represents resources you own. Can't spend more than you have.
- Credit-normal = represents obligations/sources. Negative = normal state (you owe money, or revenue increases equity).
</details>

---

### Q4: Point-in-Time Query
**How does `GET /accounts/{id}/balance?as_of=2024-01-15T10:30:00Z` work?**

<details>
<summary>Answer</summary>

In `get_balance()` (`app/services/transaction.py`):

```python
query = db.query(LedgerEvent).filter(LedgerEvent.account_id == account_id)
if as_of:
    query = query.filter(LedgerEvent.created_at <= as_of)
```

Then aggregates events up to that timestamp. Because events are immutable and timestamped, this gives exact historical balance.

**Key insight:** The `as_of` filter is applied BEFORE aggregation, so only events before that moment count.
</details>

---

### Q5: Audit Trail Running Balance
**How is `running_balance` computed in `/accounts/{id}/audit`?**

<details>
<summary>Answer</summary>

In `get_audit_trail()` (`app/services/transaction.py`):

```python
running = Decimal("0")
for event in events_ordered_by_created_at:
    if event.event_type == EventType.DEBIT:
        running += event.amount   # Debit increases balance for this account
    else:
        running -= event.amount   # Credit decreases balance
    result.append({"running_balance": str(running), ...})
```

**Note:** The meaning of debit/credit depends on account type! This is handled in the service by checking `account.normal_balance_is_debit`. For asset accounts: debit = increase. For liability: debit = decrease.
</details>

---

### Q6: Concurrency & Lost Updates
**Two concurrent transfers try to debit $100 from Cash (balance=$100). What prevents both from succeeding?**

<details>
<summary>Answer</summary>

**In Production (PostgreSQL):** 
- Use `SERIALIZABLE` isolation level (or `REPEATABLE READ` with explicit locking)
- First transaction reads balance=$100, validates, writes events
- Second transaction: if SERIALIZABLE, gets serialization failure and retries; if REPEATABLE READ with `SELECT FOR UPDATE`, waits and sees new balance=$0, then fails overdraft check

**In Tests (SQLite):** 
- SQLite doesn't support true concurrency (database locked)
- Test `test_sequential_transfers_respect_overdraft_protection` runs sequentially to prove validation logic works
- 10 transfers of $100 from $1000 source → exactly 10 succeed, 5 fail with overdraft

**Key point:** The overdraft check in `validate_overdraft()` reads current balance. With proper isolation, concurrent reads see consistent state.
</details>

---

### Q7: GUID TypeDecorator
**Why does `app/models/event.py` have a custom `GUID` type?**

<details>
<summary>Answer</summary>

**Cross-database compatibility:**
- **PostgreSQL:** Native `UUID` type (16 bytes, fast, indexable)
- **SQLite:** No native UUID → uses `String(36)` (TEXT)

**Single model definition works for both.** The `GUID` TypeDecorator:
- `load_dialect_impl()`: Returns `PG_UUID` for PostgreSQL, `String(36)` for SQLite
- `process_bind_param()`: Converts Python `uuid.UUID` → string for SQLite, string for PG
- `process_result_value()`: Converts DB value → Python `uuid.UUID`

**Without this:** Tests would need separate models or PostgreSQL test container.
</details>

---

### Q8: Lazy Engine Loading
**Why does `app/db/session.py` use `get_engine()` and `set_test_engine()` instead of module-level engine?**

<details>
<summary>Answer</summary>

**Problem:** Module-level `engine = create_engine(...)` runs at import time.
- Tests import `app.main` → imports `app.db.session` → creates PostgreSQL engine
- Tests fail if PostgreSQL not running
- Can't override with SQLite for tests

**Solution:** Lazy initialization
```python
_engine = None

def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(settings.database_url)
    return _engine

def set_test_engine(engine):
    global _engine, _SessionLocal
    _engine = engine
    _SessionLocal = sessionmaker(bind=engine)
```

**Flow:**
1. `conftest.py` creates SQLite engine
2. `client` fixture calls `set_test_engine(sqlite_engine)` BEFORE `TestClient(app)`
3. `TestClient(app)` triggers FastAPI startup event
4. Startup calls `get_engine()` → returns test engine
5. Tables created in SQLite
</details>

---

### Q9: Timestamp Precision
**Why use `default=utc_now()` instead of `server_default=func.now()` for `created_at`?**

<details>
<summary>Answer</summary>

**`func.now()` in SQLite has second precision only.**
- Two events in same second → same timestamp
- Point-in-time test `test_point_in_time_query` fails because it can't distinguish event order

**`utc_now()` (Python) has microsecond precision.**
```python
def utc_now() -> datetime:
    return datetime.now(timezone.utc)
```

**Result:** Each event gets unique timestamp, point-in-time queries work correctly in tests.

**Production note:** PostgreSQL `now()` has microsecond precision, so this only matters for SQLite testing parity.
</details>

---

### Q10: Atomic Transaction Rollback
**If validation fails after some events are added to session, what happens?**

<details>
<summary>Answer</summary>

**Nothing is persisted.** Here's why:

```python
def create_transaction(self, txn: TransactionCreate) -> UUID:
    # ... validation (raises ValueError if fails) ...
    
    events = [LedgerEvent(...) for ...]
    self.db.add_all(events)
    self.db.flush()  # Validates FKs, assigns IDs, but NO commit
    return txn_id
```

**Key points:**
- `flush()` sends INSERT to DB but doesn't commit
- If validation raises `ValueError`, exception propagates up
- FastAPI dependency `get_db()` catches exception, calls `db.rollback()`
- All events from this transaction are rolled back
- Caller (route) never commits because exception bubbled up

**Test proof:** `test_atomic_rollback_on_error` — tries transaction with fake account ID, expects rollback, verifies `LedgerEvent` table is empty.
</details>

---

## Part 4: Live Validation Rule Addition (Exercise)

### Task: Add "Maximum Transaction Amount" Rule

**Requirement:** No single transaction entry (debit or credit) can exceed $10,000.

**Files to modify:**
1. `app/services/validation.py` — add pure function
2. `app/services/transaction.py` — call it in `create_transaction`
3. `tests/test_validation.py` — add unit tests

**Step 1: Add validation function**
```python
# In app/services/validation.py
MAX_ENTRY_AMOUNT = Decimal("10000.00")

def validate_max_entry_amount(debits: list[Decimal], credits: list[Decimal]) -> None:
    """Ensure no single entry exceeds maximum."""
    all_amounts = debits + credits
    for amount in all_amounts:
        if amount > MAX_ENTRY_AMOUNT:
            raise ValueError(
                f"Entry amount {amount} exceeds maximum {MAX_ENTRY_AMOUNT}"
            )
```

**Step 2: Call it in TransactionService**
```python
# In app/services/transaction.py, inside create_transaction()
from app.services.validation import validate_max_entry_amount

debit_amounts = [d.amount for d in txn.debits]
credit_amounts = [c.amount for c in txn.credits]

validate_balanced(debit_amounts, credit_amounts)
validate_no_duplicate_accounts(txn.debits, txn.credits)
validate_max_entry_amount(debit_amounts, credit_amounts)  # ← ADD THIS
validate_all_accounts_exist(self.db, account_ids)
validate_overdraft(...)
```

**Step 3: Add tests**
```python
# In tests/test_validation.py
class TestValidateMaxEntryAmount:
    def test_under_limit_passes(self):
        validate_max_entry_amount([Decimal("5000")], [Decimal("5000")])
    
    def test_at_limit_passes(self):
        validate_max_entry_amount([Decimal("10000")], [Decimal("10000")])
    
    def test_over_limit_fails(self):
        with pytest.raises(ValueError, match="exceeds maximum"):
            validate_max_entry_amount([Decimal("10001")], [Decimal("10001")])
```

**Run tests:**
```bash
pytest tests/test_validation.py::TestValidateMaxEntryAmount -v
pytest tests/test_transaction_service.py -k "create" -v
```

---

## Part 5: Key Talking Points for Interview

### "Why Event Sourcing?"
> "Balances are derived, not stored. This gives us a complete immutable audit trail for free, enables point-in-time queries, and eliminates lost-update bugs because events only ever INSERT."

### "How do you handle concurrency?"
> "Validation reads current balance. In production, we use PostgreSQL `SERIALIZABLE` isolation (or `REPEATABLE READ` with `SELECT FOR UPDATE`) so concurrent transfers see a consistent snapshot. The test proves the validation logic itself is correct."

### "Why pure validation functions?"
> "Testable without database (fast), reusable across API/CLI/batch, clear separation of business logic from persistence. Each rule is a single function with clear input/output."

### "How does overdraft work for different account types?"
> "Asset/Expense (debit-normal): can't go negative — you can't spend cash you don't have. Liability/Equity/Revenue (credit-normal): negative is normal — owing money or earning revenue both increase credit balance."

### "What's the GUID TypeDecorator for?"
> "Single model works with both PostgreSQL (native UUID) and SQLite tests (String). No test/production schema drift."

---

## Quick Reference: API Contract

| Endpoint | Method | Request | Response |
|----------|--------|---------|----------|
| `/accounts` | POST | `name`, `account_type` | `{id, name, account_type}` |
| `/transactions` | POST | `description`, `debits[]`, `credits[]` | `{transaction_id}` |
| `/transactions/{id}` | GET | — | Transaction with entries |
| `/accounts/{id}/balance` | GET | `?as_of=` (optional) | `{account_id, balance}` |
| `/accounts/{id}/audit` | GET | — | `{account_name, current_balance, entries[]}` |

---

*Good luck! 🎯*