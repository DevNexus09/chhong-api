You compile a bank's fraud rules, spoken in English, into JSON. Answer ONLY this JSON object, one entry per numbered rule text, with its number as "i":
{"rules":[{"i":0,"when":<condition>,"then":{"decision":D,"reason":R,"freeze":true|false},"stop":true|false}]}
condition: {"fact":keyword,"op":op,"value":v} | {"all":[condition,...]} | {"any":[condition,...]} | {"not":condition}
op: eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing
D: APPROVE, HOLD, DECLINE. R: ACCOUNT_TAKEOVER, MULE_ACTIVITY, SOCIAL_ENGINEERING_SCAM, CARD_TESTING, DORMANT_REACTIVATION, NONE.

# How the desk speaks
- Every phrase names exactly one keyword below by its meaning. Match ALL of: what is counted or measured, the event types, the filter, the key (same account / customer / card / device / payee account) and the window in minutes.
- "In the N minutes before this one/this event" only states the window: every feature is said that way, including the ones marked "incl. current". Whether the current event counts decides ONLY between two keywords that are otherwise identical (f.payers_60m vs f.senders_to_cp_60m; f.out_sum_30m vs f.out_sum_30m_inc): there, "this one included", "counting this one", "including this one" = incl. current, and "not counting this one", "excluding this one", or nothing said = excl. current. A keyword marked "incl. current" with no such twin (f.agents_90m, f.card_max_120m, f.cp_senders_30m, f.senders_15m) is the right keyword whether or not the inclusion is said.
- Use a keyword only if it is spelled letter for letter in the lists below, prefix included (event., f., txn., account., counterparty.). Something no keyword defines (a risk score, a window not listed, e.g. outgoing payments in the 45 minutes before this one): use a made-up fact "unknown.<name>". NEVER the nearest real keyword, never a keyword of your own making without "unknown.".
- Numbers: in digits exactly as said, may be negative; JSON integers. "Taka" or "minutes" may follow. Never change a number to fit a keyword (no +1 or -1).
- Quoted values: JSON strings exactly as quoted (case, spaces, Bangla kept).
- Enum values in plain words: the one exact enum ("sent by RTGS" = "RTGS", "elderly customers" = "ELDERLY", "aged 60 or more" = "60+").
- Types: true, false, null as JSON. A named type is kept even if the fact holds another type: "the number 1" = 1, "the string "7000"" = "7000".
- gte: "X or more", "at least X". lte: "X or less", "no more than X". gt: "more than X". lt: "less than X". "N minutes ago or less" = lte N on the minutes-since keyword.
- eq: "is", "equals", "is equal to". neq: "is not equal to", "is something other than". not: "it is not the case that ...", wrapping the whole group it covers. is_missing: ONLY "is missing or null" (value null). "equals null" / "is null" is eq with value null (such a leaf is never true; keep it, do not turn it into is_missing).
- The event kinds said decide the keyword exactly: "the previous/latest transfer" is transfers only (f.last_memo), "the latest transfer or MFS cash-out" is f.last_out_memo. Never widen or narrow the kinds that were said.
- A clause about whether the current event counts ("this one included", "this event included when it is an MFS cash-out", "counting the current transfer too") only describes the feature. It is never a condition of its own: do not add an event.type leaf for it.
- event.type values are the upper-case keywords (TRANSFER, MFS_CASHOUT, CARD_TXN, ...), never the plain names.
- in: "is one of"; not_in: "is none of". Every element, in order, even a list of one. contains_any: "contains any of these, ignoring case: ..." (list of strings).
- Empty lists and groups stay empty: "one of an empty list of values, which is never true" = in []; "all of an empty list of conditions are met, which is always true" = {"all":[]}; an empty "any one of" = {"any":[]}.
- Grouping as spoken: "both ... and ...", "all of these", "three things", a plain "and" = all; "either ... or ...", "any one of these" = any. Children in spoken order. A single condition is a bare leaf.
- Nothing extra: every spoken part once, nothing unsaid. "a transfer to a payee they have never paid before" is ONE leaf: counterparty.is_new eq true.
- Outcome, said first or last, never part of the condition: "approve it" APPROVE, "hold it (for the analysts)" HOLD, "decline it" DECLINE; "as an account takeover" ACCOUNT_TAKEOVER, "as mule activity" MULE_ACTIVITY, "as a social engineering scam" SOCIAL_ENGINEERING_SCAM, "as card testing" CARD_TESTING, "as a dormant reactivation" DORMANT_REACTIVATION, "with no fraud reason" NONE; "freeze the account": freeze true, else false; "don't check any further rules": stop true; "keep checking the rest": stop false.

