"""Live compiler eval against the configured provider chain.

Needs OPENAI_API_KEY and/or GEMINI_API_KEY in the environment.

usage: python tests/compile_eval.py [path/to/.env]
Compiles each English text as its own ruleset (no cache) and compares the result
with the expected compiled rule. all/any children are compared order-insensitively.
"""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.rules import compiler  # noqa: E402

T = True
CASES = [
    ("N0 R-1 R-ATO-02",
     "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules.",
     {"when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}, {"fact": "counterparty.is_new", "op": "eq", "value": T},
                       {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
      "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": T}, "stop": T}),
    ("N0 R-2 R-ATO-02 reworded",
     "Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules.",
     {"when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}, {"fact": "counterparty.is_new", "op": "eq", "value": T},
                       {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
      "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": T}, "stop": T}),
    ("N0 R-2 R-ATO-03",
     "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
     {"when": {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
      "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False}),
    ("GPT case 38/39 R-H",
     "If the amount is 500 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.",
     {"when": {"fact": "event.amount", "op": "gte", "value": 500},
      "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False}),
    ("GPT case 40 R-F",
     "If the amount is 500 Taka or more, decline it as mule activity, freeze the account, and don't check any further rules.",
     {"when": {"fact": "event.amount", "op": "gte", "value": 500},
      "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": T}, "stop": T}),
    ("mule fan-in, current counts",
     "Hold it for the analysts as mule activity and keep checking the rest if 3 or more different accounts have sent transfers to this same payee account in the 15 minutes before this event, counting this transfer too.",
     {"when": {"fact": "f.senders_15m", "op": "gte", "value": 3},
      "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": False}),
    ("elderly + memo contains_any + not",
     "Decline it as a social engineering scam and keep checking the rest when all of these hold: the event is a transfer, the customer is one of the elderly customers, the memo contains any of these, ignoring case: \"lottery\", \"পুরস্কার\", and it is not the case that the payee was first paid more than 30 days ago.",
     {"when": {"all": [{"fact": "event.type", "op": "eq", "value": "TRANSFER"}, {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"},
                       {"fact": "event.memo", "op": "contains_any", "value": ["lottery", "পুরস্কার"]},
                       {"not": {"fact": "counterparty.first_seen_days", "op": "gt", "value": 30}}]},
      "then": {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, "stop": False}),
    ("card testing, small card window",
     "Decline it as card testing, freeze the account, and don't check any further rules when the same card already made 3 or more card payments of 100 Taka or less in the 10 minutes before this one and the amount is more than 5000 Taka.",
     {"when": {"all": [{"fact": "f.small_card_10m", "op": "gte", "value": 3}, {"fact": "event.amount", "op": "gt", "value": 5000}]},
      "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": T}, "stop": T}),
    ("undefined window -> outside table",
     "If the account sent 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 12 minutes before this one, hold it for the analysts with no fraud reason and keep checking the rest.",
     {"when": {"fact": "<UNDEFINED>", "op": "gte", "value": 2},
      "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False}),
    ("typed string + is_missing + rail in",
     "Hold it for the analysts as a dormant reactivation and keep checking the rest if either the memo is missing or null, or both it was sent by RTGS or BEFTN and the agent is the string \"7000\".",
     {"when": {"any": [{"fact": "event.memo", "op": "is_missing", "value": None},
                       {"all": [{"fact": "event.rail", "op": "in", "value": ["RTGS", "BEFTN"]}, {"fact": "event.agent_id", "op": "eq", "value": "7000"}]}]},
      "then": {"decision": "HOLD", "reason": "DORMANT_REACTIVATION", "freeze": False}, "stop": False}),
]

KNOWN_UNDEFINED_OK = lambda f: f not in __import__("app.features", fromlist=["KNOWN"]).KNOWN and not f.startswith("event.")


def canon(c):
    if isinstance(c, dict):
        if "all" in c or "any" in c:
            k = "all" if "all" in c else "any"
            return {k: sorted((canon(x) for x in c[k]), key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False))}
        if "not" in c:
            return {"not": canon(c["not"])}
        return {k: c.get(k) for k in ("fact", "op", "value")}
    return c


def matches(got, exp):
    g, e = json.loads(json.dumps(got)), json.loads(json.dumps(exp))
    if e["when"].get("fact") == "<UNDEFINED>":
        f = g["when"].get("fact")
        if not (isinstance(f, str) and KNOWN_UNDEFINED_OK(f)):
            return False
        g["when"]["fact"] = "<UNDEFINED>"
    return canon(g["when"]) == canon(e["when"]) and g["then"] == e["then"] and g["stop"] == e["stop"]


async def main():
    ok = 0
    times = []
    for name, text, exp in CASES:
        compiler._cache.clear()
        rs = {"version": "E", "default": {"decision": "APPROVE", "reason": "NONE"},
              "rules": [{"id": "R-X", "priority": 1, "enabled": True, "text": text}]}
        t0 = time.perf_counter()
        try:
            got = (await compiler.compile_ruleset(rs)).rules[0]
            got = {k: got[k] for k in ("when", "then", "stop")}
            good = matches(got, exp)
        except compiler.CompileError as e:
            got, good = f"COMPILE ERROR: {e}", False
        dt = time.perf_counter() - t0
        times.append(dt)
        ok += good
        print(f"{'ok  ' if good else 'FAIL'} {dt:5.2f}s  {name}")
        if not good:
            print("      got:", json.dumps(got, ensure_ascii=False))
            print("      exp:", json.dumps(exp, ensure_ascii=False))
    print(f"\n{ok}/{len(CASES)} correct; latency max {max(times):.2f}s, avg {sum(times)/len(times):.2f}s")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        for line in open(sys.argv[1], encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    asyncio.run(main())
