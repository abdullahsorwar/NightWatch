# Night Watch: Build Strategy

Plan derived from `Night_Watch_Problem_Statement.pdf` (PS), `Night_Watch_Rule_Language.pdf` (RL) and `Night_Watch_Night_0.json` (N0). Section references point at those documents.

---

## 0. The problem in one paragraph

We build **one HTTPS service** with `GET /health` and `POST /decide`. The grader streams events from many simulated **nights** (one `session_id` each, run concurrently). For every event we must:
1. put it in **seq order** (events arrive late, duplicated, out of order, or never);
2. keep the **bank state**: balances, holds, freezes, and history;
3. **compile the English ruleset** into exact rules using the keyword table and run them;
4. reply synchronously with **the single correct JSON**.

Grading compares field by field against a reference. It is deterministic, but each night is graded against **our own earlier answers**, so one mistake doesn't cascade.

### Scoring weights (PS §11) → where to spend effort
| Dimension | Marks | Main driver |
|---|---|---|
| Facts & features | **18** | Exact feature/fact computation + windows |
| Rule engine | **14** | Correct compile (LLM) + evaluator semantics |
| Concurrency | **12** | Per-session lock, many nights at once, 30-request bursts |
| Out-of-order handling | **12** | Reorder buffer + gap timeout + STALE_SEQ |
| Consequences (Taka) | **12** | Just apply the rules exactly (exact = score 1) |
| Ledger | **10** | Available balance, holds, verdicts, INTERNAL credits |
| Idempotency | **9** | Duplicate → identical stored response; PAYLOAD_MISMATCH |
| Validation | **7** | 400 error codes |
| Isolation | **6** | All state keyed by `session_id` |

Tie-breaks: total Taka saved, then the **explanation video** (it is a required submission item).

---

## 1. Hard requirements checklist

- [ ] `GET /health` → `200 {"status":"ok"}` (grader waits up to 90 s before the first night).
- [ ] `POST /decide`: every response within **8 s**, *including* time spent holding an event back and compiling rules.
- [ ] Only statuses **200 / 400 / 409 / 422**. Anything else, or a non-JSON body, fails every check on that event.
- [ ] `422 {"error":"COMPILATION_FAILED"}` is allowed **only** on `SESSION_START` / `RULES_UPDATE`. It is never the expected answer, so treat it as a last resort.
- [ ] Service stays up **10 Dec 10 PM → 12 Dec 10 PM** (48 h evaluation). No commits or redeploys after 10 PM.
- [ ] Submit: **base URL + GitHub repo + explanation video** before 10:00 PM.
- [ ] README lists the tech stack and **AI tools/models used**.

---

## 2. Tech stack (decided)

| Layer | Choice | Why |
|---|---|---|
| Language/runtime | **Python 3.12** | Fast to write; arbitrary-precision ints (numbers "may exceed 32 bits") |
| Web | **FastAPI + Uvicorn, 1 worker** | Async lets held-back requests wait without blocking others. **One process** so in-memory state is shared. |
| Body parsing | `await request.body()` + `json.loads` **manually** | We control MALFORMED_JSON / MISSING_FIELD / INVALID_FIELD exactly. No Pydantic auto-422. |
| State | In-memory dicts per session + `asyncio.Lock` per session | Nights are short and isolated; no DB needed |
| Rule compiler | **Google Gemini API (free tier)**: primary `gemini-3.5-flash-lite`, fallback `gemini-3.5-flash`. JSON mode (`responseMimeType: application/json` + `responseSchema` of the compiled-rule language). Called over REST with `httpx` (async). | English → exact JSON condition tree; that is the "AI" part. See §5. |
| Hosting | Always-on single instance: **Railway / Fly.io (min 1 machine, auto-stop off) / VPS + Caddy** | Must not sleep mid-night (in-memory state); 48 h uptime |

---

## 3. Architecture (modules)

```
app/
  main.py         FastAPI routes: /health, /decide; error-body helpers
  validate.py     Envelope + per-type field validation -> (status, error code)
  session.py      Session state, reorder buffer, gap timeout, duplicate store
  ledger.py       Balances, holds, freezes, verdict effects, hold capacity
  features.py     Built-in facts + every f.* feature from history
  rules/
    compiler.py   English ruleset -> compiled rules (LLM + validation + cache)
    keywords.py   Keyword table (facts/features/event fields/outcomes) as data
    evaluator.py  Condition tree evaluation with strict typing semantics
  pipeline.py     PS §10.2 decision pipeline + response/explanation builder
tests/
  replay.py       Replays a night file (N0 format, honoring waves) against BASE_URL and diffs responses
  nights/         Our own hand-made nights for edge cases
```

