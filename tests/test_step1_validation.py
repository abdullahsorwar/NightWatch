import copy

from starlette.testclient import TestClient

from app.main import app
from app.validate import validate_event

c = TestClient(app)

ENV = {"session_id": "S-1", "seq": 2, "ts": "2026-12-10T23:00:00+06:00",
       "received_at": "2026-12-10T23:00:01+06:00"}
CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
        "home_geo": "Dhaka", "account_age_days": 100, "last_active_days": 1}

VALID = {
    "SESSION_START": {"seq": 1, "config": {
        "night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
        "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
        "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}},
    "SESSION_END": {},
    "RULES_UPDATE": {"rules": {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}},
    "ANALYST_VERDICT": {"ref_seq": 1, "verdict": "FRAUD"},
    "SIM_SWAP": {"customer": CUST},
    "LOGIN": {"customer": CUST, "device_id": "D-1", "geo": "Dhaka", "success": False},
    "DEVICE_CHANGE": {"customer": CUST, "old_device_id": "D-1", "new_device_id": "D-2"},
    "PASSWORD_RESET": {"customer": CUST, "device_id": "D-1", "method": "SMS_OTP"},
    "BENEFICIARY_ADD": {"customer": CUST, "beneficiary": {"account_id": "X-1", "bank": "B", "name": "N"}},
    "TRANSFER": {"customer": CUST, "account_id": "A-1", "amount": 100, "rail": "NPSB", "device_id": "D-1",
                 "geo": "Dhaka", "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None}},
    "MFS_CASHOUT": {"customer": CUST, "account_id": "A-1", "amount": 100, "agent_id": "AG-1", "geo": "Dhaka"},
    "CARD_TXN": {"customer": CUST, "account_id": "A-1", "amount": 100, "card_id": "K-1",
                 "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "POS"},
    "BILL_PAY": {"customer": CUST, "account_id": "A-1", "amount": 100, "biller_category": "ELECTRICITY"},
    "SALARY_CREDIT": {"customer": CUST, "account_id": "A-1", "amount": 100, "source": "ACME"},
    "REMITTANCE_IN": {"customer": CUST, "account_id": "A-1", "amount": 100, "source_country": "AE"},
}


def ev(t, **over):
    e = {**ENV, "type": t, **copy.deepcopy(VALID[t])}
    e.update(over)
    return e


def post(body):
    r = c.post("/decide", json=body) if not isinstance(body, (bytes, str)) else c.post(
        "/decide", content=body, headers={"Content-Type": "application/json"})
    return r.status_code, r.json()


def test_health_and_ui():
    r = c.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    r = c.get("/")
    assert r.status_code == 200 and b"Night Watch" in r.content


def test_malformed():
    assert post(b"{not json") == (400, {"error": "MALFORMED_JSON"})
    assert post(b"[1,2]") == (400, {"error": "MALFORMED_JSON"})
    assert post(b"") == (400, {"error": "MALFORMED_JSON"})


def test_every_type_valid():
    for t in VALID:
        assert validate_event(ev(t)) is None, t


def test_envelope_errors():
    e = ev("SIM_SWAP"); del e["session_id"]
    assert post(e) == (400, {"error": "MISSING_FIELD"})
    assert post(ev("SIM_SWAP", seq=None)) == (400, {"error": "MISSING_FIELD"})
    assert post(ev("SIM_SWAP", seq="2")) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("SIM_SWAP", seq=True)) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("SIM_SWAP", ts="2026-12-10 23:00:00")) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("SIM_SWAP", ts="2026-12-10T23:00:00Z")) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("SIM_SWAP", ts="2026-02-30T23:00:00+06:00")) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("SIM_SWAP", type="HEIST")) == (400, {"error": "UNKNOWN_TYPE"})


def test_type_field_errors():
    assert post(ev("TRANSFER", amount=0)) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("TRANSFER", amount=-5)) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("TRANSFER", amount=10.5)) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("TRANSFER", amount=True)) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("TRANSFER", rail="SWIFT")) == (400, {"error": "INVALID_FIELD"})
    e = ev("TRANSFER"); del e["counterparty"]["first_seen"]
    assert post(e) == (400, {"error": "MISSING_FIELD"})
    e = ev("TRANSFER"); e["counterparty"]["first_seen"] = "2026-13-01"
    assert post(e) == (400, {"error": "INVALID_FIELD"})
    assert validate_event(ev("TRANSFER", memo=None)) is None          # memo may be null
    assert post(ev("TRANSFER", memo=5)) == (400, {"error": "INVALID_FIELD"})
    e = ev("LOGIN"); del e["success"]
    assert post(e) == (400, {"error": "MISSING_FIELD"})
    assert post(ev("LOGIN", success="false")) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("CARD_TXN", entry_mode="ATM")) == (400, {"error": "INVALID_FIELD"})
    assert post(ev("ANALYST_VERDICT", verdict="MAYBE")) == (400, {"error": "INVALID_FIELD"})
    e = ev("SIM_SWAP"); e["customer"]["segment"] = "VIP"
    assert post(e) == (400, {"error": "INVALID_FIELD"})
    e = ev("SIM_SWAP"); del e["customer"]["home_geo"]
    assert post(e) == (400, {"error": "MISSING_FIELD"})
    assert validate_event(ev("SIM_SWAP", extra_field="ignored")) is None  # unknown fields ignored
