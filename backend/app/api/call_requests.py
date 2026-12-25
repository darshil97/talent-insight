"""Call-back requests: a signed-in person asks, an admin approves or denies, the dialer calls.

A request keeps the short resume phrases the interviewer needs, never the PDF or its full text;
they are erased when the call is finished or the request is closed.
"""

import asyncio
import logging
import re
import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import delete, func, null, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.screenings import load_screening_job, shared_report
from app.auth import AdminAccount, CurrentAccount
from app.errors import ErrorResponse
from app.models import MAX_CALL_ATTEMPTS, OPEN_CALL_STATUSES, CallRequest
from app.voice.context import upload_context
from app.voice.contracts import DemoCandidateRef, StrictInput, UploadCandidateRef, VoiceFailure
from app.voice.envelope import verify_context
from app.voice.phone import next_opening
from app.voice.report import ScreeningReport

logger = logging.getLogger(__name__)
router = APIRouter(tags=["call requests"])
responses = {status: {"model": ErrorResponse} for status in (401, 403, 404, 409, 422, 429, 503)}

CALL_NOTICE_VERSION = "2026-12-25.2"
CALL_NOTICE_TEXT = (
    "You are asking for a phone call from an AI assistant about this role's job-related "
    "requirements. A person reviews each request before any call is made. We call between 9 am "
    "and 9 pm India time; if it is a bad moment, tell the assistant when to call back. Your "
    "voice is carried by Plivo and sent to Deepgram for speech recognition, and the conversation "
    "text is processed by our backend and Amazon Bedrock. The call is not recorded. The "
    "conversation text stays in server memory for up to 24 hours so that a recruiter can review "
    "it; the recruiter makes every decision. We store your name, email, phone number and short "
    "facts from the resume you selected. The resume facts are deleted after the call, or straight "
    "away if the request is denied or cancelled, and the request is deleted after 30 days. If you "
    "ask us not to call again, we keep only the phone number, so that we do not call it."
)
RETENTION_DAYS = 30
REQUESTS_PER_DAY = 3
PURGE_INTERVAL_SECONDS = 3600
ADMIN_LIST_LIMIT = 200

# Consent goes stale: an older request must be made again before it can be approved.
APPROVAL_DAYS = 7

CallStatus = Literal[
    "requested",
    "approved",
    "calling",
    "completed",
    "failed",
    "declined",
    "denied",
    "cancelled",
]
RequestId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


class CallRequestInput(StrictInput):
    job_id: Annotated[str, StringConstraints(pattern=r"^demo_[a-z0-9_]+$", max_length=64)]
    candidate: Annotated[DemoCandidateRef | UploadCandidateRef, Field(discriminator="kind")]
    phone: str = Field(max_length=32)
    consent: Literal[True]
    notice_version: str = Field(max_length=32)

    @field_validator("phone")
    @classmethod
    def indian_mobile(cls, value: str) -> str:
        number = re.sub(r"[\s().-]", "", value)
        # The rented caller number may only call within India.
        if not re.fullmatch(r"\+91[6-9][0-9]{9}", number):
            raise ValueError("Use an Indian mobile number that starts with +91")
        return number


class MyCallRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_id: str
    job_title: str
    status: CallStatus
    created_at: datetime
    phone_ending: str
    call_at: datetime | None
    outcome: str | None


class MyCall(BaseModel):
    notice_version: str = CALL_NOTICE_VERSION
    notice_text: str = CALL_NOTICE_TEXT
    request: MyCallRequest | None


class AccountResponse(BaseModel):
    is_admin: bool


class AdminCallRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    email: str
    phone: str
    job_title: str
    candidate_kind: Literal["demo", "upload"]
    status: CallStatus
    created_at: datetime
    decided_at: datetime | None
    call_at: datetime | None
    called_at: datetime | None
    attempts: int
    outcome: str | None
    can_approve: bool = False
    has_report: bool = False


class AdminCallRequests(BaseModel):
    requests: list[AdminCallRequest]
    # False: approving only records the decision, because calling is not set up.
    calling: bool


def call_session(request: Request) -> Iterator[Session]:
    """One short read-write transaction, committed only if the route succeeds."""
    engine = request.app.state.database_engine
    if engine is None:
        raise HTTPException(503)
    try:
        with Session(engine) as session, session.begin():
            if engine.dialect.name == "postgresql":
                session.execute(text("SET LOCAL statement_timeout = '5000ms'"))
            yield session
    except SQLAlchemyError as exc:
        logger.warning("Call request storage failed (%s)", type(exc).__name__)
        raise HTTPException(503) from None


# "function" scope commits before the response is sent, so a success is never reported early.
CallSession = Annotated[Session, Depends(call_session, scope="function")]


