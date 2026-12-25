"""Call requests: verified sign-in, one open request, admin decisions and erasure. Fully offline."""

import logging
import time
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from test_screenings import catalog_rows, voice_settings  # noqa: F401

from app.api.call_requests import CALL_NOTICE_VERSION, purge_requests
from app.application import create_app
from app.config import Settings
from app.models import CallRequest
from app.voice.contracts import ContextFact, ContextJudgment
from app.voice.envelope import EnvelopePayload, _encode, _signature

ORIGIN = "https://auth.example.test"
BASE = f"{ORIGIN}/neondb/auth"
ADMIN = "admin@example.com"
KEY = Ed25519PrivateKey.generate()
PHONE = "+91 98765-00143"
SECRET = "test-signing-secret-" + "x" * 32


def token(email="pat@example.com", *, key=KEY, kid="k1", algorithm="EdDSA", **changes) -> str:
    claims = {
        "sub": f"id-{email}",
        "email": email,
        "emailVerified": True,
        "name": "Pat Example",
        "role": "authenticated",
        "banned": False,
        "iss": ORIGIN,
        "aud": ORIGIN,
        "exp": int(time.time()) + 600,
        **changes,
    }
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": kid})


@pytest.fixture
def app(catalog_rows):  # noqa: F811
    app = create_app(
        voice_settings(
            neon_auth_base_url=BASE, admin_emails=(ADMIN,), session_signing_secret=SECRET
        )
    )
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    ).execution_options(schema_translate_map={"talent_insight": None})
    CallRequest.__table__.create(engine)
    app.state.database_engine = engine
    app.state.key_fetches = 0

    def keys(request: httpx.Request) -> httpx.Response:
        app.state.key_fetches += 1
        assert str(request.url) == f"{BASE}/.well-known/jwks.json"
        jwk = jwt.algorithms.OKPAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
        return httpx.Response(200, json={"keys": [{**jwk, "alg": "EdDSA", "kid": "k1"}]})

    app.state.auth_keys.transport = httpx.MockTransport(keys)
    return app


@pytest.fixture
def call(app, api_request):
    def send(method, path, bearer=None, **kwargs):
        headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
        return api_request(app, method, path, headers=headers, **kwargs)

    return send


def body(candidate=None, **changes):
    return {
        "job_id": "demo_ds",
        "candidate": candidate or {"kind": "demo", "candidate_id": "demo_ds_avery"},
        "phone": PHONE,
        "consent": True,
        "notice_version": CALL_NOTICE_VERSION,
        **changes,
    }


def upload(catalog, job_id="demo_ds", requirement_id=None):
    now = int(time.time())
    requirement = requirement_id or catalog["demo_ds"].requirements[0].id
    payload = EnvelopePayload(
        v=1,
        job_id=job_id,
        iat=now,
        exp=now + 600,
        facts=[ContextFact(kind="skill", value="Private resume phrase")],
        judgments=[ContextJudgment(requirement_id=requirement, status="met")],
        ref="up_0123456789abcdef",
    )
    encoded = _encode(payload.model_dump_json().encode())
    return {"kind": "upload", "context": f"{encoded}.{_signature(SECRET, encoded)}"}


def rows(app):
    with Session(app.state.database_engine) as session:
        return list(session.scalars(select(CallRequest)))


