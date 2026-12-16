"""RS256 key handling: multi-key verification (rotation overlap), external IdP JWKS, and a published JWKS for our own signer."""
from __future__ import annotations

import base64
import hashlib
import os
import re
from functools import lru_cache
from typing import Any
from urllib.parse import urljoin

import jwt
from cryptography.hazmat.primitives import serialization
from app.config import is_local

_PEM_RE = re.compile(r"-----BEGIN [A-Z ]*PUBLIC KEY-----.*?-----END [A-Z ]*PUBLIC KEY-----", re.S)


def _b64u(n: int) -> str:
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _normalize_pem(raw: str) -> str:
    v = (raw or "").strip()
    if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
        v = v[1:-1].strip()
    v = v.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\r\n", "\n")
    # Handle single-line PEMs where newlines became spaces (e.g. copied from multi-line inputs)
    m = re.match(r"^(-----BEGIN [A-Z0-9 ]+-----)\s+([A-Za-z0-9+/=\s]+?)\s+(-----END [A-Z0-9 ]+-----)$", v)
    if m and "\n" not in m.group(2):
        body = "".join(m.group(2).split())
        lines = "\n".join(body[i : i + 64] for i in range(0, len(body), 64))
        return f"{m.group(1)}\n{lines}\n{m.group(3)}\n"
    return v


def split_pems(blob: str) -> list[str]:
    return _PEM_RE.findall(_normalize_pem(blob or ""))


@lru_cache(maxsize=32)
def _public_from_pem(pem: str):
    return serialization.load_pem_public_key(pem.encode())


def kid_for_public_pem(pem: str) -> str:
    pub = _public_from_pem(pem).public_numbers()
    return hashlib.sha256(f"{pub.e}:{pub.n}".encode()).hexdigest()[:16]


def public_pem_from_private(private_pem: str) -> str:
    key = serialization.load_pem_private_key(private_pem.encode(), password=None)
    return key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def signing_private_key() -> str | None:
    """Production signer secret. `JWT_PRIVATE_KEY` (preferred) or the legacy `JWT_SIGNING_PRIVATE_KEY`; never read from a mounted dev key in production."""
    for var in ("JWT_PRIVATE_KEY", "JWT_SIGNING_PRIVATE_KEY"):
        v = _normalize_pem(os.getenv(var, ""))
        if v:
            return v
    return None


def configured_public_pems() -> list[str]:
    """Every public key we will accept: current JWT_PUBLIC_KEY (may hold several PEMs), keys derived from our signer, and
    JWT_PREVIOUS_PUBLIC_KEYS kept during a rotation window."""
    pems: list[str] = []
    pems += split_pems(os.getenv("JWT_PUBLIC_KEY", ""))
    priv = signing_private_key()
    if priv:
        try:
            pems.append(public_pem_from_private(priv))
        except Exception:
            pass
    pems += split_pems(os.getenv("JWT_PREVIOUS_PUBLIC_KEYS", ""))
    seen, out = set(), []
    for p in pems:
        k = p.strip()
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def published_jwks() -> dict[str, Any]:
    keys = []
    for pem in configured_public_pems():
        pub = _public_from_pem(pem).public_numbers()
        keys.append({"kty": "RSA", "use": "sig", "alg": "RS256", "kid": kid_for_public_pem(pem), "n": _b64u(pub.n), "e": _b64u(pub.e)})
    return {"keys": keys}


_jwk_clients: dict[str, jwt.PyJWKClient] = {}


def jwks_url() -> str:
    configured_url = os.getenv("JWT_JWKS_URL", "").strip()
    frontend_url = os.getenv("QEVN_FRONTEND_URL", "").strip()
    if is_local() and configured_url:
        return configured_url
    if frontend_url:
        return urljoin(f"{frontend_url.rstrip('/')}/", "api/auth/jwks")
    return configured_url


def verification_keys(token: str) -> list[Any]:
    """Return candidate verification keys for `token`: fast local/static PEM match first, then external JWKS."""
    keys: list[Any] = []
    pems = configured_public_pems()
    try:
        kid = jwt.get_unverified_header(token).get("kid")
    except jwt.PyJWTError:
        kid = None

    exact_pem_match = bool(kid and any(kid_for_public_pem(p) == kid for p in pems))
    ordered = sorted(pems, key=lambda p: 0 if kid and kid_for_public_pem(p) == kid else 1)

    if exact_pem_match:
        for p in ordered:
            keys.append(_public_from_pem(p))
        return keys

    url = jwks_url()
    if url:
        try:
            client = _jwk_clients.setdefault(url, jwt.PyJWKClient(url, cache_keys=True, lifespan=300))
            keys.append(client.get_signing_key_from_jwt(token).key)
        except Exception:
            pass        # Fall back cleanly to configured local/static PEMs when kid belongs to QEVN signer
    for p in ordered:
        keys.append(_public_from_pem(p))
    return keys