def _utc(moment: datetime | None) -> datetime | None:
    """SQLite, used by the tests, returns times without a zone."""
    return moment.replace(tzinfo=UTC) if moment and moment.tzinfo is None else moment


def _fresh(row: CallRequest) -> bool:
    return (
        row.attempts < MAX_CALL_ATTEMPTS
        and _utc(row.created_at) > datetime.now(UTC) - timedelta(days=APPROVAL_DAYS)
        # Approved before calling was set up: approving again starts the call.
        and (row.status == "requested" or (row.status == "approved" and row.call_at is None))
    )


def _admin_view(row: CallRequest, dialer) -> AdminCallRequest:
    view = AdminCallRequest.model_validate(row)
    view.can_approve = _fresh(row) and (row.status == "requested" or dialer.ready)
    view.created_at, view.call_at = _utc(row.created_at), _utc(row.call_at)
    view.decided_at, view.called_at = _utc(row.decided_at), _utc(row.called_at)
    view.has_report = dialer.session_for(row.id) is not None
    return view


def _mine(row: CallRequest | None) -> MyCall:
    if row is None:
        return MyCall(request=None)
    # from_attributes cannot derive the ending, and the full number is never sent back.
    return MyCall(
        request=MyCallRequest(
            id=row.id,
            job_id=row.job_id,
            job_title=row.job_title,
            status=row.status,
            created_at=row.created_at,
            phone_ending=row.phone[-4:],
            call_at=_utc(row.call_at),
            outcome=row.outcome,
        )
    )


@router.get("/account", response_model=AccountResponse, responses=responses)
def account(person: CurrentAccount, response: Response) -> AccountResponse:
    response.headers["Cache-Control"] = "no-store"
    return AccountResponse(is_admin=person.is_admin)


@router.get("/call-requests/mine", response_model=MyCall, responses=responses)
def my_request(person: CurrentAccount, session: CallSession, response: Response) -> MyCall:
    response.headers["Cache-Control"] = "no-store"
    return _mine(
        session.scalar(
            select(CallRequest)
            .where(CallRequest.user_id == person.user_id)
            .order_by(CallRequest.created_at.desc())
            .limit(1)
        )
    )


async def prepared_request(body: CallRequestInput, request: Request, person: CurrentAccount):
    """Check the job and resume reference before the write transaction opens."""
    if body.notice_version != CALL_NOTICE_VERSION:
        raise HTTPException(409)
    if body.candidate.kind == "demo":
        job, _ = await run_in_threadpool(
            load_screening_job, request, body.job_id, body.candidate.candidate_id
        )
        # The synthetic resume is already in the catalog, so only its ID is kept.
        return job, body.candidate.candidate_id, None
    secret = request.app.state.settings.session_signing_secret
    if secret is None:
        raise VoiceFailure("voice_configuration_error")
    payload = verify_context(body.candidate.context, secret.get_secret_value(), body.job_id)
    job, _ = await run_in_threadpool(load_screening_job, request, body.job_id, None)
    upload_context(job, payload)  # Refuses judgments that do not belong to this job.
    return job, payload.ref, payload.model_dump(mode="json", include={"facts", "judgments"})


