import asyncio
import copy
import uuid

import httpx
import pytest

from app.main import app
from app.rules import compiler
from app.rules.evaluator import MISSING, evaluate

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
        "home_geo": "Dhaka", "account_age_days": 100, "last_active_days": 1}

# Fake "LLM": rule text -> compiled form
FAKE = {
    "hold none": {"when": {"fact": "event.amount", "op": "gte", "value": 500},
                  "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False},
    "hold big": {"when": {"fact": "event.amount", "op": "gte", "value": 500},
                 "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False},
    "decline huge freeze": {"when": {"fact": "event.amount", "op": "gte", "value": 5000},
                            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True}, "stop": True},
    "decline fraud payee": {"when": {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
                            "then": {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False},
                            "stop": True},
    "approve rtgs": {"when": {"fact": "event.rail", "op": "eq", "value": "RTGS"},
                     "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False},
}


@pytest.fixture(autouse=True)
def fake_compiler(monkeypatch):
    async def fake(items, deadline):
        if any(it["text"] not in FAKE for it in items):
            raise compiler.CompileError("no translation")
        return {it["text"]: FAKE[it["text"]] for it in items}
    monkeypatch.setattr(compiler, "compile_batch", fake)


def rules(*texts):
    return {"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": f"R-{i}", "priority": i * 10, "enabled": True, "text": t}
                      for i, t in enumerate(texts, 1)]}


class Night:
    def __init__(self, c, ruleset, cap=5, accounts=None):
        self.c, self.sid, self.seq = c, "S-" + uuid.uuid4().hex[:8], 1
        self.minute = 0
        self.ruleset = ruleset
        self.cap = cap
        self.accounts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000},
                                     {"account_id": "A-2", "customer_id": "C-2", "balance": 0}]

    def _env(self, t, **f):
        ts = f.pop("ts", None) or f"2026-12-10T23:{self.minute:02d}:00+06:00"
        self.minute += 1
        e = {"session_id": self.sid, "seq": self.seq, "type": t, "ts": ts, "received_at": ts, **f}
        self.seq += 1
        return e

    async def send(self, e):
        r = await self.c.post("/decide", json=e)
        return r.status_code, r.json()

    async def start(self):
        e = self._env("SESSION_START", config={
            "night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": self.cap, "gap_timeout_ms": 1500, "accounts": self.accounts,
            "rules": self.ruleset})
        return await self.send(e)

    async def transfer(self, amount, payee="X-1", rail="NPSB", ts=None):
        return await self.send(self._env("TRANSFER", ts=ts, customer=copy.deepcopy(CUST), account_id="A-1",
                                         amount=amount, rail=rail, device_id="D-1", geo="Dhaka",
                                         counterparty={"account_id": payee, "bank": "B", "name": "N",
                                                       "first_seen": None}))

    async def salary(self, amount):
        return await self.send(self._env("SALARY_CREDIT", customer=copy.deepcopy(CUST), account_id="A-1",
                                         amount=amount, source="ACME"))

    async def verdict(self, ref, v):
        return await self.send(self._env("ANALYST_VERDICT", ref_seq=ref, verdict=v))

    async def update(self, ruleset):
        return await self.send(self._env("RULES_UPDATE", rules=ruleset))


def run(fn):
    async def wrapper():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            await fn(c)
    asyncio.run(wrapper())


def test_credit_default_approve_and_insufficient_funds():
    async def t(c):
        n = Night(c, rules())
        assert (await n.start())[0] == 200
        st, b = await n.salary(200)
        assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("APPROVE", ["NONE"], 1200)
        st, b = await n.transfer(300)
        assert (b["decision"], b["matched_rules"], b["balance_after"]) == ("APPROVE", [], 900)
        st, b = await n.transfer(901)
        assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("DECLINE", ["INSUFFICIENT_FUNDS"], 900)
        assert b["matched_rules"] == [] and b["actions"] == []
    run(t)


def test_hold_reserves_then_verdicts():
    async def t(c):
        n = Night(c, rules("hold big"))
        await n.start()
        _, b = await n.transfer(600)              # seq 2 HOLD
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]) == \
               ("HOLD", ["ACCOUNT_TAKEOVER"], ["R-1"], 400)
        _, b = await n.transfer(500)              # seq 3: available 400 < 500 -> funds
        assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("DECLINE", ["INSUFFICIENT_FUNDS"], 400)
        assert (await n.verdict(2, "FRAUD")) [1]["decision"] == "ACK"     # released
        _, b = await n.transfer(10)
        assert b["balance_after"] == 990
        _, b = await n.transfer(600)              # seq 6 HOLD
        assert b["balance_after"] == 390
        await n.verdict(6, "LEGIT")               # captured: no change
        await n.verdict(6, "FRAUD")               # already resolved: no money effect
        _, b = await n.transfer(10)
        assert b["balance_after"] == 380
    run(t)


def test_hold_capacity_per_hour():
    async def t(c):
        n = Night(c, rules("hold big"), cap=1)
        await n.start()
        _, b = await n.transfer(500, ts="2026-12-10T23:10:00+06:00")
        assert b["decision"] == "HOLD"
        _, b = await n.transfer(500, ts="2026-12-10T23:50:00+06:00")
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]) == \
               ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-1"], 0)
        await n.salary(1000)
        _, b = await n.transfer(500, ts="2026-12-11T00:05:00+06:00")   # next hour: capacity again
        assert b["decision"] == "HOLD"
    run(t)


