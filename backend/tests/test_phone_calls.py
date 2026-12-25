"""Phone calls end to end against a stand-in Plivo and Deepgram on loopback; nothing is dialled."""

import asyncio
import base64
import hashlib
import hmac
import json
import re
import socket
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import uvicorn
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_call_requests import ADMIN, KEY, _row, token
from test_screenings import FakeChunk, catalog_rows, voice_settings  # noqa: F401
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus

from app.application import create_app
from app.calls import bridge, plivo
from app.calls.dialer import Dialer, PhoneCall, calling_ready
from app.models import CallRequest
from app.voice import interviewer
from app.voice.phone import INDIA, PhoneLine, PhoneMarkerFilter, next_opening, parse_callback

PUBLIC = "https://backend.example.test"
AUTH_TOKEN = "plivo-test-token"
NOON = datetime(2026, 12, 28, 12, 0, tzinfo=INDIA).astimezone(UTC)
READY = {
    "ai_mode": "bedrock",
    "bedrock_model_id": "test-model",
    "aws_region": "us-east-1",
    "voice_mode": "deepgram",
    "deepgram_api_key": "dg-key",
    "voice_public_api_url": PUBLIC,
    "plivo_auth_id": "MA" + "X" * 18,
    "plivo_auth_token": AUTH_TOKEN,
    "plivo_from_number": "+918000000000",
    "neon_auth_base_url": "https://auth.example.test/neondb/auth",
    "admin_emails": (ADMIN,),
}


def signed(url: str, form: dict | None = None, secret: str = AUTH_TOKEN) -> dict[str, str]:
    """The documented V3 algorithm, written independently of the code under test."""
    text = url
    if form:
        text += "?" + "".join(name + form[name] for name in sorted(form))
    digest = hmac.new(secret.encode(), f"{text}.nonce-1".encode(), hashlib.sha256).digest()
    return {
        "X-Plivo-Signature-V3": base64.b64encode(digest).decode(),
        "X-Plivo-Signature-V3-Nonce": "nonce-1",
    }


@pytest.fixture
def app(catalog_rows, tmp_path, monkeypatch):  # noqa: F811
    app = create_app(voice_settings(**READY))
    engine = create_engine(f"sqlite:///{tmp_path}/calls.db").execution_options(
        schema_translate_map={"talent_insight": None}
    )
    CallRequest.__table__.create(engine)
    app.state.database_engine = engine
    app.state.dialer.clock = lambda: NOON
    jwk = __import__("jwt").algorithms.OKPAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
    app.state.auth_keys.transport = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"keys": [{**jwk, "alg": "EdDSA", "kid": "k1"}]})
    )
    return app


def add(app, **changes) -> str:
    values = {
        "phone": "+919876500143",
        "candidate_ref": "demo_ds_avery",
        "status": "approved",
        "call_at": NOON,
        "attempts": 0,
        "created_at": NOON,
    }
    row = _row(**{**values, **changes})
    with Session(app.state.database_engine) as db, db.begin():
        db.add(row)
        return row.id


def read(app, request_id="f" * 32) -> CallRequest:
    with Session(app.state.database_engine) as db:
        return db.get(CallRequest, request_id)


