"""HTTP API for the anonymous in-meeting questionnaire.

Two authentication channels mirror the two separated ends:

* Cookie session (the ordinary meeting account) is used for host management and
  for the IDENTITY end (``/identity``) that reveals the caller's own random
  acceptance token.
* The ANSWER end (``/answer`` and ``/receipt``) is authenticated by the random
  token in the body/query only — no cookie, no account. This keeps a removed
  member's already-issued identity usable after their meeting session is revoked
  and keeps the answer store free of account identifiers.

The keyed ``/internal/totals`` endpoint is the controlled-backend audit channel:
it returns aggregate totals only and never an identity↔answer mapping.
"""
import os

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .. import polls, state
from ..state import Err

COOKIE = "ms_session"
router = APIRouter(prefix="/api/polls", tags=["polls"])

DEFAULT_INTERNAL_KEY = "ccdev-poll-internal-dev"


def ok(data=None):
    return {"ok": True, "data": data}


def run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Err as e:
        raise HTTPException(status_code=e.status, detail=e.message)


def _session(request: Request):
    sid = request.cookies.get(COOKIE)
    got = state.session_valid(sid) if sid else None
    if got is None:
        raise HTTPException(
            status_code=401,
            detail="会话无效：请重新加入会议；若你已被移出，可用原受理号在匿名答案页作答",
        )
    return got


def _require_host(request: Request):
    _s, u, m = _session(request)
    if u["role"] != "HOST" or m["host_id"] != u["id"]:
        raise HTTPException(status_code=403, detail="只有主持人可以管理匿名问卷")
    return u, m


def _internal_key_ok(request: Request) -> bool:
    import secrets

    provided = request.headers.get("x-internal-key", "")
    expected = os.environ.get("POLL_INTERNAL_KEY", DEFAULT_INTERNAL_KEY)
    return bool(provided) and secrets.compare_digest(provided, expected)


# ------------------------------------------------------------------ models
class PollCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    kind: str = Field(pattern="^(SINGLE|MULTI)$")
    options: list[object] = Field(min_length=2, max_length=10)
    windowSeconds: int = 120
    threshold: int = 5
    openNow: bool = True


class PollPatchIn(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    kind: str | None = Field(default=None, pattern="^(SINGLE|MULTI)$")
    options: list[object] | None = Field(default=None, min_length=2, max_length=10)
    windowSeconds: int | None = None
    threshold: int | None = None


class ReopenIn(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    kind: str | None = Field(default=None, pattern="^(SINGLE|MULTI)$")
    options: list[object] | None = Field(default=None, min_length=2, max_length=10)
    windowSeconds: int | None = None
    threshold: int | None = None


class IdentityIn(BaseModel):
    pass


class AnswerIn(BaseModel):
    token: str = Field(min_length=8, max_length=128)
    choices: list[str] = Field(min_length=1, max_length=10)


class ReceiptIn(BaseModel):
    token: str = Field(min_length=8, max_length=128)


# ------------------------------------------------------- cookie: list/manage
@router.get("")
def list_polls(request: Request):
    _s, u, m = _session(request)
    if u["role"] == "HOST" and m["host_id"] == u["id"]:
        return ok(run(polls.list_host, m["id"], u["id"]))
    return ok(run(polls.list_member, m["id"], u["id"]))


@router.post("")
def create_poll(body: PollCreateIn, request: Request):
    u, m = _require_host(request)
    res = run(
        polls.create_poll,
        m["id"], u["id"], body.title, body.kind, body.options,
        body.windowSeconds, body.threshold, body.openNow,
    )
    return ok(res)


@router.patch("/{qid}")
def patch_poll(qid: str, body: PollPatchIn, request: Request):
    u, _m = _require_host(request)
    return ok(run(
        polls.update_draft, qid, u["id"],
        title=body.title, kind=body.kind, options_raw=body.options,
        window_seconds=body.windowSeconds, threshold=body.threshold,
    ))


@router.post("/{qid}/open")
def open_draft(qid: str, request: Request):
    u, _m = _require_host(request)
    return ok(run(polls.open_draft, qid, u["id"]))


@router.get("/{qid}/host")
def host_detail(qid: str, request: Request):
    u, _m = _require_host(request)
    return ok(run(polls.host_detail, qid, u["id"]))


@router.post("/{qid}/close")
def close_poll(qid: str, request: Request):
    u, _m = _require_host(request)
    return ok(run(polls.close_poll, qid, u["id"]))


@router.post("/{qid}/withdraw")
def withdraw_poll(qid: str, request: Request):
    u, _m = _require_host(request)
    return ok(run(polls.withdraw_poll, qid, u["id"]))


@router.post("/{qid}/reopen")
def reopen_poll(qid: str, body: ReopenIn, request: Request):
    u, _m = _require_host(request)
    overrides = {k: v for k, v in body.model_dump().items() if v is not None}
    # Map camelCase API fields to the domain's snake/raw names.
    if "windowSeconds" in overrides:
        overrides["windowSeconds"] = overrides.pop("windowSeconds")
    return ok(run(polls.reopen_poll, qid, u["id"], overrides))


# ------------------------------------------- identity end (cookie, own token)
@router.post("/{qid}/identity")
def claim_identity(qid: str, request: Request):
    _s, u, _m = _session(request)
    return ok(run(polls.claim_identity, qid, u["id"]))


# ----------------------------- public summary (no session required; qid cap)
@router.get("/{qid}/public-summary")
def public_summary(qid: str):
    return ok(run(polls.public_summary, qid))


# --------------------------------------------- answer end (token only, no cookie)
@router.post("/{qid}/answer")
def submit_answer(qid: str, body: AnswerIn):
    return ok(run(polls.submit_answer, qid, body.token, body.choices))


@router.post("/{qid}/receipt")
def receipt_post(qid: str, body: ReceiptIn):
    return ok(run(polls.receipt_lookup, qid, body.token))


@router.get("/{qid}/receipt")
def receipt_get(qid: str, token: str = ""):
    return ok(run(polls.receipt_lookup, qid, token))


# ----------------------- controlled backend totals (keyed; totals only)
@router.get("/{qid}/internal/totals")
def internal_totals(qid: str, request: Request, x_internal_key: str | None = Header(default=None)):
    if not _internal_key_ok(request):
        raise HTTPException(status_code=401, detail="受控后台接口需要有效的 X-Internal-Key")
    return ok(run(polls.internal_totals, qid))


__all__ = ["router"]