@router.post("/call-requests", status_code=201, response_model=MyCall, responses=responses)
def create_request(
    body: CallRequestInput,
    person: CurrentAccount,
    prepared: Annotated[tuple, Depends(prepared_request)],
    session: CallSession,
    response: Response,
) -> MyCall:
    job, candidate_ref, resume_context = prepared
    if session.scalar(
        select(CallRequest.id)
        .where(CallRequest.phone == body.phone, CallRequest.status == "declined")
        .limit(1)
    ):
        raise VoiceFailure("number_opted_out")
    now = datetime.now(UTC)
    recent = session.scalar(
        select(func.count())
        .select_from(CallRequest)
        .where(
            CallRequest.user_id == person.user_id,
            CallRequest.created_at > now - timedelta(days=1),
        )
    )
    if recent >= REQUESTS_PER_DAY:
        raise HTTPException(429)
    row = CallRequest(
        id=secrets.token_hex(16),
        user_id=person.user_id,
        name=person.name,
        email=person.email,
        phone=body.phone,
        job_id=job.id,
        job_title=job.title,
        candidate_kind=body.candidate.kind,
        candidate_ref=candidate_ref,
        resume_context=resume_context,
        status="requested",
        attempts=0,
        notice_version=CALL_NOTICE_VERSION,
        created_at=now,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError:
        # The database allows one open request per person, even for two clicks at once.
        raise HTTPException(409) from None
    logger.info("Call request created: %s candidate", body.candidate.kind)
    response.headers["Cache-Control"] = "no-store"
    return _mine(row)


def _close(session: Session, status: str, *conditions) -> CallRequest | None:
    """End an open request and erase its resume facts in the same statement."""
    return session.scalar(
        update(CallRequest)
        .where(CallRequest.status.in_(OPEN_CALL_STATUSES), *conditions)
        .values(status=status, decided_at=datetime.now(UTC), resume_context=null(), call_at=None)
        .returning(CallRequest)
    )


@router.post("/call-requests/mine/cancel", response_model=MyCall, responses=responses)
def cancel_request(
    person: CurrentAccount, session: CallSession, request: Request, response: Response
) -> MyCall:
    row = _close(session, "cancelled", CallRequest.user_id == person.user_id)
    if row is None:
        raise HTTPException(409)
    request.app.state.dialer.drop(row.id)
    logger.info("Call request cancelled")
    response.headers["Cache-Control"] = "no-store"
    return _mine(row)


@router.get("/admin/call-requests", response_model=AdminCallRequests, responses=responses)
def list_requests(
    _admin: AdminAccount, session: CallSession, request: Request, response: Response
) -> AdminCallRequests:
    dialer = request.app.state.dialer
    response.headers["Cache-Control"] = "no-store"
    rows = session.scalars(
        select(CallRequest)
        # Past retention an opted-out number is kept alone, only to refuse it.
        .where(CallRequest.email != "")
        # Waiting requests first, oldest first; then the most recent decisions.
        .order_by(
            (CallRequest.status == "requested").desc(),
            CallRequest.decided_at.desc(),
            CallRequest.created_at,
        )
        .limit(ADMIN_LIST_LIMIT)
    )
    return AdminCallRequests(
        requests=[_admin_view(row, dialer) for row in rows], calling=dialer.ready
    )


@router.post(
    "/admin/call-requests/{request_id}/report",
    response_model=ScreeningReport,
    responses=responses,
)
async def call_report(
    request_id: RequestId, _admin: AdminAccount, request: Request, response: Response
) -> ScreeningReport:
    """The finished call's temporary report; the conversation is gone after a day or a restart."""
    session = request.app.state.dialer.session_for(request_id)
    if session is None:
        raise VoiceFailure("call_report_unavailable")
    response.headers["Cache-Control"] = "no-store"
    return await shared_report(request, session)


@router.post(
    "/admin/call-requests/{request_id}/{decision}",
    response_model=AdminCallRequest,
    responses=responses,
)
def decide_request(
    request: Request,
    background: BackgroundTasks,
    request_id: RequestId,
    decision: Literal["approve", "deny"],
    _admin: AdminAccount,
    session: CallSession,
    response: Response,
) -> AdminCallRequest:
    dialer = request.app.state.dialer
    if decision == "approve":
        now = datetime.now(UTC)
        current = session.get(CallRequest, request_id)
        row = None
        if current is not None and _admin_view(current, dialer).can_approve:
            # Without a call time nothing is ever dialled, for example before calling is set up.
            call_at = next_opening(now) if dialer.ready else None
            row = session.scalar(
                update(CallRequest)
                .where(
                    CallRequest.id == request_id,
                    CallRequest.status == current.status,
                    CallRequest.call_at.is_(None),
                )
                .values(status="approved", decided_at=now, call_at=call_at)
                .returning(CallRequest)
            )
    else:
        # Denying an approved request withdraws the approval.
        row = _close(session, "denied", CallRequest.id == request_id)
        if row is not None:
            dialer.drop(row.id)
    if row is None:
        raise HTTPException(409 if session.get(CallRequest, request_id) else 404)
    logger.info("Call request decided: %s", row.status)
    response.headers["Cache-Control"] = "no-store"
    # Runs after the commit, so the dialer sees the approval.
    background.add_task(dialer.wake)
    return _admin_view(row, dialer)


def purge_requests(engine) -> int:
    """Delete every request past retention; an opted-out number is kept with nothing else."""
    with Session(engine) as session, session.begin():
        cutoff = datetime.now(UTC) - timedelta(days=RETENTION_DAYS)
        old = CallRequest.created_at < cutoff
        session.execute(
            update(CallRequest)
            .where(old, CallRequest.status == "declined", CallRequest.email != "")
            .values(user_id="", name="", email="", candidate_ref=None)
        )
        return session.execute(
            delete(CallRequest).where(old, CallRequest.status != "declined")
        ).rowcount


async def purge_periodically(app) -> None:
    """Run at startup too: a free host sleeps, so an hourly timer alone may never fire."""
    while True:
        engine = app.state.database_engine
        if engine is not None and app.state.settings.neon_auth_base_url is not None:
            try:
                removed = await asyncio.to_thread(purge_requests, engine)
                if removed:
                    logger.info("Expired call requests deleted: %d", removed)
            except SQLAlchemyError as exc:
                logger.warning("Call request purge failed (%s)", type(exc).__name__)
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)