class World:
    """A person with a phone (Plivo's side) and a speech agent (Deepgram's side)."""

    def __init__(self, app, port, *, says=(), hangs_up=False, answers=True, status="no-answer"):
        self.app, self.base = app, f"http://127.0.0.1:{port}"
        self.says, self.hangs_up, self.answers, self.status = says, hangs_up, answers, status
        self.placed, self.deleted, self.events, self.settings = [], [], [], None
        self.audio_in = asyncio.Event()
        self.tasks = []

    def plivo_api(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"].startswith("Basic ")
        if request.method == "DELETE":
            self.deleted.append(request.url.path)
            return httpx.Response(204)
        self.placed.append(json.loads(request.content))
        self.tasks.append(asyncio.create_task(self.phone(self.placed[-1])))
        return httpx.Response(201, json={"request_uuid": "r-1"})

    async def post(self, url, form):
        async with httpx.AsyncClient() as client:
            return await client.post(
                url.replace(PUBLIC, self.base), data=form, headers=signed(url, form)
            )

    async def phone(self, placed) -> None:
        if self.answers:
            answered = await self.post(placed["answer_url"], {"CallUUID": "c-1", "To": "91 é"})
            url = re.search(r">(wss://[^<]+)</Stream>", answered.text)[1]
            local = url.replace(PUBLIC.replace("https", "wss"), self.base.replace("http", "ws"))
            async with connect(local, additional_headers=signed(url)) as line:
                start = {"streamId": "s-1", "callId": "c-1"}
                await line.send(json.dumps({"event": "start", "start": start}))
                self.tasks.append(asyncio.create_task(self.talk(line)))
                try:
                    async for text in line:
                        event = json.loads(text)
                        self.events.append(event)
                        if event["event"] == "checkpoint":
                            reply = {"event": "playedStream", "name": event["name"]}
                            await line.send(json.dumps(reply))
                except ConnectionClosed:
                    pass
        status = "completed" if self.answers else self.status
        await self.post(placed["hangup_url"], {"CallUUID": "c-1", "CallStatus": status})

    async def talk(self, line) -> None:
        payload = base64.b64encode(b"\xff" * 160).decode()
        try:
            while True:
                await line.send(json.dumps({"event": "media", "media": {"payload": payload}}))
                await asyncio.sleep(0.005)
        except ConnectionClosed:
            pass

    async def agent(self, link) -> None:
        await link.send(json.dumps({"type": "Welcome"}))
        self.settings = json.loads(await link.recv())
        await link.send(json.dumps({"type": "SettingsApplied"}))
        await link.send(b"\x01" * 320)
        endpoint = self.settings["agent"]["think"]["endpoint"]
        history = [{"role": "assistant", "content": self.settings["agent"]["greeting"]}]
        for words in self.says:
            assert await link.recv() == b"\xff" * 160
            await link.send(json.dumps({"type": "UserStartedSpeaking"}))
            history.append({"role": "user", "content": words})
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    endpoint["url"].replace(PUBLIC, self.base),
                    json={"messages": history, "stream": True},
                    headers=endpoint["headers"],
                )
            spoken, ended = "", False
            for part in response.text.split("\n\n"):
                if part and part != "data: [DONE]":
                    delta = json.loads(part.removeprefix("data: "))["choices"][0]["delta"]
                    spoken += delta.get("content", "")
                    ended = ended or "tool_calls" in delta
            history.append({"role": "assistant", "content": spoken})
            self.events.append({"event": "spoken", "text": spoken})
            if ended:
                call = {"id": "f1", "name": "end_screening", "client_side": True}
                await link.send(json.dumps({"type": "FunctionCallRequest", "functions": [call]}))
            await link.send(b"\x02" * 320)
            await link.send(json.dumps({"type": "AgentAudioDone"}))
        if self.hangs_up:
            # The person ends the call: Plivo closes the stream.
            return await self.end_line()
        async for _ in link:
            pass

    async def end_line(self) -> None:
        self.app.state.dialer.call.over.set()


class Script:
    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    async def astream(self, messages, config=None, **kwargs):
        self.prompts.append(messages[0][1])
        for piece in re.findall(r".{1,7}", self.replies.pop(0), re.S):
            yield FakeChunk(piece)


