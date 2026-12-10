"""Fact phrase → keyword (RL §1.5, §2). Every function returns a keyword or None.

A fact phrase is the leaf text with its comparison replaced by "#", e.g.
"the amount is # taka" or "this account made # outgoing payments in the 10 minutes
before this one". Three tables are tried, in order:
  NOUNS     "<noun> is #"        event fields and built-in facts by name
  VERBALS   fixed sentences      e.g. "the customer first paid this payee # days ago"
  features  a signature          (measure, event kinds, key, window, current, filter)
            matched against app.features.FEATURES: exactly one must fit.
"""

import re

from app.features import FEATURES, Count, Distinct, Latest, Max, MinsSince, Sum, Where

CUSTOMER = r"(?:the|this) customer's|their"
NOUNS: dict[str, str] = {
    "event.amount": r"(?:the|this) (?:payment |transfer |transaction )?amount|the amount of (?:the|this) (?:payment|transfer|cash-out)",
    "event.account_id": r"the customer's own account|the source account",
    "event.customer.id": r"the customer id|the customer's id",
    "event.customer.segment": rf"(?:{CUSTOMER}) segment|the customer segment",
    "event.customer.age_band": rf"(?:{CUSTOMER}) age band|the customer age band",
    "event.customer.account_age_days": rf"the number of days since (?:{CUSTOMER}) account was opened|(?:{CUSTOMER}) account age in days",
    "event.customer.last_active_days": r"the number of days since the customer was last active(?: before tonight)?",
    "event.customer.avg_monthly_out": rf"(?:{CUSTOMER}) average monthly outgoing amount",
    "event.customer.home_geo": rf"(?:{CUSTOMER}) (?:home|usual) (?:city|district|city or district)",
    "event.geo": r"the place where (?:the|this) (?:payment|event|transfer|cash-out) was made|where (?:the|this) (?:payment|event|transfer|cash-out) was made",
    "event.device_id": r"the device used|the device id",
    "event.rail": r"the (?:transfer )?rail",
    "event.memo": r"the (?:transfer |payment )?memo|the customer's memo",
    "event.counterparty.account_id": r"the payee's account|the payee account",
    "event.counterparty.bank": r"the payee's bank",
    "event.counterparty.name": r"the payee's name",
    "event.counterparty.first_seen": r"the date (?:the|this) customer first paid (?:this|the) payee",
    "event.agent_id": r"the (?:mfs )?agent(?: id)?",
    "event.card_id": r"the card id|the card used",
    "event.merchant.id": r"the merchant(?: id)?",
    "event.merchant.category": r"the merchant's category|the merchant category|what the merchant sells",
    "event.merchant.country": r"the merchant's country|the merchant country",
    "event.entry_mode": r"the (?:card )?entry mode",
    "event.biller_category": r"the bill(?:er)? category|the bill's category",
    "event.source": r"who paid the salary|the salary source",
    "event.source_country": r"where the remittance came from|the remittance's source country",
    "event.success": r"whether the login (?:worked|succeeded)",
    "event.old_device_id": r"the old device",
    "event.new_device_id": r"the new device(?: of this device change)?",
    "event.method": r"how the password was reset|the reset method",
    "event.beneficiary.account_id": r"the beneficiary's account|the account saved as a payee",
    "event.beneficiary.bank": r"the beneficiary's bank",
    "event.beneficiary.name": r"the beneficiary's name",
    "event.ref_seq": r"the referenced seq",
    "event.verdict": r"the (?:analyst )?verdict",
    "event.type": r"the event type",
    "account.balance": r"what the customer could still spend from (?:the|this|their) account just before this (?:event|one|payment)|the available balance just before this (?:event|one|payment)",
    "txn.hour": r"the hour on a (?:dhaka )?clock(?: in dhaka)?|the hour a clock in dhaka showed(?: when it happened)?",
    "txn.geo_is_home": r"whether the (?:payment|transfer|event) was made in the customer's home (?:city|district)",
    "txn.amount_pct_of_monthly_avg": r"the amount as a percentage of the customer's average monthly outgoing amount",
    "counterparty.is_new": r"whether the payee is new|whether this is a transfer to a payee (?:this|the) customer has never paid before",
    "counterparty.first_seen_days": r"the number of days since (?:the|this) customer first paid (?:this|the) payee",
    "counterparty.confirmed_fraud": r"whether the (?:bank's )?analysts have confirmed (?:this|the) payee as a fraudster",
}
UNITS = {"event.amount": "taka", "account.balance": "taka", "event.customer.avg_monthly_out": "taka",
         "event.customer.account_age_days": "days", "event.customer.last_active_days": "days",
         "counterparty.first_seen_days": "days", "txn.amount_pct_of_monthly_avg": "percent"}

