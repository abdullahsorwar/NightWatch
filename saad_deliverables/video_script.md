# Night Watch — Explanation Video Script (Target: ~3:30 / 3–4 minutes)

> **Recording notes:** ~500 spoken words (~140 wpm = ~3.5 minutes). Suggested screen visuals are in `[brackets]`.

---

**[0:00 – 0:30 | Intro & Architecture]**
*[Show `README.md` or `app/main.py` + `railway.json`]*

Hi, we're team DU_CodeBreakers, and this is Night Watch, our real-time fraud rule engine for Byte City Bank.
We built the service in Python 3.12 on plain Starlette running under a single Uvicorn worker (`--workers 1`). Skipping Pydantic request/response models lets us parse raw request bytes directly with `json.loads` in `app/main.py`, so we return exact 400 error codes—like `MALFORMED_JSON`, `MISSING_FIELD`, and `INVALID_FIELD`—without framework overhead. Because we run a single async worker, all per-night state lives in memory inside a `SESSIONS` dictionary keyed by `session_id`, giving complete isolation between concurrent nights with zero database round-trips.

**[0:30 – 1:20 | Ordering, Gap Timeout & Idempotency]**
*[Show `app/session.py`]*

Next, messy network delivery is handled in `app/session.py`. Every incoming request is fingerprinted by hashing its canonical JSON payload while excluding `received_at`, which is purely network timing.
- If a `seq` already finished, an identical fingerprint immediately replays the exact stored status and JSON body—even if the ruleset changed later—while a modified payload returns `409 PAYLOAD_MISMATCH`.
- If a `seq` is currently waiting in line, duplicates shield and await the same `asyncio.Future`.
- Otherwise, events enter a per-session queue and are drained strictly in `seq` order, one at a time, so concurrent bursts never race on an account balance.
- When `next_seq` is missing and higher `seq`s are buffered, `_arm_gap_timer` starts a single `gap_timeout_ms` timer—1500 milliseconds. If the missing event doesn't arrive before the timer fires, the gap is marked in `given_up`, `next_seq` advances to the lowest buffered sequence number, and draining resumes. Any late arrival for a given-up slot returns `409 STALE_SEQ`.

**[1:20 – 2:20 | LLM Compiler Chain, Caching & Strict Evaluator]**
*[Show `app/rules/compiler.py`, `app/rules/claude.py`, `app/rules/gemini.py`, `app/rules/evaluator.py`]*

The core AI component compiles English fraud rules into executable condition trees in `app/rules/`.
`compiler.py` walks an ordered provider chain—`claude-haiku-5-5` first, with `gemini-3.5-flash-lite` and `gemini-3.5-flash` as fallbacks—skipping any provider without a configured key. All uncached enabled rules in a ruleset are compiled in one batched call under a strict 4.5-second overall deadline and a 2.5-second cap on the primary attempt, keeping total request latency comfortably under the 8-second limit.
To protect free-tier quota and guarantee determinism, we use a fixed byte-for-byte `SYSTEM_PROMPT` for prompt caching, a process-wide `sha256(text)` compile cache, and single-flight deduplication across concurrent nights. Raw LLM outputs are normalised and strictly validated—falling back or returning `422 COMPILATION_FAILED` without overwriting an existing ruleset on `RULES_UPDATE`.
At runtime, `evaluator.py` enforces strict Rule Language semantics: rules run in ascending `(priority, id)` order stopping on `stop: true`; booleans never match numbers; missing or mismatched types always evaluate to `false` except `is_missing`; and `contains_any` uses Unicode NFC normalization plus lowercasing for Bangla, Banglish, and English memos.

**[2:20 – 3:05 | Bank Pipeline & Features]**
*[Show `app/engine.py` and `app/features.py`]*

In `app/engine.py`, every valid money event follows the seven-step pipeline:
1. Money-in (`SALARY_CREDIT`, `REMITTANCE_IN`) credits immediately, even on frozen accounts.
2. Frozen accounts decline with `ACCOUNT_FROZEN`.
3. Insufficient available balance declines with `INSUFFICIENT_FUNDS`.
4. Events reaching the rule engine compute only the built-in facts and `f.*` features referenced by enabled rules—implemented in `app/features.py` as 57 table-driven specs covering built-ins, inclusive-window aggregates, and latest-event lookups. Multiple matched rules resolve to the strictest decision (`DECLINE > HOLD > APPROVE`), taking reason codes only from rules matching that winning decision.
5. Excess `HOLD` decisions beyond the Dhaka-hour `hold_capacity_per_hour` convert to `APPROVE` with `HOLD_CAPACITY_EXCEEDED`.
6. Any matched `DECLINE` rule with `freeze: true` emits a `FREEZE` action and locks the account for the night.
7. Finally, `APPROVE` debits (and credits the receiver on `INTERNAL` transfers), `HOLD` reserves funds until an `ANALYST_VERDICT` releases or captures them, and any `FRAUD` verdict on a transfer flags `counterparty.confirmed_fraud`.

**[3:05 – 3:30 | Test Results & Wrap-up]**
*[Show terminal with `pytest` and `tests/replay.py` output]*

We verified the full system with 40/40 core unit and HTTP tests passing across validation, session ordering, ledger mechanics, all 57 facts and features, and compiler provider fallback (41/41 with the winning-decision reason test)—plus 7/7 exact matches on the Night 0 replay harness including out-of-order delivery. Thanks for watching.
