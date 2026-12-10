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

_TBD: filled in as the build progresses (language, framework, LLM used for rule compilation, hosting)._

## Setup & run locally

_TBD._

## Testing

_TBD: replay of the Night 0 practice file (`Night_Watch_Night_0.json`) plus our own edge-case nights._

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
