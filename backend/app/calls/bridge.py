"""Carry one answered call's audio between Plivo and Deepgram, 8 kHz mu-law both ways."""

import asyncio
import base64
import binascii
import json
import logging
from contextlib import suppress

from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from app.calls.plivo import MULAW, RATE
from app.voice.agent_settings import END_FUNCTION, build_settings

logger = logging.getLogger(__name__)
GOODBYE = "goodbye"
# The closing line normally ends the call through its checkpoint; this covers a lost event.
END_GRACE_SECONDS = 20
# Nobody has said anything since the call was answered.
SILENCE_SECONDS = 45
CONNECT_SECONDS = 10


def phone_greeting(job_title: str, minutes: int) -> str:
    # No name: it comes from the requester's account, so it could be used to make us say anything.
    return (
        "Hello, I'm an AI assistant calling from Talent Insight, because a call about the "
        f"{job_title} role was requested with this number. I'd ask a few job-related questions "
        f"for up to {minutes} minutes. A human recruiter reviews the conversation and makes every "
        "decision, and you can stop at any time. Is now a good time to talk?"
    )


def phone_settings(settings, call) -> dict:
    title = call.session.context.job_title
    message = build_settings(settings, call.session.id, call.capability, title)
    message["audio"] = {
        "input": {"encoding": "mulaw", "sample_rate": RATE},
        "output": {"encoding": "mulaw", "sample_rate": RATE, "container": "none"},
    }
    message["agent"]["greeting"] = phone_greeting(title, settings.voice_screening_seconds // 60)
    return message


def open_agent(settings):
    """Server to server, so the permanent key is used and no browser token is needed."""
    key = settings.deepgram_api_key.get_secret_value()
    return connect(
        settings.voice_agent_url,
        additional_headers={"Authorization": f"Token {key}"},
        open_timeout=CONNECT_SECONDS,
        close_timeout=2,
        max_size=2**20,
    )


class Bridge:
    def __init__(self, call, phone, agent):
        self.call, self.phone, self.agent = call, phone, agent
        self.ready = False
        self.ending = False
        self.heard = asyncio.Event()

    async def run(self, settings) -> None:
        """Return when either side closes, the goodbye has played, or nobody speaks."""
        tasks = [
            asyncio.create_task(step)
            for step in (
                self._from_phone(),
                self._from_agent(settings),
                self._silence(),
                # Cancelled by the person or withdrawn by the admin while talking.
                self.call.over.wait(),
            )
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                error = task.exception()
                if error is not None:
                    self.call.broken = True
                    logger.warning("Phone bridge stopped (%s)", type(error).__name__)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _silence(self) -> None:
        with suppress(TimeoutError):
            await asyncio.wait_for(self.heard.wait(), SILENCE_SECONDS)
            await asyncio.Event().wait()

    async def _from_phone(self) -> None:
        while True:
            message = await self.phone.receive()
            if message["type"] == "websocket.disconnect":
                return
            try:
                event = json.loads(message.get("text") or "")
                kind = event["event"]
                if kind == "media":
                    audio = base64.b64decode(event["media"]["payload"], validate=True)
            except (ValueError, KeyError, TypeError, binascii.Error):
                continue
            if kind == "media" and self.ready:
                # A closed agent connection is handled by the task that reads it.
                with suppress(WebSocketException):
                    await self.agent.send(audio)
            elif kind == "stop" or (kind == "playedStream" and event.get("name") == GOODBYE):
                return

    async def _to_phone(self, event: str, **values) -> None:
        await self.phone.send_text(
            json.dumps({"event": event, "streamId": self.call.stream_id, **values})
        )

    async def _from_agent(self, settings) -> None:
        deadline = None
        try:
            while True:
                async with asyncio.timeout_at(deadline):
                    message = await self.agent.recv()
                if isinstance(message, bytes):
                    payload = base64.b64encode(message).decode("ascii")
                    await self.phone.send_text(
                        json.dumps(
                            {
                                "event": "playAudio",
                                "media": {
                                    "contentType": MULAW,
                                    "sampleRate": RATE,
                                    "payload": payload,
                                },
                            }
                        )
                    )
                    continue
                event = json.loads(message)
                kind = event.get("type")
                if kind == "Welcome":
                    await self.agent.send(json.dumps(phone_settings(settings, self.call)))
                elif kind == "SettingsApplied":
                    self.ready = True
                elif kind == "UserStartedSpeaking":
                    self.heard.set()
                    # The person talked over the assistant: drop what is still queued.
                    if not self.ending:
                        await self._to_phone("clearAudio")
                elif kind == "FunctionCallRequest":
                    if await self._functions(event.get("functions")) and deadline is None:
                        deadline = asyncio.get_running_loop().time() + END_GRACE_SECONDS
                elif kind == "AgentAudioDone" and self.ending:
                    await self._to_phone("checkpoint", name=GOODBYE)
                elif kind == "Error":
                    code = event.get("code")
                    logger.warning(
                        "Deepgram ended a phone call: %s",
                        code if isinstance(code, str) and code.isidentifier() else "error",
                    )
                    self.call.broken = True
                    return
        except TimeoutError:
            return
        except (WebSocketDisconnect, RuntimeError):
            return  # The phone side closed while audio was on its way to it.
        except WebSocketException:
            # Deepgram closing before the goodbye is a failure, not a finished call.
            self.call.broken = not self.ending
            if self.ending:
                # Queued speech may still be playing; the checkpoint ends the call.
                await asyncio.sleep(END_GRACE_SECONDS)

    async def _functions(self, functions) -> bool:
        ended = False
        for item in functions if isinstance(functions, list) else []:
            if not isinstance(item, dict) or item.get("client_side") is not True:
                continue
            known = item.get("name") == END_FUNCTION
            await self.agent.send(
                json.dumps(
                    {
                        "type": "FunctionCallResponse",
                        "id": item.get("id"),
                        "name": item.get("name"),
                        "content": "ended" if known else "unsupported",
                    }
                )
            )
            ended = ended or known
        self.ending = self.ending or ended
        return ended
