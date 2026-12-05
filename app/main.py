from fastapi import FastAPI
from app.api import transactions
from app.db.session import Base, get_engine

app = FastAPI(
    title="Event-Sourced Double-Entry Ledger",
    description="A financial ledger with immutable event sourcing",
    version="1.0.0",
)

app.include_router(transactions.router)
app.include_router(transactions.router_balance)


@app.on_event("startup")
def create_tables():
    """Create tables on startup."""
    Base.metadata.create_all(bind=get_engine())


@app.get("/")
def root():
    return {"message": "Event-Sourced Double-Entry Ledger API", "docs": "/docs"}


@app.get("/health")
def health():
    return {"status": "healthy"}