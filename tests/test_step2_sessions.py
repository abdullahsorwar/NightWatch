import asyncio
import copy
import time
import uuid

import httpx

from app.main import app
from app.session import SESSIONS

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
        "home_geo": "Dhaka", "account_age_days": 100, "last_active_days": 1}
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def start(sid, gap_ms=300):
    return {"session_id": sid, "seq": 1, "type": "SESSION_START",
            "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00",
            "config": {"night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                       "hold_capacity_per_hour": 5, "gap_timeout_ms": gap_ms,
                       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
                       "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}}


def sim(sid, seq, minute=0):
    ts = f"2026-12-10T23:{minute:02d}:00+06:00"
    return {"session_id": sid, "seq": seq, "type": "SIM_SWAP", "ts": ts, "received_at": ts,
            "customer": copy.deepcopy(CUST)}


def run(coro):
    return asyncio.run(coro)


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def post(c, body):
    r = await c.post("/decide", json=body)
    return r.status_code, r.json()


def sid():
    return "S-" + uuid.uuid4().hex[:8]


def history_seqs(s):
    return [e["seq"] for e in SESSIONS[s].state.history if e["type"] != "SESSION_START"]


def test_unknown_session_and_start_idempotency():
    async def t():
        async with client() as c:
            s = sid()
            assert await post(c, sim(s, 2)) == (400, {"error": "UNKNOWN_SESSION"})
            assert await post(c, start(s)) == (200, ACK)
            assert await post(c, start(s)) == (200, ACK)                  # duplicate
            changed = start(s); changed["config"]["hold_capacity_per_hour"] = 9
            assert await post(c, changed) == (409, {"error": "PAYLOAD_MISMATCH"})
            dup = start(s); dup["received_at"] = "2026-12-10T22:30:05+06:00"
            assert await post(c, dup) == (200, ACK)                       # only timing differs
    run(t())


def test_in_order_duplicate_and_mismatch():
    async def t():
        async with client() as c:
            s = sid()
            await post(c, start(s))
            assert await post(c, sim(s, 2)) == (200, ACK)
            assert await post(c, sim(s, 2)) == (200, ACK)
            assert await post(c, sim(s, 2, minute=5)) == (409, {"error": "PAYLOAD_MISMATCH"})
            assert history_seqs(s) == [2]
    run(t())


def test_out_of_order_is_reordered():
    async def t():
        async with client() as c:
            s = sid()
            await post(c, start(s, gap_ms=1500))

            async def late(seq, delay):
                await asyncio.sleep(delay)
                return await post(c, sim(s, seq, minute=seq))
            t0 = time.perf_counter()
            res = await asyncio.gather(late(4, 0), late(3, 0.05), late(2, 0.1))
            assert all(r == (200, ACK) for r in res)
            assert history_seqs(s) == [2, 3, 4]
            assert time.perf_counter() - t0 < 1.0   # no gap wait when the hole is filled
    run(t())


def test_gap_timeout_gives_up_then_stale():
    async def t():
        async with client() as c:
            s = sid()
            await post(c, start(s, gap_ms=300))
            t0 = time.perf_counter()
            assert await post(c, sim(s, 3, minute=3)) == (200, ACK)   # seq 2 lost
            waited = time.perf_counter() - t0
            assert 0.25 < waited < 1.0, waited
            assert history_seqs(s) == [3]
            assert await post(c, sim(s, 2, minute=2)) == (409, {"error": "STALE_SEQ"})
            assert await post(c, sim(s, 4, minute=4)) == (200, ACK)
            assert history_seqs(s) == [3, 4]
    run(t())


def test_duplicate_while_pending():
    async def t():
        async with client() as c:
            s = sid()
            await post(c, start(s, gap_ms=1500))

            async def send(seq, delay):
                await asyncio.sleep(delay)
                return await post(c, sim(s, seq, minute=seq))
            res = await asyncio.gather(send(3, 0), send(3, 0.02), send(2, 0.1))
            assert all(r == (200, ACK) for r in res)
            assert history_seqs(s) == [2, 3]
    run(t())


def test_invalid_event_does_not_take_its_turn():
    async def t():
        async with client() as c:
            s = sid()
            await post(c, start(s))
            bad = sim(s, 2); bad["customer"]["segment"] = "VIP"
            assert await post(c, bad) == (400, {"error": "INVALID_FIELD"})
            assert await post(c, sim(s, 2)) == (200, ACK)
            assert history_seqs(s) == [2]
    run(t())


def test_unknown_account():
    async def t():
        async with client() as c:
            s = sid()
            await post(c, start(s))
            tr = {"session_id": s, "seq": 2, "type": "TRANSFER", "ts": "2026-12-10T23:00:00+06:00",
                  "received_at": "2026-12-10T23:00:00+06:00", "customer": copy.deepcopy(CUST),
                  "account_id": "A-404", "amount": 10, "rail": "NPSB", "device_id": "D", "geo": "Dhaka",
                  "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None}}
            assert await post(c, tr) == (400, {"error": "UNKNOWN_ACCOUNT"})
            tr["account_id"] = "A-1"; tr["rail"] = "INTERNAL"
            assert await post(c, tr) == (400, {"error": "UNKNOWN_ACCOUNT"})   # X- payee on INTERNAL
    run(t())


def test_isolation_between_nights():
    async def t():
        async with client() as c:
            a, b = sid(), sid()
            await asyncio.gather(post(c, start(a)), post(c, start(b)))
            await asyncio.gather(*(post(c, sim(x, n, minute=n)) for x in (a, b) for n in (2, 3, 4)))
            assert history_seqs(a) == [2, 3, 4] and history_seqs(b) == [2, 3, 4]
            assert await post(c, sim(a, 2, minute=59)) == (409, {"error": "PAYLOAD_MISMATCH"})
            assert await post(c, sim(b, 2, minute=2)) == (200, ACK)
    run(t())
