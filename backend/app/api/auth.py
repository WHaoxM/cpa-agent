"""Compatibility imports for the existing identity Blueprint."""

from cpa_core.domains.identity.api import (
    account_profile,
    auth_bp,
    change_password,
    csrf_token,
    limiter,
    login,
    logout,
    me,
    notification_preferences,
    register,
    save_notification_preferences,
    update_account_profile,
)

__all__ = [
    "account_profile",
    "auth_bp",
    "change_password",
    "csrf_token",
    "limiter",
    "login",
    "logout",
    "me",
    "notification_preferences",
    "register",
    "save_notification_preferences",
    "update_account_profile",
]
