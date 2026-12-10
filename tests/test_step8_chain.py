import asyncio
import time

import pytest

from app.rules import claude, compiler, gemini

GOOD = {"when": {"fact": "event.amount", "op": "gte", "value": 500},
        "then": {"decision": "hold", "reason": "account takeover", "freeze": False}, "stop": False}


def answer(items):
    return [{"id": it["id"], **GOOD} for it in items]


@pytest.fixture
def calls(monkeypatch):
    log = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.delenv("LLM_CHAIN", raising=False)
    return log


def patch(monkeypatch, log, claude_mode, gemini_mode="ok"):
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
    monkeypatch.setattr(claude, "generate", lambda *a, **k: fake(claude_mode, "claude", *a, **k))
    monkeypatch.setattr(gemini, "generate", lambda *a, **k: fake(gemini_mode, "gemini", *a, **k))


def run(items):
    return asyncio.run(compiler.compile_batch(items, time.monotonic() + compiler.COMPILE_DEADLINE_S))


ITEMS = [{"id": "r0", "text": "t"}]


def test_claude_primary_used_and_output_normalised(monkeypatch, calls):
    patch(monkeypatch, calls, "ok")
    out = run(ITEMS)
    assert out["t"]["then"] == {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}
    assert [c[:2] for c in calls] == [("claude", "claude-haiku-5-5")]


def test_rate_limit_falls_back_to_gemini_fast(monkeypatch, calls):
    patch(monkeypatch, calls, "429")
    t0 = time.monotonic()
    run(ITEMS)
    assert [c[0] for c in calls] == ["claude", "gemini"]
    assert time.monotonic() - t0 < 0.5


def test_bad_output_falls_back(monkeypatch, calls):
    patch(monkeypatch, calls, "garbage")
    run(ITEMS)
    assert [c[0] for c in calls] == ["claude", "gemini"]


def test_stall_falls_back_within_deadline(monkeypatch, calls):
    patch(monkeypatch, calls, "stall")
    t0 = time.monotonic()
    run(ITEMS)
    dt = time.monotonic() - t0
    assert [c[0] for c in calls] == ["claude", "gemini"]
    assert calls[0][2] == compiler.FIRST_ATTEMPT_S          # primary capped at 2.5 s
    assert dt < compiler.COMPILE_DEADLINE_S


def test_everything_stalls_gives_compile_error_before_deadline(monkeypatch, calls):
    patch(monkeypatch, calls, "stall", "stall")
    t0 = time.monotonic()
    with pytest.raises(compiler.CompileError):
        run(ITEMS)
    assert time.monotonic() - t0 < compiler.COMPILE_DEADLINE_S + 0.1


def test_missing_claude_key_skips_to_gemini(monkeypatch, calls):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    patch(monkeypatch, calls, "ok")
    run(ITEMS)
    assert [c[:2] for c in calls] == [("gemini", "gemini-3.5-flash-lite")]


def test_no_keys_at_all(monkeypatch, calls):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(compiler.CompileError):
        run(ITEMS)


def test_chain_override(monkeypatch, calls):
    monkeypatch.setenv("LLM_CHAIN", "gemini:gemini-3.5-flash,claude:claude-sonnet-5-5")
    patch(monkeypatch, calls, "ok", "429")
    run(ITEMS)
    assert [c[:2] for c in calls] == [("gemini", "gemini-3.5-flash"), ("claude", "claude-sonnet-5-5")]


def test_extract_json_handles_fences_and_preamble():
    assert claude._extract_json('```json\n{"rules": []}\n```') == {"rules": []}
    assert claude._extract_json('Here you go:\n{"rules": [1]}') == {"rules": [1]}
