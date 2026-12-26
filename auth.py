"""Authentication and session management for Campus OS.

Uses PBKDF2-HMAC-SHA256 with per-user salts and SHA-256 hashed opaque session tokens
stored in SQLite. Raw tokens are sent only via HttpOnly SameSite=Lax cookies.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from db import create_default_profile, new_id, utc_now_iso

SESSION_COOKIE_NAME = "campus_os_session"
SESSION_DAYS = 14
PBKDF2_ITERATIONS = 180_000
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return dk.hex(), salt.hex()


def verify_password(password: str, stored_hash: str, salt_hex: str) -> bool:
    computed, _ = hash_password(password, salt_hex)
    return hmac.compare_digest(computed, stored_hash)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn: Any, user_id: str) -> tuple[str, str]:
    raw_token = secrets.token_urlsafe(32)
    token_digest = hash_token(raw_token)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=SESSION_DAYS)
    conn.execute(
        "INSERT INTO sessions (id, user_id, token_hash, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
        (new_id("sess"), user_id, token_digest, now.replace(microsecond=0).isoformat(), expires.replace(microsecond=0).isoformat()),
    )
    return raw_token, expires.replace(microsecond=0).isoformat()


def register_user(conn: Any, name: str, email: str, password: str) -> tuple[dict[str, Any], str]:
    clean_name = (name or "").strip()
    clean_email = (email or "").strip().lower()
    if len(clean_name) < 2:
        raise ValueError("Please enter your full name (at least 2 characters).")
    if not EMAIL_RE.match(clean_email):
        raise ValueError("Please enter a valid email address.")
    if len(password or "") < 6:
        raise ValueError("Password must be at least 6 characters.")

    existing = conn.execute("SELECT id FROM users WHERE email = ?", (clean_email,)).fetchone()
    if existing:
        raise ValueError("An account with this email already exists.")

    user_id = new_id("usr")
    pw_hash, pw_salt = hash_password(password)
    created_at = utc_now_iso()
    conn.execute(
        "INSERT INTO users (id, email, name, password_hash, password_salt, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, clean_email, clean_name, pw_hash, pw_salt, created_at),
    )
    create_default_profile(conn, user_id)
    raw_token, _ = create_session(conn, user_id)
    return {"id": user_id, "email": clean_email, "name": clean_name, "created_at": created_at}, raw_token


def login_user(conn: Any, email: str, password: str) -> tuple[dict[str, Any], str]:
    clean_email = (email or "").strip().lower()
    row = conn.execute(
        "SELECT id, email, name, password_hash, password_salt, created_at FROM users WHERE email = ?",
        (clean_email,),
    ).fetchone()
    if not row or not verify_password(password or "", row["password_hash"], row["password_salt"]):
        raise ValueError("Invalid email or password.")
    raw_token, _ = create_session(conn, row["id"])
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "created_at": row["created_at"],
    }, raw_token


def get_user_by_token(conn: Any, raw_token: str | None) -> dict[str, Any] | None:
    if not raw_token:
        return None
    digest = hash_token(raw_token)
    row = conn.execute(
        """
        SELECT u.id, u.email, u.name, u.created_at, s.expires_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ?
        """,
        (digest,),
    ).fetchone()
    if not row:
        return None
    try:
        exp = datetime.fromisoformat(row["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
            return None
    except Exception:
        return None
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "created_at": row["created_at"],
    }


def delete_session(conn: Any, raw_token: str | None) -> None:
    if not raw_token:
        return
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(raw_token),))


def make_session_cookie(raw_token: str, max_age: int = SESSION_DAYS * 86400) -> str:
    return f"{SESSION_COOKIE_NAME}={raw_token}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax"


def clear_session_cookie() -> str:
    return f"{SESSION_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
