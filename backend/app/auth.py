"""Who is calling: verified Neon Auth tokens. A valid token identifies a person, nothing more."""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlsplit

import httpx
import jwt
from fastapi import Depends, HTTPException, Request

logger = logging.getLogger(__name__)
MAX_TOKEN_CHARACTERS = 4096
KEYS_TTL_SECONDS = 3600
# An unknown key ID refetches the keys, but forged tokens must not cause a fetch each.
KEYS_RETRY_SECONDS = 30


@dataclass(frozen=True)
class Account:
    user_id: str
    email: str
    name: str
    is_admin: bool


class KeyStore:
    """Neon Auth's public signing keys, cached per process."""

    def __init__(self, base_url: str | None):
        self.base_url = base_url
        self.transport: httpx.AsyncBaseTransport | None = None
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched = self._tried = float("-inf")
        self._lock = asyncio.Lock()

    async def get(self, key_id: str) -> jwt.PyJWK | None:
        async with self._lock:
            now = time.monotonic()
            stale = key_id not in self._keys or now - self._fetched > KEYS_TTL_SECONDS
            if stale and now - self._tried > KEYS_RETRY_SECONDS:
                self._tried = now
                try:
                    self._keys = await self._fetch()
                    self._fetched = now
                except (httpx.HTTPError, ValueError, KeyError, TypeError, jwt.PyJWTError) as exc:
                    logger.warning("Sign-in keys could not be loaded (%s)", type(exc).__name__)
                    if not self._keys:
                        # Allow the next request to try again instead of refusing valid users.
                        self._tried = float("-inf")
                        raise HTTPException(503) from None
            return self._keys.get(key_id)

    async def _fetch(self) -> dict[str, jwt.PyJWK]:
        async with httpx.AsyncClient(transport=self.transport, timeout=10) as client:
            response = await client.get(f"{self.base_url}/.well-known/jwks.json")
            response.raise_for_status()
        return {
            key["kid"]: jwt.PyJWK.from_dict(key, algorithm="EdDSA")
            for key in response.json()["keys"]
            if key.get("kty") == "OKP" and key.get("crv") == "Ed25519"
        }


def _unauthenticated() -> HTTPException:
    return HTTPException(401, headers={"WWW-Authenticate": "Bearer"})


async def current_account(request: Request) -> Account:
    settings = request.app.state.settings
    if settings.neon_auth_base_url is None:
        raise HTTPException(503)
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > MAX_TOKEN_CHARACTERS:
        raise _unauthenticated()
    parts = urlsplit(settings.neon_auth_base_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    try:
        key_id = jwt.get_unverified_header(token).get("kid")
        key = await request.app.state.auth_keys.get(key_id) if isinstance(key_id, str) else None
        if key is None:
            raise _unauthenticated()
        claims = jwt.decode(
            token,
            key,
            algorithms=["EdDSA"],
            issuer=origin,
            audience=origin,
            leeway=30,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError:
        raise _unauthenticated() from None
    user_id, email, name = claims["sub"], claims.get("email"), claims.get("name")
    # Admin rights follow the email, so an unverified address must never count.
    if (
        not isinstance(email, str)
        or claims.get("emailVerified") is not True
        or claims.get("banned") is True
        or not 0 < len(user_id) <= 64
        or not 0 < len(email) <= 254
    ):
        raise HTTPException(403)
    email = email.lower()
    return Account(
        user_id=user_id,
        email=email,
        name=(name if isinstance(name, str) else "").strip()[:80] or email,
        is_admin=email in settings.admin_emails,
    )


CurrentAccount = Annotated[Account, Depends(current_account)]


async def admin_account(account: CurrentAccount) -> Account:
    if not account.is_admin:
        raise HTTPException(403)
    return account


AdminAccount = Annotated[Account, Depends(admin_account)]
