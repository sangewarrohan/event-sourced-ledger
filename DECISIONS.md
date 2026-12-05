# Design Decisions

This document records the key architectural and implementation decisions made during the development of the Event-Sourced Double-Entry Ledger.

---

## 1. Event Sourcing over Traditional CRUD

**Decision**: Use event sourcing — store every balance change as an immutable `LedgerEvent` rather than updating account balances in place.

**Why**:
- Complete audit trail by default (no separate audit table needed)
- Point-in-time queries are natural (filter events by `created_at`)
- Regulatory compliance — financial systems require immutable history
- Balance calculation is deterministic: `SUM(debits) - SUM(credits)` per account
- No "lost update" problems — events only ever INSERT

**Trade-offs**:
- Balance queries require aggregation (mitigated by indexes on `account_id, created_at`)
- More storage (one row per event vs. one row per account)
- Slightly more complex queries

---

## 2. Double-Entry Enforcement at Application Layer

**Decision**: Validate `debits == credits` in the application layer (pure function `validate_balanced()`), not via database constraint.

**Why**:
- Transaction involves multiple rows (one per entry)
- Database check constraints can't span multiple rows
- Pure function is unit-testable without database
- Clear error messages with exact mismatch amounts

**Implementation**:
```python
def validate_balanced(debits: list[Decimal], credits: list[Decimal]) -> None:
    if sum(debits) != sum(credits):
        raise ValueError(f"Unbalanced: debits={sum(debits)} != credits={sum(credits)}")
```

---

## 3. Overdraft Protection by Account Type

**Decision**: Allow negative balances only for credit-normal accounts (LIABILITY, EQUITY, REVENUE). Block overdrafts on debit-normal accounts (ASSET, EXPENSE).

**Why**:
- Matches accounting principles
- Asset/Expense accounts represent real resources — can't spend what you don't have
- Liability/Equity/Revenue represent obligations/sources — negative is normal

**Implementation**: `Account.allows_negative_balance` property checked in `validate_overdraft()`.

---

## 4. GUID TypeDecorator for Cross-Database UUIDs

**Decision**: Custom SQLAlchemy `GUID` type that uses PostgreSQL `UUID` in production and `String(36)` in SQLite tests.

**Why**:
- PostgreSQL native UUID is efficient (16 bytes, indexable)
- SQLite doesn't have native UUID type
- Single model definition works for both
- No test/production schema drift

**Implementation**:
```python
class GUID(types.TypeDecorator):
    impl = String(36)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PG_UUID(as_uuid=True))
        return dialect.type_descriptor(String(36))
```

---

## 5. Pure Validation Functions (No DB Coupling)

**Decision**: All validation logic in `app/services/validation.py` as pure functions taking data structures, not ORM objects.

**Why**:
- Unit testable without database (fast tests)
- Reusable across CLI, API, batch jobs
- Separation of concerns — validation is business logic, not persistence
- Easy to add new rules without touching transaction code

**Functions**:
- `sum_debits()`, `sum_credits()`
- `validate_balanced()`
- `validate_no_duplicate_accounts()`
- `validate_overdraft()`
- `validate_all_accounts_exist()`

---

## 6. Function-Scoped Test Fixtures

**Decision**: Each test function gets a fresh SQLite in-memory database via `scope="function"` fixtures.

**Why**:
- Complete isolation — no test pollution
- Parallel test execution safe
- No manual cleanup needed
- SQLite `:memory:` is fast enough for unit/integration tests

**Trade-off**: Slightly slower than session-scoped, but correctness > speed for financial code.

---

## 7. Lazy Engine Loading with Test Override

**Decision**: Database engine created lazily via `get_engine()` and can be overridden with `set_test_engine()` for testing.

**Why**:
- Production: uses `DATABASE_URL` from config at first access
- Tests: override before app startup to use SQLite
- Avoids importing `psycopg` in test environment
- FastAPI startup event calls `get_engine()` to create tables

---

## 8. UTC Timestamps with Timezone Awareness

**Decision**: All `created_at` columns use `DateTime(timezone=True)` with `default=utc_now()` (not `server_default=func.now()`).

**Why**:
- `func.now()` has second precision in SQLite — breaks point-in-time tests
- Python `datetime.now(timezone.utc)` has microsecond precision
- Consistent behavior across PostgreSQL and SQLite
- Timezone-aware datetimes prevent subtle bugs

---

## 9. Precision 19,4 for Monetary Values

**Decision**: `Numeric(precision=19, scale=4)` for all amounts.

**Why**:
- 15 digits before decimal = 999 trillion (enough for any realistic ledger)
- 4 decimal places = supports fractional cents (crypto, forex, stock splits)
- Avoids floating-point errors entirely
- SQLAlchemy `Numeric` maps to Python `Decimal`

---

## 10. Atomic Transaction with Single DB Commit

**Decision**: All `LedgerEvent` rows for a transaction inserted in one database transaction.

