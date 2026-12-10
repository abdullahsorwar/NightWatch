"""Event processor: called by Session._drain, one event at a time, in seq order.

Step 2: control events only (rules compile, everything else ACK).
Step 3 adds the ledger and the money pipeline.
"""
from .rules.compiler import CompileError, compile_ruleset, empty_ruleset
from .session import ACK

COMPILATION_FAILED = (422, {"error": "COMPILATION_FAILED"})


class NightState:
    __slots__ = ("ruleset", "history")

    def __init__(self):
        self.ruleset = None
        self.history: list[dict] = []


async def process(session, ev: dict):
    t = ev["type"]
    if t == "SESSION_START":
        session.state = NightState()
        rules = ev["config"]["rules"]
        try:
            session.state.ruleset = await compile_ruleset(rules)
        except CompileError:
            session.state.ruleset = empty_ruleset(rules.get("default") or {"decision": "APPROVE", "reason": "NONE"})
            return COMPILATION_FAILED
        return ACK
    st = session.state
    if t == "RULES_UPDATE":
        try:
            st.ruleset = await compile_ruleset(ev["rules"])  # failure keeps the old ruleset
        except CompileError:
            return COMPILATION_FAILED
        return ACK
    st.history.append(ev)
    return ACK
