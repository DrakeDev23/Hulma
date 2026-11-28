"""
Tests for app/security.py — JWT validation, audience checks, expiry, and config.
"""
import time
import json
import pytest
from unittest.mock import patch, MagicMock
from fastapi import HTTPException

# Ensure test env is in place before importing security
import os
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("ALLOW_DEV_TOKENS", "true")
os.environ.setdefault("CLERK_ISSUER", "https://test.clerk.accounts.dev")
os.environ.setdefault("CLERK_JWKS_URL", "https://test.clerk.accounts.dev/.well-known/jwks.json")
os.environ.setdefault("CLERK_AUDIENCE", "")
os.environ.setdefault("ALLOWED_ORIGINS", "http://localhost:5173")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:5173")

from app.security import verify_clerk_jwt, validate_auth_config, get_clerk_jwks


class TestDevTokens:
    """
    Dev tokens (dev_token_<sub>) are only accepted when ALLOW_DEV_TOKENS=true
    and APP_ENV is a local/dev value.
    """

    def test_valid_dev_token_accepted(self):
        with patch("app.security.settings") as mock_settings:
            mock_settings.app_env = "development"
            mock_settings.allow_dev_tokens = True
            mock_settings.clerk_issuer = "https://test.clerk.accounts.dev"
            mock_settings.clerk_jwks_url = "https://test.clerk.accounts.dev/.well-known/jwks.json"
            mock_settings.allowed_origins = "http://localhost:5173"
            mock_settings.cors_origins = "http://localhost:5173"
            mock_settings.cors_origin_regex = None
            mock_settings.clerk_audience = ""
            mock_settings.require_clerk_audience = False

            claims = verify_clerk_jwt("dev_token_user123")
            assert claims["sub"] == "user123"
            assert claims["azp"] == "http://localhost:5173"

    def test_dev_token_rejected_when_disabled(self):
        with patch("app.security.settings") as mock_settings:
            mock_settings.app_env = "development"
            mock_settings.allow_dev_tokens = False

            with pytest.raises(HTTPException) as exc_info:
                verify_clerk_jwt("dev_token_user123")
            assert exc_info.value.status_code == 401

    def test_dev_token_rejected_in_production(self):
        with patch("app.security.settings") as mock_settings:
            mock_settings.app_env = "production"
            mock_settings.allow_dev_tokens = True  # Even if set True, prod blocks it

            with pytest.raises(HTTPException) as exc_info:
                verify_clerk_jwt("dev_token_user123")
            assert exc_info.value.status_code == 401

    def test_dev_token_with_suspicious_sub_rejected(self):
        """Dev token sub must not contain path characters."""
        with patch("app.security.settings") as mock_settings:
            mock_settings.app_env = "development"
            mock_settings.allow_dev_tokens = True

            with pytest.raises(HTTPException) as exc_info:
                verify_clerk_jwt("dev_token_../../etc/passwd")
            assert exc_info.value.status_code == 401


