"""Built-in facts and f.* features (Rule Language §1.5-1.6, §2).

compute(st, event, names) -> {name: value or None}     (st = engine.NightState)
  * st.history: processed valid events in seq order (current event excluded)
  * st.available[account_id]: available balance before this event
  * st.confirmed_fraud: payee account_ids confirmed as fraud
  * None = missing. Names not in the keyword table -> None (never computed).
  * Windows: ts in [t - W, t], both ends included; "minutes since" rounded down.
  * A feature is missing when the current event has no value at its key; past
    events without a value at the key never count.
"""
from datetime import date, datetime
from functools import lru_cache

OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


@lru_cache(maxsize=1 << 16)
def epoch(ts: str) -> float:
    return datetime.fromisoformat(ts).timestamp()


def _path(ev: dict, path: str):
    v = ev
    for p in path.split("."):
        if not isinstance(v, dict):
            return None
        v = v.get(p)
    return v


def _tkey(v):
    """Distinct-value identity: values of different JSON types differ."""
    return (type(v), v)


# ---- window aggregates ----------------------------------------------------------
# name: (types, key, window_min, include_current, aggregate, field, filter)
#   aggregate: count | distinct | sum | max
def _w(types, key, w, cur, agg, field=None, flt=None):
    return (frozenset(types if isinstance(types, tuple) else (types,)), key, w, cur, agg, field, flt)


_failed = lambda e: e.get("success") is False
_big = lambda e: type(e.get("amount")) is int and e["amount"] >= 10000
_small = lambda e: type(e.get("amount")) is int and e["amount"] <= 100
_new_payee = lambda e: _path(e, "counterparty.first_seen") is None

WINDOW = {
    "f.agents_90m":       _w("MFS_CASHOUT", "account_id", 90, True, "distinct", "agent_id"),
    "f.bills_20m":        _w("BILL_PAY", "account_id", 20, False, "count"),
    "f.card_30m":         _w("CARD_TXN", "card_id", 30, False, "count"),
    "f.card_cnt_5m":      _w("CARD_TXN", "card_id", 5, False, "count"),
    "f.card_count_10m":   _w("CARD_TXN", "card_id", 10, False, "count"),
    "f.card_max_120m":    _w("CARD_TXN", "card_id", 120, True, "max", "amount"),
    "f.card_max_30m":     _w("CARD_TXN", "card_id", 30, False, "max", "amount"),
    "f.card_txn_15m":     _w("CARD_TXN", "card_id", 15, False, "count"),
    "f.cash_count_60m":   _w("MFS_CASHOUT", "customer.id", 60, False, "count"),
    "f.cash_max_45m":     _w("MFS_CASHOUT", "account_id", 45, False, "max", "amount"),
    "f.cashouts_10m":     _w("MFS_CASHOUT", "account_id", 10, False, "count"),
    "f.cp_senders_30m":   _w("TRANSFER", "counterparty.account_id", 30, True, "distinct", "account_id"),
    "f.cust_amt_60m":     _w(("TRANSFER", "LOGIN"), "customer.id", 60, False, "sum", "amount"),
    "f.dev_big_60m":      _w(("TRANSFER", "MFS_CASHOUT"), "device_id", 60, False, "count", flt=_big),
    "f.dev_fail_30m":     _w("LOGIN", "device_id", 30, False, "count", flt=_failed),
    "f.dev_people_60m":   _w(("LOGIN", "TRANSFER"), "device_id", 60, False, "distinct", "customer.id"),
    "f.devices_60m":      _w("LOGIN", "customer.id", 60, False, "distinct", "device_id"),
    "f.failed_25m":       _w("LOGIN", "customer.id", 25, False, "count", flt=_failed),
    "f.out_cnt_60m":      _w(OUT, "account_id", 60, False, "count"),
    "f.out_new_sum_90m":  _w("TRANSFER", "account_id", 90, False, "sum", "amount", _new_payee),
    "f.out_sum_30m_inc":  _w(OUT, "account_id", 30, True, "sum", "amount"),
    "f.payers_60m":       _w("TRANSFER", "counterparty.account_id", 60, False, "distinct", "account_id"),
    "f.senders_15m":      _w("TRANSFER", "counterparty.account_id", 15, True, "distinct", "account_id"),
    "f.senders_to_cp_60m": _w("TRANSFER", "counterparty.account_id", 60, True, "distinct", "account_id"),
    "f.small_card_10m":   _w("CARD_TXN", "card_id", 10, False, "count", flt=_small),
    "f.tr_max_60m":       _w("TRANSFER", "account_id", 60, False, "max", "amount"),
}
for _n in (20, 30, 45, 60):
    WINDOW[f"f.failed_logins_{_n}m"] = _w("LOGIN", "customer.id", _n, False, "count", flt=_failed)
