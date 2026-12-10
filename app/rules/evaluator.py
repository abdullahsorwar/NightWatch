"""Condition evaluation with the strict semantics of Rule Language §1.3-1.5.

A fact value of MISSING (or None) makes every leaf false except is_missing.
Booleans are never numbers. Every condition is exactly True or False.
"""
import unicodedata

MISSING = object()


def _same_type(a, b) -> bool:
    # JSON types: bool, number (int), string, null. bool must not match int.
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is bool and type(b) is bool
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return True
    return type(a) is type(b)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def _leaf(fact_val, op: str, value) -> bool:
    missing = fact_val is MISSING or fact_val is None
    if op == "is_missing":
        return missing
    if missing:
        return False
    if op == "eq":
        return _same_type(fact_val, value) and fact_val == value
    if op == "neq":
        return _same_type(fact_val, value) and fact_val != value
    if op in ("gt", "gte", "lt", "lte"):
        if not (_is_num(fact_val) and _is_num(value)):
            return False
        if op == "gt":
            return fact_val > value
        if op == "gte":
            return fact_val >= value
        if op == "lt":
            return fact_val < value
        return fact_val <= value
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(_same_type(fact_val, el) and fact_val == el for el in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fact_val, str) or not isinstance(value, list):
            return False
        f = _norm(fact_val)
        return any(isinstance(el, str) and _norm(el) in f for el in value)
    return False  # unknown operator


def evaluate(cond: dict, resolve) -> bool:
    """resolve(fact_name) -> value or MISSING."""
    if "all" in cond:
        return all(evaluate(c, resolve) for c in cond["all"])
    if "any" in cond:
        return any(evaluate(c, resolve) for c in cond["any"])
    if "not" in cond:
        return not evaluate(cond["not"], resolve)
    return _leaf(resolve(cond.get("fact")), cond.get("op"), cond.get("value"))


def facts_in(cond: dict, out: set):
    """Collect every fact name a condition reads."""
    if "all" in cond or "any" in cond:
        for c in cond.get("all") or cond.get("any") or []:
            facts_in(c, out)
    elif "not" in cond:
        facts_in(cond["not"], out)
    elif "fact" in cond:
        out.add(cond["fact"])
    return out


def run_rules(rules: list, resolve):
    """rules: compiled rules, already filtered to enabled and sorted by (priority, id).
    Returns list of matched compiled rules in evaluation order."""
    matched = []
    for r in rules:
        if evaluate(r["when"], resolve):
            matched.append(r)
            if r["stop"]:
                break
    return matched
