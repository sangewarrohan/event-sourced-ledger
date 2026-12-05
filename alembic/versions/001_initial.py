"""Initial migration: create accounts and ledger_events tables

Revision ID: 001
Revises:
Create Date: 2024-01-01 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Create enum types
    account_type_enum = postgresql.ENUM(
        "asset", "liability", "equity", "revenue", "expense",
        name="account_type_enum",
        create_type=True
    )
    account_type_enum.create(op.get_bind(), checkfirst=True)

    event_type_enum = postgresql.ENUM(
        "debit", "credit",
        name="event_type_enum",
        create_type=True
    )
    event_type_enum.create(op.get_bind(), checkfirst=True)

    # Create accounts table
    op.create_table(
        "accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("name", sa.String(255), nullable=False, unique=True),
        sa.Column("account_type", account_type_enum, nullable=False),
        sa.Column("is_credit_account", sa.String(10), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    # Create ledger_events table
    op.create_table(
        "ledger_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", event_type_enum, nullable=False),
        sa.Column("amount", sa.Numeric(precision=19, scale=4), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    # Create indexes
    op.create_index("ix_ledger_events_account_created", "ledger_events", ["account_id", "created_at"])
    op.create_index("ix_ledger_events_txn_created", "ledger_events", ["transaction_id", "created_at"])
    op.create_index("ix_ledger_events_account_id", "ledger_events", ["account_id"])
    op.create_index("ix_ledger_events_transaction_id", "ledger_events", ["transaction_id"])


def downgrade() -> None:
    op.drop_index("ix_ledger_events_transaction_id", table_name="ledger_events")
    op.drop_index("ix_ledger_events_account_id", table_name="ledger_events")
    op.drop_index("ix_ledger_events_txn_created", table_name="ledger_events")
    op.drop_index("ix_ledger_events_account_created", table_name="ledger_events")
    op.drop_table("ledger_events")
    op.drop_table("accounts")

    # Drop enum types
    postgresql.ENUM(name="event_type_enum").drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(name="account_type_enum").drop(op.get_bind(), checkfirst=True)