**Why**:
- All-or-nothing: either all events persist or none
- Validation errors trigger rollback before commit
- `SERIALIZABLE` isolation (production) prevents phantom reads during concurrent transfers

**Implementation**:
```python
def create_transaction(self, txn: TransactionCreate) -> UUID:
    # ... validation ...
    events = [
        LedgerEvent(account_id=d.account_id, transaction_id=txn_id, 
                    event_type=EventType.DEBIT, amount=d.amount, description=txn.description)
        for d in txn.debits
    ] + [
        LedgerEvent(account_id=c.account_id, transaction_id=txn_id,
                    event_type=EventType.CREDIT, amount=c.amount, description=txn.description)
        for c in txn.credits
    ]
    self.db.add_all(events)
    self.db.flush()  # Validates FKs, assigns IDs
    return txn_id
# Caller commits
```

---

## 11. Point-in-Time Query via `as_of` Parameter

**Decision**: Add optional `as_of` timestamp to balance query, filtering events `WHERE created_at <= as_of`.

**Why**:
- Natural fit for event sourcing
- No schema changes needed
- Enables historical reporting, reconciliation
- Audit trail shows running balance at each point

---

## 12. Audit Trail Returns Running Balance

**Decision**: `/accounts/{id}/audit` returns entries with `running_balance` after each event.

**Why**:
- Most useful form for auditors/reconciliation
- Computed in Python (not SQL window function) for portability
- Shows the "story" of the account

**Implementation**:
```python
def get_audit_trail(db: Session, account_id: UUID) -> list[dict]:
    events = db.query(LedgerEvent).filter(
        LedgerEvent.account_id == account_id
    ).order_by(LedgerEvent.created_at).all()
    
    running = Decimal("0")
    result = []
    for event in events:
        if event.event_type == EventType.DEBIT:
            running += event.amount
        else:
            running -= event.amount
        result.append({
            "event_id": event.id,
            "event_type": event.event_type.value,
            "amount": str(event.amount),
            "running_balance": str(running),
            "description": event.description,
            "created_at": event.created_at.isoformat()
        })
    return result
```

---

## 13. Concurrent Transfer Safety

**Decision**: Document that production requires `SERIALIZABLE` isolation; tests verify validation logic sequentially.

**Why**:
- SQLite doesn't support true concurrent access (database locked)
- `SERIALIZABLE` in PostgreSQL prevents lost updates
- Test `test_sequential_transfers_respect_overdraft_protection` proves validation works
- Real concurrent test would need PostgreSQL test container

---

## 14. Account Creation via API (Not Seeded)

**Decision**: `POST /accounts` endpoint creates accounts; no seed data.

**Why**:
- Explicit is better than implicit
- Tests create exactly what they need
- Production deployments control their chart of accounts
- Auditable: every account creation is a deliberate act

---

## 15. Decimal Strings in JSON (Not Floats)

**Decision**: Pydantic models use `Decimal` internally, serialize as strings in JSON.

**Why**:
- JSON doesn't have a decimal type
- Float serialization loses precision (`0.1 + 0.2 = 0.30000000000000004`)
- String preserves exact value
- Frontend can use `decimal.js` or similar

---

## 16. No Soft Deletes

**Decision**: Accounts and events are never deleted (no `deleted_at` column).

**Why**:
- Financial records must be immutable
- "Closing" an account = stop using it, not delete it
- Simpler schema, no filter logic everywhere

---

## 17. Single Transaction ID for All Events

**Decision**: All events in one transaction share a `transaction_id` (UUID).

**Why**:
- Groups related events for audit/reversal
- Enables "show me all events for this business transaction"
- Simpler than separate transaction table with foreign keys

---

## 18. Description on Events (Not Just Transaction)

**Decision**: `LedgerEvent.description` copies from transaction; can differ per-entry in future.

**Why**:
- Allows line-item descriptions ("Sale - Cash portion", "Sale - Revenue portion")
- Audit trail shows context per event
- Minimal cost (nullable column)

---

## Summary Table

| Decision | Category | Impact |
|----------|----------|--------|
| Event Sourcing | Architecture | High — fundamental |
| Pure Validation | Architecture | High — testability |
| GUID TypeDecorator | Implementation | Medium — cross-DB |
| Function-scoped Fixtures | Testing | High — isolation |
| Lazy Engine Loading | Implementation | Medium — test override |
| UTC Timestamps | Implementation | Medium — precision |
| Precision 19,4 | Data Model | High — correctness |
| Atomic DB Transaction | Architecture | High — consistency |
| Point-in-Time Query | Feature | Medium — reporting |
| Running Balance Audit | Feature | Medium — audit |
| SERIALIZABLE Isolation | Operations | High — concurrency |
| No Soft Deletes | Data Model | Low — simplicity |
| Shared Transaction ID | Data Model | Medium — audit |
| Description per Event | Data Model | Low — flexibility |

---

*Last updated: 2024-12-05*