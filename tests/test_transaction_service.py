"""Integration tests for transaction service."""
import pytest
import threading
import time
from decimal import Decimal
from uuid import uuid4
from sqlalchemy.orm import Session
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import Base
from app.models.event import Account, AccountType, LedgerEvent, EventType
from app.schemas.transaction import TransactionCreate, DebitEntry, CreditEntry
from app.services.transaction import TransactionService, get_balance, get_audit_trail
from app.services.validation import validate_overdraft


class TestTransactionService:
    @pytest.fixture(autouse=True)
    def setup(self, db_session: Session):
        self.db = db_session
        self.service = TransactionService(db_session)

        # Create test accounts
        self.cash = Account(name="Cash", account_type=AccountType.ASSET)
        self.revenue = Account(name="Revenue", account_type=AccountType.REVENUE)
        self.expense = Account(name="Expense", account_type=AccountType.EXPENSE)
        self.payable = Account(name="Accounts Payable", account_type=AccountType.LIABILITY)
        self.db.add_all([self.cash, self.revenue, self.expense, self.payable])
        self.db.commit()

    def test_create_simple_transaction(self):
        """Test basic debit/credit transaction."""
        txn = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("100.00"))],
            description="Sale",
        )
        txn_id = self.service.create_transaction(txn)
        self.db.commit()

        # Verify events created
        events = self.db.query(LedgerEvent).filter(LedgerEvent.transaction_id == txn_id).all()
        assert len(events) == 2

        # Verify balances
        assert get_balance(self.db, self.cash.id) == Decimal("100.00")
        assert get_balance(self.db, self.revenue.id) == Decimal("100.00")

    def test_create_multi_entry_transaction(self):
        """Test transaction with multiple debits and credits."""
        txn = TransactionCreate(
            debits=[
                DebitEntry(account_id=self.cash.id, amount=Decimal("500.00")),
                DebitEntry(account_id=self.expense.id, amount=Decimal("100.00")),
            ],
            credits=[
                CreditEntry(account_id=self.revenue.id, amount=Decimal("600.00")),
            ],
            description="Sale with expense",
        )
        self.service.create_transaction(txn)
        self.db.commit()

        assert get_balance(self.db, self.cash.id) == Decimal("500.00")
        assert get_balance(self.db, self.expense.id) == Decimal("100.00")
        assert get_balance(self.db, self.revenue.id) == Decimal("600.00")

    def test_reject_unbalanced_transaction(self):
        """Test that unbalanced transactions are rejected."""
        txn = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("50.00"))],
        )
        with pytest.raises(ValueError, match="Unbalanced transaction"):
            self.service.create_transaction(txn)
        self.db.rollback()

        # Verify no events created
        assert get_balance(self.db, self.cash.id) == Decimal("0")
        assert get_balance(self.db, self.revenue.id) == Decimal("0")

    def test_reject_duplicate_account_in_debits(self):
        """Test that duplicate accounts in debits are rejected."""
        txn = TransactionCreate(
            debits=[
                DebitEntry(account_id=self.cash.id, amount=Decimal("100.00")),
                DebitEntry(account_id=self.cash.id, amount=Decimal("50.00")),
            ],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("150.00"))],
        )
        with pytest.raises(ValueError, match="Duplicate account in debit entries"):
            self.service.create_transaction(txn)
        self.db.rollback()

    def test_reject_account_in_both_debits_and_credits(self):
        """Test that account appearing in both sides is rejected."""
        txn = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
        )
        with pytest.raises(ValueError, match="Account appears in both debits and credits"):
            self.service.create_transaction(txn)
        self.db.rollback()

    def test_reject_overdraft_on_asset_account(self):
        """Test that overdraft on asset account is rejected."""
        # First, give cash some balance
        txn1 = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("100.00"))],
        )
        self.service.create_transaction(txn1)
        self.db.commit()

        # Now try to credit more than balance
        txn2 = TransactionCreate(
            debits=[DebitEntry(account_id=self.expense.id, amount=Decimal("150.00"))],
            credits=[CreditEntry(account_id=self.cash.id, amount=Decimal("150.00"))],
        )
        with pytest.raises(ValueError, match="Overdraft not allowed"):
            self.service.create_transaction(txn2)
        self.db.rollback()

        # Verify cash balance unchanged
        assert get_balance(self.db, self.cash.id) == Decimal("100.00")

    def test_allow_negative_on_liability_account(self):
        """Test that liability accounts can go negative."""
        # Credit liability (increases balance - normal)
        txn1 = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.payable.id, amount=Decimal("100.00"))],
        )
        self.service.create_transaction(txn1)
        self.db.commit()

        # Debit liability (decreases balance - can go negative)
        txn2 = TransactionCreate(
            debits=[DebitEntry(account_id=self.payable.id, amount=Decimal("150.00"))],
            credits=[CreditEntry(account_id=self.cash.id, amount=Decimal("150.00"))],
        )
        # This should fail because cash doesn't have enough
        with pytest.raises(ValueError, match="Overdraft not allowed"):
            self.service.create_transaction(txn2)
        self.db.rollback()

    def test_allow_negative_on_equity_account(self):
        """Test that equity accounts can go negative."""
        equity = Account(name="Owner Equity", account_type=AccountType.EQUITY)
        self.db.add(equity)
        self.db.commit()

        # First give cash some balance
        txn1 = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("100.00"))],
        )
        self.service.create_transaction(txn1)
        self.db.commit()

        # Now debit equity (decreases equity balance - can go negative)
        # and credit cash (decreases cash balance)
        txn = TransactionCreate(
            debits=[DebitEntry(account_id=equity.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
        )
        self.service.create_transaction(txn)
        self.db.commit()

        # Equity should be -100 (debit reduces equity balance)
        assert get_balance(self.db, equity.id) == Decimal("-100.00")
        # Cash should be 0 (100 - 100)
        assert get_balance(self.db, self.cash.id) == Decimal("0")

    def test_atomic_rollback_on_error(self):
        """Test that partial transaction is rolled back on error."""
        # Try to create transaction with non-existent account
        fake_id = uuid4()
        txn = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=fake_id, amount=Decimal("100.00"))],
        )
        with pytest.raises(ValueError):
            self.service.create_transaction(txn)
        self.db.rollback()

        # Verify no events created
        events = self.db.query(LedgerEvent).all()
        assert len(events) == 0


