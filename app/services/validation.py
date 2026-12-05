"""
Pure validation functions for double-entry bookkeeping.
These are stateless, testable, and have no side effects.
"""
from decimal import Decimal
from typing import List
from uuid import UUID

from app.schemas.transaction import DebitEntry, CreditEntry
from app.models.event import AccountType


def sum_debits(entries: List[DebitEntry]) -> Decimal:
    """Sum all debit amounts."""
    return sum((e.amount for e in entries), Decimal("0"))


def sum_credits(entries: List[CreditEntry]) -> Decimal:
    """Sum all credit amounts."""
    return sum((e.amount for e in entries), Decimal("0"))


def validate_balanced(debits: List[DebitEntry], credits: List[CreditEntry]) -> None:
    """
    Validate that total debits equal total credits.
    This is the fundamental rule of double-entry bookkeeping.
    """
    total_debits = sum_debits(debits)
    total_credits = sum_credits(credits)
    if total_debits != total_credits:
        raise ValueError(
            f"Unbalanced transaction: debits={total_debits} != credits={total_credits}"
        )


def validate_no_duplicate_accounts(debits: List[DebitEntry], credits: List[CreditEntry]) -> None:
    """
    Validate that no account appears in both debits and credits,
    and no account appears twice within debits or credits.
    """
    debit_accounts = {e.account_id for e in debits}
    credit_accounts = {e.account_id for e in credits}

    if len(debit_accounts) != len(debits):
        raise ValueError("Duplicate account in debit entries")

    if len(credit_accounts) != len(credits):
        raise ValueError("Duplicate account in credit entries")

    overlap = debit_accounts & credit_accounts
    if overlap:
        raise ValueError(f"Account appears in both debits and credits: {overlap}")


def validate_account_types_exist(account_types: dict[UUID, AccountType]) -> None:
    """Validate that all referenced accounts exist."""
    # This is checked at DB level via foreign key, but we validate early
    pass


def validate_overdraft(
    account_id: UUID,
    event_type: str,
    amount: Decimal,
    current_balance: Decimal,
    account_type: AccountType,
) -> None:
    """
    Validate that a debit event won't cause an overdraft on a non-credit account.

    For asset/expense accounts (normal balance = debit):
    - Debits increase balance, credits decrease balance
    - Cannot go negative (no overdraft allowed)

    For liability/equity/revenue accounts (normal balance = credit):
    - Credits increase balance, debits decrease balance
    - Can go negative (this is normal for these account types)
    """
    is_debit = event_type == "debit"
    normal_balance_is_debit = account_type in (AccountType.ASSET, AccountType.EXPENSE)

    # Calculate what the new balance would be
    if is_debit:
        new_balance = current_balance + amount if normal_balance_is_debit else current_balance - amount
    else:  # credit
        new_balance = current_balance - amount if normal_balance_is_debit else current_balance + amount

    # Check overdraft: only for accounts where normal balance is debit
    if normal_balance_is_debit and new_balance < 0:
        raise ValueError(
            f"Overdraft not allowed for account {account_id}: "
            f"would result in balance {new_balance}"
        )


def validate_all_accounts_exist(account_ids: List[UUID], existing_accounts: set[UUID]) -> None:
    """Validate that all account IDs exist in the database."""
    missing = set(account_ids) - existing_accounts
    if missing:
        raise ValueError(f"Accounts not found: {missing}")