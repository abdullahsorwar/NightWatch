"""Per-night state, ordering, gap timeout and idempotency (STRATEGY.md §6).

Everything runs on one asyncio loop (single uvicorn worker), so plain dicts are
safe; the `draining` flag guarantees that events of one night are processed one
at a time, strictly in seq order.
"""
import asyncio
import json
import time

ACK = (200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})
SESSIONS: dict[str, "Session"] = {}
RESPONSE_BUDGET_S = 7.5  # leave margin before the grader's 8-second HTTP timeout


def fingerprint(ev: dict) -> str:
    """Payload identity for duplicate detection; received_at is network timing."""
    return json.dumps({k: v for k, v in ev.items() if k != "received_at"},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Session:
    def __init__(self, sid: str, start_event: dict, processor):
        cfg = start_event["config"]
        self.sid = sid
        self.config = cfg
        self.gap_s = cfg["gap_timeout_ms"] / 1000.0
        self.account_ids = {a["account_id"] for a in cfg["accounts"]}
        self.process = processor          # async (session, event) -> (status, body)
        self.next_seq = 1
        self.queue: dict[int, dict] = {}          # accepted, waiting for their turn
        self.waiters: dict[int, tuple] = {}       # seq -> (fingerprint, future, first arrival)
        self.responses: dict[int, tuple] = {}     # seq -> (fingerprint, status, body)
        self.given_up: set[int] = set()
        self.draining = False
        self._gap_task = None
        self._gap_seq = None
        self.state = None                 # filled by the processor (ledger, history, rules)
        self.current_deadline = None      # earliest pending request's response deadline

    # ---- entry point -------------------------------------------------------
    async def submit(self, ev: dict):
        seq, fp = ev["seq"], fingerprint(ev)
        done = self.responses.get(seq)
        if done is not None:
            return done[1:] if done[0] == fp else (409, {"error": "PAYLOAD_MISMATCH"})
        w = self.waiters.get(seq)
        if w is not None:
            if w[0] != fp:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return await asyncio.shield(w[1])
        if seq in self.given_up or seq < self.next_seq:
            return 409, {"error": "STALE_SEQ"}
        fut = asyncio.get_running_loop().create_future()
        self.waiters[seq] = (fp, fut, time.monotonic())
        self.queue[seq] = ev
        asyncio.ensure_future(self._drain())
        return await asyncio.shield(fut)

    # ---- ordered processing -----------------------------------------------
    async def _drain(self):
        if self.draining:
            return
        self.draining = True
        try:
            while self.next_seq in self.queue:
                seq = self.next_seq
                ev = self.queue.pop(seq)
                self.current_deadline = min(w[2] for w in self.waiters.values()) + RESPONSE_BUDGET_S
                try:
                    status, body = await self.process(self, ev)
                except Exception as e:  # never leave a request hanging
                    status, body = 500, {"error": "INTERNAL", "detail": str(e)}
                fp, fut, _ = self.waiters.pop(seq)
                self.responses[seq] = (fp, status, body)
                self.next_seq = seq + 1
                if not fut.done():
                    fut.set_result((status, body))
        finally:
            self.draining = False
        self._arm_gap_timer()

    def _arm_gap_timer(self):
        """Blocked = later seqs are queued but next_seq has not arrived."""
        if not self.queue or self.next_seq in self.queue:
            return
        if self._gap_seq == self.next_seq and self._gap_task and not self._gap_task.done():
            return  # already counting for this gap
        self._gap_seq = self.next_seq
        self._gap_task = asyncio.ensure_future(self._gap_wait(self.next_seq))

    async def _gap_wait(self, blocked_seq: int):
        await asyncio.sleep(self.gap_s)
        if self.draining or self.next_seq != blocked_seq or blocked_seq in self.queue or not self.queue:
            return
        lowest = min(self.queue)
        self.given_up.update(range(self.next_seq, lowest))
        self.next_seq = lowest
        await self._drain()
