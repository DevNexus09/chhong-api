"""Every fact keyword of Rule Language §2 (event fields, built-in facts, features)."""

EVENT_FIELDS = frozenset({
    "event.type", "event.amount", "event.account_id", "event.customer.id",
    "event.customer.segment", "event.customer.age_band", "event.customer.account_age_days",
    "event.customer.last_active_days", "event.customer.avg_monthly_out",
    "event.customer.home_geo", "event.geo", "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen", "event.agent_id", "event.card_id", "event.merchant.id",
    "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method",
    "event.beneficiary.account_id", "event.beneficiary.bank", "event.beneficiary.name",
    "event.ref_seq", "event.verdict",
})

BUILT_INS = frozenset({
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
})

FEATURES = frozenset({
    "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m",
    "f.card_max_120m", "f.card_max_30m", "f.card_txn_15m", "f.cash_count_60m",
    "f.cash_max_45m", "f.cashouts_10m", "f.cp_senders_30m", "f.cust_amt_60m",
    "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m", "f.devices_60m", "f.failed_25m",
    *(f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)),
    "f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.mins_since_device_change",
    "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out", "f.mins_since_reset",
    "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m",
    *(f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)),
    "f.out_new_sum_90m", "f.out_sum_30m_inc",
    *(f"f.out_sum_{n}m" for n in (15, 30, 60, 90)),
    "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m", "f.small_card_10m",
    "f.tr_max_60m",
})

KEYWORDS = EVENT_FIELDS | BUILT_INS | FEATURES


def is_listed(fact: str) -> bool:
    """A keyword of the table, or a made-up "unknown." fact (meant to read missing)."""
    return fact in KEYWORDS or fact.startswith("unknown.")


def _parts(fact: str) -> set[str]:
    return set(fact.replace(".", "_").split("_")) - {"f", "event", ""}


def closest_keywords(fact: str, count: int = 3) -> list[str]:
    """Keywords that share the most name parts (words, window) with an unlisted fact."""
    parts = _parts(fact)
    scored = sorted(KEYWORDS, key=lambda k: (-len(parts & _parts(k)), k))
    return [k for k in scored[:count] if parts & _parts(k)]
