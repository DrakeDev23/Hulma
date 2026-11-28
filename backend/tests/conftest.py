"""
Shared fixtures for the Hulma backend test suite.

Uses SQLite (in-memory) so tests run without a real Postgres instance.
"""
import os

# Point to SQLite BEFORE any app module is imported.
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("DEBUG", "true")
os.environ.setdefault("ALLOW_DEV_TOKENS", "true")
os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-long-enough-32ch")
os.environ.setdefault("CLERK_ISSUER", "https://test.clerk.accounts.dev")
os.environ.setdefault("CLERK_JWKS_URL", "https://test.clerk.accounts.dev/.well-known/jwks.json")
os.environ.setdefault("CLERK_AUDIENCE", "")
os.environ.setdefault("ALLOWED_ORIGINS", "http://localhost:5173")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:5173")
os.environ.setdefault("SUPABASE_URL", "https://test.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "")
os.environ.setdefault("GROQ_API_KEY", "")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.deps import get_db
from app.main import app
from app.models import User, Portfolio


# ---------------------------------------------------------------------------
# In-memory SQLite engine – recreated fresh for each test module.
# ---------------------------------------------------------------------------
SQLITE_URL = "sqlite:///:memory:"
_engine = create_engine(
    SQLITE_URL,
    connect_args={"check_same_thread": False},
)

# SQLite doesn't enforce FK constraints by default; enable them so tests are
# closer to Postgres behaviour.
@event.listens_for(_engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _record):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


_TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=_engine)


@pytest.fixture(scope="function", autouse=False)
def db_session():
    """Provide a transactional SQLite session that is rolled back after each test."""
    Base.metadata.create_all(bind=_engine)
    connection = _engine.connect()
    transaction = connection.begin()
    session = _TestingSession(bind=connection)
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture(scope="function")
def client(db_session):
    """TestClient wired to the in-memory DB."""

    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def db_user(db_session) -> User:
    """Create a minimal active user in the test DB."""
    user = User(
        clerk_id="test_clerk_user_001",
        email="testuser@example.com",
        username="testuser",
        is_active=True,
        settings={},
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def null_username_user(db_session) -> User:
    """User with a NULL username — the crash scenario from issue #1."""
    user = User(
        clerk_id="test_clerk_null_username",
        email="nulluser@example.com",
        username=None,
        is_active=True,
        settings={},
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def db_portfolio(db_session, db_user) -> Portfolio:
    """Create a minimal portfolio for db_user."""
    portfolio = Portfolio(
        user_id=db_user.id,
        title="Test Portfolio",
        summary="A test summary with enough words to pass validation checks.",
        sections={"meta": {"templateId": "simple"}},
        projects=[],
        views=0,
        completion=0,
        slug="test-slug-abc",
    )
    db_session.add(portfolio)
    db_session.commit()
    db_session.refresh(portfolio)
    return portfolio
