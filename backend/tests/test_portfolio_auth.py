"""
Tests for portfolio_auth.py — focusing on nullable username crash (Issue #1)
and other nullable field safety in get_or_create_user.
"""
import pytest
from unittest.mock import patch

from app.routers.portfolio_auth import get_or_create_user, get_owned_portfolio
from app.models import User, Portfolio
from fastapi import HTTPException


class TestNullUsernameCrash:
    """
    Regression tests for the AttributeError when user.username is NULL.

    Root cause: `user.username.startswith('user_') or not user.username`
    evaluates left-to-right; .startswith() raises AttributeError on None
    before the None-guard is reached.

    Fix: `not user.username or user.username.startswith('user_')`
    """

    def test_existing_user_null_username_does_not_crash(self, db_session, null_username_user):
        """
        Calling get_or_create_user for an existing user with username=NULL
        and a Clerk claim that includes a username must NOT raise AttributeError.
        """
        claims = {
            "sub": null_username_user.clerk_id,
            "email": "nulluser@example.com",
            "username": "newusername",
        }
        # This would crash before the fix.
        user = get_or_create_user(db_session, claims)
        assert user.id == null_username_user.id
        # The username should now be updated from the Clerk claim.
        assert user.username == "newusername"

    def test_existing_user_null_username_no_claim_username(self, db_session, null_username_user):
        """
        Existing user with NULL username but no username in claims
        should return successfully without updating username.
        """
        claims = {
            "sub": null_username_user.clerk_id,
            "email": "nulluser@example.com",
        }
        user = get_or_create_user(db_session, claims)
        assert user.id == null_username_user.id
        # username remains None (no claim supplied)
        assert user.username is None

    def test_existing_user_user_prefixed_username_gets_replaced(self, db_session):
        """
        A user whose username starts with 'user_' should be eligible for
        replacement when a real username arrives from Clerk claims.
        """
        from app.models import User as UserModel
        u = UserModel(
            clerk_id="clerk_user_prefixed",
            email="userpfx@example.com",
            username="user_abcd1234",
            is_active=True,
            settings={},
        )
        db_session.add(u)
        db_session.commit()

        claims = {
            "sub": "clerk_user_prefixed",
            "email": "userpfx@example.com",
            "username": "realname",
        }
        user = get_or_create_user(db_session, claims)
        assert user.username == "realname"

    def test_existing_user_good_username_not_overwritten(self, db_session, db_user):
        """
        An existing user with a non-prefixed username should NOT have it
        replaced by a Clerk claim username.
        """
        original_username = db_user.username
        claims = {
            "sub": db_user.clerk_id,
            "username": "differentname",
        }
        user = get_or_create_user(db_session, claims)
        # The existing good username is preserved.
        assert user.username == original_username

    def test_new_user_created_with_null_username_in_claims(self, db_session):
        """
        Creating a new user when claims have no username falls back to email prefix.
        """
        claims = {
            "sub": "clerk_new_no_username",
            "email": "noname@example.com",
        }
        user = get_or_create_user(db_session, claims)
        assert user is not None
        # Username is derived from email prefix.
        assert user.username is not None
        assert "noname" in user.username or user.username.startswith("user")

    def test_deactivated_user_raises_403(self, db_session):
        """Inactive users should get HTTP 403."""
        from app.models import User as UserModel
        u = UserModel(
            clerk_id="clerk_inactive",
            email="inactive@example.com",
            username="inactive_user",
            is_active=False,
            settings={},
        )
        db_session.add(u)
        db_session.commit()

        claims = {"sub": "clerk_inactive"}
        with pytest.raises(HTTPException) as exc_info:
            get_or_create_user(db_session, claims)
        assert exc_info.value.status_code == 403

    def test_missing_sub_raises_401(self, db_session):
        """Claims without 'sub' must raise HTTP 401."""
        with pytest.raises(HTTPException) as exc_info:
            get_or_create_user(db_session, {})
        assert exc_info.value.status_code == 401

    def test_get_owned_portfolio_not_found_raises_404(self, db_session, db_user):
        """Requesting a non-existent portfolio raises 404."""
        with pytest.raises(HTTPException) as exc_info:
            get_owned_portfolio(db_session, 99999, db_user.id)
        assert exc_info.value.status_code == 404

    def test_get_owned_portfolio_wrong_user_raises_404(self, db_session, db_portfolio, db_user):
        """Requesting another user's portfolio raises 404 (not 403) to avoid enumeration."""
        with pytest.raises(HTTPException) as exc_info:
            get_owned_portfolio(db_session, db_portfolio.id, db_user.id + 999)
        assert exc_info.value.status_code == 404
