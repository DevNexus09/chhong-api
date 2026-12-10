"""Facts a rule can read (SPEC Rule Language §1.5, §1.6, §2).

G2 stub: event.* fields and counterparty.confirmed_fraud. G3 adds every other built-in
and every f.* feature. A value of None means missing.
"""

from app.night import Night


def event_field(event: dict, path: str) -> object:
    """event.<dotted path> of the current event; absent or null → None (RL §1.5)."""
    value: object = event
    for key in path.split("."):
        if type(value) is not dict:
            return None
        value = value.get(key)
    return value


def confirmed_fraud(night: Night, event: dict) -> bool | None:
    if event["type"] != "TRANSFER":
        return None
    return event["counterparty"]["account_id"] in night.confirmed_fraud


BUILT_INS = {
    "counterparty.confirmed_fraud": confirmed_fraud,
}


def fact_value(night: Night, event: dict, name: str) -> object:
    if name.startswith("event."):
        return event_field(event, name[len("event."):])
    compute = BUILT_INS.get(name)
    return compute(night, event) if compute else None  # not in the table → missing


def fact_values(night: Night, event: dict, names: list[str]) -> dict:
    """Every named fact for the current event, computed before its money effect."""
    return {name: fact_value(night, event, name) for name in names}
