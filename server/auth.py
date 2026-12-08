"""Account registration, login and token lookup.

Passwords are never stored. Each user gets a random 16-byte salt and we keep
scrypt(password, salt). Logging in recomputes the hash and compares it in
constant time.
"""

import asyncio
import hashlib
import hmac
import os
import re
import secrets

from .storage import Storage

USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,20}$")
MIN_PASSWORD_LEN = 4

_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


class AuthError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT)


def normalize_username(raw: str) -> str:
    return (raw or "").strip().lower()


def bearer_token(headers) -> str | None:
    header = headers.get("Authorization", "")
    return header[7:] if header.startswith("Bearer ") else None


class Accounts:
    def __init__(self, storage: Storage):
        self.storage = storage

    async def register(self, username: str, password: str) -> str:
        username = normalize_username(username)
        if not USERNAME_RE.fullmatch(username):
            raise AuthError("bad_username", "Username must be 3-20 characters: letters, digits, _ . -")
        if len(password or "") < MIN_PASSWORD_LEN:
            raise AuthError("weak_password", f"Password must be at least {MIN_PASSWORD_LEN} characters")
        salt = os.urandom(16)
        digest = await _off_loop(hash_password, password, salt)
        if not self.storage.create_user(username, salt, digest):
            raise AuthError("username_taken", "That username is already taken")
        return self._issue_token(username)

    async def login(self, username: str, password: str) -> str:
        username = normalize_username(username)
        stored = self.storage.credentials(username)
        if stored is None:
            raise AuthError("bad_credentials", "Wrong username or password")
        salt, expected = stored
        digest = await _off_loop(hash_password, password or "", salt)
        if not hmac.compare_digest(digest, expected):
            raise AuthError("bad_credentials", "Wrong username or password")
        return self._issue_token(username)

    def user_for(self, token: str | None) -> str | None:
        if not token:
            return None
        return self.storage.user_for_token(token)

    def logout(self, token: str) -> None:
        self.storage.delete_token(token)

    def _issue_token(self, username: str) -> str:
        token = secrets.token_urlsafe(24)
        self.storage.save_token(token, username)
        return token


async def _off_loop(fn, *args):
    # scrypt takes tens of milliseconds on purpose; keep it off the event loop
    # so chat traffic is not stalled while someone logs in.
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)
