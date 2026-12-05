# Event-Sourced Double-Entry Ledger

A financial ledger system built with event sourcing principles. Every balance change is an immutable, append-only event. Balances are derived by replaying events.

## Stack
- Python 3.11+
- FastAPI
- PostgreSQL
- SQLAlchemy / psycopg
- pytest
- Docker Compose

## Features
- Immutable append-only events (no UPDATE on balances)
- Double-entry bookkeeping (debits = credits)
- Point-in-time balance queries
- Atomic transaction rejection (overdraft protection, balance validation)
- Audit trail endpoint
- Concurrent transfer safety

## Quick Start
```bash
docker compose up -d
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload
```