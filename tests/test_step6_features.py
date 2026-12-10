import json
from pathlib import Path

from app.engine import NightState
from app.features import KNOWN, compute

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
        "home_geo": "Rajshahi", "account_age_days": 100, "last_active_days": 1}


def state(history, balance=80000):
    st = NightState({"accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": balance}],
                     "hold_capacity_per_hour": 5})
    st.history = history
    return st


def ts(hm, sec=0, day=10):
    h, m = hm.split(":")
    return f"2026-12-{day:02d}T{h}:{m}:{sec:02d}+06:00"


def ev(t, at, sec=0, cust=CUST, **f):
    return {"session_id": "S", "seq": 0, "type": t, "ts": ts(at, sec), "received_at": ts(at, sec),
            "customer": dict(cust), **f}


def transfer(at, amount=100, payee="X-1", first_seen=None, sec=0, account="A-1", memo=None, device="D-1"):
    e = ev("TRANSFER", at, sec, account_id=account, amount=amount, rail="NPSB", device_id=device,
           geo="Dhaka", counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen})
    if memo is not None:
        e["memo"] = memo
    return e


def card(at, amount=50, sec=0, card_id="K-1"):
    return ev("CARD_TXN", at, sec, account_id="A-1", amount=amount, card_id=card_id,
              merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="POS")


def login(at, ok, device="D-1", sec=0):
    return ev("LOGIN", at, sec, device_id=device, geo="Dhaka", success=ok)


def test_night0_seq6_facts():
    n0 = json.loads(Path("tests/nights/night_0.json").read_text(encoding="utf-8"))
    by_seq = {d["event"]["seq"]: d["event"] for d in n0["deliveries"]}
    st = state([by_seq[s] for s in (1, 2, 3, 4, 5)])
    want = n0["deliveries"][5]["body"]["facts"]
    assert compute(st, by_seq[6], list(want)) == want


def test_window_edges_inclusive_and_current_excluded():
    cur = card("23:30")
    st = state([card("22:59", sec=59), card("23:00"), card("23:15")])
    f = compute(st, cur, ["f.card_30m", "f.card_count_10m", "f.card_cnt_5m"])
    assert f == {"f.card_30m": 2, "f.card_count_10m": 0, "f.card_cnt_5m": 0}   # 23:00 is exactly 30 min


def test_max_missing_vs_count_zero_and_include_current():
    st = state([])
    f = compute(st, card("23:00", amount=70), ["f.card_max_30m", "f.card_max_120m", "f.card_30m"])
    assert f == {"f.card_max_30m": None, "f.card_max_120m": 70, "f.card_30m": 0}
    st = state([card("22:00", amount=900), card("22:50", amount=300)])
    f = compute(st, card("23:00", amount=70), ["f.card_max_30m", "f.card_max_120m"])
    assert f == {"f.card_max_30m": 300, "f.card_max_120m": 900}


def test_missing_when_current_event_has_no_key():
    f = compute(state([card("23:00")]), transfer("23:05"), ["f.card_30m", "f.small_card_10m", "f.agents_90m"])
    assert f == {"f.card_30m": None, "f.small_card_10m": None, "f.agents_90m": 0}   # keyed by account_id


def test_other_card_and_filters():
    st = state([card("23:00", amount=100), card("23:01", amount=101), card("23:02", card_id="K-2", amount=5)])
    assert compute(st, card("23:05"), ["f.small_card_10m"]) == {"f.small_card_10m": 1}
    st = state([login("23:00", False), login("23:01", True), login("23:02", False, device="D-2")])
    f = compute(st, transfer("23:10"), ["f.dev_fail_30m", "f.failed_25m", "f.failed_logins_20m",
                                        "f.devices_60m", "f.dev_people_60m"])
    assert f == {"f.dev_fail_30m": 1, "f.failed_25m": 2, "f.failed_logins_20m": 2,
                 "f.devices_60m": 2, "f.dev_people_60m": 1}