class TestJwtValidation:
    """
    Test JWT signature, expiry, issuer, and audience validation paths.
    Uses mocked JWKS and jwt.decode to avoid needing real Clerk keys.
    """

    def test_missing_bearer_credentials_raises_401(self):
        """get_current_user raises 401 when no credentials are provided."""
        from app.security import get_current_user
        from fastapi.security import HTTPAuthorizationCredentials
        from fastapi import Request
        from unittest.mock import MagicMock

        mock_request = MagicMock(spec=Request)
        with pytest.raises(HTTPException) as exc_info:
            get_current_user(mock_request, None)
        assert exc_info.value.status_code == 401

    def test_expired_token_raises_401(self):
        """An expired JWT raises HTTP 401."""
        import jwt as pyjwt

        with patch("app.security.settings") as mock_settings, \
             patch("app.security.get_clerk_jwks") as mock_jwks:
            mock_settings.app_env = "development"
            mock_settings.allow_dev_tokens = False
            mock_settings.clerk_issuer = "https://test.clerk.accounts.dev"
            mock_settings.clerk_jwks_url = "https://test.clerk.accounts.dev/.well-known/jwks.json"
            mock_settings.clerk_audience = ""
            mock_settings.require_clerk_audience = False
            mock_settings.allowed_origins = "http://localhost:5173"
            mock_settings.cors_origins = "http://localhost:5173"
            mock_settings.cors_origin_regex = None

            # Provide a fake JWKS with a known key
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.hazmat.backends import default_backend
            private_key = rsa.generate_private_key(
                public_exponent=65537,
                key_size=2048,
                backend=default_backend(),
            )
            public_key = private_key.public_key()

            # Build an expired token
            payload = {
                "sub": "user_123",
                "iss": "https://test.clerk.accounts.dev",
                "azp": "http://localhost:5173",
                "iat": int(time.time()) - 7200,
                "exp": int(time.time()) - 3600,  # already expired
            }
            token = pyjwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "test-key-id"})

            from jwt import PyJWK
            fake_jwk = PyJWK.from_dict({
                "kty": "RSA",
                "kid": "test-key-id",
                "use": "sig",
                "n": _int_to_base64url(public_key.public_numbers().n),
                "e": _int_to_base64url(public_key.public_numbers().e),
                "alg": "RS256",
            })
            mock_jwks.return_value = [{"kid": "test-key-id", "kty": "RSA", "alg": "RS256"}]

            with patch("app.security.PyJWK.from_dict", return_value=fake_jwk):
                with pytest.raises(HTTPException) as exc_info:
                    verify_clerk_jwt(token)
                assert exc_info.value.status_code == 401

    def test_invalid_audience_raises_401(self):
        """
        When CLERK_AUDIENCE is set and the token's aud doesn't match,
        verify_clerk_jwt must raise HTTP 401.
        """
        import jwt as pyjwt
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.backends import default_backend

        private_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
            backend=default_backend(),
        )
        public_key = private_key.public_key()

        payload = {
            "sub": "user_123",
            "iss": "https://test.clerk.accounts.dev",
            "azp": "http://localhost:5173",
            "aud": "wrong-audience",
            "iat": int(time.time()) - 60,
            "exp": int(time.time()) + 3600,
        }
        token = pyjwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "aud-test-key"})

        from jwt import PyJWK
        fake_jwk = PyJWK.from_dict({
            "kty": "RSA",
            "kid": "aud-test-key",
            "use": "sig",
            "n": _int_to_base64url(public_key.public_numbers().n),
            "e": _int_to_base64url(public_key.public_numbers().e),
            "alg": "RS256",
        })

        with patch("app.security.settings") as mock_settings, \
             patch("app.security.get_clerk_jwks") as mock_jwks, \
             patch("app.security.PyJWK.from_dict", return_value=fake_jwk):
            mock_settings.app_env = "development"
            mock_settings.allow_dev_tokens = False
            mock_settings.clerk_issuer = "https://test.clerk.accounts.dev"
            mock_settings.clerk_jwks_url = "https://test.clerk.accounts.dev/.well-known/jwks.json"
            mock_settings.clerk_audience = "expected-audience"  # mismatch
            mock_settings.require_clerk_audience = True
            mock_settings.allowed_origins = "http://localhost:5173"
            mock_settings.cors_origins = "http://localhost:5173"
            mock_settings.cors_origin_regex = None

            mock_jwks.return_value = [{"kid": "aud-test-key"}]

            with pytest.raises(HTTPException) as exc_info:
                verify_clerk_jwt(token)
            assert exc_info.value.status_code == 401

    def test_jwks_fetch_failure_raises_503(self):
        """
        When the JWKS endpoint is unreachable, verify_clerk_jwt raises HTTP 503.
        """
        import httpx

        with patch("app.security.settings") as mock_settings, \
             patch("app.security.get_clerk_jwks") as mock_jwks:
            mock_settings.app_env = "development"
            mock_settings.allow_dev_tokens = False
            mock_settings.clerk_jwks_url = "https://test.clerk.accounts.dev/.well-known/jwks.json"
            mock_settings.clerk_issuer = "https://test.clerk.accounts.dev"

            mock_jwks.side_effect = HTTPException(
                status_code=503, detail="Authentication service temporarily unavailable"
            )

            # Provide a header that looks like a JWT (not a dev_token) to reach the JWKS path
            fake_token = "eyJhbGciOiJSUzI1NiIsImtpZCI6ImZha2UifQ.eyJzdWIiOiJ0ZXN0In0.fake"
            with pytest.raises(HTTPException) as exc_info:
                verify_clerk_jwt(fake_token)
            assert exc_info.value.status_code == 503


