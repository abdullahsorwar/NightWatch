import asyncio
import time

import httpx
import pytest

from app.rules import compiler, gemini, openai

GOOD = {"when": {"fact": "event.amount", "op": "gte", "value": 500},
        "then": {"decision": "hold", "reason": "account takeover", "freeze": False}, "stop": False}


def answer(items):
    return [{"id": it["id"], **GOOD} for it in items]


@pytest.fixture
def calls(monkeypatch):
    log = []
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.delenv("LLM_CHAIN", raising=False)
    return log


def patch(monkeypatch, log, openai_mode, gemini_mode="ok"):
    async def fake(mode, prov, items, model, timeout, key_index=0):
        log.append((prov, model, round(timeout, 1)))
        if mode == "ok":
            return answer(items)
        if mode == "429":
            raise gemini.GeminiError(f"{model}: 429")
        if mode == "stall":
            await asyncio.sleep(timeout)
            raise gemini.GeminiError(f"{model}: timeout")
        if mode == "garbage":
            return [{"id": items[0]["id"], "when": {"fact": "x", "op": "??"}, "then": {}, "stop": 1}]
    monkeypatch.setattr(openai, "generate", lambda *a, **k: fake(openai_mode, "openai", *a, **k))
    monkeypatch.setattr(gemini, "generate", lambda *a, **k: fake(gemini_mode, "gemini", *a, **k))


def run(items):
    return asyncio.run(compiler.compile_batch(items, time.monotonic() + compiler.COMPILE_DEADLINE_S))


ITEMS = [{"id": "r0", "text": "t"}]


def test_openai_primary_used_and_output_normalised(monkeypatch, calls):
    patch(monkeypatch, calls, "ok")
    out = run(ITEMS)
    assert out["t"]["then"] == {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}
    assert [c[:2] for c in calls] == [("openai", "gpt-6-luna")]


def test_rate_limit_falls_back_to_gemini_fast(monkeypatch, calls):
    patch(monkeypatch, calls, "429")
    t0 = time.monotonic()
    run(ITEMS)
    assert [c[0] for c in calls] == ["openai", "gemini"]
    assert time.monotonic() - t0 < 0.5


def test_bad_output_falls_back(monkeypatch, calls):
    patch(monkeypatch, calls, "garbage")
    run(ITEMS)
    assert [c[0] for c in calls] == ["openai", "gemini"]


def test_stall_falls_back_within_deadline(monkeypatch, calls):
    patch(monkeypatch, calls, "stall")
    t0 = time.monotonic()
    run(ITEMS)
    dt = time.monotonic() - t0
    assert [c[0] for c in calls] == ["openai", "gemini"]
    assert calls[0][2] == compiler.FIRST_ATTEMPT_S
    assert dt < compiler.COMPILE_DEADLINE_S


def test_everything_stalls_gives_compile_error_before_deadline(monkeypatch, calls):
    patch(monkeypatch, calls, "stall", "stall")
    t0 = time.monotonic()
    with pytest.raises(compiler.CompileError):
        run(ITEMS)
    assert time.monotonic() - t0 < compiler.COMPILE_DEADLINE_S + 0.1


def test_missing_openai_key_skips_to_gemini(monkeypatch, calls):
    monkeypatch.delenv("OPENAI_API_KEY")
    patch(monkeypatch, calls, "ok")
    run(ITEMS)
    assert [c[:2] for c in calls] == [("gemini", "gemini-3.5-flash-lite")]


def test_no_keys_at_all(monkeypatch, calls):
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(compiler.CompileError):
        run(ITEMS)


def test_chain_override(monkeypatch, calls):
    monkeypatch.setenv("LLM_CHAIN", "gemini:gemini-3.5-flash,openai:gpt-6-luna")
    patch(monkeypatch, calls, "ok", "429")
    run(ITEMS)
    assert [c[:2] for c in calls] == [("gemini", "gemini-3.5-flash"), ("openai", "gpt-6-luna")]


def test_openai_responses_payload_and_parse(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    seen = []

    def handle(request):
        seen.append((request.headers["Authorization"], request.url, request.read()))
        return httpx.Response(200, json={"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": '{"rules":[{"id":"r0"}]}'}]}
        ]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(openai, "client", lambda: client)

    async def run_request():
        try:
            assert await openai.generate(ITEMS, "gpt-6-luna", 2.5) == [{"id": "r0"}]
        finally:
            await client.aclose()

    asyncio.run(run_request())
    import json
    auth, url, raw = seen[0]
    body = json.loads(raw)
    assert auth == "Bearer test"
    assert str(url) == openai.URL
    assert body["model"] == "gpt-6-luna"
    assert body["text"] == {"format": {"type": "json_object"}}
    assert body["reasoning"] == {"effort": "none"}
    assert body["store"] is False


@pytest.mark.parametrize("data", [
    [],
    {"status": "completed", "output": None},
    {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []},
    {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal"}]}]},
    {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": "{}"}]}]},
])
def test_openai_invalid_responses_fall_back(data):
    with pytest.raises(gemini.GeminiError):
        openai.parse_response(data, "gpt-6-luna")


def test_model_event_type_alias_is_canonicalised():
    raw = {"when": {"fact": "event.type", "op": "eq", "value": "MFS_CASH_OUT"},
           "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True}, "stop": True}
    assert gemini.normalise(raw)["when"]["value"] == "MFS_CASHOUT"
