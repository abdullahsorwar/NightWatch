# Night Watch

Real-time fraud rule engine for **Byte City Bank**, built for **Mission 01 (Online Preliminary)** of the Byte City AI Hackathon at RUET CSE Fest 2K27.

The service receives a stream of banking events for many simulated nights. For each event it puts the event back in order, keeps every account's balance, holds and freezes correct, and compiles the bank's fraud rules from plain English into exact executable rules. It then returns a single deterministic decision.

> Status: 🚧 in development during the contest window (10 Dec 2026, 6:00 PM – 10:00 PM BST).

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Returns `{"status":"ok"}` with HTTP 200 |
| `POST` | `/decide` | Accepts one event as JSON and returns its decision as JSON |

**Live base URL:** _TBD_

## Tech stack

- **Python 3.12+**, **Starlette** (no request/response model overhead) on **Uvicorn**, single worker, all state in memory
- **Google Gemini API** for English → rule compilation (see `app/rules/compiler.py`)
- Minimal console page at `GET /`: one constant HTML string, no build step

## Layout

```
app/main.py            routes, session lookup, error bodies
app/validate.py        400 validation (PS §7, §8.4)
app/session.py         per-night ordering, gap timeout, duplicates, STALE_SEQ
app/engine.py          ledger + decision pipeline (PS §10)
app/features.py        built-in facts + f.* features            (TODO: f.*)
app/rules/compiler.py  ruleset compile, cache, single-flight     (TODO: Gemini call)
app/rules/evaluator.py strict condition evaluation (RL §1.3-1.5)
app/ui.py              console page
tests/replay.py        replays a night file against a running server
```

## Setup & run locally

```bash
python -m venv .venv
.venv/Scripts/activate            # Windows  (Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt
export GEMINI_API_KEY=...         # PowerShell: $env:GEMINI_API_KEY="..."
uvicorn app.main:app --port 8000 --workers 1
```

## Testing

```bash
pip install pytest
python -m pytest -q tests/                              # unit + HTTP tests
python tests/replay.py tests/nights/night_0.json http://127.0.0.1:8000
```

## AI tools used

- **Claude Code** (Anthropic): AI coding assistant used for planning and implementation.
- **Google Gemini API** (free tier, `gemini-3.5-flash-lite` with `gemini-3.5-flash` as fallback): used at runtime to compile the bank's English fraud rules into the exact JSON rule language.

## Credits

_Open-source libraries, frameworks and APIs will be credited here._

## Team

**DU_CodeBreakers** (University of Dhaka)

| Member | GitHub |
|---|---|
| Md. Abdullah Bin Sorwar Chowdhury (Leader) | [@abdullahsorwar](https://github.com/abdullahsorwar) |
| Tahjir Tansim | [@noob-tansim](https://github.com/noob-tansim) |
| Nafees Mubarrat | [@nafeesmubarrat-2090](https://github.com/nafeesmubarrat-2090) |
