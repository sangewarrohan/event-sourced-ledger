"""
Transaction service: handles writing events atomically.
All event writes happen in a single database transaction.
"""
from decimal import Decimal
from typing import List, Dict
from uuid import UUID, uuid4
from datetime import datetime, timezone

from sqlalchemy.orm import Session
from sqlalchemy import select, func

from app.models.event import LedgerEvent, Account, EventType, AccountType
from app.schemas.transaction import TransactionCreate, DebitEntry, CreditEntry
from app.services.validation import (
    validate_balanced,
    validate_no_duplicate_accounts,
    validate_overdraft,
    validate_all_accounts_exist,
)


class TransactionService:
    def __init__(self, db: Session):
        self.db = db

    def _get_accounts(self, account_ids: List[UUID]) -> Dict[UUID, Account]:
        """Fetch accounts by IDs and return as dict."""
        accounts = self.db.execute(
            select(Account).where(Account.id.in_(account_ids))
        ).scalars().all()
        return {acc.id: acc for acc in accounts}

    def _get_current_balance(self, account_id: UUID) -> Decimal:
        """Calculate current balance by replaying all events for an account."""
        result = self.db.execute(
            select(
                func.sum(
                    func.case(
                        (LedgerEvent.event_type == EventType.DEBIT, LedgerEvent.amount),
                        else_=-LedgerEvent.amount
                    )
                )
            ).where(LedgerEvent.account_id == account_id)
        ).scalar()
        return result or Decimal("0")

    def _get_current_balance_sqlite(self, account_id: UUID) -> Decimal:
        """Calculate current balance for SQLite (which doesn't support func.case with else_)."""
        # Use a simpler approach for SQLite compatibility
        debits = self.db.execute(
            select(func.sum(LedgerEvent.amount))
            .where(LedgerEvent.account_id == account_id)
            .where(LedgerEvent.event_type == EventType.DEBIT)
        ).scalar() or Decimal("0")
        credits = self.db.execute(
            select(func.sum(LedgerEvent.amount))
            .where(LedgerEvent.account_id == account_id)
            .where(LedgerEvent.event_type == EventType.CREDIT)
        ).scalar() or Decimal("0")
        return debits - credits

    def _get_balance_with_account_type(self, account_id: UUID) -> tuple[Decimal, AccountType]:
        """Get current balance and account type in one query."""
        account = self.db.get(Account, account_id)
        if not account:
            raise ValueError(f"Account {account_id} not found")
        balance = self._get_current_balance(account_id)
        return balance, account.account_type

    def create_transaction(self, txn: TransactionCreate) -> UUID:
        """
        Create a new transaction with all its events atomically.
        Raises ValueError for validation failures.
        """
        # Collect all account IDs
        all_account_ids = [e.account_id for e in txn.debits] + [e.account_id for e in txn.credits]

        # Validate structure
        validate_balanced(txn.debits, txn.credits)
        validate_no_duplicate_accounts(txn.debits, txn.credits)

        # Fetch all accounts
        accounts = self._get_accounts(all_account_ids)
        validate_all_accounts_exist(all_account_ids, set(accounts.keys()))

        # Validate overdraft for each entry
        # We need to calculate running balance as we process entries within this transaction
        running_balances: Dict[UUID, Decimal] = {}

        # Initialize running balances with current balances
        for account_id in all_account_ids:
            # Use SQLite-compatible method
            running_balances[account_id] = self._get_current_balance_sqlite(account_id)

        transaction_id = uuid4()

        # Process debits
        for entry in txn.debits:
            account = accounts[entry.account_id]
            current = running_balances[entry.account_id]
            validate_overdraft(
                entry.account_id,
                "debit",
                entry.amount,
                current,
                account.account_type
            )
            # Update running balance
            if account.normal_balance_is_debit:
                running_balances[entry.account_id] = current + entry.amount
            else:
                running_balances[entry.account_id] = current - entry.amount

            # Create event
            event = LedgerEvent(
                account_id=entry.account_id,
                transaction_id=transaction_id,
                event_type=EventType.DEBIT,
                amount=entry.amount,
                description=entry.description or txn.description,
            )
            self.db.add(event)

        # Process credits
        for entry in txn.credits:
            account = accounts[entry.account_id]
            current = running_balances[entry.account_id]
            validate_overdraft(
                entry.account_id,
                "credit",
                entry.amount,
                current,
                account.account_type
            )
            # Update running balance
            if account.normal_balance_is_debit:
                running_balances[entry.account_id] = current - entry.amount
            else:
                running_balances[entry.account_id] = current + entry.amount

            # Create event
            event = LedgerEvent(
                account_id=entry.account_id,
                transaction_id=transaction_id,
                event_type=EventType.CREDIT,
                amount=entry.amount,
                description=entry.description or txn.description,
            )
            self.db.add(event)

        # Flush to get IDs but don't commit yet (caller commits)
        self.db.flush()

        return transaction_id


def get_balance(db: Session, account_id: UUID, as_of: datetime | None = None) -> Decimal:
    """
    Get balance of an account at a point in time.
    If as_of is None, returns current balance.

    For asset/expense accounts (normal balance = debit): balance = debits - credits
    For liability/equity/revenue accounts (normal balance = credit): balance = credits - debits
    """
    # Get account type
    account = db.get(Account, account_id)
    if not account:
        raise ValueError(f"Account {account_id} not found")

    # SQLite-compatible approach: separate queries for debits and credits
    debits_query = select(func.sum(LedgerEvent.amount)).where(
        LedgerEvent.account_id == account_id,
        LedgerEvent.event_type == EventType.DEBIT
    )
    credits_query = select(func.sum(LedgerEvent.amount)).where(
        LedgerEvent.account_id == account_id,
        LedgerEvent.event_type == EventType.CREDIT
    )

    if as_of:
        debits_query = debits_query.where(LedgerEvent.created_at <= as_of)
        credits_query = credits_query.where(LedgerEvent.created_at <= as_of)

    debits = db.execute(debits_query).scalar() or Decimal("0")
    credits = db.execute(credits_query).scalar() or Decimal("0")

    if account.normal_balance_is_debit:
        return debits - credits
    else:
        return credits - debits


def get_audit_trail(db: Session, account_id: UUID) -> List[dict]:
    """
    Get full audit trail for an account showing how balance was reached.
    Returns list of events with running balance after each event.
    """
    events = db.execute(
        select(LedgerEvent)
        .where(LedgerEvent.account_id == account_id)
        .order_by(LedgerEvent.created_at)
    ).scalars().all()

    account = db.get(Account, account_id)
    if not account:
        raise ValueError(f"Account {account_id} not found")

    running_balance = Decimal("0")
    entries = []

    for event in events:
        if account.normal_balance_is_debit:
            if event.event_type == EventType.DEBIT:
                running_balance += event.amount
            else:
                running_balance -= event.amount
        else:
            if event.event_type == EventType.CREDIT:
                running_balance += event.amount
            else:
                running_balance -= event.amount

        entries.append({
            "event_id": event.id,
            "transaction_id": event.transaction_id,
            "event_type": event.event_type.value,
            "amount": event.amount,
            "description": event.description,
            "running_balance": running_balance,
            "created_at": event.created_at.isoformat(),
        })

    return entries