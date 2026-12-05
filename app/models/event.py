import enum
from datetime import datetime
from decimal import Decimal
from sqlalchemy import Column, String, DateTime, Numeric, Enum, ForeignKey, Index, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
import uuid

from app.db.session import Base


class EventType(str, enum.Enum):
    DEBIT = "debit"
    CREDIT = "credit"


class AccountType(str, enum.Enum):
    ASSET = "asset"          # Normal balance: debit (e.g., cash, receivables)
    LIABILITY = "liability"  # Normal balance: credit (e.g., payables, loans)
    EQUITY = "equity"        # Normal balance: credit
    REVENUE = "revenue"      # Normal balance: credit
    EXPENSE = "expense"      # Normal balance: debit


class LedgerEvent(Base):
    __tablename__ = "ledger_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    transaction_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    event_type = Column(Enum(EventType), nullable=False)
    amount = Column(Numeric(precision=19, scale=4), nullable=False)
    description = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    account = relationship("Account", back_populates="events")

    # Composite indexes for common queries
    __table_args__ = (
        Index("ix_ledger_events_account_created", "account_id", "created_at"),
        Index("ix_ledger_events_txn_created", "transaction_id", "created_at"),
    )


class Account(Base):
    __tablename__ = "accounts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(255), nullable=False, unique=True)
    account_type = Column(Enum(AccountType), nullable=False)
    is_credit_account = Column(String(10), nullable=False, default="false")  # "true" for credit-type accounts (liability, equity, revenue)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    events = relationship("LedgerEvent", back_populates="account", order_by="LedgerEvent.created_at")

    @property
    def normal_balance_is_debit(self) -> bool:
        """Returns True if this account's normal balance is debit (asset, expense)"""
        return self.account_type in (AccountType.ASSET, AccountType.EXPENSE)

    @property
    def allows_negative_balance(self) -> bool:
        """Credit-type accounts (liability, equity, revenue) can go negative"""
        return not self.normal_balance_is_debit