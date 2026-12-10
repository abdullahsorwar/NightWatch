"""Event processor: called by Session._drain, one event at a time, in seq order.

Implements the bank mechanics of Problem Statement §10:
ledger, decision pipeline, hold capacity, freeze, analyst verdicts.
"""
import json

from . import features
from .rules.compiler import CompileError, compile_ruleset, empty_ruleset
from .rules.evaluator import MISSING, run_rules
from .session import ACK
from .validate import MONEY_IN, MONEY_OUT

COMPILATION_FAILED = (422, {"error": "COMPILATION_FAILED"})
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
DEFAULT_DEFAULT = {"decision": "APPROVE", "reason": "NONE"}


class NightState:
    __slots__ = ("ruleset", "history", "processed", "available", "frozen", "holds",
                 "hold_count", "hold_cap", "confirmed_fraud")

    def __init__(self, cfg: dict):
        self.ruleset = None
        self.history: list[dict] = []          # processed valid events, seq order
        self.processed: dict[int, dict] = {}   # seq -> event (for verdict lookups)
        self.available = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.frozen: set[str] = set()
        self.holds: dict[int, tuple] = {}      # seq -> (account, amount, internal_target|None)
        self.hold_count: dict[str, int] = {}   # "YYYY-MM-DDTHH" (Dhaka clock) -> final HOLDs
        self.hold_cap = cfg["hold_capacity_per_hour"]
        self.confirmed_fraud: set[str] = set()


async def process(session, ev: dict):
    t = ev["type"]
    if t == "SESSION_START":
        st = session.state = NightState(ev["config"])
        rules = ev["config"]["rules"]
        try:
            st.ruleset = await compile_ruleset(rules, deadline=session.current_deadline)
        except CompileError:
            st.ruleset = empty_ruleset(rules.get("default") or DEFAULT_DEFAULT)
            result = COMPILATION_FAILED
        else:
            result = ACK
    else:
        st = session.state
        if t == "RULES_UPDATE":
            try:
                st.ruleset = await compile_ruleset(ev["rules"], deadline=session.current_deadline)
                # failure keeps the old ruleset
                result = ACK
            except CompileError:
                result = COMPILATION_FAILED
        elif t in MONEY_IN:
            result = _money_in(st, ev)
        elif t in MONEY_OUT:
            result = _money_out(st, ev)
        elif t == "ANALYST_VERDICT":
            _verdict(st, ev)
            result = ACK
        else:
            result = ACK
    st.history.append(ev)
    st.processed[ev["seq"]] = ev
    return result


# ---- money ---------------------------------------------------------------------
def _money_in(st, ev):
    acct = ev["account_id"]
    st.available[acct] += ev["amount"]  # credited even into a frozen account
    return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
                 "balance_after": st.available[acct],
                 "explanation": f"APPROVE: incoming {ev['type']} of {ev['amount']} credited."}


def _decline_system(st, ev, code, why):
    acct = ev["account_id"]
    return 200, {"decision": "DECLINE", "reason_codes": [code], "matched_rules": [], "actions": [],
                 "balance_after": st.available[acct], "explanation": f"DECLINE ({code}): {why}."}


def _money_out(st, ev):
    acct, amount = ev["account_id"], ev["amount"]
    # step 2: frozen
    if acct in st.frozen:
        return _decline_system(st, ev, "ACCOUNT_FROZEN", f"account {acct} is frozen")
    # step 3: funds
    if st.available[acct] < amount:
        return _decline_system(st, ev, "INSUFFICIENT_FUNDS",
                               f"available {st.available[acct]} is lower than amount {amount}")

    # step 4: rule engine
    rs = st.ruleset
    facts = features.compute(st, ev, rs.reads)

    def resolve(name):
        if isinstance(name, str) and name.startswith("event."):
            v = ev
            for part in name[6:].split("."):
                if not isinstance(v, dict) or part not in v:
                    return MISSING
                v = v[part]
            return MISSING if v is None else v
        v = facts.get(name)
        return MISSING if v is None else v

    matched = run_rules(rs.rules, resolve)
    decision, reasons = _combine(matched, rs.default)
    matched_ids = [r["id"] for r in matched]

    # step 5: hold capacity (per Dhaka clock hour of ts)
    if decision == "HOLD":
        hour = ev["ts"][:13]
        if st.hold_count.get(hour, 0) >= st.hold_cap:
            decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
        else:
            st.hold_count[hour] = st.hold_count.get(hour, 0) + 1

    # step 6: freeze
    actions = []
    if decision == "DECLINE" and any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze")
                                     for r in matched):
        actions = [{"type": "FREEZE", "account_id": acct}]
        st.frozen.add(acct)

    # step 7: apply
    target = ev["counterparty"]["account_id"] if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" else None
    if decision == "APPROVE":
        st.available[acct] -= amount
        if target is not None:
            st.available[target] += amount
    elif decision == "HOLD":
        st.available[acct] -= amount
        st.holds[ev["seq"]] = (acct, amount, target)

    return 200, {"decision": decision, "reason_codes": reasons, "matched_rules": matched_ids,
                 "actions": actions, "balance_after": st.available[acct], "facts": facts,
                 "explanation": _explain(decision, reasons, matched_ids, facts)}


def _combine(matched, default):
    """Organiser clarification (10 Dec): the strictest decision wins (DECLINE > HOLD >
    APPROVE); reason_codes come only from matched rules with that winning decision, in
    evaluation order. A later clarification confirms NONE is omitted alongside a
    real reason. Reason de-duplication remains an assumption."""
    if not matched:
        return default["decision"], [default["reason"]]
    decision = max((r["then"]["decision"] for r in matched), key=SEVERITY.__getitem__)
    reasons = []
    for r in matched:
        if r["then"]["decision"] != decision:
            continue
        code = r["then"]["reason"]
        if code not in reasons:
            reasons.append(code)
    if len(reasons) > 1 and "NONE" in reasons:
        reasons.remove("NONE")
    return decision, reasons


def _explain(decision, reasons, matched_ids, facts):
    who = f"by {', '.join(matched_ids)}" if matched_ids else "by default"
    fs = ", ".join(f"{k}={json.dumps(v)}" for k, v in facts.items())
    return f"{decision} {who} ({', '.join(reasons)}); facts: {fs or 'none'}."


# ---- analyst verdicts (§10.4) ----------------------------------------------------
def _verdict(st, ev):
    ref = ev["ref_seq"]
    hold = st.holds.pop(ref, None)
    if hold is not None:
        acct, amount, target = hold
        if ev["verdict"] == "FRAUD":
            st.available[acct] += amount          # released
        elif target is not None:
            st.available[target] += amount        # captured INTERNAL transfer credits receiver
    if ev["verdict"] == "FRAUD":
        ref_ev = st.processed.get(ref)
        if ref_ev is not None and ref_ev["type"] == "TRANSFER":
            st.confirmed_fraud.add(ref_ev["counterparty"]["account_id"])