ROUTES = [
    ("GET", "/account"),
    ("GET", "/call-requests/mine"),
    ("POST", "/call-requests"),
    ("POST", "/call-requests/mine/cancel"),
    ("GET", "/admin/call-requests"),
    ("POST", f"/admin/call-requests/{'a' * 32}/approve"),
    ("POST", f"/admin/call-requests/{'a' * 32}/report"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_route_needs_a_valid_token(call, method, path) -> None:
    kwargs = {"json": body()} if path == "/call-requests" else {}
    assert call(method, path, **kwargs).status_code == 401
    assert call(method, path, "not.a.token", **kwargs).status_code == 401


def test_forged_expired_and_foreign_tokens_are_refused(call, app) -> None:
    other = Ed25519PrivateKey.generate()
    bad = [
        token(key=other),
        token(kid="unknown"),
        token(exp=int(time.time()) - 120),
        token(exp=None),
        token(iss="https://evil.example"),
        token(aud="https://evil.example"),
        token(key="s" * 32, algorithm="HS256"),
        jwt.encode({"sub": "x", "email": ADMIN}, None, algorithm="none", headers={"kid": "k1"}),
    ]
    for value in bad:
        assert call("GET", "/account", value).status_code == 401
    # Unknown key IDs do not cause a fetch each.
    assert app.state.key_fetches == 1


def test_unverified_or_banned_people_are_refused_even_with_an_admin_email(call) -> None:
    for changes in ({"emailVerified": False}, {"emailVerified": "true"}, {"banned": True}):
        assert call("GET", "/admin/call-requests", token(ADMIN, **changes)).status_code == 403


def test_only_listed_emails_are_admins(call) -> None:
    assert call("GET", "/account", token()).json() == {"is_admin": False}
    assert call("GET", "/account", token("Admin@Example.com")).json() == {"is_admin": True}
    # A role claim in the token grants nothing here.
    for person in (token(), token(role="admin")):
        assert call("GET", "/admin/call-requests", person).status_code == 403
        path = f"/admin/call-requests/{'a' * 32}/approve"
        assert call("POST", path, person).status_code == 403


def test_request_is_stored_and_shown_without_the_full_number(call, app) -> None:
    empty = call("GET", "/call-requests/mine", token()).json()
    assert empty["request"] is None and empty["notice_version"] == CALL_NOTICE_VERSION
    created = call("POST", "/call-requests", token(), json=body())
    assert created.status_code == 201
    shown = call("GET", "/call-requests/mine", token())
    # SQLite returns times without a zone; everything else must match.
    first, second = created.json()["request"], shown.json()["request"]
    assert {**first, "created_at": ""} == {**second, "created_at": ""}
    assert shown.json()["request"]["status"] == "requested"
    assert shown.json()["request"]["phone_ending"] == "0143"
    assert "+9198765" not in shown.text and shown.headers["cache-control"] == "no-store"
    (row,) = rows(app)
    assert (row.phone, row.email, row.candidate_ref) == (
        "+919876500143",
        "pat@example.com",
        "demo_ds_avery",
    )
    # Another person sees nothing of it.
    other = call("GET", "/call-requests/mine", token("sam@example.com"))
    assert other.json()["request"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"phone": "9876500143"},
        {"phone": "+12025550143"},
        {"phone": "+911234567890"},
        {"phone": "+91987650014x"},
        {"phone": "+9198765"},
        {"consent": False},
        {"email": "someone@else.com"},
        {"status": "approved"},
    ],
)
def test_invalid_requests_are_refused(call, app, changes) -> None:
    assert call("POST", "/call-requests", token(), json=body(**changes)).status_code == 422
    assert rows(app) == []


def test_outdated_notice_and_unknown_candidate_are_refused(call, app) -> None:
    old = body(notice_version="2020-01-01")
    assert call("POST", "/call-requests", token(), json=old).status_code == 409
    missing = body({"kind": "demo", "candidate_id": "demo_nobody"})
    assert call("POST", "/call-requests", token(), json=missing).status_code == 404
    assert rows(app) == []


def test_one_open_request_and_a_daily_limit(call, app) -> None:
    for blocked in (409, 409, 429):
        assert call("POST", "/call-requests", token(), json=body()).status_code == 201
        again = call("POST", "/call-requests", token(), json=body())
        assert again.status_code == blocked
        assert call("POST", "/call-requests/mine/cancel", token()).status_code == 200
    assert call("POST", "/call-requests", token(), json=body()).status_code == 429
    assert len(rows(app)) == 3
    with Session(app.state.database_engine) as session:
        for number in range(2):
            session.add(_row(id=str(number) * 32, user_id="same"))
        with pytest.raises(IntegrityError):
            session.commit()


def _row(**changes) -> CallRequest:
    values = {
        "id": "f" * 32,
        "user_id": "someone",
        "name": "Sam",
        "email": "sam@example.com",
        "phone": "+919876500199",
        "job_id": "demo_ds",
        "job_title": "Senior Data Scientist",
        "candidate_kind": "demo",
        "status": "requested",
        "notice_version": CALL_NOTICE_VERSION,
        "created_at": datetime.now(UTC),
    }
    return CallRequest(**{**values, **changes})


