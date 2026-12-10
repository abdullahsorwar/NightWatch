"""Gemini REST client + output normalisation for the rule compiler."""
import json
import os
import time

import httpx

from .prompt import SYSTEM_PROMPT

BASE = "https://generativelanguage.googleapis.com/v1beta/models"
PRIMARY = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
FALLBACK = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash")   # separate free-tier quota

_client: httpx.AsyncClient | None = None


class GeminiError(Exception):
    pass


def _keys():
    return [k for k in (os.environ.get("GEMINI_API_KEY"), os.environ.get("GEMINI_API_KEY_2")) if k]


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(http2=False, timeout=10,
                                    limits=httpx.Limits(max_keepalive_connections=20, keepalive_expiry=120))
    return _client


async def generate(rules: list[dict], model: str, timeout: float, key_index: int = 0) -> list[dict]:
    """rules: [{"id","text"}] -> raw parsed list of {"id","when","then","stop"}."""
    keys = _keys()
    if not keys:
        raise GeminiError("GEMINI_API_KEY not set")
    key = keys[key_index % len(keys)]
    user = "Compile these rules:\n" + json.dumps(
        [{"id": r["id"], "text": r["text"]} for r in rules], ensure_ascii=False)
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                             "thinkingConfig": {"thinkingLevel": "minimal"}},   # 0.9-6.5s -> ~1.2s
    }
    try:
        r = await client().post(f"{BASE}/{model}:generateContent", json=body, timeout=timeout,
                                headers={"x-goog-api-key": key})
    except httpx.HTTPError as e:
        raise GeminiError(f"{model}: {type(e).__name__}") from e
    if r.status_code != 200:
        raise GeminiError(f"{model}: HTTP {r.status_code} {r.text[:200]}")
    try:
        parts = r.json()["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        data = json.loads(text)
    except (KeyError, IndexError, ValueError) as e:
        raise GeminiError(f"{model}: unparseable output") from e
    out = data.get("rules") if isinstance(data, dict) else data
    if not isinstance(out, list):
        raise GeminiError(f"{model}: no rules array")
    return out


# ---- normalisation / validation ------------------------------------------------
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}
REASON_WORDS = {"NO_FRAUD_REASON": "NONE", "NO_FRAUD": "NONE", "NO_REASON": "NONE"}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
OP_ALIASES = {"==": "eq", "!=": "neq", ">": "gt", ">=": "gte", "<": "lt", "<=": "lte",
              "notin": "not_in", "not in": "not_in", "containsany": "contains_any", "ismissing": "is_missing"}
EVENT_TYPE_ALIASES = {"MFS_CASH_OUT": "MFS_CASHOUT", "CARD_PAYMENT": "CARD_TXN",
                      "BILL_PAYMENT": "BILL_PAY"}


def _code(v) -> str:
    return str(v).strip().upper().replace(" ", "_").replace("-", "_")


def _cond(c, depth=0):
    if depth > 8 or not isinstance(c, dict):
        raise GeminiError("bad condition")
    for k in ("all", "any"):
        if k in c:
            kids = c[k]
            if not isinstance(kids, list):
                raise GeminiError(f"{k} not a list")
            return {k: [_cond(x, depth + 1) for x in kids]}
    if "not" in c:
        return {"not": _cond(c["not"], depth + 1)}
    fact, op = c.get("fact"), c.get("op")
    if not isinstance(fact, str) or not fact or not isinstance(op, str):
        raise GeminiError("bad leaf")
    op = OP_ALIASES.get(op.strip().lower(), op.strip().lower())
    if op not in OPS:
        raise GeminiError(f"unknown op {op}")
    value = c.get("value")
    if fact.strip() == "event.type":
        if isinstance(value, str):
            value = EVENT_TYPE_ALIASES.get(value, value)
        elif isinstance(value, list):
            value = [EVENT_TYPE_ALIASES.get(v, v) if isinstance(v, str) else v for v in value]
    if op in ("in", "not_in", "contains_any") and not isinstance(value, list):
        raise GeminiError(f"{op} needs a list")
    if op in ("gt", "gte", "lt", "lte") and (isinstance(value, bool) or not isinstance(value, (int, float))):
        raise GeminiError(f"{op} needs a number")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return {"fact": fact.strip(), "op": op, "value": None if op == "is_missing" else value}


def normalise(rule: dict) -> dict:
    then = rule.get("then") or {}
    decision = _code(then.get("decision", ""))
    reason = _code(then.get("reason", "NONE"))
    reason = REASON_WORDS.get(reason, reason)
    if decision not in DECISIONS:
        raise GeminiError(f"bad decision {decision}")
    if reason not in REASONS:
        raise GeminiError(f"bad reason {reason}")
    freeze = then.get("freeze") is True and decision == "DECLINE"
    stop = rule.get("stop")
    if not isinstance(stop, bool):
        raise GeminiError("stop not boolean")
    return {"when": _cond(rule.get("when")),
            "then": {"decision": decision, "reason": reason, "freeze": freeze},
            "stop": stop}