VERBALS: list[tuple[str, str]] = [
    (r"the customer was last active # days (?:before tonight|ago)", "event.customer.last_active_days"),
    (rf"(?:{CUSTOMER}) account was opened # days ago", "event.customer.account_age_days"),
    (r"(?:the|this) customer first paid (?:this|the) payee # days ago", "counterparty.first_seen_days"),
    (r"the customer (?:last )?added this payee as a beneficiary # minutes ago", "counterparty.mins_since_beneficiary_add"),
    (r"the amount is # percent of the customer's average monthly outgoing amount", "txn.amount_pct_of_monthly_avg"),
]


def noun_fact(phrase: str) -> str | None:
    found = set()
    for keyword, noun in NOUNS.items():
        unit = UNITS.get(keyword)
        tail = rf" (?:is|equals|was|contains) #(?: {unit})?" if unit else r" (?:is|equals|was|contains) #"
        if re.fullmatch(rf"(?:{noun}){tail}", phrase):
            found.add(keyword)
    for pattern, keyword in VERBALS:
        if re.fullmatch(pattern, phrase):
            found.add(keyword)
    return found.pop() if len(found) == 1 else None


# ---- features: signature matching ---------------------------------------------

OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
KIND_WORDS = [
    (r"\bmfs cash-?outs?\b|\bcash-?outs?\b", "MFS_CASHOUT"),
    (r"\bcard payments?\b", "CARD_TXN"),
    (r"\bbill payments?\b", "BILL_PAY"),
    (r"\btransfers?\b", "TRANSFER"),
    (r"\bfailed logins?\b|\bsuccessful logins?\b|\blog(?:ged)? in\b|\blogins?\b", "LOGIN"),
    (r"\bsim (?:card )?(?:was )?swapped\b|\bsim swaps?\b", "SIM_SWAP"),
    (r"\bdevice changes?\b|\bchanged (?:their |the )?device\b", "DEVICE_CHANGE"),
    (r"\bpassword (?:was )?reset\b|\bpassword resets?\b", "PASSWORD_RESET"),
]
KEYS = [  # order matters: the most specific first, each removed once found
    (r"\b(?:this|the|same|the same) payee(?:'s)?(?: account)?\b", "counterparty.account_id"),
    (r"\b(?:this|the|same|the same) card(?:'s)?\b", "card_id"),
    (r"\b(?:this|the|same|the same) device(?:'s)?\b", "device_id"),
    (r"\b(?:this|the|same|the same|its|their|the customer's|this customer's) account(?:'s)?\b", "account_id"),
    (r"\b(?:this|the|same|the same) customer(?:'s)?\b|\btheir\b|\bthey\b", "customer.id"),
]
DISTINCT_FIELDS = [
    (r"\bdifferent (?:mfs )?agents\b", "agent_id"),
    (r"\bdifferent (?:sending |paying )?accounts\b", "account_id"),
    (r"\bdifferent devices\b", "device_id"),
    (r"\bdifferent (?:customers|people)\b", "customer.id"),
]
LATEST_FIELDS = [(r"\bmemo\b", "memo"), (r"\b(?:reset )?method\b", "method"), (r"\bnew device\b", "new_device_id")]
INCLUDED = (r"(?:including|counting) this (?:one|transfer|payment|cash-out|event)(?: too)?"
            r"|this (?:one|transfer|payment|cash-out|event) (?:included|too|also counts|counts too)")
