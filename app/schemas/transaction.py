from decimal import Decimal
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator
from uuid import UUID
import uuid


class EntryBase(BaseModel):
    account_id: UUID
    amount: Decimal = Field(..., gt=0, decimal_places=4)
    description: Optional[str] = None


class DebitEntry(EntryBase):
    pass


class CreditEntry(EntryBase):
    pass


class TransactionCreate(BaseModel):
    debits: List[DebitEntry] = Field(..., min_length=1)
    credits: List[CreditEntry] = Field(..., min_length=1)
    description: Optional[str] = None

    @field_validator("debits", "credits")
    @classmethod
    def validate_entries_not_empty(cls, v):
        if not v:
            raise ValueError("At least one entry required")
        return v


class TransactionResponse(BaseModel):
    id: UUID
    description: Optional[str] = None
    created_at: str
    debits: List[EntryBase]
    credits: List[EntryBase]

    class Config:
        from_attributes = True


class BalanceResponse(BaseModel):
    account_id: UUID
    account_name: str
    balance: Decimal
    as_of: Optional[str] = None


class AuditEntry(BaseModel):
    event_id: UUID
    transaction_id: UUID
    event_type: str
    amount: Decimal
    description: Optional[str]
    running_balance: Decimal
    created_at: str


class AuditResponse(BaseModel):
    account_id: UUID
    account_name: str
    current_balance: Decimal
    entries: List[AuditEntry]