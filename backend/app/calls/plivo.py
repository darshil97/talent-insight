"""The small part of Plivo this app uses: place and end a call, answer it, check its signature."""

import base64
import hashlib
import hmac
import logging
from collections.abc import Mapping
from xml.sax.saxutils import escape

import httpx

logger = logging.getLogger(__name__)
API_URL = "https://api.plivo.com/v1/Account"
RING_SECONDS = 40
_TIMEOUT_SECONDS = 15
MULAW = "audio/x-mulaw"
RATE = 8000


class CallFailure(Exception):
    """Plivo refused or could not be reached; carries a safe code, never the number."""


def configured(settings) -> bool:
    return bool(settings.plivo_auth_id and settings.plivo_auth_token and settings.plivo_from_number)


async def _send(settings, method: str, path: str, transport, **kwargs) -> httpx.Response:
    try:
        async with httpx.AsyncClient(
            timeout=_TIMEOUT_SECONDS,
            transport=transport,
            follow_redirects=False,
            auth=(settings.plivo_auth_id, settings.plivo_auth_token.get_secret_value()),
        ) as client:
            return await client.request(
                method, f"{API_URL}/{settings.plivo_auth_id}/Call/{path}", **kwargs
            )
    except httpx.HTTPError as exc:
        # Messages can include request details; log the class only.
        logger.warning("Plivo request failed with %s", type(exc).__name__)
        raise CallFailure("unreachable") from None


async def place_call(settings, phone: str, url: str, limit_seconds: int, transport=None) -> None:
    response = await _send(
        settings,
        "POST",
        "",
        transport,
        json={
            "from": settings.plivo_from_number.removeprefix("+"),
            "to": phone.removeprefix("+"),
            "answer_url": f"{url}/answer",
            "answer_method": "POST",
            "hangup_url": f"{url}/hangup",
            "hangup_method": "POST",
            "ring_timeout": RING_SECONDS,
            "time_limit": limit_seconds,
        },
    )
    if response.status_code != 201:
        logger.warning("Plivo refused a call with HTTP %d", response.status_code)
        raise CallFailure("refused")


async def hang_up(settings, call_uuid: str, transport=None) -> None:
    """Best effort: closing the audio stream already ends the call."""
    try:
        await _send(settings, "DELETE", f"{call_uuid}/", transport)
    except CallFailure:
        pass


def stream_xml(stream_url: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Stream bidirectional="true" keepCallAlive="true" contentType="{MULAW};rate={RATE}">'
        f"{escape(stream_url)}</Stream></Response>"
    )


HANGUP_XML = '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>'


def _digest(token: str, message: str) -> bytes:
    return base64.b64encode(hmac.new(token.encode(), message.encode(), hashlib.sha256).digest())


def valid_signature(
    settings, urls: list[str], headers: Mapping[str, str], form: Mapping[str, str] | None = None
) -> bool:
    """Signature V3: base64 HMAC-SHA256 of URL, sorted form values and nonce, joined with a dot.

    `urls` lists the forms one address can be signed in; each still needs the account's token.
    """
    nonce = headers.get("x-plivo-signature-v3-nonce", "")
    sent = headers.get("x-plivo-signature-v3", "").encode("ascii", "replace").split(b",")
    if not nonce:
        return False
    body = "?" + "".join(f"{key}{form[key]}" for key in sorted(form)) if form else ""
    token = settings.plivo_auth_token.get_secret_value()
    expected = [_digest(token, f"{url}{body}.{nonce}") for url in urls]
    return any(hmac.compare_digest(one, two.strip()) for one in expected for two in sent)