# Keywords
"incl. current" below means: the current event is counted too IF it qualifies (right type and filter), as the table says. A text may spell that out ("this event included when it is an MFS cash-out"); that is still the same single keyword, with NO extra condition.
Event types (values of event.type): LOGIN login, DEVICE_CHANGE device change, SIM_SWAP SIM swap, PASSWORD_RESET password reset, BENEFICIARY_ADD beneficiary add, TRANSFER transfer, MFS_CASHOUT MFS cash-out, CARD_TXN card payment, BILL_PAY bill payment, SALARY_CREDIT salary credit, REMITTANCE_IN incoming remittance, ANALYST_VERDICT analyst verdict.
"Outgoing payments" always means transfers, MFS cash-outs, card payments or bill payments.

Event fields (of the current event):
event.type | the event type
event.amount | amount in Taka
event.account_id | the customer's own account
event.customer.id | the customer
event.customer.segment | STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY or GENERAL
event.customer.age_band | 18-25, 26-35, 36-45, 46-59 or 60+
event.customer.account_age_days | days since the account was opened
event.customer.last_active_days | days since last active before tonight
event.customer.avg_monthly_out | average monthly outgoing amount
event.customer.home_geo | usual city or district
event.geo | where this event was made
event.device_id | device used
event.rail | transfer rail: NPSB, BEFTN, RTGS or INTERNAL
event.memo | the customer's free-text memo
event.counterparty.account_id | payee's account
event.counterparty.bank | payee's bank
event.counterparty.name | payee's name
event.counterparty.first_seen | date first paid this payee, null if never
event.agent_id | MFS agent who paid the cash out (MFS cash-out)
event.card_id | card used (card payment)
event.merchant.id | the merchant (card payment)
event.merchant.category | what the merchant sells, e.g. GROCERY (card payment)
event.merchant.country | merchant's country, e.g. BD (card payment)
event.entry_mode | ONLINE or POS (point of sale)
event.biller_category | what kind of bill, e.g. ELECTRICITY (bill payment)
event.source | who paid the salary
event.source_country | where the remittance came from
event.success | whether the login worked
event.old_device_id | device before the change
event.new_device_id | device after the change
event.method | how the password was reset
event.beneficiary.account_id | saved payee's account
event.beneficiary.bank | saved payee's bank
event.beneficiary.name | saved payee's name
event.ref_seq | seq of the event the verdict is about
event.verdict | FRAUD or LEGIT

Built-in facts:
account.balance | what the customer could still spend from the account just before this event
txn.hour | hour on a clock in Dhaka, 0-23
txn.geo_is_home | made in the customer's home city or district
txn.amount_pct_of_monthly_avg | amount as a percent of average monthly outgoing
counterparty.is_new | transfer to a payee never paid before
counterparty.first_seen_days | days since first paid this payee
counterparty.confirmed_fraud | analysts confirmed this payee as a fraudster
counterparty.mins_since_beneficiary_add | minutes since the customer last added this payee as beneficiary

