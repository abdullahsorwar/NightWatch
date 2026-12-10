# Live API Edge-Case Probe Report & UptimeRobot Note

**Target tested:** `https://web-production-1a283ad3.up.railway.app`
**Scope:** 42 requests across `GET /health`, `GET /`, and `POST /decide` using isolated `saad-probe-*` and `saad-gap-*` session IDs.

---

## 1. Probes Returning Expected Statuses (`200`, `400`, `409`)

- `GET /health` -> `200 {"status":"ok"}`
- `GET /` -> `200` HTML (984 bytes)
- **Malformed JSON:** invalid JSON (`{bad json`), empty body, `[1,2,3]`, `"hello"`, `null`, non-UTF8 bytes (`\xff\xfe\xfd`) -> `400 {"error":"MALFORMED_JSON"}`
- **Wrong types & values:** `seq=True`, `seq="1"`, `seq=0`, `ts` ending with `Z`, `amount=-5`, `amount=10.5`, `LOGIN.success=1`, `CARD_TXN.entry_mode="TAP"`, `ANALYST_VERDICT.ref_seq=0`, `customer.age_band="99+"` -> `400 {"error":"INVALID_FIELD"}`
- **Missing fields:** absent `ts`, absent `counterparty.first_seen` key -> `400 {"error":"MISSING_FIELD"}`
- **Session & account checks:** unknown `type` -> `400 {"error":"UNKNOWN_TYPE"}`; event before `SESSION_START` -> `400 {"error":"UNKNOWN_SESSION"}`; `SESSION_START` with `seq=2` on fresh session -> `400 {"error":"INVALID_FIELD"}`; unknown `account_id` or `INTERNAL` transfer to unknown `counterparty.account_id` -> `400 {"error":"UNKNOWN_ACCOUNT"}`
- **Idempotency & duplicates:** duplicate `seq=1` (identical or differing only in `received_at`) -> `200 ACK`; duplicate `seq=1` with changed `config`, duplicate `seq=3` with changed `amount`, duplicate `seq=4` with changed `customer.id` -> `409 {"error":"PAYLOAD_MISMATCH"}`
- **Gap timeout & stale sequence:** `gap_timeout_ms=400`, `seq=3` sent without `seq=2` -> `200`; late `seq=2` sent afterwards -> `409 {"error":"STALE_SEQ"}`
- **64-bit / >32-bit integers:** opening balance `1000000000000`, transfer `50000000000` -> `200 APPROVE`, `balance_after: 950000000000`
- **Live rule compilation:** `SESSION_START` with an English rule -> `200 ACK`

---

## 2. Anomalies / Findings

1. **`HTTP 500` on malformed `rules` payloads inside `SESSION_START` / `RULES_UPDATE` (out-of-spec input):**
   - `SESSION_START` with a rule missing `"text"` returned `500 {"error":"INTERNAL","detail":"'text'"}`.
   - `RULES_UPDATE` with `"rules": "oops"` (string instead of list) returned `500 {"error":"INTERNAL","detail":"'str' object has no attribute 'get'"}`.
   - *Context:* `Night_Watch_Rule_Language.pdf` §1.2 states *"Rulesets from the grader are always well-formed... You never need to validate a ruleset"*, so this should not trigger on official grader runs, though `app/validate.py` currently only checks `_obj(cfg, "rules")`.

2. **`SESSION_START` with `seq=2` on an *already active* session:**
   - Returned `200 ACK` and overwrote `session.state = NightState(ev["config"])` because `if ev["seq"] != 1:` in `app/main.py` only runs inside `if sess is None:`.

---

## 3. UptimeRobot Setup Note

- Automated browser setup could not connect to Chrome (`DevToolsActivePort` missing / remote debugging disabled) and UptimeRobot requires signing in / verifying your own alert email.
- **Manual setup:** Create a free **HTTP(s)** monitor at `https://uptimerobot.com` pointing to `https://web-production-1a283ad3.up.railway.app/health`, set interval to **5 minutes**, and attach your email alert contact (active through **12 Dec, 10:00 PM**).