def run_call(app, monkeypatch, replies=(), during=None, **world):
    """Serve the real app, make one dialer step and return what each side saw."""
    model = Script(*replies)
    monkeypatch.setattr(interviewer, "get_chat_model", lambda settings: model)

    async def scenario():
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        config = uvicorn.Config(app, port=port, lifespan="off", log_config=None, access_log=False)
        server = uvicorn.Server(config)
        serving = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.01)
        side = World(app, port, **world)
        async with serve(side.agent, "127.0.0.1", 0) as agent:
            address = f"ws://127.0.0.1:{agent.sockets[0].getsockname()[1]}"
            app.state.agent_connect = lambda settings: connect(address)
            app.state.dialer.transport = httpx.MockTransport(side.plivo_api)
            app.state.dialer._loop = asyncio.get_running_loop()
            step = asyncio.create_task(app.state.dialer.step())
            if during:
                await during(side)
            async with asyncio.timeout(15):
                while not step.done():
                    await asyncio.sleep(0.01)
                    for task in side.tasks:
                        if task.done() and task.exception():
                            raise task.exception()
            await step
            await asyncio.wait(side.tasks, timeout=5) if side.tasks else None
        server.should_exit = True
        await serving
        return side

    side = asyncio.run(scenario())
    side.model = model
    return side


def spoken(side) -> str:
    return " ".join(event["text"] for event in side.events if event["event"] == "spoken")


def test_a_whole_call_reaches_the_person_and_erases_the_resume(app, monkeypatch, catalog_rows):  # noqa: F811
    requirement = catalog_rows["demo_ds"].requirements[0].id
    facts = {
        "facts": [{"kind": "skill", "value": "Private resume phrase"}],
        "judgments": [{"requirement_id": requirement, "status": "partial"}],
    }
    add(app, candidate_kind="upload", candidate_ref="up_0123456789abcdef", resume_context=facts)
    side = run_call(
        app,
        monkeypatch,
        replies=["Great. What did you build?", "Thank you. Goodbye. [[END]]"],
        says=["Yes, now is fine.", "I built a model."],
    )
    (placed,) = side.placed
    assert (placed["to"], placed["from"]) == ("919876500143", "918000000000")
    assert placed["time_limit"] == 690
    # Phone audio both ways, and the greeting says it is an AI and asks first.
    assert side.settings["audio"]["input"] == {"encoding": "mulaw", "sample_rate": 8000}
    assert side.settings["audio"]["output"]["encoding"] == "mulaw"
    greeting = side.settings["agent"]["greeting"]
    assert "AI assistant" in greeting and "Is now a good time" in greeting
    assert "Sam" not in greeting
    played = [event for event in side.events if event["event"] == "playAudio"]
    assert base64.b64decode(played[0]["media"]["payload"]) == b"\x01" * 320
    assert side.events[-1]["event"] == "checkpoint"
    assert "clearAudio" in [event["event"] for event in side.events]
    assert "[[" not in spoken(side)
    assert "Private resume phrase" in side.model.prompts[0]
    assert "Monday 2026-12-28 12:00" in side.model.prompts[0]
    row = read(app)
    assert (row.status, row.outcome, row.attempts) == ("completed", "completed", 1)
    assert row.resume_context is None
    assert side.deleted == [f"/v1/Account/{READY['plivo_auth_id']}/Call/c-1/"]
    # The admin can still open the conversation's report from memory.
    assert app.state.dialer.session_for(row.id).transcript[-1].text == "Thank you. Goodbye."


def test_a_busy_person_is_called_back_at_the_agreed_time(app, monkeypatch) -> None:
    add(app)
    side = run_call(
        app,
        monkeypatch,
        replies=[
            "Of course. When suits you?",
            "Tomorrow at 6:30 pm, is that right?",
            "Good, we will call tomorrow at 6:30 pm. Bye. [[CALLBACK 2026-12-29 18:30]]",
        ],
        says=["I'm driving.", "Tomorrow half past six in the evening.", "Yes."],
    )
    row = read(app)
    assert (row.status, row.outcome) == ("approved", "callback")
    agreed = datetime(2026, 12, 29, 18, 30, tzinfo=INDIA)
    assert row.call_at.replace(tzinfo=UTC) == agreed
    assert "CALLBACK" not in spoken(side)
    # Nothing is dialled before then; at that time the same request is called again.
    dialer = app.state.dialer
    assert asyncio.run(dialer.step()) == 3600
    dialer.clock = lambda: agreed.astimezone(UTC) + timedelta(seconds=1)
    again = run_call(app, monkeypatch, replies=["Bye. [[END]]"], says=["Stop, please."])
    assert len(again.placed) == 1
    assert (read(app).status, read(app).attempts) == ("completed", 2)


