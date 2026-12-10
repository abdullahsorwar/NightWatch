"""Night Watch HTTP layer. Plain Starlette: no request/response model overhead."""
import json

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from .engine import process
from .session import ACK, SESSIONS, Session
from .ui import INDEX_HTML
from .validate import MONEY, validate_event

ACK_BODY = ACK[1]

_JSON = "application/json"
_HEALTH = b'{"status":"ok"}'
_ACK = b'{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}'


def jresp(status: int, body) -> Response:
    raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    return Response(raw, status_code=status, media_type=_JSON)


def err(status: int, code: str) -> Response:
    return jresp(status, {"error": code})


async def health(_: Request) -> Response:
    return Response(_HEALTH, media_type=_JSON)


async def index(_: Request) -> Response:
    return Response(INDEX_HTML, media_type="text/html")


async def decide(request: Request) -> Response:
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return err(400, "MALFORMED_JSON")
    if not isinstance(ev, dict):
        return err(400, "MALFORMED_JSON")
    code = validate_event(ev)
    if code:
        return err(400, code)

    sid = ev["session_id"]
    sess = SESSIONS.get(sid)
    if sess is None:
        if ev["type"] != "SESSION_START":
            return err(400, "UNKNOWN_SESSION")
        if ev["seq"] != 1:
            return err(400, "INVALID_FIELD")
        sess = SESSIONS[sid] = Session(sid, ev, process)
    elif ev["type"] in MONEY:
        if ev["account_id"] not in sess.account_ids:
            return err(400, "UNKNOWN_ACCOUNT")
        if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" \
                and ev["counterparty"]["account_id"] not in sess.account_ids:
            return err(400, "UNKNOWN_ACCOUNT")

    status, body = await sess.submit(ev)
    if status == 200 and body is ACK_BODY:
        return Response(_ACK, media_type=_JSON)
    return jresp(status, body)


app = Starlette(routes=[
    Route("/", index, methods=["GET"]),
    Route("/health", health, methods=["GET"]),
    Route("/decide", decide, methods=["POST"]),
])
