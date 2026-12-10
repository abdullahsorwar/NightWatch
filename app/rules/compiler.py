"""English ruleset -> compiled ruleset (STRATEGY.md §5).

Owner: rule compiler. SKELETON: compile_text() is the single place where the
Gemini call goes. Everything around it (ordering, cache, single-flight, deadline,
enabled filter, facts read) is already in place.

Compiled rule shape (Rule Language §1.1):
  {"id", "priority", "when": condition,
   "then": {"decision", "reason", "freeze"}, "stop"}
"""
import asyncio
import hashlib

from .evaluator import facts_in

COMPILE_DEADLINE_S = 6.0

_cache: dict[str, dict] = {}            # sha256(text) -> {"when","then","stop"}
_inflight: dict[str, asyncio.Future] = {}


class CompileError(Exception):
    pass


class CompiledRuleset:
    __slots__ = ("default", "rules", "reads")

    def __init__(self, default: dict, rules: list):
        self.default = default
        # enabled only, lower priority first, ties by id (code point order)
        self.rules = sorted((r for r in rules if r["enabled"]),
                            key=lambda r: (r["priority"], r["id"]))
        reads = set()
        for r in self.rules:
            facts_in(r["when"], reads)
        # facts reported in the response: everything except event.* fields
        self.reads = sorted(f for f in reads if isinstance(f, str) and not f.startswith("event."))


def empty_ruleset(default: dict) -> CompiledRuleset:
    """Used after a failed SESSION_START: no rules, only the default."""
    return CompiledRuleset(default, [])


async def compile_text(text: str) -> dict:
    """TODO(rule compiler): call Gemini (gemini-3.5-flash-lite, fallback
    gemini-3.5-flash) with the keyword-table system prompt + responseSchema,
    then validate/normalise. Must return {"when", "then", "stop"} or raise
    CompileError. Until implemented, rules never match (empty `any`)."""
    return {"when": {"any": []},
            "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
            "stop": False}


async def _compile_cached(text: str) -> dict:
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    hit = _cache.get(key)
    if hit is not None:
        return hit
    fut = _inflight.get(key)
    if fut is not None:                    # single-flight: share the in-progress call
        return await asyncio.shield(fut)
    fut = asyncio.get_running_loop().create_future()
    _inflight[key] = fut
    try:
        result = await compile_text(text)
        _cache[key] = result
        fut.set_result(result)
        return result
    except BaseException as e:
        fut.set_exception(e)
        fut.exception()                    # mark retrieved
        raise
    finally:
        _inflight.pop(key, None)


async def compile_ruleset(ruleset: dict) -> CompiledRuleset:
    """Raises CompileError -> caller answers 422 COMPILATION_FAILED."""
    default = ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"}
    raw = ruleset.get("rules") or []
    todo = [r for r in raw if r.get("enabled")]
    try:
        parts = await asyncio.wait_for(
            asyncio.gather(*(_compile_cached(r["text"]) for r in todo)),
            timeout=COMPILE_DEADLINE_S)
    except CompileError:
        raise
    except Exception as e:  # timeout, network, bad output
        raise CompileError(str(e)) from e
    compiled = [{"id": r["id"], "priority": r["priority"], "enabled": True, **p}
                for r, p in zip(todo, parts)]
    return CompiledRuleset(default, compiled)
