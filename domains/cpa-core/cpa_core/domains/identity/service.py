"""Identity persistence and policy, independent of Flask request and host wiring."""

from __future__ import annotations

import re
from datetime import datetime

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError, VerificationError
from sqlalchemy import text


USERNAME_PATTERN = re.compile(r"[A-Za-z0-9_.-]{3,50}\Z")
PROFILE_COLUMNS = ("name", "email", "phone", "signature")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+\Z")
_PHONE = re.compile(r"[0-9+() .-]{3,20}\Z")
_HASHER = PasswordHasher()
_DUMMY_HASH = _HASHER.hash("never-a-valid-account-password")
_PROFILE_FIELDS = (
    "id,username,name,email,phone,signature,role,status,created_at,"
    "last_login_at,profile_revision,"
    "CASE WHEN password_hash IS NOT NULL THEN 'account_password' ELSE NULL END AS auth_method "
)
_PREFERENCE_FIELDS = "email_preference,system_preference,sms_preference,revision "


def _verified_password(password_hash, password: str) -> bool:
    try:
        return _HASHER.verify(password_hash, password)
    except (InvalidHashError, VerifyMismatchError, VerificationError):
        return False


def profile_value(field: str, value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("个人资料格式不正确")
    value = value.strip()
    if not value:
        return None
    limits = {"name": 100, "email": 100, "phone": 20, "signature": 255}
    if len(value) > limits[field]:
        raise ValueError("个人资料长度超出限制")
    if field == "email" and not _EMAIL.fullmatch(value):
        raise ValueError("邮箱格式不正确")
    if field == "phone" and (
        not _PHONE.fullmatch(value) or not any(character.isdigit() for character in value)
    ):
        raise ValueError("手机号格式不正确")
    return value


class IdentityService:
    def __init__(self, mysql_factory):
        self._mysql_factory = mysql_factory

    def account_row(self, *, username: str | None = None, user_id: str | None = None):
        mysql = self._mysql_factory()
        select = "SELECT id, username, password_hash, name, role, status, auth_epoch FROM user_account "
        if username is not None:
            return mysql.execute_single(select + "WHERE username = :value LIMIT 1", {"value": username})
        return mysql.execute_single(select + "WHERE id = :value LIMIT 1", {"value": user_id})

    def create_account(self, account_id, username, password, name, *, role):
        self._mysql_factory().execute_write(
            "INSERT INTO user_account (id, username, password_hash, name, role, status, "
            "created_at, updated_at) VALUES (:id, :username, :password_hash, :name, "
            ":role, 'active', NOW(), NOW())",
            {"id": account_id, "username": username, "password_hash": _HASHER.hash(password),
             "name": name, "role": role},
        )

    def authenticate(self, username, password):
        row = self.account_row(username=username)
        valid = _verified_password(row["password_hash"] if row else _DUMMY_HASH, password)
        return row if valid and row is not None and row["status"] == "active" else None

    def record_login(self, account_id, ip):
        self._mysql_factory().execute_write(
            "UPDATE user_account SET last_login_at = :when, last_login_ip = :ip WHERE id = :id",
            {"when": datetime.now(), "ip": ip, "id": account_id},
        )

    def change_password(self, account_id, expected_epoch, old_password, new_password):
        with self._mysql_factory().engine.begin() as conn:
            row = conn.execute(text(
                "SELECT password_hash,status,auth_epoch FROM user_account WHERE id=:id FOR UPDATE"
            ), {"id": account_id}).mappings().first()
            if (row is None or row["status"] != "active" or type(expected_epoch) is not int
                    or row["auth_epoch"] != expected_epoch):
                return "expired"
            if not _verified_password(row["password_hash"], old_password):
                return "wrong_password"
            if old_password == new_password:
                return "same_password"
            new_hash = _HASHER.hash(new_password)
            updated = conn.execute(text(
                "UPDATE user_account SET password_hash=:hash,updated_at=NOW() "
                "WHERE id=:id AND auth_epoch=:epoch"
            ), {"hash": new_hash, "id": account_id, "epoch": expected_epoch})
            if updated.rowcount != 1:
                raise RuntimeError("密码更新未通过版本核对")
            saved = conn.execute(text(
                "SELECT password_hash,auth_epoch FROM user_account WHERE id=:id"
            ), {"id": account_id}).mappings().one()
            if saved["password_hash"] != new_hash or saved["auth_epoch"] != expected_epoch + 1:
                raise RuntimeError("密码更新未通过事务内回读")
        return "saved"

    def get_profile(self, account_id):
        return self._mysql_factory().execute_single(
            "SELECT " + _PROFILE_FIELDS + "FROM user_account WHERE id=:id LIMIT 1", {"id": account_id}
        )

    @staticmethod
    def _profile_row(connection, account_id, *, lock=False):
        suffix = " FOR UPDATE" if lock else ""
        return connection.execute(text(
            "SELECT " + _PROFILE_FIELDS + "FROM user_account WHERE id=:id" + suffix
        ), {"id": account_id}).mappings().first()

    def save_profile(self, account_id, expected_revision, fields):
        with self._mysql_factory().engine.begin() as connection:
            row = self._profile_row(connection, account_id, lock=True)
            if row is None or row["status"] != "active":
                return "expired", None
            if int(row["profile_revision"]) != expected_revision:
                return "stale", row
            values = {field: fields.get(field, row[field]) for field in PROFILE_COLUMNS}
            result = connection.execute(text(
                "UPDATE user_account SET name=:name,email=:email,phone=:phone,"
                "signature=:signature,profile_revision=profile_revision+1,updated_at=NOW() "
                "WHERE id=:id AND profile_revision=:revision"
            ), {**values, "id": account_id, "revision": expected_revision})
            if result.rowcount != 1:
                return "stale", None
            saved = self._profile_row(connection, account_id)
            if saved is None:
                raise RuntimeError("Updated account profile could not be read back")
        return "saved", saved

    def get_preferences(self, account_id):
        return self._mysql_factory().execute_single(
            "SELECT " + _PREFERENCE_FIELDS + "FROM user_account_notification_preference WHERE user_id=:id LIMIT 1",
            {"id": account_id},
        )

    def save_preferences(self, account_id, expected_revision, preferences):
        query = "SELECT " + _PREFERENCE_FIELDS + "FROM user_account_notification_preference WHERE user_id=:id"
        with self._mysql_factory().engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO user_account_notification_preference (user_id,revision) "
                "VALUES (:id,0) ON DUPLICATE KEY UPDATE user_id=VALUES(user_id)"
            ), {"id": account_id})
            row = connection.execute(text(query + " FOR UPDATE"), {"id": account_id}).mappings().first()
            if row is None:
                raise RuntimeError("Account preferences row could not be created")
            if int(row["revision"]) != expected_revision:
                return "stale", row
            result = connection.execute(text(
                "UPDATE user_account_notification_preference SET "
                "email_preference=:email,system_preference=:system,sms_preference=:sms,"
                "revision=revision+1,updated_at=NOW(6) WHERE user_id=:id AND revision=:revision"
            ), {"email": preferences["email"], "system": preferences["system"],
                "sms": preferences["sms"], "id": account_id, "revision": expected_revision})
            if result.rowcount != 1:
                return "stale", row
            saved = connection.execute(text(query), {"id": account_id}).mappings().first()
            if saved is None:
                raise RuntimeError("Saved preferences could not be read back")
        return "saved", saved

    def patch_legacy_account(self, account_id, fields):
        """Keep legacy account writes distinct from optional portrait syncing."""
        mysql = self._mysql_factory()
        account = mysql.execute("SELECT id FROM user_account WHERE id = :id LIMIT 1", {"id": account_id})
        if not account:
            return "missing", {}
        fields = {key: fields[key] for key in (*PROFILE_COLUMNS, "avatar") if fields.get(key) is not None}
        if not fields:
            return "empty", {}
        sets = ", ".join(f"{key} = :{key}" for key in fields)
        mysql.execute_write(
            f"UPDATE user_account SET {sets}, updated_at = NOW() WHERE id = :id", {**fields, "id": account_id}
        )
        return "saved", fields

    def legacy_account_profile(self, account_id):
        return self._mysql_factory().execute(
            "SELECT id, name, email, phone, avatar, signature, role, updated_at FROM user_account WHERE id = :id",
            {"id": account_id},
        )[0]