for _n in (10, 15, 20, 25, 30):
    WINDOW[f"f.out_count_{_n}m"] = _w(OUT, "account_id", _n, False, "count")
for _n in (15, 30, 60, 90):
    WINDOW[f"f.out_sum_{_n}m"] = _w(OUT, "account_id", _n, False, "sum", "amount")


def _window(st, ev, spec):
    types, key, w, cur, agg, field, flt = spec
    kv = _path(ev, key)
    if kv is None:
        return None
    kk = _tkey(kv)
    t = epoch(ev["ts"])
    lo = t - w * 60
    picked = []
    for p in reversed(st.history):          # newest first; stop once out of window
        pt = epoch(p["ts"])
        if pt < lo:
            break
        if pt > t or p["type"] not in types:
            continue
        pv = _path(p, key)
        if pv is None or _tkey(pv) != kk:
            continue
        if flt is not None and not flt(p):
            continue
        picked.append(p)
    if cur and ev["type"] in types and (flt is None or flt(ev)):
        picked.append(ev)

    if agg == "count":
        return len(picked)
    if agg == "distinct":
        return len({_tkey(v) for v in (_path(p, field) for p in picked) if v is not None})
    nums = [p[field] for p in picked if type(p.get(field)) is int]
    if agg == "sum":
        return sum(nums)
    return max(nums) if nums else None     # max: missing when none


# ---- latest earlier event --------------------------------------------------------
# name: (types, key, filter, result)  result: "mins" or a field path
_ok_login = lambda e: e.get("success") is True
LATEST = {
    "f.last_memo":                (("TRANSFER",), "account_id", None, "memo"),
    "f.last_out_memo":            (("TRANSFER", "MFS_CASHOUT"), "account_id", None, "memo"),
    "f.last_reset_method":        (("PASSWORD_RESET",), "customer.id", None, "method"),
    "f.mins_since_device_change": (("DEVICE_CHANGE",), "customer.id", None, "mins"),
    "f.mins_since_fail":          (("LOGIN",), "customer.id", _failed, "mins"),
    "f.mins_since_login":         (("LOGIN",), "customer.id", _ok_login, "mins"),
    "f.mins_since_out":           (OUT, "account_id", None, "mins"),
    "f.mins_since_reset":         (("PASSWORD_RESET",), "customer.id", None, "mins"),
    "f.mins_since_sim_swap":      (("SIM_SWAP",), "customer.id", None, "mins"),
    "f.new_device":               (("DEVICE_CHANGE",), "customer.id", None, "new_device_id"),
}


def _mins(ev, past) -> int:
    return int((epoch(ev["ts"]) - epoch(past["ts"])) // 60)


def _latest(st, ev, spec):
    types, key, flt, result = spec
    kv = _path(ev, key)
    if kv is None:
        return None
    kk = _tkey(kv)
    for p in reversed(st.history):
        if p["type"] not in types:
            continue
        pv = _path(p, key)
        if pv is None or _tkey(pv) != kk or (flt is not None and not flt(p)):
            continue
        if result == "mins":
            return _mins(ev, p)
        return p.get(result)               # latest event without the field -> missing
    return None


# ---- built-in facts -------------------------------------------------------------
def _builtin(st, ev, name):
    t = ev["type"]
    if t not in OUT:                        # built-ins are money-out only
        return None
    if name == "account.balance":
        return st.available[ev["account_id"]]
    if name == "txn.hour":
        return datetime.fromisoformat(ev["ts"]).hour   # ts is always +06:00 (Dhaka)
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
        return None if fs is None else (date.fromisoformat(ev["ts"][:10]) - date.fromisoformat(fs)).days
    if name == "counterparty.confirmed_fraud":
        return cp["account_id"] in st.confirmed_fraud
    if name == "counterparty.mins_since_beneficiary_add":
        cid, payee = ev["customer"]["id"], cp["account_id"]
        for p in reversed(st.history):
            if p["type"] == "BENEFICIARY_ADD" and _path(p, "customer.id") == cid \
                    and _path(p, "beneficiary.account_id") == payee:
                return _mins(ev, p)
        return None
    return None


BUILTINS = frozenset({"account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
                      "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
                      "counterparty.mins_since_beneficiary_add"})
KNOWN = BUILTINS | WINDOW.keys() | LATEST.keys()


def compute(st, event: dict, names) -> dict:
    out = {}
    for n in names:
        if n in WINDOW:
            out[n] = _window(st, event, WINDOW[n])
        elif n in LATEST:
            out[n] = _latest(st, event, LATEST[n])
        elif n in BUILTINS:
            out[n] = _builtin(st, event, n)
        else:
            out[n] = None                   # not in the keyword table: always missing
    return out
