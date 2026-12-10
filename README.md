# Night Watch

Real-time fraud rule engine for **Byte City Bank**, built for **Mission 01 (Online Preliminary)** of the Byte City AI Hackathon at RUET CSE Fest 2K27.

The service receives a stream of banking events for many simulated nights. For each event it puts the event back in order, keeps every account's balance, holds and freezes correct, and compiles the bank's fraud rules from plain English into exact executable rules. It then returns a single deterministic decision.

> Status: working service; rule compilation requires an API key for at least one provider.

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Returns `{"status":"ok"}` with HTTP 200 |
| `POST` | `/decide` | Accepts one event as JSON and returns its decision as JSON |

**Live base URL:** `https://web-production-1a283ad3.up.railway.app`

## Tech stack

- **Python 3.12+**, **Starlette** (no request/response model overhead) on **Uvicorn**, single worker, all state in memory
- **OpenAI Responses API** (`gpt-6-luna`) for English → rule compilation, with Gemini as fallback (see `app/rules/compiler.py`)
- Minimal console page at `GET /`: one constant HTML string, no build step

## Layout

```
app/main.py            routes, session lookup, error bodies
app/validate.py        400 validation (PS §7, §8.4)
app/session.py         per-night ordering, gap timeout, duplicates, STALE_SEQ
app/engine.py          ledger + decision pipeline (PS §10)
app/features.py        built-in facts + f.* features
app/rules/compiler.py  ruleset compile, cache, single-flight, fallback
app/rules/openai.py    OpenAI Responses API client
app/rules/gemini.py    Gemini fallback client
app/rules/evaluator.py strict condition evaluation (RL §1.3-1.5)
app/ui.py              console page
tests/replay.py        replays a night file against a running server
```

## Setup & run locally

```bash
python -m venv .venv
.venv/Scripts/activate            # Windows  (Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt
export OPENAI_API_KEY=...         # PowerShell: $env:OPENAI_API_KEY="..."
export GEMINI_API_KEY=...         # PowerShell: $env:GEMINI_API_KEY="..."
uvicorn app.main:app --port 8000 --workers 1
```

`OPENAI_API_KEY` is the primary provider's key. `GEMINI_API_KEY` enables the
fallback; either key alone also works. The default chain is
`openai:gpt-6-luna,gemini:gemini-3.5-flash-lite,gemini:gemini-3.5-flash`.
Override it with `LLM_CHAIN` if needed. Set the same variables on the hosting
service. API keys must stay out of Git.

## Testing

```bash
pip install pytest
python -m pytest -q tests/                              # unit + HTTP tests
python tests/replay.py tests/nights/night_0.json http://127.0.0.1:8000
```

## AI tools used

- **Claude Code** (Anthropic): AI coding assistant used for planning and implementation.
- **OpenAI API** (`gpt-6-luna`): primary runtime compiler for English fraud rules.
- **Google Gemini API** (`gemini-3.5-flash-lite`, then `gemini-3.5-flash`): runtime fallback.

## Credits

- Starlette, Uvicorn, and HTTPX (open-source Python libraries).
- OpenAI Responses API and Google Gemini API (rule compilation providers).

## Team

**DU_CodeBreakers** (University of Dhaka)

| Member | GitHub |
|---|---|
| Md. Abdullah Bin Sorwar Chowdhury (Leader) | [@abdullahsorwar](https://github.com/abdullahsorwar) |
| Tahjir Tansim | [@noob-tansim](https://github.com/noob-tansim) |
| Nafees Mubarrat | [@nafeesmubarrat-2090](https://github.com/nafeesmubarrat-2090) |