def test_do_not_call_ends_the_request_and_blocks_the_number(app, monkeypatch, api_request) -> None:
    add(app)
    run_call(
        app,
        monkeypatch,
        replies=["Sorry. We will not call again. [[DO_NOT_CALL]]"],
        says=["Wrong number, never call me."],
    )
    assert read(app).status == "declined"
    body = {
        "job_id": "demo_ds",
        "candidate": {"kind": "demo", "candidate_id": "demo_ds_avery"},
        "phone": "+919876500143",
        "consent": True,
        "notice_version": "2026-12-25.2",
    }
    headers = {"Authorization": f"Bearer {token('new@example.com')}"}
    refused = api_request(app, "POST", "/call-requests", json=body, headers=headers)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "number_opted_out")


@pytest.mark.parametrize(
    ("world", "outcome"),
    [
        ({"answers": False}, "no_answer"),
        ({"answers": False, "status": "busy"}, "busy"),
        ({"says": ["Hello?"], "hangs_up": True}, "cut_short"),
        ({"says": ["Beep."], "reply": "Goodbye. [[NO_PERSON]]"}, "no_answer"),
        ({"says": ["Later."], "reply": "Bye. [[CALLBACK 2026-12-29 23:30]]"}, "callback_unclear"),
    ],
)
def test_an_unfinished_call_goes_back_to_the_admin(app, monkeypatch, world, outcome) -> None:
    add(app)
    replies = [world.pop("reply", "Is now a good time?")]
    run_call(app, monkeypatch, replies=replies, **world)
    row = read(app)
    assert (row.status, row.outcome, row.call_at) == ("requested", outcome, None)


def test_a_third_unanswered_call_closes_the_request(app, monkeypatch) -> None:
    add(app, attempts=2)
    run_call(app, monkeypatch, answers=False)
    assert (read(app).status, read(app).attempts) == ("failed", 3)


def test_cancelling_during_a_call_hangs_up(app, monkeypatch, api_request) -> None:
    add(app, user_id="id-pat@example.com")

    async def cancel(side):
        while side.settings is None:
            await asyncio.sleep(0.01)
        async with httpx.AsyncClient() as client:
            headers = {"Authorization": f"Bearer {token()}"}
            url = f"{side.base}/call-requests/mine/cancel"
            assert (await client.post(url, headers=headers)).status_code == 200

    side = run_call(app, monkeypatch, during=cancel)
    assert read(app).status == "cancelled" and side.deleted


def test_plivo_refusal_and_agent_failure_are_not_the_persons_fault(app, monkeypatch) -> None:
    add(app)
    dialer = app.state.dialer
    dialer.transport = httpx.MockTransport(lambda _: httpx.Response(400, json={"error": "x"}))
    asyncio.run(dialer.step())
    assert (read(app).status, read(app).outcome) == ("requested", "technical_problem")

    add(app, id="e" * 32, user_id="other")

    async def fails(side):
        def broken(settings):
            raise OSError("private detail")

        app.state.agent_connect = broken

    run_call(app, monkeypatch, during=fails)
    assert read(app, "e" * 32).outcome == "technical_problem"


