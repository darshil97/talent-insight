"""Place approved calls when they are due, one at a time, and settle each request afterwards.

It sleeps until the next due time instead of polling, so the shared Neon database can suspend.
Calls live in this process's memory: run one worker.
"""

import asyncio
import json
import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import func, null, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.screenings import load_screening_job
from app.calls import plivo
from app.models import MAX_CALL_ATTEMPTS, CallRequest
from app.voice.context import demo_context, upload_context
from app.voice.contracts import VoiceFailure
from app.voice.deepgram import check_voice_configured
from app.voice.envelope import EnvelopePayload
from app.voice.phone import PhoneLine, next_opening, now_utc

logger = logging.getLogger(__name__)
CALLS_PER_DAY = 20
# A call this late no longer matches what the person agreed to; the admin decides again.
OVERDUE = timedelta(hours=2)
BUSY_RETRY_SECONDS = 60
IDLE_SECONDS = 3600
# Added to the screening limit: greeting, closing line and hang-up.
CALL_MARGIN_SECONDS = 90
# Fewer spoken answers than this before a hang-up is a dropped call, not a screening.
MIN_ANSWERS = 3
# The conversation stays in memory this long so that the admin can open its report.
REPORT_SECONDS = 24 * 3600
SETTLE_ATTEMPTS = 3


def calling_ready(settings) -> bool:
    """Calls need Plivo, the real Deepgram agent and a public backend address."""
    if settings.voice_mode != "deepgram" or not plivo.configured(settings):
        return False
    try:
        check_voice_configured(settings)
    except VoiceFailure:
        return False
    return True


@dataclass(eq=False)
class PhoneCall:
    request_id: str
    session: object = field(repr=False)
    capability: str = field(repr=False)
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    stream_id: str = ""
    call_uuid: str | None = None
    connected: bool = False
    # Deepgram, the bridge or Plivo failed; nothing the person did.
    broken: bool = False
    # Set as soon as either the audio stream or the hang-up notice says the call is over.
    over: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    cause: str | None = None