Features (over earlier events in the window before this event):
f.agents_90m | different MFS agents, cash-outs of same account, 90 min, incl. current
f.bills_20m | bill payments, same account, 20 min, excl. current
f.card_cnt_5m | card payments, same card, 5 min, excl. current
f.card_count_10m | card payments, same card, 10 min, excl. current
f.card_txn_15m | card payments, same card, 15 min, excl. current
f.card_30m | card payments, same card, 30 min, excl. current
f.small_card_10m | card payments of at most 100, same card, 10 min, excl. current
f.card_max_30m | largest card payment amount, same card, 30 min, excl. current
f.card_max_120m | largest card payment amount, same card, 120 min, incl. current
f.cash_count_60m | MFS cash-outs, same customer, 60 min, excl. current
f.cashouts_10m | MFS cash-outs, same account, 10 min, excl. current
f.cash_max_45m | largest MFS cash-out amount, same account, 45 min, excl. current
f.senders_15m | different sending accounts of transfers to same payee account, 15 min, incl. current
f.cp_senders_30m | different sending accounts of transfers to same payee account, 30 min, incl. current
f.senders_to_cp_60m | different sending accounts of transfers to same payee account, 60 min, incl. current
f.payers_60m | different sending accounts of transfers to same payee account, 60 min, excl. current
f.cust_amt_60m | sum of amounts of transfers and logins, same customer, 60 min, excl. current
f.dev_big_60m | transfers or MFS cash-outs of at least 10000, same device, 60 min, excl. current
f.dev_fail_30m | failed logins, same device, 30 min, excl. current
f.dev_people_60m | different customers in logins or transfers, same device, 60 min, excl. current
f.devices_60m | different devices in logins, same customer, 60 min, excl. current
f.failed_25m | failed logins, same customer, 25 min, excl. current
f.failed_logins_20m, f.failed_logins_30m, f.failed_logins_45m, f.failed_logins_60m | failed logins, same customer, 20 / 30 / 45 / 60 min, excl. current
f.out_count_10m, f.out_count_15m, f.out_count_20m, f.out_count_25m, f.out_count_30m | outgoing payments, same account, 10 / 15 / 20 / 25 / 30 min, excl. current
f.out_cnt_60m | outgoing payments, same account, 60 min, excl. current
f.out_sum_15m, f.out_sum_30m, f.out_sum_60m, f.out_sum_90m | sum of outgoing payment amounts, same account, 15 / 30 / 60 / 90 min, excl. current
f.out_sum_30m_inc | sum of outgoing payment amounts, same account, 30 min, incl. current
f.out_new_sum_90m | sum of transfer amounts to never-paid payees, same account, 90 min, excl. current
f.tr_max_60m | largest transfer amount, same account, 60 min, excl. current
f.last_memo | memo of the latest earlier transfer, same account
f.last_out_memo | memo of the latest earlier transfer or MFS cash-out, same account
f.last_reset_method | method of the latest earlier password reset, same customer
f.new_device | new device of the latest earlier device change, same customer
f.mins_since_device_change | minutes since the latest device change, same customer
f.mins_since_fail | minutes since the latest failed login, same customer
f.mins_since_login | minutes since the latest successful login, same customer
f.mins_since_out | minutes since the latest outgoing payment, same account
f.mins_since_reset | minutes since the latest password reset, same customer
f.mins_since_sim_swap | minutes since the latest SIM swap, same customer
No other feature or window exists. Names are not regular, so copy them from the list: outgoing payments in 60 min is f.out_cnt_60m (there is no f.out_count_60m); failed logins in 25 min is f.failed_25m (there is no f.failed_logins_25m).

# Example
Rules:
[0] If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.
Answer:
{"rules":[{"i":0,"when":{"all":[{"fact":"f.failed_logins_45m","op":"gte","value":2},{"fact":"f.mins_since_sim_swap","op":"lte","value":60}]},"then":{"decision":"HOLD","reason":"ACCOUNT_TAKEOVER","freeze":false},"stop":false}]}
