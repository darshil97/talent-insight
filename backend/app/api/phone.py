"""Plivo's side of a phone call: answer and hang-up webhooks and the audio WebSocket.

Every request needs the call's random token and a valid Plivo signature.
"""

import asyncio
import logging
from typing import Annotated
from urllib.parse import parse_qsl

from fastapi import APIRouter, HTTPException, Path, Request, Response, WebSocket
from starlette.requests import HTTPConnection

from app.calls import plivo
from app.calls.bridge import Bridge
from app.calls.dialer import PhoneCall

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/phone/calls", include_in_schema=False)
Token = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{43}$")]
MAX_FORM_BYTES = 16_384
START_SECONDS = 10
XML = "application/xml"


def _urls(connection: HTTPConnection) -> list[str]:
    """The public address, not the proxied one; a stream may be signed as wss or https."""
    base = connection.app.state.settings.voice_public_api_url
    url = f"{base}{connection.url.path}"
    if connection.scope["type"] == "websocket":
        return [url.replace("https://", "wss://", 1), url]
    return [url]


def _check(connection: HTTPConnection, form: dict | None = None) -> None:
    dialer = connection.app.state.dialer
    if not dialer.ready or not plivo.valid_signature(
        dialer.settings, _urls(connection), connection.headers, form
    ):
        logger.warning("Phone webhook refused: bad signature")
        raise HTTPException(403)


def _call(connection: HTTPConnection, token: str, form: dict | None = None) -> PhoneCall:
    _check(connection, form)
    call = connection.app.state.dialer.find(token)
    if call is None:
        raise HTTPException(404)
    return call


async def _form(request: Request) -> dict[str, str]:
    declared = request.headers.get("content-length", "")
    if not declared.isdigit() or int(declared) > MAX_FORM_BYTES:
        raise HTTPException(413)
    body = (await request.body()).decode("utf-8", "replace")
    return dict(parse_qsl(body, keep_blank_values=True))


@router.post("/{token}/answer")
async def answer(token: Token, request: Request) -> Response:
    call = _call(request, token, await _form(request))
    if call.over.is_set() or call.connected:
        return Response(plivo.HANGUP_XML, media_type=XML)
    base = request.app.state.settings.voice_public_api_url.replace("https://", "wss://", 1)
    return Response(plivo.stream_xml(f"{base}/phone/calls/{token}/audio"), media_type=XML)


@router.post("/{token}/hangup")
async def hangup(token: Token, request: Request) -> Response:
    form = await _form(request)
    _check(request, form)
    call = request.app.state.dialer.find(token)
    if call is None:
        # Usual after a finished conversation: closing the audio already settled the call.
        return Response(status_code=204)
    status = form.get("CallStatus", "")
    call.cause = status if status in ("busy", "no-answer", "timeout", "cancel") else "ended"
    if status == "completed" and not call.connected:
        # Answered, but the audio never reached us.
        call.broken = True
    logger.info("Phone call hung up: %s", call.cause)
    call.over.set()
    return Response(status_code=204)


@router.websocket("/{token}/audio")
async def audio(token: Token, socket: WebSocket) -> None:
    try:
        call = _call(socket, token)
    except HTTPException:
        await socket.close(1008)
        return
    if call.connected or call.over.is_set():
        await socket.close(1008)
        return
    call.connected = True
    await socket.accept()
    settings = socket.app.state.settings
    try:
        start = None
        async with asyncio.timeout(START_SECONDS):
            while start is None:
                event = await socket.receive_json()
                start = event.get("start") if event.get("event") == "start" else None
        call.stream_id, call.call_uuid = str(start["streamId"]), str(start["callId"])
        async with socket.app.state.agent_connect(settings) as agent:
            await Bridge(call, socket, agent).run(settings)
    except Exception as exc:
        call.broken = True
        logger.warning("Phone audio failed (%s)", type(exc).__name__)
    finally:
        call.over.set()
        try:
            await socket.close()
        except RuntimeError:
            pass  # Plivo already closed it.