def test_out_counts_sums_and_new_payee_sum():
    bill = ev("BILL_PAY", "23:01", account_id="A-1", amount=40, biller_category="GAS")
    st = state([transfer("23:00", 1000), bill, transfer("23:02", 500, first_seen="2025-01-01"),
                transfer("23:03", 200, account="A-9")])
    f = compute(st, transfer("23:10", 300), ["f.out_count_10m", "f.out_sum_15m", "f.out_sum_30m_inc",
                                             "f.out_new_sum_90m", "f.tr_max_60m", "f.out_cnt_60m"])
    assert f == {"f.out_count_10m": 3, "f.out_sum_15m": 1540, "f.out_sum_30m_inc": 1840,
                 "f.out_new_sum_90m": 1000, "f.tr_max_60m": 1000, "f.out_cnt_60m": 3}


def test_dev_big_and_cust_amt():
    st = state([transfer("23:00", 10000), transfer("23:01", 9999), login("23:02", True)])
    f = compute(st, transfer("23:05", 5), ["f.dev_big_60m", "f.cust_amt_60m"])
    assert f == {"f.dev_big_60m": 1, "f.cust_amt_60m": 19999}


def test_distinct_senders_to_payee_include_current():
    other = dict(CUST, id="C-2")
    t2 = transfer("23:01", payee="X-7", account="A-2"); t2["customer"] = other
    st = state([transfer("22:00", payee="X-7", account="A-3"), transfer("23:00", payee="X-7"), t2])  # seq order = ts order
    f = compute(st, transfer("23:05", payee="X-7", account="A-4"),
                ["f.senders_15m", "f.payers_60m", "f.senders_to_cp_60m", "f.cp_senders_30m"])
    assert f == {"f.senders_15m": 3, "f.payers_60m": 2, "f.senders_to_cp_60m": 3, "f.cp_senders_30m": 3}


def test_latest_features():
    reset = ev("PASSWORD_RESET", "22:50", device_id="D-1", method="CALL_CENTER")
    dc = ev("DEVICE_CHANGE", "22:55", old_device_id="D-1", new_device_id="D-9")
    st = state([login("22:40", True), reset, dc, transfer("23:00", memo="gift"), transfer("23:01"),
                login("23:02", False)])
    f = compute(st, transfer("23:10", sec=30), [
        "f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.mins_since_reset",
        "f.mins_since_device_change", "f.new_device", "f.mins_since_login", "f.mins_since_fail",
        "f.mins_since_out", "f.mins_since_sim_swap"])
    assert f == {"f.last_memo": None,                 # latest transfer has no memo
                 "f.last_out_memo": None, "f.last_reset_method": "CALL_CENTER",
                 "f.mins_since_reset": 20, "f.mins_since_device_change": 15, "f.new_device": "D-9",
                 "f.mins_since_login": 30, "f.mins_since_fail": 8, "f.mins_since_out": 9,
                 "f.mins_since_sim_swap": None}


def test_builtins():
    ben = ev("BENEFICIARY_ADD", "22:30", beneficiary={"account_id": "X-5", "bank": "B", "name": "N"})
    st = state([ben], balance=1234)
    f = compute(st, transfer("23:15", 600, payee="X-5", first_seen="2026-12-01"), [
        "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
        "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
        "counterparty.mins_since_beneficiary_add"])
    assert f == {"account.balance": 1234, "txn.hour": 23, "txn.geo_is_home": False,
                 "txn.amount_pct_of_monthly_avg": 2, "counterparty.is_new": False,
                 "counterparty.first_seen_days": 9, "counterparty.confirmed_fraud": False,
                 "counterparty.mins_since_beneficiary_add": 45}
    f = compute(state([]), card("23:15"), ["counterparty.is_new", "txn.geo_is_home", "txn.hour"])
    assert f == {"counterparty.is_new": None, "txn.geo_is_home": None, "txn.hour": 23}


def test_undefined_names_are_missing():
    f = compute(state([transfer("23:00")]), transfer("23:05"), ["f.out_count_12m", "risk.score", "f.failed_logins_15m"])
    assert f == {"f.out_count_12m": None, "risk.score": None, "f.failed_logins_15m": None}
    assert len(KNOWN) == 57   # 8 built-ins + 39 window + 10 latest
