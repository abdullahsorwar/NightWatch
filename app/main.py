"""Night Watch HTTP layer. Plain Starlette: no request/response model overhead."""
import json

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from .ui import INDEX_HTML
from .validate import validate_event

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
    return Response(_ACK, media_type=_JSON)  # step 1 placeholder


app = Starlette(routes=[
    Route("/", index, methods=["GET"]),
    Route("/health", health, methods=["GET"]),
    Route("/decide", decide, methods=["POST"]),
])
