"""OpenAI Responses API client for batched English rule compilation."""
import json
import os

import httpx

from .gemini import GeminiError as LLMError
from .prompt import SYSTEM_PROMPT

URL = "https://api.openai.com/v1/responses"
_client: httpx.AsyncClient | None = None


def has_key() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY"))


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(http2=False, timeout=10,
                                    limits=httpx.Limits(max_keepalive_connections=20, keepalive_expiry=120))
    return _client


def parse_response(data: dict, model: str) -> list[dict]:
    """Accept only a completed, non-refusal response with a rules array."""
    if not isinstance(data, dict):
        raise LLMError(f"{model}: unparseable response")
    if data.get("status") != "completed":
        reason = (data.get("incomplete_details") or {}).get("reason") or data.get("status")
        raise LLMError(f"{model}: response {reason}")
    chunks = []
    output = data.get("output")
    if not isinstance(output, list):
        raise LLMError(f"{model}: no output array")
    for item in output:
        if not isinstance(item, dict):
            raise LLMError(f"{model}: malformed output item")
        if item.get("type") != "message":
            continue
        content = item.get("content")
        if not isinstance(content, list):
            raise LLMError(f"{model}: malformed message")
        for part in content:
            if not isinstance(part, dict):
                raise LLMError(f"{model}: malformed message part")
            if part.get("type") == "refusal":
                raise LLMError(f"{model}: refusal")
            if part.get("type") == "output_text":
                chunks.append(part.get("text", ""))
    try:
        parsed = json.loads("".join(chunks))
    except (TypeError, ValueError) as exc:
        raise LLMError(f"{model}: unparseable output") from exc
    rules = parsed.get("rules") if isinstance(parsed, dict) else None
    if not isinstance(rules, list):
        raise LLMError(f"{model}: no rules array")
    return rules


async def generate(rules: list[dict], model: str, timeout: float) -> list[dict]:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise LLMError("OPENAI_API_KEY not set")
    user = "Compile these rules. Answer with the JSON object only.\n" + json.dumps(
        [{"id": r["id"], "text": r["text"]} for r in rules], ensure_ascii=False)
    body = {
        "model": model,
        "input": [{"role": "system", "content": SYSTEM_PROMPT},
                  {"role": "user", "content": user}],
        "text": {"format": {"type": "json_object"}},
        "reasoning": {"effort": "none"},
        "max_output_tokens": 4096,
        "store": False,
    }
    try:
        response = await client().post(URL, json=body, timeout=timeout,
                                       headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError as exc:
        raise LLMError(f"{model}: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise LLMError(f"{model}: HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise LLMError(f"{model}: unparseable response") from exc
    return parse_response(data, model)