def test_freeze_blocks_later_out_but_not_in():
    async def t(c):
        n = Night(c, rules("decline huge freeze", "hold big"), accounts=[
            {"account_id": "A-1", "customer_id": "C-1", "balance": 10000}])
        await n.start()
        _, b = await n.transfer(6000)
        assert (b["decision"], b["reason_codes"], b["matched_rules"]) == ("DECLINE", ["MULE_ACTIVITY"], ["R-1"])
        assert b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}] and b["balance_after"] == 10000
        _, b = await n.transfer(1)
        assert b["reason_codes"] == ["ACCOUNT_FROZEN"] and b["balance_after"] == 10000
        _, b = await n.salary(5)
        assert (b["decision"], b["balance_after"]) == ("APPROVE", 10005)
    run(t)


def test_internal_transfer_credits_receiver():
    async def t(c):
        n = Night(c, rules("hold big"))
        await n.start()
        _, b = await n.transfer(100, payee="A-2", rail="INTERNAL")        # approve -> A-2 +100
        assert b["balance_after"] == 900
        _, b = await n.transfer(600, payee="A-2", rail="INTERNAL")        # seq 3 hold
        assert b["decision"] == "HOLD"
        await n.verdict(3, "LEGIT")                                       # A-2 +600
        from app.session import SESSIONS
        assert SESSIONS[n.sid].state.available == {"A-1": 300, "A-2": 700}
    run(t)


def test_fraud_verdict_marks_payee_even_if_approved():
    async def t(c):
        n = Night(c, rules("decline fraud payee"))
        await n.start()
        _, b = await n.transfer(10, payee="X-9")                          # seq 2 approved
        assert b["facts"] == {"counterparty.confirmed_fraud": False}
        await n.verdict(2, "FRAUD")
        _, b = await n.transfer(10, payee="X-9")
        assert (b["decision"], b["facts"]) == ("DECLINE", {"counterparty.confirmed_fraud": True})
        _, b = await n.transfer(10, payee="X-8")
        assert b["decision"] == "APPROVE"
    run(t)


def test_combining_and_facts_exclude_event_fields():
    async def t(c):
        n = Night(c, rules("approve rtgs", "hold big"))
        await n.start()
        _, b = await n.transfer(600, rail="RTGS")
        assert (b["decision"], b["reason_codes"], b["matched_rules"]) == ("HOLD", ["ACCOUNT_TAKEOVER"], ["R-1", "R-2"])
        assert b["facts"] == {}                                           # only event.* read
    run(t)


def test_reasons_only_from_winning_decision():
    # organiser clarification: a matched HOLD rule's reason is dropped when DECLINE wins
    async def t(c):
        n = Night(c, rules("hold big", "approve rtgs", "decline huge freeze"),
                  accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                            {"account_id": "A-2", "customer_id": "C-2", "balance": 0}])
        await n.start()
        _, b = await n.transfer(6000, rail="RTGS")
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"]) == \
            ("DECLINE", ["MULE_ACTIVITY"], ["R-1", "R-2", "R-3"], [{"type": "FREEZE", "account_id": "A-1"}])
    run(t)


def test_none_omitted_when_winning_rules_have_real_reason():
    async def t(c):
        n = Night(c, rules("hold none", "hold big"))
        await n.start()
        _, body = await n.transfer(600)
        assert body["decision"] == "HOLD"
        assert body["matched_rules"] == ["R-1", "R-2"]
        assert body["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    run(t)


def test_compile_failure_422_and_old_rules_kept():
    async def t(c):
        n = Night(c, rules("hold big"))
        await n.start()
        e = n._env("RULES_UPDATE", rules=rules("untranslatable"))
        assert await n.send(e) == (422, {"error": "COMPILATION_FAILED"})
        assert await n.send(e) == (422, {"error": "COMPILATION_FAILED"})  # duplicate -> same
        _, b = await n.transfer(600)
        assert b["decision"] == "HOLD"                                    # old ruleset still live
        n2 = Night(c, rules("untranslatable"))
        assert await n2.start() == (422, {"error": "COMPILATION_FAILED"})
        _, b = await n2.transfer(600)
        assert (b["decision"], b["matched_rules"]) == ("APPROVE", [])     # default only
    run(t)


def test_evaluator_strict_semantics():
    get = {"b": True, "i": 1, "s": "Cash Out জরুরি", "z": None}.get
    r = lambda n: MISSING if get(n) is None else get(n)
    assert not evaluate({"fact": "b", "op": "eq", "value": 1}, r)             # bool is not number
    assert not evaluate({"fact": "i", "op": "eq", "value": True}, r)
    assert evaluate({"fact": "i", "op": "eq", "value": 1}, r)
    assert not evaluate({"fact": "z", "op": "neq", "value": 5}, r)            # missing -> false
    assert not evaluate({"fact": "nope", "op": "not_in", "value": [1]}, r)
    assert evaluate({"not": {"fact": "z", "op": "eq", "value": 5}}, r)        # not flips
    assert evaluate({"fact": "z", "op": "is_missing"}, r)
    assert not evaluate({"fact": "b", "op": "gte", "value": 0}, r)
    assert evaluate({"fact": "s", "op": "contains_any", "value": ["cash", "x"]}, r)
    assert evaluate({"fact": "s", "op": "contains_any", "value": ["জরুরি"]}, r)
    assert evaluate({"fact": "s", "op": "contains_any", "value": [""]}, r)
    assert not evaluate({"fact": "i", "op": "contains_any", "value": [""]}, r)
    assert not evaluate({"fact": "i", "op": "in", "value": []}, r)
    assert evaluate({"fact": "i", "op": "not_in", "value": []}, r)
    assert not evaluate({"fact": "i", "op": "in", "value": [True, "1"]}, r)
    assert evaluate({"all": []}, r) and not evaluate({"any": []}, r)