class TestValidateAuthConfig:
    """Tests for the startup config validation."""

    def test_suspicious_audience_logs_warning(self, caplog):
        """CLERK_AUDIENCE containing '=' triggers a startup warning."""
        import logging
        with patch("app.security.settings") as mock_settings:
            mock_settings.app_env = "development"
            mock_settings.clerk_audience = "hulma=api"
            mock_settings.clerk_issuer = "https://test.clerk.accounts.dev"
            mock_settings.clerk_jwks_url = "https://test.clerk.accounts.dev/.well-known/jwks.json"
            mock_settings.allowed_origins = "http://localhost:5173"
            mock_settings.require_clerk_audience = False
            mock_settings.secret_key = "a" * 32
            mock_settings.debug = False
            mock_settings.allow_dev_tokens = False

            with caplog.at_level(logging.WARNING, logger="app.security"):
                validate_auth_config()

        assert any("CLERK_AUDIENCE" in r.message and "=" in r.message for r in caplog.records), \
            "Expected a warning about suspicious CLERK_AUDIENCE value"

    def test_production_missing_clerk_issuer_raises(self):
        """Production startup fails if CLERK_ISSUER is missing."""
        with patch("app.security.settings") as mock_settings:
            mock_settings.app_env = "production"
            mock_settings.clerk_audience = ""
            mock_settings.clerk_issuer = ""
            mock_settings.clerk_jwks_url = "https://test.clerk.accounts.dev/.well-known/jwks.json"
            mock_settings.allowed_origins = "https://example.com"
            mock_settings.require_clerk_audience = False
            mock_settings.secret_key = "a" * 32
            mock_settings.debug = False
            mock_settings.allow_dev_tokens = False

            with pytest.raises(RuntimeError, match="CLERK_ISSUER"):
                validate_auth_config()

    def test_production_debug_true_raises(self):
        """Production startup fails if DEBUG=true."""
        with patch("app.security.settings") as mock_settings:
            mock_settings.app_env = "production"
            mock_settings.clerk_audience = ""
            mock_settings.clerk_issuer = "https://test.clerk.accounts.dev"
            mock_settings.clerk_jwks_url = "https://test.clerk.accounts.dev/.well-known/jwks.json"
            mock_settings.allowed_origins = "https://example.com"
            mock_settings.require_clerk_audience = False
            mock_settings.secret_key = "a" * 64
            mock_settings.debug = True  # problem
            mock_settings.allow_dev_tokens = False

            with pytest.raises(RuntimeError, match="DEBUG"):
                validate_auth_config()

    def test_production_weak_secret_raises(self):
        """Production startup fails if SECRET_KEY is weak."""
        with patch("app.security.settings") as mock_settings:
            mock_settings.app_env = "production"
            mock_settings.clerk_audience = ""
            mock_settings.clerk_issuer = "https://test.clerk.accounts.dev"
            mock_settings.clerk_jwks_url = "https://test.clerk.accounts.dev/.well-known/jwks.json"
            mock_settings.allowed_origins = "https://example.com"
            mock_settings.require_clerk_audience = False
            mock_settings.secret_key = "changeme"
            mock_settings.debug = False
            mock_settings.allow_dev_tokens = False

            with pytest.raises(RuntimeError, match="SECRET_KEY"):
                validate_auth_config()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _int_to_base64url(n: int) -> str:
    """Convert a large integer to URL-safe base64 without padding (JWK format)."""
    import base64
    byte_length = (n.bit_length() + 7) // 8
    b = n.to_bytes(byte_length, "big")
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")
