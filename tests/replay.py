"""Replay a night file (Night_Watch_Night_0.json format) against a running service.

usage: python tests/replay.py NIGHT.json [BASE_URL] [--keep-session]

* wave "seq": sent one at a time, waiting for each answer.
* wave "ooo": consecutive deliveries of one block are sent concurrently, in the
  block's listed `order`, staggered by 50 ms (grader: at most 100 ms).
* Diffs every graded field: status / error code, decision, reason_codes,
  matched_rules, actions, balance_after and each value inside facts.
By default the session_id gets a random suffix so a night can be replayed again.
"""
import asyncio
import json
import sys
import time
import uuid

import httpx

GRADED = ("decision", "reason_codes", "matched_rules", "actions")


def diff(exp_status, exp, got_status, got):
    probs = []
    if exp_status != got_status:
        return [f"status {got_status} != expected {exp_status} (body {got})"]
    if exp_status != 200:
        if got.get("error") != exp.get("error"):
            probs.append(f"error {got.get('error')} != {exp.get('error')}")
        return probs
    for k in GRADED:
        if got.get(k) != exp.get(k):
            probs.append(f"{k}: {got.get(k)} != {exp.get(k)}")
    if "balance_after" in exp and exp["balance_after"] is not None and got.get("balance_after") != exp["balance_after"]:
        probs.append(f"balance_after: {got.get('balance_after')} != {exp['balance_after']}")
    for k, v in (exp.get("facts") or {}).items():
        gv = (got.get("facts") or {}).get(k)
        if gv != v or type(gv) is not type(v):
            probs.append(f"facts[{k}]: {gv!r} != {v!r}")
    return probs


async def main(path, base, keep):
    night = json.load(open(path, encoding="utf-8"))
    suffix = "" if keep else "-" + uuid.uuid4().hex[:6]
    deliveries = night["deliveries"]
    for d in deliveries:
        d["event"]["session_id"] += suffix

    results = {}
    async with httpx.AsyncClient(base_url=base, timeout=10) as c:
        async def send(i, delay=0.0):
            await asyncio.sleep(delay)
            t0 = time.perf_counter()
            r = await c.post("/decide", json=deliveries[i]["event"])
            try:
                body = r.json()
            except ValueError:
                body = {"_raw": r.text}
            results[i] = (r.status_code, body, time.perf_counter() - t0)

        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d["wave"] != "ooo":
                await send(i); i += 1
                continue
            block, j = d.get("block"), i
            while j < len(deliveries) and deliveries[j]["wave"] == "ooo" and deliveries[j].get("block") == block:
                j += 1
            idx = list(range(i, j))
            order = night["waves"][block]["order"] if block is not None else None
            if order:
                by_seq = {deliveries[k]["event"]["seq"]: k for k in idx}
                idx = [by_seq[s] for s in order if s in by_seq] + [k for k in idx if deliveries[k]["event"]["seq"] not in order]
            await asyncio.gather(*(send(k, n * 0.05) for n, k in enumerate(idx)))
            i = j

    ok = 0
    for i, d in enumerate(deliveries):
        st, body, dt = results[i]
        p = diff(d["status"], d["body"], st, body)
        ev = d["event"]
        tag = f"seq {ev['seq']:>3} {ev['type']:<15} {dt*1000:7.1f} ms"
        if p:
            print(f"FAIL {tag}\n     " + "\n     ".join(p))
        else:
            ok += 1
            print(f"ok   {tag}")
    print(f"\n{night.get('night')}: {ok}/{len(deliveries)} deliveries match")
    return ok == len(deliveries)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    good = asyncio.run(main(args[0], args[1] if len(args) > 1 else "http://127.0.0.1:8000",
                            "--keep-session" in sys.argv))
    sys.exit(0 if good else 1)