---

## 4. Request flow for `POST /decide`

1. **Parse JSON.** Invalid JSON or not an object → `400 MALFORMED_JSON`.
2. **Envelope validation:** `session_id` (str), `seq` (int ≥ 1, **not bool**), `type`, `ts`, `received_at` (strict `YYYY-MM-DDTHH:MM:SS+06:00`).
   - absent or `null` → `MISSING_FIELD`; wrong type or format → `INVALID_FIELD`; unknown `type` → `UNKNOWN_TYPE`.
3. **Session lookup:** no `SESSION_START` seen for this `session_id` (and this isn't one) → `400 UNKNOWN_SESSION`.
4. **Type-specific validation** (PS §7.3–7.6). Every listed field is required except `memo`. `counterparty.first_seen` key is required but may be `null`. Enums: `rail`, `entry_mode`, `verdict`, `segment`, `age_band`. `amount` is a positive int (not bool). `first_seen` is in `YYYY-MM-DD` format.
5. **Accounts:** money event `account_id` not in `config.accounts`, or an INTERNAL transfer's `counterparty.account_id` not in accounts → `400 UNKNOWN_ACCOUNT`.
6. **Duplicate check:** seq already answered → same payload: return the **stored** response (same status + body, even 422); different payload → `409 PAYLOAD_MISMATCH`.
7. **Stale check:** seq was **given up** (gap timeout passed) → `409 STALE_SEQ`.
8. Otherwise → **enqueue in the reorder buffer** and await this seq's turn (§6), then run the pipeline (§7) under the session lock, store the response, and return it.

> A 400 event **changes no state, is not stored, and does not take its seq's turn** (PS §8.4). A 422 **does** take its turn and is stored.

**Payload comparison for duplicates:** compare the canonical JSON of the whole event **excluding `received_at`**. Confirmed by the organisers (10 Dec): a duplicate has the same session_id, seq and payload, but `received_at` may differ.

---

## 5. Rule compilation (the AI part)

### 5.1 Target language (RL §1)
```
compiled rule {id, when: condition, then: {decision, reason, freeze}, stop}
condition     {fact, op, value} | {all:[...]} | {any:[...]} | {not: c}
ops           eq neq gt gte lt lte in not_in contains_any is_missing
```
`priority` / `enabled` / `id` come from JSON. **Only `text` needs compiling.**

### 5.2 Compiler design (Gemini)

**Measured on our key (10 Dec):**

| Model | Rule → JSON latency | Status |
|---|---|---|
| `gemini-3.5-flash-lite` | ~1.2 s | ✅ Primary |
| `gemini-3.5-flash` | ~5.6 s | ✅ Fallback only |
| `gemini-flash-lite-latest` | ~8.1 s | ❌ Too slow for the 8 s limit |
| `gemini-3.8-flash`, `gemini-flash-latest`, `gemini-3.1-flash-lite` | 503 "high demand" | ❌ Unreliable |
| `gemini-2.5-*` | 404 (closed to new users) | ❌ |

- **Endpoint:** `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`.
  - Send the key in the **`x-goog-api-key` header**, never in the URL, so it doesn't end up in logs.
  - Key from env `GEMINI_API_KEY`.
- **One call per rule, all in parallel** (`asyncio.gather`), with a **hard overall deadline of ~6 s** so the whole ruleset fits inside the 8 s limit.
- **Per-call timeout ~3 s on the primary model.**
  - On a timeout, 429 or 503 → retry once on the fallback, but only if the remaining deadline allows (≥ 2.5 s left).
  - Otherwise the rule fails → 422.
- **JSON mode:** `generationConfig = {responseMimeType: "application/json", responseSchema: <compiled-rule schema>, temperature: 0}`.
  - The schema must **enumerate** `op`, `decision` and `reason`. In our test, without enums the model returned `"hold"` / `"account takeover"` instead of `HOLD` / `ACCOUNT_TAKEOVER`.
  - Even with the schema, **normalise in code**: upper-case enums, map plain words to codes, coerce `freeze` to a bool.
  - Gemini's `responseSchema` handles recursive conditions poorly, so make it permissive (e.g. `value` as any type, nested `all`/`any`/`not` up to depth 5) and **validate strictly in code** afterwards.
- **System instruction** (`systemInstruction`) = RL §1.3–1.7 conventions + the full keyword table (RL §2) + the two N0 examples (the R-ATO-02 / R-ATO-03 compiled forms from RL p.8 are gold few-shot examples). Keep this text constant, byte for byte, so Gemini's implicit caching can kick in.
- **Free-tier protection (48 h of grading):**
  - The process-global compile cache (below) is the main defence, since many nights should reuse the same rule texts.
  - Also add a **single-flight** guard: concurrent sessions compiling the same text share one in-flight request instead of firing duplicates.
  - Log every 429/503 to see how close we get to the rate limit.
- **Optional local fallback:** a small regex/phrase parser for the most common shapes, e.g. "X or more"-style single comparisons joined by "and". Use it only if Gemini fails and the parse covers the *whole* text; otherwise 422.
- **Phrase mapping rules to put in the prompt** (from RL §1.7):
  - "X or more" / "at least X" → `gte`; "X or less" / "no more than X" → `lte`; "more than X" → `gt`; "less than X" → `lt`.
  - "is not equal to" / "is something other than" → `neq`; "it is not the case that …" → `not` over the whole group.
  - "is missing or null" → `is_missing`. "is one of" → `in`; "is none of" → `not_in`; "contains any of these, ignoring case" → `contains_any`.
  - "both … and" / "all of these" / "three things" → `all`; "either … or" / "any one of these" → `any`.
  - "the number 1" → int; "the string \"7000\"" → string; `true`/`false`/`null` literal.
  - Quoted values are **exact** (case, spacing, Bangla kept).
  - Plain-word enums map to the code value: "sent by RTGS" → `event.rail eq "RTGS"`, "elderly customers" → `event.customer.segment eq "ELDERLY"`, "aged 60 or more" → `age_band eq "60+"`.
  - Outcome words: approve / hold / decline; "as an account takeover" → ACCOUNT_TAKEOVER, and so on; "with no fraud reason" → NONE; "freeze the account" → freeze true; "don't check any further rules" → stop true; "keep checking the rest" → stop false.
  - **Anything not in the keyword table** (e.g. "risk score above 70", a window the table lacks like `f.out_count_12m`) → emit it as a fact name **outside** the table. The evaluator treats it as **missing** and must never compute it.
  - Parametrised features exist **only** for the listed N: `failed_logins_{20,30,45,60}m`, `out_count_{10,15,20,25,30}m`, `out_sum_{15,30,60,90}m`. Any other N is undefined, so it is missing.
- **Post-validation (deterministic, in code):** check the schema shape, op names, decision/reason enums, `freeze` only on DECLINE, and value types per op. If it is invalid, **retry once** while there is time left.
- **Cache** compiled rules by `sha256(text)` in a process-global dict. The same text in another night or a later update compiles instantly, and duplicate deliveries are trivially consistent.
- **Failure (timeout/invalid after retry)** → `422 COMPILATION_FAILED`:
  - failed SESSION_START → the night has no rules, so `default` applies;
  - failed RULES_UPDATE → the previous ruleset stays.
- **Safety:** only the rule `text` goes to the LLM. Customer `memo` text is data and never sent to the LLM, so prompt injection via memo is impossible.
- **Offline test:** compile N0's R-1/R-2 texts and assert equality with the RL p.8 JSON. Also write 15–20 extra rule texts of our own covering every op/grouping/feature and check them.

### 5.3 Evaluator semantics (RL §1.3–1.5): strict!
- Leaf with a **missing / null / wrong-type** fact → **false** for every op except `is_missing`, **including `neq` and `not_in`**. A surrounding `not` may flip it to true.
- **Booleans are not numbers.** In Python `True == 1`, so compare with type checks (`type(a) is type(b)`, treating bool separately from int).
- `gt/gte/lt/lte`: both must be int (not bool).
- `in`/`not_in`: elements of a different type never equal. Empty list: `in` → false, `not_in` → true (if the fact is present).
- `contains_any`: fact must be str. NFC-normalise + lower-case both sides, substring test. Empty element `""` matches any present string. Empty list → false.
- `all([])` = true, `any([])` = false.
- Rule order: **priority ascending, then `id` by code point**; skip `enabled:false`; a matched rule with `stop` ends evaluation.

---

## 6. Ordering, gaps, duplicates (Out-of-order 12 + Idempotency 9)

Per session: `next_seq` (the next seq whose turn it is), `pending: {seq: future}`, `given_up: set`, `responses: {seq: (status, body, payload_hash)}`.

- `SESSION_START` is always seq 1 and is sent alone. Process it immediately, then `next_seq = 2`.
- An arriving event with `seq == next_seq` → process it, advance, then **drain** any buffered successors in order.
- `seq > next_seq` → buffer it and await. If the missing slot(s) still haven't arrived **`gap_timeout_ms` (1500 ms) after the session first became blocked on them**, mark every missing seq below the lowest buffered seq as **given up**, advance, and drain.
  - Implement this with one timer task per session, re-armed whenever the session gets blocked on a new gap.
- An event whose seq is in `given_up` → `409 STALE_SEQ` (a late copy comes ≥ 4 s after give-up).
- Duplicate of a seq that is **still pending** → await the same future and return the same response.
- Given-up and invalid events are **not in history** (RL §1.6.1).
- Organiser clarification (10 Dec): a burst of up to about 30 concurrent requests may
  mix new events and duplicates, and several nights may run concurrently. The
  8-second timeout applies to each request from its own arrival. A pending
  duplicate shares the first delivery's future; it does not take another turn.
  A request delayed by a gap must leave less time for any later rule compile.
  The implementation caps compilation against the oldest pending request's
  response deadline, with a small margin before 8 seconds.

**Concurrency (12):** one `asyncio.Lock` per session around "process + store". Different sessions run independently. Because everything is processed in seq order under the lock, a rush of withdrawals on the same account can never overspend.

---

## 7. Decision pipeline (PS §10.2), money events only

Money-in = `SALARY_CREDIT`, `REMITTANCE_IN`. Money-out = `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY`.

1. **Money in:** credit (even if frozen) → `APPROVE`, `["NONE"]`, no rules, `balance_after`.
2. **Frozen:** → `DECLINE ["ACCOUNT_FROZEN"]`, `matched_rules: []`, `actions: []`.
3. **Funds:** available < amount → `DECLINE ["INSUFFICIENT_FUNDS"]`.
4. **Rule engine:** compute facts, evaluate rules → decision/reason/matched.
5. **Hold capacity:** if the decision is HOLD and the count of final HOLDs in this event's **Dhaka clock hour (date+hour of `ts`)** ≥ `hold_capacity_per_hour` → `APPROVE`, `["HOLD_CAPACITY_EXCEEDED"]`, `matched_rules` unchanged. Only final HOLDs consume capacity; it never comes back.
6. **Freeze:** final decision is DECLINE **and any matched DECLINE rule has freeze** → `actions=[{"type":"FREEZE","account_id":…}]`, account frozen for the rest of the night.
7. **Apply & store:**
   - APPROVE → debit (INTERNAL transfer: credit the receiving A- account now);
   - HOLD → reserve (reduces available);
   - DECLINE → nothing.
   - `balance_after` = available balance of `account_id` after the event.

Non-money events → exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`. That includes `ANALYST_VERDICT` (which still has ledger effects) and successful `RULES_UPDATE`.

### 7.1 Combining multiple matched rules (organiser clarification, 10 Dec)
- **Decision** = the strictest among matched rules: `DECLINE > HOLD > APPROVE` (confirmed). If nothing matched → `default.decision`.
- **reason_codes** = reasons of only those matched rules **whose decision is the winning decision**, in evaluation order (confirmed). Still our assumption: de-duplicated, and `NONE` dropped if a real reason exists. Nothing matched → `[default.reason]`.
- `matched_rules` = ids of all matched rules in evaluation order (up to and including a stop rule).
- **Keep this isolated in one function** so it can be flipped quickly (alternative: first matched rule decides).

### 7.2 Analyst verdicts (PS §10.4)
- `ref_seq` refers to our stored **HOLD** that is still open:
  - FRAUD → release the reservation;
  - LEGIT → capture it (final debit; INTERNAL → credit the receiver).
- Every other case → no money effect (not a HOLD, already resolved, never processed, given up, future, not a money event).
- FRAUD on a **TRANSFER** (any decision) → mark `counterparty.account_id` as confirmed fraud for the night. `counterparty.confirmed_fraud` then = true on later transfers to that payee, false otherwise (transfers only).

### 7.3 Response extras
- `facts`: for every event that **reached the rule engine**, include **every built-in fact and feature read by any enabled rule** of the live ruleset (not just the evaluated ones; see N0 seq 6), using `null` for missing values. Never echo `event.*` facts. Unknown names → `null` or omit.
- `explanation`: required on every money event, not scored. Format like N0: `"HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.x=…, …."`.
- `balance_after`: on every money event, including steps 2/3 declines.

---

## 8. Facts & features (18 marks, the biggest bucket)

**Common machinery:** history = list of processed valid events in seq order (all event types). A helper `window(t, W)` selects events whose `ts ∈ [t−W, t]`, **both ends inclusive**. "Minutes since" = `floor(seconds/60)`. All times are `+06:00`, so the Dhaka clock = the literal timestamp.

**Key rule:** a feature is **missing** if the current event has no value at the feature's key (e.g. `f.card_30m` on a TRANSFER has no `card_id` → missing, *not 0*). Past events without the key never count. Features are only computed for events that reach step 4.

Built-ins (money-out only unless noted):
- `account.balance` = available before the event.
- `txn.hour` = hour of `ts`.
- `txn.geo_is_home` = `geo == customer.home_geo` (missing if the event has no geo).
- `txn.amount_pct_of_monthly_avg` = `amount*100 // max(1, avg_monthly_out)`.
- `counterparty.is_new` (first_seen is null; TRANSFER only).
- `counterparty.first_seen_days`: Dhaka calendar days from `first_seen` to the event date.
- `counterparty.confirmed_fraud`.
- `counterparty.mins_since_beneficiary_add`: latest BENEFICIARY_ADD by this customer with `beneficiary.account_id == counterparty.account_id`.

Implement every `f.*` row of RL §2 as **data-driven specs** where possible:

```
spec = (event_types, key, window_min, include_current, aggregate, extra_filter)
aggregate ∈ count | distinct(field) | sum(amount) | max(amount) | latest(field) | mins_since_latest
```
Watch-outs per row:
- **Current event counts:** `agents_90m`, `card_max_120m`, `cp_senders_30m`, `out_sum_30m_inc`, `senders_15m`, `senders_to_cp_60m`. All others exclude it.
- **Distinct counts** compare values type-sensitively.
- **Keyed by customer:** `cash_count_60m`, `cust_amt_60m` (TRANSFER+LOGIN, skip events without amount), `devices_60m`, `failed_*`, `mins_since_*` (device change, fail, login (success==true), reset, sim_swap), `last_reset_method`, `new_device`.
- **Keyed by account:** `agents_90m`, `bills_20m`, `cash_max_45m`, `cashouts_10m`, `last_memo`, `last_out_memo`, `mins_since_out`, `out_*`, `tr_max_60m`.
- **Keyed by payee** (`counterparty.account_id`): `cp_senders_30m`, `payers_60m`, `senders_15m`, `senders_to_cp_60m`.
- **Keyed by card** (`card_id`): `card_*`, `small_card_10m` (amount ≤ 100).
- **Keyed by device** (`device_id`): `dev_big_60m` (TRANSFER/MFS amount ≥ 10000), `dev_fail_30m`, `dev_people_60m` (LOGIN/TRANSFER distinct customer).
- `out_new_sum_90m`: earlier TRANSFERs whose `counterparty.first_seen` is missing/null.
- `max` / `latest` features → **missing** when there are no events (not 0); counts/sums → 0.
- Outgoing = TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY.

**Rule language reminder:** facts are read **regardless of which ruleset was live** when past events arrived (features see the whole night's history).

---

## 9. Validation details (7 marks)

| Code | Status | Trigger |
|---|---|---|
| MALFORMED_JSON | 400 | Not JSON, or JSON not an object |
| MISSING_FIELD | 400 | Required field absent or `null` (not `memo`; `first_seen` key must exist but may be null) |
| INVALID_FIELD | 400 | Wrong type, `amount` ≤ 0 / non-int / bool, unknown enum, bad timestamp/date format |
| UNKNOWN_TYPE | 400 | `type` not one of the 14 types |
| UNKNOWN_SESSION | 400 | No SESSION_START for session |
| UNKNOWN_ACCOUNT | 400 | Money event account not in config, or INTERNAL counterparty not in config |
| PAYLOAD_MISMATCH | 409 | Known seq, different payload |
| STALE_SEQ | 409 | Seq already given up |
| COMPILATION_FAILED | 422 | SESSION_START / RULES_UPDATE couldn't compile |

Each invalid test event has **exactly one** problem, so check order matters little, but follow §4. Ignore unknown extra fields. Also validate the nested `customer`, `counterparty`, `merchant`, `beneficiary` and `config` blocks.

---

## 10. Testing plan (no grader during the contest; testing is on us)

1. **`tests/replay.py`**: reads a night file in N0 format. It sends `wave:"seq"` deliveries one by one, sends `ooo` blocks concurrently in the listed `order` with ≤ 100 ms stagger, and diffs status + every graded field (`decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after`, each `facts` value).
2. **N0 must pass 100%**, locally and against the live URL.
3. **Hand-written nights** (`tests/nights/*.json`) for:
   - insufficient funds; freeze then later declines; hold capacity overflow in one hour;
   - LEGIT/FRAUD verdicts (including INTERNAL);
   - duplicate after RULES_UPDATE; payload mismatch; a dropped seq → gap give-up → STALE_SEQ;
   - every validation code;
   - each feature family's window boundaries (exactly W minutes ago counts);
   - type-strictness traps (`eq 1` vs `true`, `neq` on a missing value).
4. **Load sanity:** test mixed bursts of new events and duplicates across several
   nights, and check each request against its own 8-second deadline. Include a
   gap followed by a slow RULES_UPDATE to exercise the remaining time budget.
5. **Compiler eval:** a table of ~20 English rule texts → expected JSON, run against the LLM; target 100% before freeze.

---

## 11. Deployment

- `Procfile`/start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`.
- Secrets: `GEMINI_API_KEY` as a host env var, **never committed**. `.env` lives outside the repo; also add `.env` to `.gitignore`.
- **Deploy a skeleton early** (health + a stub decide) to prove HTTPS works, then redeploy as features land.
- After final deploy: `curl /health`, replay N0 against the live URL, and record the deployed commit hash.
- **Disable auto-deploy** before 10 PM. Set up an UptimeRobot monitor on `/health` until 12 Dec 10 PM.
- The Gemini **free tier** has per-minute and per-day request limits. Most compiles should hit the cache, but many unique hidden rulesets could still hit the cap. Keep a second key (another team member's) ready as an env fallback, `GEMINI_API_KEY_2`, rotated on 429.

---

## 12. Timeline (BST, 10 Dec; adjust to the actual start)

| Time | Milestone |
|---|---|
| T+0:00–0:20 | Read PS/RL (done), repo + README pushed, roles split |
| T+0:20–0:45 | Skeleton: `/health`, `/decide` parsing + validation + ACK path; **deploy** |
| T+0:45–1:45 | In parallel: (A) session/reorder/duplicates/ledger/pipeline; (B) LLM compiler + evaluator; (C) features + replay harness |
| T+1:45–2:30 | Integrate; N0 passing; hand-made nights |
| T+2:30–3:15 | Edge cases, compiler eval, load sanity, deploy |
| **T+3:15** | **Freeze.** README finalised, record the explanation video (2–4 min: architecture, LLM compiler, ordering, ledger) |
| T+3:30–3:45 | **Submit form** (base URL, repo, video). Buffer to 10:00 PM. **No commits after 10 PM.** |

---

## 13. Team & roles

**Team:** DU_CodeBreakers (University of Dhaka)

| Member | GitHub | Role | Owns |
|---|---|---|---|
| **Md. Abdullah Bin Sorwar Chowdhury** (Leader) | [@abdullahsorwar](https://github.com/abdullahsorwar) | Core engine + Ops & submission | `session.py`, `ledger.py`, `pipeline.py`, validation; hosting, env vars, monitor, form |
| **Tahjir Tansim** | [@noob-tansim](https://github.com/noob-tansim) | Rule compiler | Gemini prompt + schema + cache + `evaluator.py` + compiler eval set |
| **Nafees Mubarrat** | [@nafeesmubarrat-2090](https://github.com/nafeesmubarrat-2090) | Features & QA | `features.py`, `replay.py`, hand-made nights, live testing, explanation video |

Role split is a suggestion. Swap freely, but keep one owner per module to avoid merge conflicts. Work on short-lived branches or separate files and commit often (rulebook: "commit regularly").

---

## 14. Open questions / assumptions to revisit
1. ~~Combining several matched rules~~: answered by the organisers (§7.1). Still open: de-duplicating reasons and dropping `NONE`.
2. ~~Duplicate payload comparison excludes `received_at`~~: confirmed by the organisers (§4).
3. Gap-timer start = when the session first became blocked on the missing seq (§6).
4. ANALYST_VERDICT `ref_seq` for a stored 422/400 → no effect.
5. Facts for events that ended at steps 1–3: omit `facts` (allowed: "may omit or send {}").
