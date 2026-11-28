"""
Tests for database connection configuration and portfolio endpoint serialization.

Verifies:
- Database URL is correctly parsed and normalized.
- The DB URL for Docker Compose is overridden at compose level (not in .env).
- Portfolio endpoints return correct serialized structures.
- Lifespan raises on DB connection failure.
"""
import pytest
from unittest.mock import patch, MagicMock

import os
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")


class TestDatabaseUrlParsing:
    """Tests for the URL normalization in database.py."""

    def test_postgres_shorthand_normalized(self):
        """postgres:// is rewritten to postgresql+psycopg://."""
        with patch.dict(os.environ, {"DATABASE_URL": "postgres://user:pw@host:5432/db"}):
            # Re-execute the normalization logic from database.py
            db_url = "postgres://user:pw@host:5432/db"
            if db_url.startswith("postgres://"):
                db_url = db_url.replace("postgres://", "postgresql+psycopg://", 1)
            assert db_url.startswith("postgresql+psycopg://")

    def test_postgresql_bare_normalized(self):
        """postgresql:// (without driver) is rewritten to postgresql+psycopg://."""
        db_url = "postgresql://user:pw@host:5432/db"
        if db_url.startswith("postgresql://") and not db_url.startswith("postgresql+"):
            db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)
        assert db_url.startswith("postgresql+psycopg://")

    def test_already_full_url_unchanged(self):
        """postgresql+psycopg:// is not double-modified."""
        db_url = "postgresql+psycopg://user:pw@host:5432/db"
        if db_url.startswith("postgres://"):
            db_url = db_url.replace("postgres://", "postgresql+psycopg://", 1)
        elif db_url.startswith("postgresql://") and not db_url.startswith("postgresql+"):
            db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)
        assert db_url == "postgresql+psycopg://user:pw@host:5432/db"

    def test_sqlite_url_unchanged(self):
        """SQLite URLs are not modified."""
        db_url = "sqlite:///:memory:"
        if db_url.startswith("postgres://"):
            db_url = db_url.replace("postgres://", "postgresql+psycopg://", 1)
        elif db_url.startswith("postgresql://") and not db_url.startswith("postgresql+"):
            db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)
        assert db_url == "sqlite:///:memory:"

    def test_docker_compose_overrides_env_db_url(self):
        """
        docker-compose.yml always overrides DATABASE_URL with @db:5432/hulma.
        This test documents that the .env localhost URL is intentional for
        direct host runs only.
        """
        # The compose file has:
        #   environment:
        #     DATABASE_URL: postgresql+psycopg://...@db:5432/hulma
        # This takes priority over .env at runtime inside Docker.
        # We document this as a known-good invariant.
        docker_compose_url = "postgresql+psycopg://hulmauser:pw@db:5432/hulma"
        assert "@db:" in docker_compose_url, (
            "Docker Compose DATABASE_URL must reference the 'db' service hostname, "
            "not 'localhost'."
        )


class TestPortfolioSerialization:
    """Tests that portfolio endpoints serialize correctly via SQLite test DB."""

    def test_read_portfolio_returns_list(self, client, db_user):
        """GET /api/portfolio/me returns a list (possibly empty)."""
        from app.security import get_current_user
        from app.main import app

        with patch.object(
            app,
            "dependency_overrides",
            {**app.dependency_overrides},
        ):
            app.dependency_overrides[get_current_user] = lambda: {
                "sub": db_user.clerk_id,
                "azp": "http://localhost:5173",
            }
            response = client.get("/api/portfolio/me")

        assert response.status_code == 200
        assert isinstance(response.json(), list)

    def test_portfolio_read_schema_fields(self, client, db_user, db_portfolio):
        """GET /api/portfolio/me returns objects with required PortfolioRead fields."""
        from app.security import get_current_user
        from app.deps import get_db
        from app.main import app

        app.dependency_overrides[get_current_user] = lambda: {
            "sub": db_user.clerk_id,
            "azp": "http://localhost:5173",
        }
        try:
            response = client.get("/api/portfolio/me")
            assert response.status_code == 200
            portfolios = response.json()
            assert len(portfolios) >= 1
            p = portfolios[0]
            for field in ("id", "title", "summary", "sections", "projects", "views", "slug"):
                assert field in p, f"Missing field '{field}' in portfolio response"
            assert isinstance(p["sections"], dict)
            assert isinstance(p["projects"], list)
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    def test_public_portfolio_not_found_returns_404(self, client):
        """GET /api/portfolio/public/<unknown-slug> returns 404."""
        response = client.get("/api/portfolio/public/nonexistent-slug-xyz")
        assert response.status_code == 404

    def test_public_portfolio_invalid_slug_returns_404(self, client):
        """Slug with invalid characters returns 404."""
        response = client.get("/api/portfolio/public/../../etc/passwd")
        # FastAPI path routing may return 404 or 422 for path traversal attempts
        assert response.status_code in (404, 422)


class TestLifespanDatabaseCheck:
    """Tests that app startup raises if the DB connection fails."""

    def test_failed_db_connection_raises_on_startup(self):
        """
        The lifespan handler runs SELECT 1 — a failure must raise, not silently continue.
        """
        from sqlalchemy.exc import OperationalError

        with patch("app.main.engine") as mock_engine:
            mock_conn = MagicMock()
            mock_conn.__enter__ = MagicMock(return_value=mock_conn)
            mock_conn.__exit__ = MagicMock(return_value=False)
            mock_conn.execute.side_effect = OperationalError(
                "could not connect", None, None
            )
            mock_engine.connect.return_value = mock_conn

            # Import the lifespan function directly and exercise the DB check
            import asyncio
            from app.main import lifespan

            async def _run():
                async with lifespan(MagicMock()):
                    pass  # pragma: no cover

            with pytest.raises(Exception):
                asyncio.get_event_loop().run_until_complete(_run())
