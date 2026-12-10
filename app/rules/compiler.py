"""English ruleset -> compiled ruleset (STRATEGY.md §5).

Compiled rule shape (Rule Language §1.1):
  {"id", "priority", "enabled", "when": condition,
   "then": {"decision", "reason", "freeze"}, "stop"}

* Only enabled rules are compiled (disabled ones are skipped completely).
* Process-wide cache keyed by sha256(text); concurrent nights asking for the same
  text share one in-flight request (single-flight).
* All uncached texts of one ruleset go to one provider in ONE call.
* Hard deadline COMPILE_DEADLINE_S for the whole ruleset; one retry if time allows.
"""
import asyncio
import hashlib
import logging
import os
import time

from . import gemini, openai
from .evaluator import facts_in

log = logging.getLogger("nightwatch.compiler")

COMPILE_DEADLINE_S = 7.3
FIRST_ATTEMPT_S = 5.0
MIN_RETRY_S = 1.2

_cache: dict[str, dict] = {}                 # sha256(text) -> {"when","then","stop"}
_inflight: dict[str, asyncio.Future] = {}


class CompileError(Exception):
    pass


class CompiledRuleset:
    __slots__ = ("default", "rules", "reads")

    def __init__(self, default: dict, rules: list):
        self.default = default
        self.rules = sorted((r for r in rules if r["enabled"]), key=lambda r: (r["priority"], r["id"]))
        reads = set()
        for r in self.rules:
            facts_in(r["when"], reads)
        self.reads = sorted(f for f in reads if isinstance(f, str) and not f.startswith("event."))


def empty_ruleset(default: dict) -> CompiledRuleset:
    return CompiledRuleset(default, [])


def _key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def provider_chain() -> list[tuple[str, str]]:
    """LLM_CHAIN="openai:gpt-6-luna,gemini:gemini-3.5-flash-lite,gemini:gemini-3.5-flash".
    Providers without a key are skipped, so the chain degrades to whatever is configured."""
    spec = os.environ.get("LLM_CHAIN",
                          "openai:gpt-6-luna,gemini:gemini-3.5-flash-lite,gemini:gemini-3.5-flash")
    chain = []
    for part in spec.split(","):
        prov, _, model = part.strip().partition(":")
        if prov == "openai" and openai.has_key():
            chain.append((prov, model))
        elif prov == "gemini" and gemini._keys():
            chain.append((prov, model))
    return chain


async def compile_batch(items: list[dict], deadline: float) -> dict[str, dict]:
    """items: [{"id","text"}] (unique texts) -> {text: normalised rule}. Raises CompileError.
    Walks the provider chain until one answer validates or the deadline is near."""
    chain, last = provider_chain(), None
    if not chain:
        raise CompileError("no LLM provider configured")
    for attempt, (prov, model) in enumerate(chain):
        remaining = deadline - time.monotonic()
        if attempt > 0 and remaining < MIN_RETRY_S:
            break
        is_last = attempt == len(chain) - 1 or remaining < FIRST_ATTEMPT_S + MIN_RETRY_S
        budget = remaining - 0.1 if is_last else FIRST_ATTEMPT_S
        if budget <= 0.2:
            break
        t0 = time.monotonic()
        try:
            gen = openai.generate if prov == "openai" else gemini.generate
            raw = await gen(items, model, budget)
            by_id = {r.get("id"): r for r in raw if isinstance(r, dict)}
            out = {}
            for it in items:
                if it["id"] not in by_id:
                    raise gemini.GeminiError(f"missing rule {it['id']} in output")
                out[it["text"]] = gemini.normalise(by_id[it["id"]])
            log.info("compiled %d rule(s) with %s:%s in %.2fs", len(items), prov, model, time.monotonic() - t0)
            return out
        except gemini.GeminiError as e:
            last = e
            log.warning("compile attempt %d (%s:%s) failed after %.2fs: %s",
                        attempt + 1, prov, model, time.monotonic() - t0, e)
    raise CompileError(str(last) if last else "deadline")


async def compile_ruleset(ruleset: dict, deadline: float | None = None) -> CompiledRuleset:
    """Raises CompileError -> caller answers 422 COMPILATION_FAILED."""
    deadline = min(time.monotonic() + COMPILE_DEADLINE_S,
                   deadline if deadline is not None else float("inf"))
    default = ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"}
    enabled = [r for r in (ruleset.get("rules") or []) if r.get("enabled")]

    wait, mine = {}, {}                       # text -> future (someone else's / ours)
    for r in enabled:
        k = _key(r["text"])
        if k in _cache or r["text"] in wait or r["text"] in mine:
            continue
        if k in _inflight:
            wait[r["text"]] = _inflight[k]
        else:
            fut = asyncio.get_running_loop().create_future()
            _inflight[k] = mine[r["text"]] = fut

    if mine:
        items = [{"id": f"r{i}", "text": t} for i, t in enumerate(mine)]
        try:
            got = await compile_batch(items, deadline)
        except Exception as e:
            for t, fut in mine.items():
                _inflight.pop(_key(t), None)
                fut.set_exception(CompileError(str(e)))
                fut.exception()               # mark retrieved
            raise CompileError(str(e)) from e
        for t, fut in mine.items():
            _cache[_key(t)] = got[t]
            _inflight.pop(_key(t), None)
            fut.set_result(got[t])

    for t, fut in wait.items():
        try:
            await asyncio.wait_for(asyncio.shield(fut), max(0.1, deadline - time.monotonic()))
        except Exception as e:
            raise CompileError(f"shared compile failed: {e}") from e

    compiled = [{"id": r["id"], "priority": r["priority"], "enabled": True, **_cache[_key(r["text"])]}
                for r in enabled]
    return CompiledRuleset(default, compiled)