@pytest.mark.parametrize(
    "changes",
    [
        {"call_at": None},  # Approved before calling was switched on.
        {"call_at": NOON + timedelta(hours=1)},
        {"status": "requested", "call_at": None},
        {"status": "cancelled"},
    ],
)
def test_only_due_approved_requests_are_dialled(app, changes) -> None:
    add(app, **changes)
    app.state.dialer.transport = httpx.MockTransport(lambda _: pytest.fail("dialled"))
    assert asyncio.run(app.state.dialer.step()) == 3600


def test_no_call_outside_hours_or_when_long_overdue(app) -> None:
    dialer = app.state.dialer
    dialer.transport = httpx.MockTransport(lambda _: pytest.fail("dialled"))
    late = datetime(2026, 12, 28, 21, 30, tzinfo=INDIA).astimezone(UTC)
    add(app, call_at=late)
    dialer.clock = lambda: late
    assert asyncio.run(dialer.step()) == 3600
    assert read(app).status == "approved"
    dialer.clock = lambda: late + timedelta(hours=12)
    asyncio.run(dialer.step())
    assert (read(app).status, read(app).outcome) == ("requested", "missed")


def test_a_browser_screening_postpones_the_call(app) -> None:
    add(app)
    dialer = app.state.dialer
    dialer.transport = httpx.MockTransport(lambda _: pytest.fail("dialled"))
    context = asyncio.run(dialer._prepare(read(app))).session.context
    assert asyncio.run(dialer.step()) == 60
    assert (read(app).status, read(app).attempts) == ("approved", 0)
    assert context.job_id == "demo_ds"


def test_restart_returns_an_interrupted_call_to_the_admin(app) -> None:
    add(app, status="calling")
    app.state.dialer._recover()
    assert (read(app).status, read(app).outcome) == ("requested", "technical_problem")


def test_approval_schedules_the_call_and_lists_what_can_be_done(app, api_request) -> None:
    recent = datetime.now(UTC)
    add(app, status="requested", call_at=None, created_at=recent)
    add(
        app,
        id="e" * 32,
        user_id="old",
        status="requested",
        call_at=None,
        created_at=recent - timedelta(days=8),
    )
    add(app, id="d" * 32, user_id="c", status="requested", call_at=None, attempts=3)
    headers = {"Authorization": f"Bearer {token(ADMIN)}"}
    listed = api_request(app, "GET", "/admin/call-requests", headers=headers).json()
    assert listed["calling"] is True
    assert {row["id"][0]: row["can_approve"] for row in listed["requests"]} == {
        "f": True,
        "e": False,
        "d": False,
    }
    path = "/admin/call-requests/{}/approve"
    assert api_request(app, "POST", path.format("e" * 32), headers=headers).status_code == 409
    approved = api_request(app, "POST", path.format("f" * 32), headers=headers).json()
    assert approved["status"] == "approved" and approved["can_approve"] is False
    assert next_opening(recent) <= datetime.fromisoformat(approved["call_at"])
    report = f"/admin/call-requests/{'f' * 32}/report"
    assert api_request(app, "POST", report, headers=headers).status_code == 404
    person = {"Authorization": f"Bearer {token()}"}
    assert api_request(app, "POST", report, headers=person).status_code == 403


def test_logs_carry_no_number_token_or_words(app, monkeypatch, caplog) -> None:
    caplog.set_level("INFO")
    add(app)
    side = run_call(app, monkeypatch, replies=["Bye. [[END]]"], says=["Private words."])
    call_token = side.placed[0]["answer_url"].split("/")[-2]
    assert "Phone call settled" in caplog.text
    # The two test clients log their own traffic; only the server's lines matter here.
    ours = [item for item in caplog.records if item.name.startswith(("app", "uvicorn"))]
    lines = "\n".join(item.getMessage() for item in ours)
    for private in ("9876500143", call_token, "Private words", "sam@example.com"):
        assert private not in lines


