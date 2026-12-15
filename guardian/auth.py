"""Authentication and roles.

Two human levels (as required): USER and ADMIN. The operational agent identity
is BLACKBIRD_OPERATOR and is never a human login.

Tokens are stateless HMAC-signed values, so a redeploy does not lose sessions and
no session table is needed. The secret comes from the environment only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass

ROLE_USER = "USER"
ROLE_ADMIN = "ADMIN"
ROLE_ADMIN_AI = "ADMIN_AI"
ROLE_MANAGER_AI = "MANAGER_AI"
AGENT_IDENTITY = "BLACKBIRD_OPERATOR"

ROLES = (ROLE_USER, ROLE_ADMIN, ROLE_ADMIN_AI, ROLE_MANAGER_AI)

_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1


# ------------------------------------------------------------- passwords
def hash_password(password: str, salt: bytes | None = None) -> str:
    if not password:
        raise ValueError("password must not be empty")
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32
    )
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N, _SCRYPT_R, _SCRYPT_P,
        base64.urlsafe_b64encode(salt).decode().rstrip("="),
        base64.urlsafe_b64encode(digest).decode().rstrip("="),
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = encoded.split("$")
        if scheme != "scrypt":
            return False
        salt = _b64d(salt_b64)
        expected = _b64d(digest_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _b64d(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _b64e(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


# ---------------------------------------------------------------- tokens
@dataclass(frozen=True)
class Principal:
    subject: str
    role: str
    kind: str = "human"  # "human" | "agent"

    @property
    def is_agent(self) -> bool:
        return self.kind == "agent"

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN and not self.is_agent


AGENT_PRINCIPAL = Principal(AGENT_IDENTITY, AGENT_IDENTITY, kind="agent")


def issue_token(secret: str, subject: str, role: str, ttl_s: int = 12 * 3600) -> str:
    if role not in ROLES:
        raise ValueError(f"invalid role: {role}")
    payload = {"sub": subject, "role": role, "exp": int(time.time()) + int(ttl_s)}
    body = _b64e(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    sig = _b64e(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
    return f"v1.{body}.{sig}"


def verify_token(secret: str, token: str) -> Principal | None:
    try:
        version, body, sig = (token or "").split(".")
        if version != "v1":
            return None
        expected = _b64e(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected, sig):
            return None
        payload = json.loads(_b64d(body))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        role = payload.get("role")
        subject = str(payload.get("sub") or "")
        if role not in ROLES or not subject:
            return None
        return Principal(subject=subject, role=role, kind="human")
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


# ------------------------------------------------------------- user table
def parse_users(raw: str) -> dict[str, tuple[str, str]]:
    """Parse GUARDIAN_USERS="user:scrypt$...:ADMIN,user2:scrypt$...:USER".

    A colon-separated triple. The password hash itself has no colon.
    """
    users: dict[str, tuple[str, str]] = {}
    for entry in (raw or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        parts = entry.split(":", 2)
        if len(parts) != 3:
            continue
        username, pwd_hash, role = (p.strip() for p in parts)
        role = role.upper()
        if not username or role not in ROLES or not pwd_hash.startswith("scrypt$"):
            continue
        users[username.lower()] = (pwd_hash, role)
    return users


def authenticate(raw_users: str, username: str, password: str) -> Principal | None:
    record = parse_users(raw_users).get((username or "").strip().lower())
    if not record:
        # Constant-ish work on unknown users to avoid a trivial timing oracle.
        verify_password(password or "x", hash_password("dummy-value"))
        return None
    pwd_hash, role = record
    if not verify_password(password or "", pwd_hash):
        return None
    return Principal(subject=username.strip().lower(), role=role, kind="human")