EXCLUDED = (r"not counting this (?:one|transfer|payment|cash-out|event)|excluding this (?:one|transfer|payment|cash-out|event)"
            r"|this (?:one|transfer|payment|cash-out|event) (?:not included|does not count)")
WINDOW = r"\bin the (\d+) minutes before this (?:one|event|transfer|payment|cash-out)\b"
FILLER = set("""the this that a an of in on from to by at for with and or is was were are has have had made make
makes sent send sends received receive receives already earlier previous before number how many times it its
which who whom paid pay used use latest last most recent ago minutes since total sum add adds up largest biggest
highest maximum amount amounts value one event payment payments did do does were # among over taka""".split())
UNDEFINED_CONCEPTS = r"\b(?:risk score|fraud score|credit score|score)\b"


def strip(pattern: str, text: str) -> tuple[list[re.Match], str]:
    found = list(re.finditer(pattern, text))
    return found, re.sub(pattern, " ", text)


def signature(phrase: str, amount_filter: Where | None) -> dict | None:
    """What a feature phrase says, or None if any part is unclear."""
    s = f" {phrase} "
    sig = {"current": None, "window": None, "field": None, "key": None, "where": amount_filter}
    exc, s = strip(EXCLUDED, s)  # first: "not counting this one" contains "counting this one"
    inc, s = strip(INCLUDED, s)
    if inc and exc:
        return None
    sig["current"] = True if inc else (False if exc else None)
    windows, s = strip(WINDOW, s)
    if len(windows) > 1:
        return None
    sig["window"] = int(windows[0].group(1)) if windows else None
    filters = []
    if re.search(r"\bfailed\b|\bfailed to log in\b|\bunsuccessful\b", s):
        filters.append(Where("success", "eq", False))
    if re.search(r"\bsuccessful(?:ly)?\b", s):
        filters.append(Where("success", "eq", True))
    if re.search(r"\bnever paid before\b|\bnew payees?\b", s):
        filters.append(Where("counterparty.first_seen", "is_missing"))
    filters += [amount_filter] if amount_filter else []
    if len(filters) > 1:
        return None
    sig["where"] = filters[0] if filters else None
    s = re.sub(r"\bfailed to\b|\bfailed\b|\bunsuccessful\b|\bsuccessful(?:ly)?\b|"
               r"\b(?:to )?payees? (?:it|they|this customer|the customer) (?:has|have) never paid before\b|"
               r"\bnever paid before\b|\bnew payees?\b", " ", s)
    sig["measure"] = measure(s)
    if sig["measure"] is None:
        return None
    s = re.sub(r"\badd(?:s)? up to\b|\btotal\b|\bsum\b|\blargest\b|\bbiggest\b|\bhighest\b|\bmaximum\b"
               r"|\bnumber of\b|\bminutes ago\b|\bminutes since\b|\blatest\b|\bmost recent\b|\blast\b", " ", s)
    s = sig_kinds(s, sig)
    if s is None:
        return None
    s = sig_fields(s, sig)
    if s is None:
        return None
    s = sig_key(s, sig)
    if s is None or not set(re.findall(r"[^\s,;:()]+", s)) <= FILLER:
        return None
    return sig


