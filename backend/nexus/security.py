"""Key generation and hashing, admin tokens, refund confirmation tokens."""
import hashlib
import hmac
import secrets
import time

import jwt

from .config import get_settings


def new_api_key(prefix: str = "tmt_live_") -> str:
    return prefix + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    """Keyed SHA-256. API keys carry 256 bits of randomness, so a slow password hash adds latency and no safety."""
    return hmac.new(get_settings().key_pepper.encode(), key.encode(), hashlib.sha256).hexdigest()


def display_prefix(key: str) -> str:
    return key[:13] + "…" + key[-4:]


def issue_session(subject: str, role: str, ttl_s: int = 12 * 3600) -> str:
    now = int(time.time())
    return jwt.encode({"sub": subject, "role": role, "iat": now, "exp": now + ttl_s, "aud": "nexus-admin"}, get_settings().jwt_secret, "HS256")


def read_session(token: str) -> dict | None:
    try:
        return jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"], audience="nexus-admin")
    except jwt.PyJWTError:
        return None


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
