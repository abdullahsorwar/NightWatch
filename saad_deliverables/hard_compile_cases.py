"""Harder compiler evaluation cases in tests/compile_eval.py format.

20 English fraud rules following Night_Watch_Rule_Language.pdf §1.7 & §2,
each paired with its exact expected compiled JSON rule.

Usage (from repo root, once API key(s) are set or passed via .env):
    python saad_deliverables/hard_compile_cases.py [path/to/.env]
"""
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

T = True
F = False

CASES = [
    ("01 not over compound any + neq + approve stop",
     "Approve it with no fraud reason and don't check any further rules when all of these hold: the customer's segment is something other than salaried, and it is not the case that either whether the event's place is exactly the customer's usual city or district equals true or the amount is more than 10000 Taka.",
     {"when": {"all": [
         {"fact": "event.customer.segment", "op": "neq", "value": "SALARIED"},
         {"not": {"any": [
             {"fact": "txn.geo_is_home", "op": "eq", "value": T},
             {"fact": "event.amount", "op": "gt", "value": 10000},
         ]}},
     ]},
      "then": {"decision": "APPROVE", "reason": "NONE", "freeze": F}, "stop": T}),

    ("02 any of + not gte + elderly or 60+",
     "If the amount is more than 25000 Taka, and any one of these is true: the customer is an elderly customer, the customer's age band is aged 60 or more, or the payee's name contains any of these, ignoring case: \"agent\", \"urgent\", and it is not the case that the customer first paid this payee at least 180 days ago, then hold it for the analysts as a social engineering scam, and keep checking the rest.",
     {"when": {"all": [
         {"fact": "event.amount", "op": "gt", "value": 25000},
         {"any": [
             {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"},
             {"fact": "event.customer.age_band", "op": "eq", "value": "60+"},
             {"fact": "event.counterparty.name", "op": "contains_any", "value": ["agent", "urgent"]},
         ]},
         {"not": {"fact": "counterparty.first_seen_days", "op": "gte", "value": 180}},
     ]},
      "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": F}, "stop": F}),

    ("03 Bangla & mixed contains_any on f.last_out_memo",
     "Decline it as a social engineering scam and keep checking the rest when both of these hold: the memo of the latest earlier transfer or MFS cash-out of the same account contains any of these, ignoring case: \"বিকাশ জরুরি\", \"Loan Fee\", \"টাকা পাঠান\", and the event is an MFS cash-out.",
     {"when": {"all": [
         {"fact": "f.last_out_memo", "op": "contains_any", "value": ["বিকাশ জরুরি", "Loan Fee", "টাকা পাঠান"]},
         {"fact": "event.type", "op": "eq", "value": "MFS_CASHOUT"},
     ]},
      "then": {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": F}, "stop": F}),

    ("04 Banglish memo contains_any + 1-element not_in",
     "Hold it for the analysts as card testing and keep checking the rest if either the merchant's country is none of these: \"BD\", or the memo contains any of these, ignoring case: \"OTP দিন\", \"otp lagbe\", \"PIN reset\".",
     {"when": {"any": [
         {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]},
         {"fact": "event.memo", "op": "contains_any", "value": ["OTP দিন", "otp lagbe", "PIN reset"]},
     ]},
      "then": {"decision": "HOLD", "reason": "CARD_TESTING", "freeze": F}, "stop": F}),

    ("05 gte vs gt vs lte vs lt boundaries + freeze + stop",
     "Decline it as a dormant reactivation, freeze the account, and don't check any further rules when all of these hold: the days since the customer's last activity before tonight is at least 90, the available balance the customer could still spend from the account just before this event is more than 100000 Taka, the days since the customer's account was opened is no more than 365, and the hour a clock in Dhaka showed when the event happened is less than 5.",
     {"when": {"all": [
         {"fact": "event.customer.last_active_days", "op": "gte", "value": 90},
         {"fact": "account.balance", "op": "gt", "value": 100000},
         {"fact": "event.customer.account_age_days", "op": "lte", "value": 365},
         {"fact": "txn.hour", "op": "lt", "value": 5},
     ]},
      "then": {"decision": "DECLINE", "reason": "DORMANT_REACTIVATION", "freeze": T}, "stop": T}),

    ("06 current counts vs earlier only: f.out_sum_30m_inc vs f.out_sum_30m",
     "If the sum of amounts of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event, counting this event too if it qualifies, is at least 200000 Taka, and the sum of amounts of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event, not counting this one, is less than 50000 Taka, then decline it as an account takeover, freeze the account, and don't check any further rules.",
     {"when": {"all": [
         {"fact": "f.out_sum_30m_inc", "op": "gte", "value": 200000},
         {"fact": "f.out_sum_30m", "op": "lt", "value": 50000},
     ]},
      "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": T}, "stop": T}),

    ("07 current counts vs earlier only: f.senders_to_cp_60m vs f.payers_60m",
     "Hold it for the analysts as mule activity and keep checking the rest when both of these hold: the number of different sending accounts among transfers to the same payee account in the 60 minutes before this event, counting this transfer too, is at least 4, and the number of different sending accounts among earlier transfers to the same payee account in the 60 minutes before this event, without counting this transfer, is no more than 3.",
     {"when": {"all": [
         {"fact": "f.senders_to_cp_60m", "op": "gte", "value": 4},
         {"fact": "f.payers_60m", "op": "lte", "value": 3},
     ]},
      "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": F}, "stop": F}),

    ("08 indirect built-ins: pct_of_monthly_avg + mins_since_beneficiary_add + confirmed_fraud",
     "Decline it as mule activity and don't check any further rules if either the bank's analysts have confirmed this payee as a fraudster equals true, or both the amount as a whole percentage of the customer's average monthly outgoing amount is more than 300 and the full minutes passed since this customer last added this payee as a beneficiary is 15 minutes or less.",
     {"when": {"any": [
         {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": T},
         {"all": [
             {"fact": "txn.amount_pct_of_monthly_avg", "op": "gt", "value": 300},
             {"fact": "counterparty.mins_since_beneficiary_add", "op": "lte", "value": 15},
         ]},
     ]},
      "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": F}, "stop": T}),

    ("09 3-level nesting + outcome-first + f.agents_90m + f.cash_count_60m",
     "Decline it as mule activity, freeze the account, and don't check any further rules when both of these hold: the event is an MFS cash-out, and any one of these is true: the number of different MFS agents among MFS cash-outs of the same account in the 90 minutes before this event, counting this one too, is 3 or more, or both the number of earlier MFS cash-outs of the same customer in the 60 minutes before this event is at least 4 and it is not the case that the customer's segment is one of business, expat family.",
     {"when": {"all": [
         {"fact": "event.type", "op": "eq", "value": "MFS_CASHOUT"},
         {"any": [
             {"fact": "f.agents_90m", "op": "gte", "value": 3},
             {"all": [
                 {"fact": "f.cash_count_60m", "op": "gte", "value": 4},
                 {"not": {"fact": "event.customer.segment", "op": "in", "value": ["BUSINESS", "EXPAT_FAMILY"]}},
             ]},
         ]},
     ]},
      "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": T}, "stop": T}),

    ("10 card testing: entry_mode + f.card_cnt_5m + f.card_max_120m vs f.card_max_30m",
     "If the card was used online, and the number of earlier card payments with the same card in the 5 minutes before this event is 4 or more, and either the largest amount among card payments with the same card in the 120 minutes before this event, counting this payment too, is more than 20000 Taka or the largest amount among earlier card payments with the same card in the 30 minutes before this event is 500 Taka or less, then decline it as card testing, freeze the account, and don't check any further rules.",
     {"when": {"all": [
         {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"},
         {"fact": "f.card_cnt_5m", "op": "gte", "value": 4},
         {"any": [
             {"fact": "f.card_max_120m", "op": "gt", "value": 20000},
             {"fact": "f.card_max_30m", "op": "lte", "value": 500},
         ]},
     ]},
      "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": T}, "stop": T}),

    ("11 device features: f.dev_people_60m + f.dev_fail_30m + f.dev_big_60m + f.devices_60m",
     "Hold it for the analysts as an account takeover and keep checking the rest if any one of these is true: the number of different customers among earlier logins or transfers on the same device in the 60 minutes before this event is 2 or more, both the number of earlier failed logins on the same device in the 30 minutes before this event is at least 3 and the number of earlier transfers or MFS cash-outs from the same device with amount at least 10000 Taka in the 60 minutes before this event is 1 or more, or the number of different devices among earlier logins of the same customer in the 60 minutes before this event is more than 2.",
     {"when": {"any": [
         {"fact": "f.dev_people_60m", "op": "gte", "value": 2},
         {"all": [
             {"fact": "f.dev_fail_30m", "op": "gte", "value": 3},
             {"fact": "f.dev_big_60m", "op": "gte", "value": 1},
         ]},
         {"fact": "f.devices_60m", "op": "gt", "value": 2},
     ]},
      "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": F}, "stop": F}),

    ("12 mins_since_reset + last_reset_method + mins_since_device_change + not mins_since_login",
     "If the minutes since the customer's latest password reset is 30 minutes or less, and the method of the customer's latest earlier password reset is one of \"CALL_CENTER\", \"BRANCH_OVERRIDE\", and the minutes since the customer's latest device change is no more than 15 minutes, and it is not the case that the minutes since the customer's latest successful login is less than 60 minutes, then decline it as an account takeover, freeze the account, and don't check any further rules.",
     {"when": {"all": [
         {"fact": "f.mins_since_reset", "op": "lte", "value": 30},
         {"fact": "f.last_reset_method", "op": "in", "value": ["CALL_CENTER", "BRANCH_OVERRIDE"]},
         {"fact": "f.mins_since_device_change", "op": "lte", "value": 15},
         {"not": {"fact": "f.mins_since_login", "op": "lt", "value": 60}},
     ]},
      "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": T}, "stop": T}),

    ("13 64-bit integer + is_missing f.new_device + typed mismatch int on string fact",
     "Hold it for the analysts with no fraud reason and keep checking the rest when any one of these is true: the amount is more than 5000000000 Taka, the new device of the customer's latest device change is missing or null, or the customer's segment equals the number 1.",
     {"when": {"any": [
         {"fact": "event.amount", "op": "gt", "value": 5000000000},
         {"fact": "f.new_device", "op": "is_missing", "value": None},
         {"fact": "event.customer.segment", "op": "eq", "value": 1},
     ]},
      "then": {"decision": "HOLD", "reason": "NONE", "freeze": F}, "stop": F}),

    ("14 empty list and empty condition group",
     "Approve it with no fraud reason and keep checking the rest when either the merchant's category is one of an empty list of values, which is never true, or all of an empty list of conditions are met, which is always true.",
     {"when": {"any": [
         {"fact": "event.merchant.category", "op": "in", "value": []},
         {"all": []},
     ]},
      "then": {"decision": "APPROVE", "reason": "NONE", "freeze": F}, "stop": F}),

    ("15 undefined window trap: failed logins 15m (not in {20,30,45,60})",
     "If the number of earlier failed logins of the same customer in the 15 minutes before this event is 3 or more, hold it for the analysts as an account takeover, and keep checking the rest.",
     {"when": {"fact": "<UNDEFINED>", "op": "gte", "value": 3},
      "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": F}, "stop": F}),

    ("16 undefined concept trap: external fraud risk score",
     "Decline it as mule activity and don't check any further rules if the customer's external fraud risk score is more than 85.",
     {"when": {"fact": "<UNDEFINED>", "op": "gt", "value": 85},
      "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": F}, "stop": T}),

    ("17 account-keyed velocity: f.out_new_sum_90m + f.tr_max_60m + f.mins_since_out",
     "If the sum of amounts of earlier transfers of the same account to payees never paid before in the 90 minutes before this event is at least 75000 Taka, and the largest amount among earlier transfers of the same account in the 60 minutes before this event is more than 20000 Taka, and the minutes since the account's latest outgoing payment (transfer, MFS cash-out, card payment or bill payment) is no more than 5 minutes, then decline it as a dormant reactivation, freeze the account, and don't check any further rules.",
     {"when": {"all": [
         {"fact": "f.out_new_sum_90m", "op": "gte", "value": 75000},
         {"fact": "f.tr_max_60m", "op": "gt", "value": 20000},
         {"fact": "f.mins_since_out", "op": "lte", "value": 5},
     ]},
      "then": {"decision": "DECLINE", "reason": "DORMANT_REACTIVATION", "freeze": T}, "stop": T}),

    ("18 f.cust_amt_60m + f.failed_25m + f.out_cnt_60m + not internal rail",
     "Hold it for the analysts as an account takeover and keep checking the rest when all of these hold: the sum of amounts over earlier transfers or logins of the same customer in the 60 minutes before this event is at least 40000 Taka, the number of earlier failed logins of the same customer in the 25 minutes before this event is 2 or more, the number of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 60 minutes before this event is no more than 5, and it is not the case that the transfer was sent by internal rail.",
     {"when": {"all": [
         {"fact": "f.cust_amt_60m", "op": "gte", "value": 40000},
         {"fact": "f.failed_25m", "op": "gte", "value": 2},
         {"fact": "f.out_cnt_60m", "op": "lte", "value": 5},
         {"not": {"fact": "event.rail", "op": "eq", "value": "INTERNAL"}},
     ]},
      "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": F}, "stop": F}),

    ("19 f.last_memo exact spacing + f.cashouts_10m + f.bills_20m",
     "If the memo of the latest earlier transfer of the same account is not equal to \"Salary  Bonus\", and either the number of earlier MFS cash-outs of the same account in the 10 minutes before this event is 2 or more or the number of earlier bill payments of the same account in the 20 minutes before this event is at least 3, then decline it as mule activity and keep checking the rest.",
     {"when": {"all": [
         {"fact": "f.last_memo", "op": "neq", "value": "Salary  Bonus"},
         {"any": [
             {"fact": "f.cashouts_10m", "op": "gte", "value": 2},
             {"fact": "f.bills_20m", "op": "gte", "value": 3},
         ]},
     ]},
      "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": F}, "stop": F}),

    ("20 f.out_sum_90m + f.failed_logins_60m + f.cp_senders_30m + txn.geo_is_home",
     "Decline it as an account takeover, freeze the account, and don't check any further rules when three things come together: whether the event's place is exactly the customer's usual city or district equals false, the number of earlier failed logins of the same customer in the 60 minutes before this event is at least 1, and either the sum of amounts of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 90 minutes before this event is more than 100000 Taka or the number of different sending accounts among transfers to the same payee account in the 30 minutes before this event, counting this transfer too, is 3 or more.",
     {"when": {"all": [
         {"fact": "txn.geo_is_home", "op": "eq", "value": F},
         {"fact": "f.failed_logins_60m", "op": "gte", "value": 1},
         {"any": [
             {"fact": "f.out_sum_90m", "op": "gt", "value": 100000},
             {"fact": "f.cp_senders_30m", "op": "gte", "value": 3},
         ]},
     ]},
      "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": T}, "stop": T}),
]


if __name__ == "__main__":
    import compile_eval
    if len(sys.argv) > 1:
        for line in open(sys.argv[1], encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    compile_eval.CASES = CASES
    asyncio.run(compile_eval.main())
