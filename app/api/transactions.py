from uuid import UUID
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.db.session import get_db
from app.schemas.transaction import (
    TransactionCreate,
    TransactionResponse,
    BalanceResponse,
    AuditResponse,
)
from app.services.transaction import TransactionService, get_balance, get_audit_trail
from app.models.event import Account, AccountType, LedgerEvent, EventType

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.post("", response_model=TransactionResponse, status_code=201)
def create_transaction(txn: TransactionCreate, db: Session = Depends(get_db)):
    """Create a new double-entry transaction."""
    service = TransactionService(db)
    try:
        transaction_id = service.create_transaction(txn)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    # Fetch created events for response
    events = db.execute(
        select(LedgerEvent).where(LedgerEvent.transaction_id == transaction_id)
    ).scalars().all()

    debits = []
    credits = []
    for event in events:
        entry = {
            "account_id": event.account_id,
            "amount": event.amount,
            "description": event.description,
        }
        if event.event_type == EventType.DEBIT:
            debits.append(entry)
        else:
            credits.append(entry)

    return TransactionResponse(
        id=transaction_id,
        description=txn.description,
        created_at=datetime.now().isoformat(),
        debits=debits,
        credits=credits,
    )


@router.get("/{transaction_id}", response_model=TransactionResponse)
def get_transaction(transaction_id: UUID, db: Session = Depends(get_db)):
    """Get transaction by ID."""
    events = db.execute(
        select(LedgerEvent).where(LedgerEvent.transaction_id == transaction_id)
    ).scalars().all()

    if not events:
        raise HTTPException(status_code=404, detail="Transaction not found")

    debits = []
    credits = []
    for event in events:
        entry = {
            "account_id": event.account_id,
            "amount": event.amount,
            "description": event.description,
        }
        if event.event_type == EventType.DEBIT:
            debits.append(entry)
        else:
            credits.append(entry)

    return TransactionResponse(
        id=transaction_id,
        description=events[0].description,
        created_at=events[0].created_at.isoformat(),
        debits=debits,
        credits=credits,
    )


router_balance = APIRouter(prefix="/accounts", tags=["accounts"])


@router_balance.get("/{account_id}/balance", response_model=BalanceResponse)
def get_account_balance(
    account_id: UUID,
    as_of: str | None = Query(None, description="ISO timestamp for point-in-time query"),
    db: Session = Depends(get_db),
):
    """Get account balance, optionally at a point in time."""
    account = db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    parsed_as_of = None
    if as_of:
        try:
            parsed_as_of = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid timestamp format. Use ISO 8601.")

    balance = get_balance(db, account_id, parsed_as_of)

    return BalanceResponse(
        account_id=account_id,
        account_name=account.name,
        balance=balance,
        as_of=as_of,
    )


@router_balance.get("/{account_id}/audit", response_model=AuditResponse)
def get_account_audit(account_id: UUID, db: Session = Depends(get_db)):
    """Get full audit trail for an account."""
    account = db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    entries = get_audit_trail(db, account_id)
    current_balance = get_balance(db, account_id)

    return AuditResponse(
        account_id=account_id,
        account_name=account.name,
        current_balance=current_balance,
        entries=entries,
    )


@router_balance.post("", response_model=dict, status_code=201)
def create_account(
    name: str,
    account_type: AccountType,
    db: Session = Depends(get_db),
):
    """Create a new account."""
    from app.models.event import Account
    account = Account(name=name, account_type=account_type)
    db.add(account)
    try:
        db.commit()
        db.refresh(account)
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    return {"id": account.id, "name": account.name, "account_type": account.account_type.value}