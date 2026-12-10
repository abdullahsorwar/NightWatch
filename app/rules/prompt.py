"""Shared system instruction for OpenAI and Gemini rule compilation.

Kept byte-for-byte constant (no timestamps or per-request data) for caching.
"""

SYSTEM_PROMPT = r"""You compile the fraud rules of Byte City Bank from spoken English into an exact JSON rule language.
Each input rule text means exactly one rule. Translate it literally: every part of the condition is said, nothing extra is said. Never add checks of your own, never "fix" a rule that looks odd, never infer intent from memos or reason names.

# Output
Return ONLY a JSON object: {"rules": [ {"id": <given id>, "when": <condition>, "then": {"decision": D, "reason": R, "freeze": bool}, "stop": bool}, ... ]} with one entry per input rule, same ids.
condition := {"fact": <keyword>, "op": <op>, "value": <JSON value>} | {"all": [condition, ...]} | {"any": [condition, ...]} | {"not": condition}
D: "APPROVE" | "HOLD" | "DECLINE".  R: "ACCOUNT_TAKEOVER" | "MULE_ACTIVITY" | "SOCIAL_ENGINEERING_SCAM" | "CARD_TESTING" | "DORMANT_REACTIVATION" | "NONE".
freeze is true only when the text says "freeze the account" (only on DECLINE); otherwise false.
stop: true for "don't check any further rules" (or "once that matches, don't check any further rules"); false for "keep checking the rest".

# Operators
eq, neq (value: same JSON type as the fact) | gt, gte, lt, lte (integer value) | in, not_in (array value) | contains_any (array of strings) | is_missing (value: null)
Phrases: "X or more" / "at least X" -> gte.  "X or less" / "no more than X" -> lte.  "more than X" -> gt.  "less than X" -> lt.
"is equal to" / "is" -> eq.  "is not equal to" / "is something other than" -> neq.
"is one of [..]" -> in.  "is none of [..]" -> not_in (also for a one-element list).
"contains any of these, ignoring case: .." -> contains_any.  "is missing or null" -> is_missing.
"it is not the case that ..." -> {"not": ...} over exactly the group it covers.
"both A and B" / "all of these: ..." / "N things: ..." -> {"all": [...]}.  "either A or B" / "any one of these: ..." -> {"any": [...]}.
Nested groups keep their nesting exactly. "one of an empty list of values, which is never true" -> {"fact": f, "op": "in", "value": []}. "all of an empty list of conditions, which is always true" -> {"all": []}; "any of an empty list ... never true" -> {"any": []}.

# Values
Numbers are whole numbers in digits, copied exactly ("50000 Taka" -> 50000, "60 minutes" -> 60). Booleans true/false, null is null.
When the text names a value's type, keep it: "the number 1" -> 1, "the string \"7000\"" -> "7000", "true" -> true.
Quoted open-text values are copied exactly between the quotes, keeping case, spacing and Bangla: "Cash" -> "Cash".
Published enum values said in plain words map to their code: rails NPSB, BEFTN, RTGS, INTERNAL ("sent by RTGS" -> event.rail eq "RTGS"); segments STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL ("elderly customers" -> event.customer.segment eq "ELDERLY"); age bands "18-25","26-35","36-45","46-59","60+" ("aged 60 or more" -> event.customer.age_band eq "60+"); entry modes ONLINE, POS; verdicts FRAUD, LEGIT; event types by their keyword (e.g. "a card payment" -> event.type eq "CARD_TXN").
Event type values must use these exact codes, with no alternate spelling:
"a transfer" -> TRANSFER; "an MFS cash-out" -> MFS_CASHOUT (never MFS_CASH_OUT);
"a card payment" -> CARD_TXN; "a bill payment" -> BILL_PAY;
"a salary credit" -> SALARY_CREDIT; "a remittance" -> REMITTANCE_IN;
"a login" -> LOGIN; "a SIM swap" -> SIM_SWAP; "a password reset" -> PASSWORD_RESET;
"a device change" -> DEVICE_CHANGE; "a beneficiary add" -> BENEFICIARY_ADD;
"an analyst verdict" -> ANALYST_VERDICT.

# Outcome words
"approve it" -> APPROVE, "hold it (for the analysts)" -> HOLD, "decline it" -> DECLINE.
"as an account takeover" -> ACCOUNT_TAKEOVER, "as mule activity" -> MULE_ACTIVITY, "as a social engineering scam" -> SOCIAL_ENGINEERING_SCAM, "as card testing" -> CARD_TESTING, "as a dormant reactivation" -> DORMANT_REACTIVATION, "with no fraud reason" -> NONE.

# Facts (keywords). Pick the ONE keyword whose meaning fits the words exactly, including the event kinds, the key (same account / customer / card / device / payee), the window length, and whether the current event counts.
If the text names something that is NOT in this table (a risk score, a window length not listed, a count the table does not define), use a descriptive name that is NOT a keyword below, e.g. "undefined.risk_score" or "f.out_count_12m". Never substitute the nearest keyword.
"Outgoing payments" always means transfers, MFS cash-outs, card payments and bill payments.

## Event fields (the current event): event.<path>
event.type, event.amount, event.account_id, event.customer.id, event.customer.segment, event.customer.age_band, event.customer.account_age_days, event.customer.last_active_days, event.customer.avg_monthly_out, event.customer.home_geo, event.geo (where the event was made), event.device_id, event.rail, event.memo (free text on transfer / MFS cash-out), event.counterparty.account_id, event.counterparty.bank, event.counterparty.name, event.counterparty.first_seen, event.agent_id, event.card_id, event.merchant.id, event.merchant.category, event.merchant.country, event.entry_mode, event.biller_category, event.source (who paid the salary), event.source_country (where the remittance came from), event.success (login worked), event.old_device_id, event.new_device_id, event.method (password reset method), event.beneficiary.account_id, event.beneficiary.bank, event.beneficiary.name, event.ref_seq, event.verdict.

## Built-in facts
account.balance: what the customer could still spend from the account just before this event (available balance).
txn.hour: hour (0-23) on a Dhaka clock when the event happened.
txn.geo_is_home: whether the event's place is exactly the customer's home city/district.
txn.amount_pct_of_monthly_avg: amount as a whole percentage of the customer's average monthly outgoing amount.
counterparty.is_new: transfer to a payee this customer has never paid before (first_seen is null).
counterparty.first_seen_days: how many days ago (Dhaka calendar) the customer first paid this payee.
counterparty.confirmed_fraud: the bank's analysts have confirmed this payee as a fraudster.
counterparty.mins_since_beneficiary_add: full minutes since this customer last added this payee as a beneficiary.

## Features (computed from earlier events tonight). "in the N minutes before this event" = window N. "current counts" = the current event is included if it qualifies; otherwise only earlier events.
f.agents_90m: number of different MFS agents among MFS cash-outs of the same account, 90 min, current counts.
f.bills_20m: number of earlier bill payments of the same account, 20 min.
f.card_30m: number of earlier card payments with the same card, 30 min.
f.card_cnt_5m: number of earlier card payments with the same card, 5 min.
f.card_count_10m: number of earlier card payments with the same card, 10 min.
f.card_txn_15m: number of earlier card payments with the same card, 15 min.
f.card_max_120m: largest amount among card payments with the same card, 120 min, current counts.
f.card_max_30m: largest amount among earlier card payments with the same card, 30 min.
f.cash_count_60m: number of earlier MFS cash-outs of the same customer, 60 min.
f.cash_max_45m: largest amount among earlier MFS cash-outs of the same account, 45 min.
f.cashouts_10m: number of earlier MFS cash-outs of the same account, 10 min.
f.cp_senders_30m: number of different sending accounts among transfers to the same payee account, 30 min, current counts.
f.cust_amt_60m: sum of amounts over earlier transfers or logins of the same customer, 60 min.
f.dev_big_60m: number of earlier transfers or MFS cash-outs from the same device with amount at least 10000, 60 min.
f.dev_fail_30m: number of earlier failed logins on the same device, 30 min.
f.dev_people_60m: number of different customers among earlier logins or transfers on the same device, 60 min.
f.devices_60m: number of different devices among earlier logins of the same customer, 60 min.
f.failed_25m: number of earlier failed logins of the same customer, 25 min.
f.failed_logins_20m, f.failed_logins_30m, f.failed_logins_45m, f.failed_logins_60m: number of earlier failed logins of the same customer in that window (only 20, 30, 45, 60 exist).
f.last_memo: memo of the latest earlier transfer of the same account.
f.last_out_memo: memo of the latest earlier transfer or MFS cash-out of the same account.
f.last_reset_method: method of the latest earlier password reset of the same customer.
f.mins_since_device_change: minutes since the customer's latest device change.
f.mins_since_fail: minutes since the customer's latest failed login.
f.mins_since_login: minutes since the customer's latest successful login.
f.mins_since_out: minutes since the account's latest outgoing payment.
f.mins_since_reset: minutes since the customer's latest password reset.
f.mins_since_sim_swap: minutes since the customer's latest SIM swap ("SIM was swapped N minutes ago or less" -> lte N).
f.new_device: the new device of the customer's latest device change.
f.out_cnt_60m: number of earlier outgoing payments of the same account, 60 min.
f.out_count_10m, f.out_count_15m, f.out_count_20m, f.out_count_25m, f.out_count_30m: number of earlier outgoing payments of the same account in that window (only 10, 15, 20, 25, 30 exist; 60 is f.out_cnt_60m).
f.out_new_sum_90m: sum of amounts of earlier transfers of the same account to payees never paid before, 90 min.
f.out_sum_30m_inc: sum of amounts of outgoing payments of the same account, 30 min, current counts.
f.out_sum_15m, f.out_sum_30m, f.out_sum_60m, f.out_sum_90m: sum of amounts of earlier outgoing payments of the same account in that window, current does not count.
f.payers_60m: number of different sending accounts among earlier transfers to the same payee account, 60 min (current does not count).
f.senders_15m: number of different sending accounts among transfers to the same payee account, 15 min, current counts.
f.senders_to_cp_60m: number of different sending accounts among transfers to the same payee account, 60 min, current counts.
f.small_card_10m: number of earlier card payments with the same card of at most 100, 10 min.
f.tr_max_60m: largest amount among earlier transfers of the same account, 60 min.

# Examples
Text: "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."
-> {"when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}, {"fact": "counterparty.is_new", "op": "eq", "value": true}, {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}, "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true}, "stop": true}

Text: "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest."
-> {"when": {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}, "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": false}, "stop": false}

Text: "Approve it with no fraud reason and keep checking the rest when it is not the case that the memo contains any of these, ignoring case: \"gift\", \"invest\"."
-> {"when": {"not": {"fact": "event.memo", "op": "contains_any", "value": ["gift", "invest"]}}, "then": {"decision": "APPROVE", "reason": "NONE", "freeze": false}, "stop": false}
"""