@pytest.mark.parametrize("close", ["deny", "cancel", "approve_then_deny"])
def test_resume_facts_are_kept_while_open_and_erased_on_close(
    call,
    app,
    catalog_rows,  # noqa: F811
    close,
) -> None:
    created = call("POST", "/call-requests", token(), json=body(upload(catalog_rows)))
    assert created.status_code == 201
    (row,) = rows(app)
    assert row.resume_context["facts"] == [{"kind": "skill", "value": "Private resume phrase"}]
    assert set(row.resume_context) == {"facts", "judgments"}
    path = f"/admin/call-requests/{row.id}"
    if close == "approve_then_deny":
        assert call("POST", f"{path}/approve", token(ADMIN)).json()["status"] == "approved"
        assert rows(app)[0].resume_context is not None
    if close == "cancel":
        assert call("POST", "/call-requests/mine/cancel", token()).status_code == 200
    else:
        assert call("POST", f"{path}/deny", token(ADMIN)).json()["status"] == "denied"
    assert rows(app)[0].resume_context is None


def test_tampered_or_foreign_resume_context_is_refused(call, app, catalog_rows) -> None:  # noqa: F811
    good = upload(catalog_rows)
    flipped = {**good, "context": "A" + good["context"][1:]}
    for candidate in (
        flipped,
        upload(catalog_rows, job_id="demo_backend"),
        upload(catalog_rows, requirement_id="demo_not_in_job"),
    ):
        assert call("POST", "/call-requests", token(), json=body(candidate)).status_code == 422
    assert rows(app) == []


def test_admin_reviews_and_each_decision_happens_once(call, app) -> None:
    call("POST", "/call-requests", token(), json=body())
    call("POST", "/call-requests", token("sam@example.com"), json=body())
    admin = token(ADMIN)
    listed = call("GET", "/admin/call-requests", admin).json()["requests"]
    assert [row["email"] for row in listed] == ["pat@example.com", "sam@example.com"]
    assert listed[0]["phone"] == "+919876500143" and "resume_context" not in listed[0]
    path = f"/admin/call-requests/{listed[0]['id']}"
    assert call("POST", f"{path}/approve", admin).json()["status"] == "approved"
    assert call("POST", f"{path}/approve", admin).status_code == 409
    assert call("POST", f"{path}/deny", admin).json()["status"] == "denied"
    assert call("POST", f"{path}/approve", admin).status_code == 409
    assert call("POST", f"/admin/call-requests/{'0' * 32}/deny", admin).status_code == 404
    assert call("POST", f"{path}/delete", admin).status_code == 422
    # The waiting request now comes first, and the person sees the decision.
    listed = call("GET", "/admin/call-requests", admin).json()["requests"]
    assert [row["status"] for row in listed] == ["requested", "denied"]
    assert call("GET", "/call-requests/mine", token()).json()["request"]["status"] == "denied"


def test_old_requests_are_deleted_whatever_their_status(app) -> None:
    old = datetime.now(UTC) - timedelta(days=31)
    with Session(app.state.database_engine) as session:
        session.add(_row(id="1" * 32, created_at=old))
        session.add(_row(id="2" * 32, user_id="b", created_at=old, status="denied"))
        session.add(_row(id="3" * 32, user_id="c"))
        session.commit()
    assert purge_requests(app.state.database_engine) == 2
    assert [row.id for row in rows(app)] == ["3" * 32]


def test_logs_carry_no_personal_data(call, caplog, catalog_rows) -> None:  # noqa: F811
    caplog.set_level(logging.DEBUG)
    call("POST", "/call-requests", token(), json=body(upload(catalog_rows)))
    call("POST", "/call-requests/mine/cancel", token())
    for private in ("9876500143", "pat@example.com", "Pat Example", "Private resume phrase"):
        assert private not in caplog.text


def test_accounts_off_or_unreachable_fail_closed(api_request, app, call) -> None:
    off = create_app(voice_settings())
    headers = {"Authorization": f"Bearer {token(ADMIN)}"}
    assert api_request(off, "GET", "/account", headers=headers).status_code == 503

    def refused(request):
        raise httpx.ConnectError("private detail")

    app.state.auth_keys.transport = httpx.MockTransport(refused)
    assert call("GET", "/account", token(ADMIN)).status_code == 503


def test_admin_emails_are_validated() -> None:
    assert Settings(admin_emails=("A@Example.com", "a@example.com")).admin_emails == (
        "a@example.com",
    )
    for value in ("nobody", "*@example.com,b@example.com", "a b@example.com"):
        with pytest.raises(ValueError):
            Settings(admin_emails=(value,))
    with pytest.raises(ValueError):
        Settings(neon_auth_base_url="http://auth.example.com/auth")