class Dialer:
    def __init__(self, app, clock=now_utc):
        self.app = app
        self.clock = clock
        self.call: PhoneCall | None = None
        # Ended calls' sessions by request, for the admin's temporary report.
        self.finished: dict[str, object] = {}
        # Tests replace the network with a mock transport.
        self.transport = None
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def settings(self):
        return self.app.state.settings

    @property
    def ready(self) -> bool:
        return calling_ready(self.settings)

    def wake(self) -> None:
        """Safe from request threads: look at the table again now."""
        if self._loop is not None and self._wake is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    def find(self, token: str) -> PhoneCall | None:
        call = self.call
        return (
            call
            if call is not None and secrets.compare_digest(call.token.encode(), token.encode())
            else None
        )

    def drop(self, request_id: str) -> None:
        """The request was cancelled or withdrawn: end its call if one is in progress."""
        call = self.call
        if call is not None and call.request_id == request_id and self._loop is not None:
            self._loop.call_soon_threadsafe(call.over.set)

    def session_for(self, request_id: str):
        session = self.finished.get(request_id)
        if session is None or self.app.state.voice_sessions.clock() >= session.expires:
            self.finished.pop(request_id, None)
            return None
        return session

    async def run(self) -> None:
        if not self.ready:
            return
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        logger.info("Phone calls are on")
        recovered = False
        while True:
            self._wake.clear()
            delay = BUSY_RETRY_SECONDS
            try:
                if self.app.state.database_engine is not None:
                    if not recovered:
                        await asyncio.to_thread(self._recover)
                        recovered = True
                    delay = await self.step()
            except SQLAlchemyError as exc:
                recovered = False
                logger.warning("Dialer storage failed (%s)", type(exc).__name__)
            except Exception as exc:
                logger.error("Dialer step failed (%s)", type(exc).__name__)
            try:
                async with asyncio.timeout(delay):
                    await self._wake.wait()
            except TimeoutError:
                pass

    async def step(self) -> float:
        """Make at most one call; return how long to wait before looking again."""
        now = self.clock()
        row = await asyncio.to_thread(self._claim, now)
        if isinstance(row, float):
            return row
        try:
            call = await self._prepare(row)
        except VoiceFailure as exc:
            # A browser screening holds the only slot, or a screening limit was reached.
            logger.info("Phone call postponed (%s)", exc.code)
            await asyncio.to_thread(self._release, row.id)
            return BUSY_RETRY_SECONDS
        except Exception as exc:
            logger.error("Phone call could not be prepared (%s)", type(exc).__name__)
            await asyncio.to_thread(self._settle, row.id, "requested", "technical_problem")
            return 0
        self.call = call
        try:
            await self._carry(call, row.phone)
        finally:
            self.call = None
            await self._finish(call)
        return 0

    # --- table steps, each one short transaction ---

    def _recover(self) -> None:
        """A restart ends any call in progress; nobody is left to settle it."""
        with Session(self.app.state.database_engine) as db, db.begin():
            db.execute(
                update(CallRequest)
                .where(CallRequest.status == "calling")
                .values(status="requested", call_at=None, outcome="technical_problem")
            )

    def _claim(self, now: datetime) -> CallRequest | float:
        with Session(self.app.state.database_engine, expire_on_commit=False) as db, db.begin():
            db.execute(
                update(CallRequest)
                .where(CallRequest.status == "approved", CallRequest.call_at < now - OVERDUE)
                .values(status="requested", call_at=None, outcome="missed")
            )
            upcoming = db.execute(
                select(CallRequest.id, CallRequest.call_at)
                .where(CallRequest.status == "approved", CallRequest.call_at.is_not(None))
                .order_by(CallRequest.call_at)
                .limit(1)
            ).first()
            if upcoming is None:
                return float(IDLE_SECONDS)
            due = aware(upcoming.call_at)
            wait = max((due - now).total_seconds(), (next_opening(now) - now).total_seconds())
            if wait > 0:
                return float(min(wait, IDLE_SECONDS))
            made = db.scalar(
                select(func.coalesce(func.sum(CallRequest.attempts), 0)).where(
                    CallRequest.called_at > now - timedelta(days=1)
                )
            )
            if made >= CALLS_PER_DAY:
                logger.warning("Daily phone call limit reached")
                return float(IDLE_SECONDS)
            # Only one process can move a request from approved to calling.
            row = db.scalar(
                update(CallRequest)
                .where(CallRequest.id == upcoming.id, CallRequest.status == "approved")
                .values(status="calling", called_at=now, attempts=CallRequest.attempts + 1)
                .returning(CallRequest)
            )
            return row if row is not None else 0.0

    def _release(self, request_id: str) -> None:
        with Session(self.app.state.database_engine) as db, db.begin():
            db.execute(
                update(CallRequest)
                .where(CallRequest.id == request_id, CallRequest.status == "calling")
                .values(status="approved", attempts=CallRequest.attempts - 1)
            )

    def _settle(
        self, request_id: str, status: str, outcome: str, call_at: datetime | None = None
    ) -> None:
        """Move a finished call on; a request cancelled meanwhile stays cancelled."""
        with Session(self.app.state.database_engine) as db, db.begin():
            row = db.get(CallRequest, request_id)
            if row is None or row.status != "calling":
                return
            if status == "requested" and row.attempts >= MAX_CALL_ATTEMPTS:
                status = "failed"
            values = {"status": status, "outcome": outcome, "call_at": call_at}
            if status not in ("requested", "approved"):
                values["resume_context"] = null()
            db.execute(
                update(CallRequest)
                .where(CallRequest.id == request_id, CallRequest.status == "calling")
                .values(**values)
            )
        logger.info("Phone call settled: %s (%s)", status, outcome)

    # --- one call ---

    async def _prepare(self, row: CallRequest) -> PhoneCall:
        request = SimpleNamespace(app=self.app)
        demo_id = row.candidate_ref if row.candidate_kind == "demo" else None
        job, assessment = await run_in_threadpool(load_screening_job, request, row.job_id, demo_id)
        if demo_id is not None:
            context = demo_context(job, assessment)
        else:
            facts = {"v": 1, "job_id": row.job_id, "iat": 0, "exp": 0, **row.resume_context}
            context = upload_context(job, EnvelopePayload.model_validate_json(json.dumps(facts)))
        session, capability = self.app.state.voice_sessions.create(
            context, "voice", row.candidate_ref
        )
        session.phone = PhoneLine(
            callback_allowed=row.attempts < MAX_CALL_ATTEMPTS, clock=self.clock
        )
        return PhoneCall(row.id, session, capability)

    async def _carry(self, call: PhoneCall, phone: str) -> None:
        settings = self.settings
        limit = settings.voice_screening_seconds + CALL_MARGIN_SECONDS
        try:
            await plivo.place_call(
                settings,
                phone,
                f"{settings.voice_public_api_url}/phone/calls/{call.token}",
                limit,
                self.transport,
            )
        except plivo.CallFailure:
            call.broken = True
            return
        logger.info("Phone call placed")
        try:
            async with asyncio.timeout(limit + 2 * plivo.RING_SECONDS):
                await call.over.wait()
        except TimeoutError:
            call.broken = not call.connected
        if call.call_uuid is not None:
            await plivo.hang_up(settings, call.call_uuid, self.transport)

    async def _finish(self, call: PhoneCall) -> None:
        store, session = self.app.state.voice_sessions, call.session
        status, outcome, call_at = result(call)
        if session.state != "ended":
            session.state = "ended"
            session.end_reason = "failure" if call.broken else "ended_early"
        session.call_ended = store.clock()
        if call.connected:
            store.record_usage(session)
        if status == "completed":
            session.expires = store.clock() + REPORT_SECONDS
            self.finished[call.request_id] = session
        else:
            store.discard(session.id)
        for attempt in range(SETTLE_ATTEMPTS):
            try:
                await asyncio.to_thread(self._settle, call.request_id, status, outcome, call_at)
                return
            except SQLAlchemyError:
                # An agreed time or "do not call" must not be lost to one dropped connection.
                if attempt == SETTLE_ATTEMPTS - 1:
                    raise
                await asyncio.sleep(2)


def aware(moment: datetime) -> datetime:
    """SQLite, used by the tests, returns times without a zone."""
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=now_utc().tzinfo)


def result(call: PhoneCall) -> tuple[str, str, datetime | None]:
    """The request's next status, a short outcome for the admin, and any agreed call time."""
    session, line = call.session, call.session.phone
    if line.result == "declined":
        return "declined", "do_not_call", None
    if line.result == "callback":
        return "approved", "callback", line.callback_at
    if line.result == "callback_unclear":
        return "requested", "callback_unclear", None
    if line.result == "no_person":
        return "requested", "no_answer", None
    if line.result == "finished" and session.end_reason != "failure":
        return "completed", "completed", None
    answers = sum(turn.role == "candidate" for turn in session.transcript)
    if session.end_reason == "time_limit" or (answers >= MIN_ANSWERS and not call.broken):
        return "completed", "completed", None
    if call.broken or session.end_reason == "failure":
        return "requested", "technical_problem", None
    if not call.connected:
        return "requested", "busy" if call.cause == "busy" else "no_answer", None
    return "requested", "cut_short", None
