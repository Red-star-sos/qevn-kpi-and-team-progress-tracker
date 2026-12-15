"""Fernet encryption for third-party tokens at rest (GitHub OAuth). Ciphertext only ever lives in PostgreSQL."""
from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken

from app.config import is_production


class CryptoConfigError(RuntimeError):
    pass


def _fernet() -> Fernet:
    key = os.getenv("TOKEN_ENCRYPTION_KEY", "").strip()
    if key:
        try:
            return Fernet(key.encode())
        except Exception as exc:  # malformed key
            raise CryptoConfigError("TOKEN_ENCRYPTION_KEY must be a urlsafe-base64 32-byte Fernet key") from exc
    if is_production():
        raise CryptoConfigError("TOKEN_ENCRYPTION_KEY is required in production")
    # Local/dev only: deterministic key so restarts keep working. Never used when QEVN_ENV=production.
    seed = hashlib.sha256(("qevn-local-dev-key|" + os.getenv("JWT_ISSUER", "qevn")).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(seed))


def encrypt_token(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_token(ciphertext: str) -> str | None:
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except (InvalidToken, ValueError):
        return None


def generate_key() -> str:
    return Fernet.generate_key().decode()
