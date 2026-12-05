"""Unit tests for validation functions."""
import pytest
from decimal import Decimal
from uuid import UUID, uuid4

from app.services.validation import (
    sum_debits,
    sum_credits,
    validate_balanced,
    validate_no_duplicate_accounts,
    validate_overdraft,
    validate_all_accounts_exist,
)
from app.schemas.transaction import DebitEntry, CreditEntry
from app.models.event import AccountType


class TestSumFunctions:
    def test_sum_debits(self):
        entries = [
            DebitEntry(account_id=uuid4(), amount=Decimal("100.00")),
            DebitEntry(account_id=uuid4(), amount=Decimal("50.00")),
        ]
        assert sum_debits(entries) == Decimal("150.00")

    def test_sum_credits(self):
        entries = [
            CreditEntry(account_id=uuid4(), amount=Decimal("100.00")),
            CreditEntry(account_id=uuid4(), amount=Decimal("50.00")),
        ]
        assert sum_credits(entries) == Decimal("150.00")

    def test_sum_empty(self):
        assert sum_debits([]) == Decimal("0")
        assert sum_credits([]) == Decimal("0")


class TestValidateBalanced:
    def test_balanced_transaction(self):
        acc1 = uuid4()
        acc2 = uuid4()
        debits = [DebitEntry(account_id=acc1, amount=Decimal("100.00"))]
        credits = [CreditEntry(account_id=acc2, amount=Decimal("100.00"))]
        validate_balanced(debits, credits)  # Should not raise

    def test_unbalanced_transaction(self):
        acc1 = uuid4()
        acc2 = uuid4()
        debits = [DebitEntry(account_id=acc1, amount=Decimal("100.00"))]
        credits = [CreditEntry(account_id=acc2, amount=Decimal("50.00"))]
        with pytest.raises(ValueError, match="Unbalanced transaction"):
            validate_balanced(debits, credits)

    def test_multiple_entries_balanced(self):
        acc1 = uuid4()
        acc2 = uuid4()
        acc3 = uuid4()
        debits = [
            DebitEntry(account_id=acc1, amount=Decimal("100.00")),
            DebitEntry(account_id=acc2, amount=Decimal("50.00")),
        ]
        credits = [CreditEntry(account_id=acc3, amount=Decimal("150.00"))]
        validate_balanced(debits, credits)  # Should not raise


class TestValidateNoDuplicateAccounts:
    def test_no_duplicates(self):
        acc1 = uuid4()
        acc2 = uuid4()
        acc3 = uuid4()
        debits = [DebitEntry(account_id=acc1, amount=Decimal("100.00"))]
        credits = [CreditEntry(account_id=acc2, amount=Decimal("100.00"))]
        validate_no_duplicate_accounts(debits, credits)  # Should not raise

    def test_duplicate_in_debits(self):
        acc1 = uuid4()
        acc2 = uuid4()
        debits = [
            DebitEntry(account_id=acc1, amount=Decimal("100.00")),
            DebitEntry(account_id=acc1, amount=Decimal("50.00")),
        ]
        credits = [CreditEntry(account_id=acc2, amount=Decimal("150.00"))]
        with pytest.raises(ValueError, match="Duplicate account in debit entries"):
            validate_no_duplicate_accounts(debits, credits)

    def test_duplicate_in_credits(self):
        acc1 = uuid4()
        acc2 = uuid4()
        debits = [DebitEntry(account_id=acc1, amount=Decimal("150.00"))]
        credits = [
            CreditEntry(account_id=acc2, amount=Decimal("100.00")),
            CreditEntry(account_id=acc2, amount=Decimal("50.00")),
        ]
        with pytest.raises(ValueError, match="Duplicate account in credit entries"):
            validate_no_duplicate_accounts(debits, credits)

    def test_account_in_both_debits_and_credits(self):
        acc1 = uuid4()
        acc2 = uuid4()
        debits = [DebitEntry(account_id=acc1, amount=Decimal("100.00"))]
        credits = [CreditEntry(account_id=acc1, amount=Decimal("100.00"))]
        with pytest.raises(ValueError, match="Account appears in both debits and credits"):
            validate_no_duplicate_accounts(debits, credits)


class TestValidateOverdraft:
    def test_asset_account_debit_increases_balance(self):
        """Debit on asset account increases balance - always allowed"""
        validate_overdraft(
            account_id=uuid4(),
            event_type="debit",
            amount=Decimal("100.00"),
            current_balance=Decimal("0"),
            account_type=AccountType.ASSET,
        )  # Should not raise

    def test_asset_account_credit_decreases_balance(self):
        """Credit on asset account decreases balance - cannot go negative"""
        # This would make balance -50, should raise
        with pytest.raises(ValueError, match="Overdraft not allowed"):
            validate_overdraft(
                account_id=uuid4(),
                event_type="credit",
                amount=Decimal("100.00"),
                current_balance=Decimal("50.00"),
                account_type=AccountType.ASSET,
            )

    def test_asset_account_credit_ok_if_sufficient_balance(self):
        """Credit on asset account OK if sufficient balance"""
        validate_overdraft(
            account_id=uuid4(),
            event_type="credit",
            amount=Decimal("50.00"),
            current_balance=Decimal("100.00"),
            account_type=AccountType.ASSET,
        )  # Should not raise, new balance = 50

    def test_liability_account_credit_increases_balance(self):
        """Credit on liability account increases balance - always allowed"""
        validate_overdraft(
            account_id=uuid4(),
            event_type="credit",
            amount=Decimal("100.00"),
            current_balance=Decimal("0"),
            account_type=AccountType.LIABILITY,
        )  # Should not raise

    def test_liability_account_debit_decreases_balance(self):
        """Debit on liability account decreases balance - can go negative (normal)"""
        # This would make balance -100, but liability accounts allow negative
        validate_overdraft(
            account_id=uuid4(),
            event_type="debit",
            amount=Decimal("100.00"),
            current_balance=Decimal("0"),
            account_type=AccountType.LIABILITY,
        )  # Should not raise

    def test_equity_account_behavior(self):
        """Equity accounts behave like liability accounts"""
        validate_overdraft(
            account_id=uuid4(),
            event_type="debit",
            amount=Decimal("100.00"),
            current_balance=Decimal("0"),
            account_type=AccountType.EQUITY,
        )  # Should not raise

    def test_revenue_account_behavior(self):
        """Revenue accounts behave like liability accounts"""
        validate_overdraft(
            account_id=uuid4(),
            event_type="debit",
            amount=Decimal("100.00"),
            current_balance=Decimal("0"),
            account_type=AccountType.REVENUE,
        )  # Should not raise

    def test_expense_account_behavior(self):
        """Expense accounts behave like asset accounts"""
        with pytest.raises(ValueError, match="Overdraft not allowed"):
            validate_overdraft(
                account_id=uuid4(),
                event_type="credit",
                amount=Decimal("100.00"),
                current_balance=Decimal("50.00"),
                account_type=AccountType.EXPENSE,
            )


class TestValidateAllAccountsExist:
    def test_all_exist(self):
        acc1 = uuid4()
        acc2 = uuid4()
        validate_all_accounts_exist([acc1, acc2], {acc1, acc2})  # Should not raise

    def test_missing_accounts(self):
        acc1 = uuid4()
        acc2 = uuid4()
        with pytest.raises(ValueError, match="Accounts not found"):
            validate_all_accounts_exist([acc1, acc2], {acc1})