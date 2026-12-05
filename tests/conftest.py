import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.db.session import Base, get_db
from app.main import app
from app.models.event import Account, AccountType, LedgerEvent, EventType

# Use in-memory SQLite for tests (faster)
TEST_DATABASE_URL = "sqlite:///:memory:"


@pytest.fixture(scope="function")
def test_engine():
    """Create test engine for each test function."""
    engine = create_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)


@pytest.fixture(scope="function")
def db_session(test_engine):
    """Create a new database session for each test."""
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def client(test_engine, db_session):
    """Create a test client with overridden db_session and test engine."""
    from app.db.session import set_test_engine, get_db, Base

    # Create tables on the test engine BEFORE creating TestClient
    Base.metadata.create_all(bind=test_engine)

    # Set the test engine before creating the TestClient (which triggers startup event)
    set_test_engine(test_engine)

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()

    # Clean up tables after test
    Base.metadata.drop_all(bind=test_engine)


@pytest.fixture
def sample_accounts(db_session):
    """Create sample accounts for testing."""
    cash = Account(name="Cash", account_type=AccountType.ASSET)
    revenue = Account(name="Revenue", account_type=AccountType.REVENUE)
    expense = Account(name="Expense", account_type=AccountType.EXPENSE)
    payable = Account(name="Accounts Payable", account_type=AccountType.LIABILITY)
    equity = Account(name="Equity", account_type=AccountType.EQUITY)

    db_session.add_all([cash, revenue, expense, payable, equity])
    db_session.commit()

    return {
        "cash": cash,
        "revenue": revenue,
        "expense": expense,
        "payable": payable,
        "equity": equity,
    }