def test_webhooks_need_plivos_signature_and_a_live_call(app, api_request) -> None:
    async def current():
        app.state.dialer.call = PhoneCall("f" * 32, None, "capability", token="t" * 43)

    asyncio.run(current())
    path = f"/phone/calls/{'t' * 43}/answer"
    form = {"CallUUID": "c-1", "From": "91"}

    def post(where=path, headers=None, data=form):
        return api_request(app, "POST", where, data=data, headers=headers or {}).status_code

    assert post(headers=signed(PUBLIC + path, form)) == 200
    assert post() == 403
    assert post(headers=signed(PUBLIC + path, form, "other-token")) == 403
    assert post(headers=signed(PUBLIC + path, form), data={**form, "From": "92"}) == 403
    other = path.replace("t" * 43, "u" * 43)
    # A hang-up notice can arrive after the call was settled; unsigned ones are still refused.
    late = other.replace("answer", "hangup")
    assert post(late, headers=signed(PUBLIC + late, form)) == 204
    assert post(late) == 403
    assert post(other, headers=signed(PUBLIC + other, form)) == 404


def test_audio_socket_refuses_strangers(app, monkeypatch) -> None:
    async def attack(side):
        while app.state.dialer.call is None:
            await asyncio.sleep(0.01)
        url = f"{side.base.replace('http', 'ws')}/phone/calls/{app.state.dialer.call.token}/audio"
        with pytest.raises(InvalidStatus):
            await connect(url)
        # Ending before the real phone connects would refuse that line too.
        while not app.state.dialer.call.connected:
            await asyncio.sleep(0.01)
        await side.end_line()

    add(app)
    run_call(app, monkeypatch, during=attack)


def test_calling_stays_off_until_everything_is_configured() -> None:
    assert calling_ready(voice_settings(**READY))
    for missing in (
        {"plivo_from_number": None},
        {"plivo_auth_token": None},
        {"voice_mode": None},
        {"voice_mode": "mock"},
        {"deepgram_api_key": None},
        {"voice_public_api_url": None},
    ):
        settings = voice_settings(**{**READY, **missing})
        assert not calling_ready(settings)
    app = create_app(voice_settings())
    assert asyncio.run(asyncio.wait_for(Dialer(app).run(), 1)) is None


def test_markers_are_never_spoken_even_when_split() -> None:
    marker = PhoneMarkerFilter()
    pieces = [
        marker.feed(part) for part in ("Bye", " now. [", "[CALL", "BACK 2026-", "12-29 18:30]]")
    ]
    assert "".join(pieces) + marker.finish() == "Bye now. "
    assert marker.ended and marker.marker == "CALLBACK 2026-12-29 18:30"
    plain = PhoneMarkerFilter()
    assert plain.feed("Array [1] and [") + plain.finish() == "Array [1] and ["
    assert not plain.ended


def test_callback_times_are_checked() -> None:
    assert parse_callback("2026-12-29 09:00", NOON) == datetime(2026, 12, 29, 3, 30, tzinfo=UTC)
    for bad in (
        "2026-12-28 11:59",
        "2026-12-29 08:59",
        "2026-12-29 21:00",
        "2027-01-20 10:00",
        "2026-13-01 10:00",
    ):
        assert parse_callback(bad, NOON) is None
    last = PhoneLine(callback_allowed=False, clock=lambda: NOON)
    last.close("CALLBACK 2026-12-29 10:00")
    assert last.result == "callback_unclear"


def test_silence_ends_the_call(app, monkeypatch) -> None:
    monkeypatch.setattr(bridge, "SILENCE_SECONDS", 0.2)
    add(app)
    run_call(app, monkeypatch, says=[])
    assert read(app).outcome == "cut_short"


def test_stream_xml_and_hangup_match_plivos_format() -> None:
    xml = plivo.stream_xml("wss://a.example/x")
    assert 'bidirectional="true" keepCallAlive="true"' in xml
    assert 'contentType="audio/x-mulaw;rate=8000">wss://a.example/x</Stream>' in xml
