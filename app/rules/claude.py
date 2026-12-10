"""Anthropic (Claude) client for the rule compiler. Same contract as gemini.generate."""
import json
import os

import anthropic

from .gemini import GeminiError as LLMError
from .prompt import SYSTEM_PROMPT

_client: anthropic.AsyncAnthropic | None = None


def has_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        # max_retries=0: the compiler's own provider chain does the fallback.
        _client = anthropic.AsyncAnthropic(max_retries=0, timeout=10.0)
    return _client


def _extract_json(text: str):
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t[3:]
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    start = min((i for i in (t.find("{"), t.find("[")) if i != -1), default=-1)
    if start > 0:
        t = t[start:]
    return json.loads(t)


async def generate(rules: list[dict], model: str, timeout: float, key_index: int = 0) -> list[dict]:
    user = ("Compile these rules. Answer with the JSON object only.\n"
            + json.dumps([{"id": r["id"], "text": r["text"]} for r in rules], ensure_ascii=False))
    try:
        resp = await client().with_options(timeout=timeout).messages.create(
            model=model,
            max_tokens=4096,
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            thinking={"type": "disabled"},          # Haiku 5.5: allowed at effort high or below
            output_config={"effort": "low"},
        )
    except anthropic.RateLimitError as e:
        raise LLMError(f"{model}: 429 rate limited") from e
    except anthropic.APITimeoutError as e:
        raise LLMError(f"{model}: timeout") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"{model}: HTTP {e.status_code} {str(e.message)[:200]}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError(f"{model}: connection error") from e
    if resp.stop_reason not in ("end_turn", "stop_sequence"):
        raise LLMError(f"{model}: stop_reason {resp.stop_reason}")
    text = "".join(b.text for b in resp.content if b.type == "text")
    try:
        data = _extract_json(text)
    except ValueError as e:
        raise LLMError(f"{model}: unparseable output") from e
    out = data.get("rules") if isinstance(data, dict) else data
    if not isinstance(out, list):
        raise LLMError(f"{model}: no rules array")
    return out