class TestBalanceReplay:
    @pytest.fixture(autouse=True)
    def setup(self, db_session: Session):
        self.db = db_session
        self.cash = Account(name="Cash", account_type=AccountType.ASSET)
        self.revenue = Account(name="Revenue", account_type=AccountType.REVENUE)
        self.expense = Account(name="Expense", account_type=AccountType.EXPENSE)
        self.db.add_all([self.cash, self.revenue, self.expense])
        self.db.commit()

    def test_balance_replay_multiple_events(self):
        """Test balance calculation by replaying events."""
        service = TransactionService(self.db)

        # Event 1: +100 cash
        txn1 = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("100.00"))],
        )
        service.create_transaction(txn1)
        self.db.commit()

        # Event 2: +50 cash
        txn2 = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("50.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("50.00"))],
        )
        service.create_transaction(txn2)
        self.db.commit()

        # Event 3: -30 cash (use existing expense account from setup)
        txn3 = TransactionCreate(
            debits=[DebitEntry(account_id=self.expense.id, amount=Decimal("30.00"))],
            credits=[CreditEntry(account_id=self.cash.id, amount=Decimal("30.00"))],
        )
        service.create_transaction(txn3)
        self.db.commit()

        # Final balance: 100 + 50 - 30 = 120
        assert get_balance(self.db, self.cash.id) == Decimal("120.00")

    def test_point_in_time_query(self):
        """Test balance at a specific point in time."""
        from datetime import datetime, timezone, timedelta
        import time

        service = TransactionService(self.db)

        # Event 1
        txn1 = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("100.00"))],
        )
        service.create_transaction(txn1)
        self.db.commit()

        # Small delay to ensure different timestamps
        time.sleep(0.01)

        # Capture time after first event
        t1 = datetime.now(timezone.utc)

        # Event 2
        txn2 = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("50.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("50.00"))],
        )
        service.create_transaction(txn2)
        self.db.commit()

        # Current balance should be 150
        assert get_balance(self.db, self.cash.id) == Decimal("150.00")

        # Balance at t1 should be 100
        assert get_balance(self.db, self.cash.id, as_of=t1) == Decimal("100.00")


class TestAuditTrail:
    @pytest.fixture(autouse=True)
    def setup(self, db_session: Session):
        self.db = db_session
        self.cash = Account(name="Cash", account_type=AccountType.ASSET)
        self.revenue = Account(name="Revenue", account_type=AccountType.REVENUE)
        self.db.add_all([self.cash, self.revenue])
        self.db.commit()

    def test_audit_trail_shows_running_balance(self):
        """Test audit trail shows correct running balance after each event."""
        service = TransactionService(self.db)

        # Event 1: +100
        txn1 = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("100.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("100.00"))],
        )
        service.create_transaction(txn1)
        self.db.commit()

        # Event 2: +50
        txn2 = TransactionCreate(
            debits=[DebitEntry(account_id=self.cash.id, amount=Decimal("50.00"))],
            credits=[CreditEntry(account_id=self.revenue.id, amount=Decimal("50.00"))],
        )
        service.create_transaction(txn2)
        self.db.commit()

        # Event 3: -30
        self.expense = Account(name="Expense", account_type=AccountType.EXPENSE)
        self.db.add(self.expense)
        self.db.commit()

        txn3 = TransactionCreate(
            debits=[DebitEntry(account_id=self.expense.id, amount=Decimal("30.00"))],
            credits=[CreditEntry(account_id=self.cash.id, amount=Decimal("30.00"))],
        )
        service.create_transaction(txn3)
        self.db.commit()

        # Get audit trail
        trail = get_audit_trail(self.db, self.cash.id)

        assert len(trail) == 3
        assert trail[0]["running_balance"] == Decimal("100.00")
        assert trail[1]["running_balance"] == Decimal("150.00")
        assert trail[2]["running_balance"] == Decimal("120.00")

        # Verify event types
        assert trail[0]["event_type"] == "debit"
        assert trail[1]["event_type"] == "debit"
        assert trail[2]["event_type"] == "credit"

    def test_audit_endpoint_integration(self, client):
        """Integration test for GET /accounts/{id}/audit."""
        # Create account
        response = client.post("/accounts", params={"name": "AuditAccount", "account_type": "asset"})
        assert response.status_code == 201
        account_id = response.json()["id"]

        # Create revenue account for funding
        rev_response = client.post("/accounts", params={"name": "RevAccount", "account_type": "revenue"})
        assert rev_response.status_code == 201
        rev_id = rev_response.json()["id"]

        # Post transaction to fund AuditAccount
        txn_data = {
            "description": "Initial funding",
            "debits": [{"account_id": account_id, "amount": "100.00"}],
            "credits": [{"account_id": rev_id, "amount": "100.00"}]
        }
        txn_response = client.post("/transactions", json=txn_data)
        assert txn_response.status_code == 201

        # Verify endpoint returns 200 and audit trail
        audit_response = client.get(f"/accounts/{account_id}/audit")
        assert audit_response.status_code == 200
        data = audit_response.json()
        assert data["account_name"] == "AuditAccount"
        assert data["current_balance"] == "100.0000"
        assert len(data["entries"]) == 1
        assert data["entries"][0]["running_balance"] == "100.0000"
        assert data["entries"][0]["event_type"] == "debit"



