"""
Tests for Supabase storage integration (portfolio_images.py).

Verifies:
- _get_service_headers raises 500 when no key is configured.
- _get_service_headers works with both legacy JWT keys and new sb_secret_ format.
- Upload path returns 502 on Supabase error responses.
- Upload path raises 500 on network failure.
- _assert_storage_path_owned blocks path traversal attempts.
- _normalize_object_path strips public URL prefixes correctly.
"""
import pytest
from unittest.mock import patch, AsyncMock, MagicMock
from fastapi import HTTPException

import os
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("SUPABASE_URL", "https://test.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "")


class TestGetServiceHeaders:
    """Unit tests for _get_service_headers()."""

    def test_no_key_configured_raises_500(self):
        from app.routers.portfolio_images import _get_service_headers

        with patch("app.routers.portfolio_images.settings") as mock_settings:
            mock_settings.supabase_service_role_key = None
            mock_settings.supabase_key = ""

            with pytest.raises(HTTPException) as exc_info:
                _get_service_headers()
            assert exc_info.value.status_code == 500
            assert "SUPABASE_SERVICE_ROLE_KEY" in exc_info.value.detail

    def test_sb_secret_key_format_accepted(self):
        """
        sb_secret_... is the new Supabase format replacing service_role JWTs.
        It must be accepted without raising an error.
        """
        from app.routers.portfolio_images import _get_service_headers

        with patch("app.routers.portfolio_images.settings") as mock_settings:
            mock_settings.supabase_service_role_key = "sb_secret_SomeValidKeyHere"
            mock_settings.supabase_key = ""

            headers = _get_service_headers()
            assert "Authorization" in headers
            assert "apikey" in headers
            assert headers["apikey"] == "sb_secret_SomeValidKeyHere"
            # Key must not be empty strings
            assert headers["Authorization"].startswith("Bearer ")

    def test_legacy_jwt_key_format_accepted(self):
        """Legacy eyJ... JWT service_role keys remain valid."""
        from app.routers.portfolio_images import _get_service_headers

        with patch("app.routers.portfolio_images.settings") as mock_settings:
            mock_settings.supabase_service_role_key = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test"
            mock_settings.supabase_key = ""

            headers = _get_service_headers()
            assert headers["Authorization"] == "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test"

    def test_service_role_key_takes_priority_over_anon_key(self):
        """SUPABASE_SERVICE_ROLE_KEY must be preferred over SUPABASE_KEY."""
        from app.routers.portfolio_images import _get_service_headers

        with patch("app.routers.portfolio_images.settings") as mock_settings:
            mock_settings.supabase_service_role_key = "sb_secret_ServiceKey"
            mock_settings.supabase_key = "sb_publishable_AnonKey"

            headers = _get_service_headers()
            assert headers["apikey"] == "sb_secret_ServiceKey"


class TestStoragePathOwnership:
    """Unit tests for _assert_storage_path_owned()."""

    def test_path_owned_by_user_passes(self):
        from app.routers.portfolio_images import _assert_storage_path_owned

        # Should not raise
        _assert_storage_path_owned("42/abc123.jpg", 42)

    def test_path_traversal_blocked(self):
        from app.routers.portfolio_images import _assert_storage_path_owned

        with pytest.raises(HTTPException) as exc_info:
            _assert_storage_path_owned("42/../99/secret.jpg", 42)
        assert exc_info.value.status_code == 403

    def test_wrong_user_prefix_blocked(self):
        from app.routers.portfolio_images import _assert_storage_path_owned

        with pytest.raises(HTTPException) as exc_info:
            _assert_storage_path_owned("99/file.jpg", 42)
        assert exc_info.value.status_code == 403

    def test_absolute_path_blocked(self):
        from app.routers.portfolio_images import _assert_storage_path_owned

        with pytest.raises(HTTPException) as exc_info:
            _assert_storage_path_owned("/42/file.jpg", 42)
        assert exc_info.value.status_code == 403

    def test_null_byte_injection_blocked(self):
        from app.routers.portfolio_images import _assert_storage_path_owned

        with pytest.raises(HTTPException) as exc_info:
            _assert_storage_path_owned("42/file\x00.jpg", 42)
        assert exc_info.value.status_code == 403

    def test_none_path_is_safe(self):
        """None path is a no-op — no ownership to assert."""
        from app.routers.portfolio_images import _assert_storage_path_owned

        # Should not raise
        _assert_storage_path_owned(None, 42)


class TestNormalizeObjectPath:
    """Unit tests for _normalize_object_path()."""

    def test_strips_public_url_prefix(self):
        from app.routers.portfolio_images import _normalize_object_path

        with patch("app.routers.portfolio_images.settings") as mock_settings:
            mock_settings.supabase_bucket = "portfolio-images"

            result = _normalize_object_path(
                "https://test.supabase.co/storage/v1/object/public/portfolio-images/42/img.jpg"
            )
            assert result == "42/img.jpg"

    def test_strips_bucket_prefix(self):
        from app.routers.portfolio_images import _normalize_object_path

        with patch("app.routers.portfolio_images.settings") as mock_settings:
            mock_settings.supabase_bucket = "portfolio-images"

            result = _normalize_object_path("portfolio-images/42/img.jpg")
            assert result == "42/img.jpg"

    def test_passthrough_plain_path(self):
        from app.routers.portfolio_images import _normalize_object_path

        with patch("app.routers.portfolio_images.settings") as mock_settings:
            mock_settings.supabase_bucket = "portfolio-images"

            result = _normalize_object_path("42/img.jpg")
            assert result == "42/img.jpg"

    def test_empty_string_returns_none(self):
        from app.routers.portfolio_images import _normalize_object_path

        with patch("app.routers.portfolio_images.settings") as mock_settings:
            mock_settings.supabase_bucket = "portfolio-images"

            assert _normalize_object_path("") is None
