"""Built-in facts and f.* features (Rule Language §1.5-1.6, §2).

Owner: features & QA. SKELETON: compute() is the interface the pipeline calls.

compute(session, event, names) -> {name: value or None}
  * session.history: list of processed valid events, seq order (current excluded)
  * session.available(account_id): available balance right now (before this event)
  * session.confirmed_fraud: set of payee account_ids confirmed as fraud
  * Return None for a missing value. Names not in the keyword table -> None.
  * Windows: ts in [t - W, t], both ends included; "minutes since" floor().
"""
from datetime import datetime, date


def ts_of(ev: dict) -> datetime:
    return datetime.fromisoformat(ev["ts"])


def compute(session, event: dict, names) -> dict:
    out = {}
    for n in names:
        out[n] = _builtin(session, event, n)
    return out


def _builtin(session, ev, name):
    # TODO(features): every f.* row of the keyword table. Built-ins below.
    t = ev["type"]
    if name == "account.balance":
        return session.available(ev["account_id"])
    if name == "txn.hour":
        return ts_of(ev).hour
    if name == "txn.geo_is_home":
        g = ev.get("geo")
        return None if g is None else g == ev["customer"]["home_geo"]
    if name == "txn.amount_pct_of_monthly_avg":
        return ev["amount"] * 100 // max(1, ev["customer"]["avg_monthly_out"])
    if t != "TRANSFER":
        return None
    cp = ev["counterparty"]
    if name == "counterparty.is_new":
        return cp["first_seen"] is None
    if name == "counterparty.first_seen_days":
        fs = cp["first_seen"]
        return None if fs is None else (ts_of(ev).date() - date.fromisoformat(fs)).days
    if name == "counterparty.confirmed_fraud":
        return cp["account_id"] in session.confirmed_fraud
    return None