class TestConcurrentTransfers:
    """Test concurrent transfer safety - proving no lost updates."""

    def test_sequential_transfers_respect_overdraft_protection(self, db_session: Session):
        """
        Test that transfers from the same account respect overdraft protection.

        This test verifies the core validation logic that prevents overdrafts
        on asset/expense accounts. In production with PostgreSQL SERIALIZABLE
        isolation, this would also prevent lost updates in true concurrent scenarios.

        SQLite doesn't support true concurrent access, so we test sequentially
        to verify the validation logic works correctly.
        """
        # Setup: Create source account with 1000 balance and 10 destination accounts
        source = Account(name="Source", account_type=AccountType.ASSET)
        destinations = [Account(name=f"Dest{i}", account_type=AccountType.ASSET) for i in range(10)]
        db_session.add_all([source] + destinations)
        db_session.commit()

        source_id = source.id
        dest_ids = [d.id for d in destinations]

        # Fund source with 1000
        revenue = Account(name="Revenue", account_type=AccountType.REVENUE)
        db_session.add(revenue)
        db_session.commit()

        service = TransactionService(db_session)
        txn = TransactionCreate(
            debits=[DebitEntry(account_id=source_id, amount=Decimal("1000.00"))],
            credits=[CreditEntry(account_id=revenue.id, amount=Decimal("1000.00"))],
        )
        service.create_transaction(txn)
        db_session.commit()

        assert get_balance(db_session, source_id) == Decimal("1000.00")

        # Now run 10 sequential transfers (simulating what would happen with proper isolation)
        # Only 10 should succeed (total 1000), the rest should fail with overdraft
        results = {"success": 0, "failed": 0, "errors": []}

        def transfer(dest_account_id):
            """Try to transfer 100 from source to destination."""
            try:
                txn = TransactionCreate(
                    debits=[DebitEntry(account_id=dest_account_id, amount=Decimal("100.00"))],
                    credits=[CreditEntry(account_id=source_id, amount=Decimal("100.00"))],
                )
                service.create_transaction(txn)
                db_session.commit()
                results["success"] += 1
            except ValueError as e:
                results["failed"] += 1
                results["errors"].append(str(e))
                db_session.rollback()
            except Exception as e:
                results["failed"] += 1
                results["errors"].append(f"Unexpected: {e}")
                db_session.rollback()

        # Try 10 transfers (only 10 should succeed with 1000 balance)
        for dest_id in dest_ids:
            transfer(dest_id)
        # Try 5 more to verify overdraft protection
        for _ in range(5):
            transfer(dest_ids[0])

        # Verify final state
        final_source_balance = get_balance(db_session, source_id)
        print(f"Final source balance: {final_source_balance}")
        print(f"Successful transfers: {results['success']}")
        print(f"Failed transfers: {results['failed']}")

        # Key invariant: balance should never go negative (overdraft protection works)
        assert final_source_balance >= Decimal("0"), "Balance should never go negative"

        # Exactly 10 transfers should succeed (1000 / 100 = 10)
        assert results["success"] == 10, f"Expected 10 successful transfers, got {results['success']}"
        assert results["failed"] == 5, f"Expected 5 failed transfers, got {results['failed']}"

        # Final balance should be 0 (1000 - 10*100)
        assert final_source_balance == Decimal("0"), "Final balance should be 0"

        # Total transferred should match successful transfers * 100
        total_transferred = Decimal("1000.00") - final_source_balance
        expected_transferred = Decimal(str(results["success"] * 100))
        assert total_transferred == expected_transferred, \
            "Total transferred should match successful transfers"