# Verification of the Four Assumptions Against the PDFs

Checked against `Night_Watch_Problem_Statement.pdf` (PS) and `Night_Watch_Rule_Language.pdf` (RL), and cross-referenced against `origin/main` (`6368baa`).

---

## 1. "When several rules match, does the most severe decision win?"

- **PDF Verdict:** **Not explicitly specified in either PDF.** Neither PS nor RL states how conflicting `decision` values across multiple matched rules are resolved (nor deduplication / dropping `"NONE"` in `reason_codes`). *(Note: per commit `6368baa`, the organisers subsequently clarified on 10 Dec that `DECLINE > HOLD > APPROVE` wins and `reason_codes` come only from rules with that winning decision.)*
- **Relevant verbatim quotes from the PDFs:**
  - `Night_Watch_Problem_Statement.pdf` §8.2 (p. 11):
    > `reason_codes` | array | "From the matched rules, or one system code from the pipeline. Order matters. `["NONE"]` when there is nothing to report."
    > `matched_rules` | array | "Rule ids in evaluation order. `[]` if no rule matched or rules were not evaluated."
  - `Night_Watch_Problem_Statement.pdf` §10.2, step 6 (p. 13):
    > "6. **Freeze.** The final decision is DECLINE and any matched DECLINE rule has `"freeze": true`: `actions = [{"type":"FREEZE","account_id":<account_id>}]` and the account is frozen. Otherwise `actions = []`."
  - `Night_Watch_Rule_Language.pdf` §1.2 (p. 4):
    > "`priority` | integer | **Lower is evaluated first.** Ties are broken by `id` in ascending code-point order."
    > "`stop` | boolean | If this rule **matches**, no later rule is evaluated. A stop rule that does not match has no effect. Always said."
- **Why it fits:** Step 6 specifically says *"The final decision is DECLINE and **any matched DECLINE rule** has `"freeze": true`"*, which assumes multiple rules can match with mixed decisions and a matched `DECLINE` produces a final `DECLINE`. Night 0 (`Night_Watch_Night_0.json`) only matches a single rule (`R-ATO-03` on seq 6), so it does not demonstrate multi-rule combination.

---

## 2. "Is `received_at` left out when comparing a duplicate to the original (`PAYLOAD_MISMATCH`)?"

- **PDF Verdict:** **Not written literally in the `PAYLOAD_MISMATCH` error row, but strongly implied by the definition of `received_at`.** *(Also confirmed by the organisers on 10 Dec per `STRATEGY.md` §4.)*
- **Relevant verbatim quotes from the PDFs:**
  - `Night_Watch_Problem_Statement.pdf` §7.2 (p. 8):
    > `received_at` | timestamp | "When the bank's server received it. Never earlier than `ts`, but delayed by the network by different amounts, so it has **no order**. No rule and no pipeline step uses it."
  - `Night_Watch_Problem_Statement.pdf` §6 (p. 7):
    > "The same event may reach you more than once (same `seq`, same payload). Answer a duplicate with exactly the response you gave that `seq` the first time, even if the rules have changed since."
  - `Night_Watch_Problem_Statement.pdf` §8.4 (p. 12):
    > `409` | `PAYLOAD_MISMATCH` | "A `seq` you already have arrives with a different payload."
- **Code alignment:** `app/session.py::fingerprint` hashes the canonical JSON excluding `received_at`, matching §7.2 (*"delayed by the network by different amounts... No rule and no pipeline step uses it"*).

---

## 3. "When does the 1500 ms gap timer start?"

- **PDF Verdict:** **The PDFs do not define the exact state-machine start trigger; they specify the timeout duration and timing bounds.**
- **Relevant verbatim quotes from the PDFs:**
  - `Night_Watch_Problem_Statement.pdf` §3 (p. 5):
    > "Events arrive out of order, twice, late, or never. You must put each night back in order yourself, and never wait forever for an event that is lost."
  - `Night_Watch_Problem_Statement.pdf` §6.2 (p. 7):
    > "Gap timeout (`config.gap_timeout_ms`) | 1500 ms in every night"
    > "Stagger inside an out-of-order wave | at most 100 ms"
    > "A late copy of a dropped event | arrives at least 4 s after its slot was given up"
  - `Night_Watch_Problem_Statement.pdf` §7.7 (p. 10):
    > `gap_timeout_ms` | integer | "How long to wait for a missing event, in milliseconds."
  - `Night_Watch_Problem_Statement.pdf` §8.4 (p. 12):
    > `409` | `STALE_SEQ` | "An event arrives after the night has already moved past its `seq` without it."
- **Code alignment:** `app/session.py::_arm_gap_timer` starts the 1500 ms timer as soon as the session is blocked on a missing `next_seq` (i.e., a higher `seq` is queued while `next_seq` is absent), and re-arms if a new gap remains after draining. Because out-of-order stagger is `"at most 100 ms"` and a late copy of a dropped event `"arrives at least 4 s after its slot was given up"`, starting the 1500 ms timer when the gap is first observed gives ~1400 ms margin over OOO waves and >= 4 s margin before late dropped copies, while staying comfortably under the 8 s HTTP timeout (§12).

---

## 4. "What should `SESSION_START` with `seq ≠ 1` return? (We return `INVALID_FIELD`.)"

- **PDF Verdict:** **Confirmed by §6 + §7.2 + §8.4 — `400 INVALID_FIELD` is the right code.**
- **Relevant verbatim quotes from the PDFs:**
  - `Night_Watch_Problem_Statement.pdf` §6 (p. 7):
    > "Within a night, events are numbered `seq = 1 . . . N`. `seq = 1` is always `SESSION_START` and `seq = N` is `SESSION_END`."
  - `Night_Watch_Problem_Statement.pdf` §7.2 (p. 8):
    > `seq` | integer | "The event's identity and its place in the night, `1 . . . N`. A duplicate delivery has the same `seq`."
  - `Night_Watch_Problem_Statement.pdf` §8.4 (p. 12):
    > `400` | `INVALID_FIELD` | "A field has the wrong type or an impossible value: non-integer or non-positive amount, unknown rail, a malformed timestamp, and so on."
    > `400` | `UNKNOWN_SESSION` | "The `session_id` has had no `SESSION_START`."
- **Code buglet spotted in `app/main.py` (lines 52–57):** On a **fresh** `session_id` (`sess is None`), `SESSION_START` with `seq != 1` properly returns `400 {"error": "INVALID_FIELD"}`. However, if `SESSION_START` with `seq != 1` (e.g. `seq = 2`) is sent to an **already started** `session_id`, `app/main.py` skips the `ev["seq"] != 1` check (because it is inside `if sess is None:`), processes it as `seq = 2`, and resets `session.state = NightState(...)`. Moving `if ev["type"] == "SESSION_START" and ev["seq"] != 1: return err(400, "INVALID_FIELD")` above `if sess is None:` closes that edge case.