def measure(s: str) -> type | None:
    """Count / Distinct / Sum / Max / Latest / MinsSince; exactly one must be said."""
    found = set()
    if re.search(r"\bminutes ago\b|\bminutes since\b", s):
        found.add(MinsSince)
    if re.search(r"\badds? up to\b|\btotal\b|\bsum\b", s):
        found.add(Sum)
    if re.search(r"\blargest\b|\bbiggest\b|\bhighest\b|\bmaximum\b", s):
        found.add(Max)
    if re.search(r"\bdifferent\b", s):
        found.add(Distinct)
    if not found and re.search(r"\b(?:memo|method|new device)\b", s) and re.search(r"\blatest\b|\bmost recent\b|\blast\b", s):
        found.add(Latest)
    if not found and (re.search(r"\bnumber of\b", s) or re.search(r"# (?:earlier )?(?:times|outgoing|transfers?|mfs|cash|card|bill|failed|logins?)", s)):
        found.add(Count)
    return found.pop() if len(found) == 1 else None


def sig_kinds(s: str, sig: dict) -> str | None:
    kinds: set[str] = set()
    out = re.search(r"\boutgoing payments?\s*\(([^)]*)\)", s)
    if out:
        listed = out.group(1)
        if not all(re.search(w, listed) for w in (r"transfer", r"cash-?out", r"card payment", r"bill payment")):
            return None
        kinds |= OUT
        s = s[:out.start()] + " " + s[out.end():]
    if re.search(r"\boutgoing payments?\b", s):
        return None  # outgoing payments are always said with their four kinds
    for pattern, kind in KIND_WORDS:
        if re.search(pattern, s):
            kinds.add(kind)
            s = re.sub(pattern, " ", s)
    if not kinds:
        return None
    sig["kinds"] = frozenset(kinds)
    return s


def sig_fields(s: str, sig: dict) -> str | None:
    table = DISTINCT_FIELDS if sig["measure"] is Distinct else LATEST_FIELDS if sig["measure"] is Latest else []
    hits = [(p, f) for p, f in table if re.search(p, s)]
    if table and len(hits) != 1:
        return None
    if hits:
        sig["field"] = hits[0][1]
        s = re.sub(hits[0][0], " ", s)
    return s.replace(" different ", " ")


def sig_key(s: str, sig: dict) -> str | None:
    keys = set()
    for pattern, key in KEYS:
        if re.search(pattern, s):
            keys.add(key)
            s = re.sub(pattern, " ", s)
    if len(keys) > 1:
        return None
    sig["key"] = keys.pop() if keys else None
    return s


def fits(feature, sig: dict, ignore_window: bool = False) -> bool:
    return (type(feature) is sig["measure"] and frozenset(feature.types) == sig["kinds"]
            and (sig["key"] is None or feature.key == sig["key"])
            and (ignore_window or feature.window == sig["window"])
            and (sig["current"] is None or feature.current == sig["current"])
            and feature.where == sig["where"]
            and (feature.field == sig["field"] if sig["measure"] in (Distinct, Latest) else True))


def feature_fact(phrase: str, amount_filter: Where | None = None) -> str | None:
    """f.<name> if exactly one feature fits; unknown.<slug> if the phrase is clearly a
    feature of the table but over a window the table doesn't define; else None."""
    sig = signature(phrase, amount_filter)
    if sig is None:
        return None
    fitting = [name for name, f in FEATURES.items() if fits(f, sig)]
    if len(fitting) == 1:
        return fitting[0]
    if not fitting and sig["window"] is not None and any(fits(f, sig, ignore_window=True) for f in FEATURES.values()):
        return "unknown." + re.sub(r"[^a-z0-9]+", "_", phrase.replace("#", "")).strip("_")
    return None


def resolve(phrase: str, amount_filter: Where | None = None) -> str | None:
    """The one keyword a fact phrase names, or None."""
    if re.search(UNDEFINED_CONCEPTS, phrase) and amount_filter is None:
        return "unknown." + re.sub(r"[^a-z0-9]+", "_", phrase.replace("#", "")).strip("_")
    noun = noun_fact(phrase)
    if noun:
        return None if amount_filter else noun
    return feature_fact(phrase, amount_filter)
