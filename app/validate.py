"""Request validation (Problem Statement §7, §8.4).

validate_event() returns (error_code or None). Session-dependent checks
(UNKNOWN_SESSION, UNKNOWN_ACCOUNT) live in main.py because they need state.
"""
import re
from datetime import date, datetime

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY = MONEY_IN | MONEY_OUT

RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})
SEGMENTS = frozenset({"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"})
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})

MISSING = "MISSING_FIELD"
INVALID = "INVALID_FIELD"


class Invalid(Exception):
    def __init__(self, code: str):
        self.code = code


# ---- primitive checkers: each raises Invalid -------------------------------
def _get(obj: dict, key: str):
    v = obj.get(key)
    if v is None:
        raise Invalid(MISSING)
    return v


def _str(obj, key):
    v = _get(obj, key)
    if not isinstance(v, str):
        raise Invalid(INVALID)
    return v


def _int(obj, key, minimum=None):
    v = _get(obj, key)
    if type(v) is not int:  # bool is not an int here
        raise Invalid(INVALID)
    if minimum is not None and v < minimum:
        raise Invalid(INVALID)
    return v


def _bool(obj, key):
    v = _get(obj, key)
    if type(v) is not bool:
        raise Invalid(INVALID)
    return v


def _enum(obj, key, allowed):
    v = _get(obj, key)
    if not isinstance(v, str) or v not in allowed:
        raise Invalid(INVALID)
    return v


def _obj(obj, key):
    v = _get(obj, key)
    if not isinstance(v, dict):
        raise Invalid(INVALID)
    return v


def is_ts(v) -> bool:
    if not isinstance(v, str) or not TS_RE.match(v):
        return False
    try:
        datetime.fromisoformat(v)
        return True
    except ValueError:
        return False


def _ts(obj, key):
    v = _get(obj, key)
    if not is_ts(v):
        raise Invalid(INVALID)
    return v


def _opt_str(obj, key):
    v = obj.get(key)
    if v is not None and not isinstance(v, str):
        raise Invalid(INVALID)


# ---- blocks -----------------------------------------------------------------
def _customer(ev):
    c = _obj(ev, "customer")
    _str(c, "id")
    _enum(c, "segment", SEGMENTS)
    _enum(c, "age_band", AGE_BANDS)
    _int(c, "account_age_days", 0)
    _int(c, "last_active_days", 0)
    _int(c, "avg_monthly_out", 0)
    _str(c, "home_geo")


def _account_amount(ev):
    _str(ev, "account_id")
    _int(ev, "amount", 1)


def _counterparty(ev):
    cp = _obj(ev, "counterparty")
    _str(cp, "account_id")
    _str(cp, "bank")
    _str(cp, "name")
    if "first_seen" not in cp:  # key required, value may be null
        raise Invalid(MISSING)
    fs = cp["first_seen"]
    if fs is not None:
        if not isinstance(fs, str) or not DATE_RE.match(fs):
            raise Invalid(INVALID)
        try:
            date.fromisoformat(fs)
        except ValueError:
            raise Invalid(INVALID)


def _config(ev):
    cfg = _obj(ev, "config")
    _ts(cfg, "night_start")
    _ts(cfg, "night_end")
    _int(cfg, "hold_capacity_per_hour", 0)
    _int(cfg, "gap_timeout_ms", 0)
    accts = _get(cfg, "accounts")
    if not isinstance(accts, list):
        raise Invalid(INVALID)
    for a in accts:
        if not isinstance(a, dict):
            raise Invalid(INVALID)
        _str(a, "account_id")
        _str(a, "customer_id")
        _int(a, "balance")
    _obj(cfg, "rules")


def _v_transfer(ev):
    _customer(ev); _account_amount(ev)
    _enum(ev, "rail", RAILS)
    _str(ev, "device_id"); _str(ev, "geo")
    _counterparty(ev)
    _opt_str(ev, "memo")


def _v_mfs(ev):
    _customer(ev); _account_amount(ev)
    _str(ev, "agent_id"); _str(ev, "geo")
    _opt_str(ev, "memo")


def _v_card(ev):
    _customer(ev); _account_amount(ev)
    _str(ev, "card_id")
    m = _obj(ev, "merchant")
    _str(m, "id"); _str(m, "category"); _str(m, "country")
    _enum(ev, "entry_mode", ENTRY_MODES)


def _v_bill(ev):
    _customer(ev); _account_amount(ev); _str(ev, "biller_category")


def _v_salary(ev):
    _customer(ev); _account_amount(ev); _str(ev, "source")


def _v_remit(ev):
    _customer(ev); _account_amount(ev); _str(ev, "source_country")


def _v_login(ev):
    _customer(ev); _str(ev, "device_id"); _str(ev, "geo"); _bool(ev, "success")


def _v_device_change(ev):
    _customer(ev); _str(ev, "old_device_id"); _str(ev, "new_device_id")


def _v_reset(ev):
    _customer(ev); _str(ev, "device_id"); _str(ev, "method")


def _v_benef(ev):
    _customer(ev)
    b = _obj(ev, "beneficiary")
    _str(b, "account_id"); _str(b, "bank"); _str(b, "name")


def _v_verdict(ev):
    _int(ev, "ref_seq", 1); _enum(ev, "verdict", VERDICTS)


TYPE_VALIDATORS = {
    "ANALYST_VERDICT": _v_verdict,
    "BENEFICIARY_ADD": _v_benef,
    "BILL_PAY": _v_bill,
    "CARD_TXN": _v_card,
    "DEVICE_CHANGE": _v_device_change,
    "LOGIN": _v_login,
    "MFS_CASHOUT": _v_mfs,
    "PASSWORD_RESET": _v_reset,
    "REMITTANCE_IN": _v_remit,
    "RULES_UPDATE": lambda ev: _obj(ev, "rules"),
    "SALARY_CREDIT": _v_salary,
    "SESSION_END": lambda ev: None,
    "SESSION_START": _config,
    "SIM_SWAP": _customer,
    "TRANSFER": _v_transfer,
}


def validate_event(ev: dict):
    """Returns an error code, or None if the event is structurally valid."""
    try:
        _str(ev, "session_id")
        _int(ev, "seq", 1)
        t = _get(ev, "type")
        _ts(ev, "ts")
        _ts(ev, "received_at")
        if not isinstance(t, str):
            return INVALID
        fn = TYPE_VALIDATORS.get(t)
        if fn is None:
            return "UNKNOWN_TYPE"
        fn(ev)
    except Invalid as e:
        return e.code
    return None
