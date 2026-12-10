"""G2 engine unit tests (RL §1.2–§1.4; D1): operator traps, conditions, order, stop, combine."""

import unicodedata

import pytest

from app.engine import combine, evaluate, fact_names, holds, leaf

DEFAULT = {"decision": "APPROVE", "reason": "NONE"}


# ---- leaf: types are strict --------------------------------------------------


@pytest.mark.parametrize("fact,op,value,expected", [
    (True, "eq", 1, False), (1, "eq", True, False), (True, "eq", True, True),
    (1, "eq", 1, True), (1, "eq", "1", False), ("7000", "eq", 7000, False),
    ("Cash", "eq", "cash", False), ("Cash ", "eq", "Cash", False), ("Cash", "eq", "Cash", True),
    (1, "neq", True, False), (1, "neq", 2, True), ("a", "neq", "a", False), (False, "neq", True, True),
])
def test_eq_neq_need_the_same_json_type(fact, op, value, expected):
    assert leaf(fact, op, value) is expected


@pytest.mark.parametrize("fact,op,value,expected", [
    (5, "gt", 4, True), (5, "gt", 5, False), (5, "gte", 5, True), (5, "lt", 6, True),
    (5, "lte", 5, True), (5, "lte", 4, False), (-5, "lt", 0, True), (2**40, "gt", 2**33, True),
    (True, "gte", 1, False), (1, "gte", True, False), ("5", "gt", 4, False), (5, "gt", "4", False),
    (5.0, "gte", 5, False),
])
def test_order_ops_need_int_fact_and_int_value(fact, op, value, expected):
    assert leaf(fact, op, value) is expected


@pytest.mark.parametrize("fact,op,value,expected", [
    ("BD", "in", ["BD", "IN"], True), ("BD", "in", [], False), ("BD", "not_in", [], True),
    ("BD", "not_in", ["IN"], True), ("BD", "not_in", ["BD"], False),
    (1, "in", [True], False), (True, "in", [1], False), (1, "in", ["1"], False),
    (1, "not_in", [True, "1"], True), ("BD", "in", "BD", False),
])
def test_in_not_in_elements_of_other_types_never_equal(fact, op, value, expected):
    assert leaf(fact, op, value) is expected


@pytest.mark.parametrize("op,value", [
    ("eq", 1), ("neq", 1), ("gt", 1), ("gte", 1), ("lt", 1), ("lte", 1),
    ("in", [1]), ("not_in", [1]), ("not_in", []), ("contains_any", [""]),
])
def test_missing_fact_is_false_for_every_op_but_is_missing(op, value):
    assert leaf(None, op, value) is False


def test_is_missing():
    assert leaf(None, "is_missing", None) is True
    assert leaf("", "is_missing", None) is False  # "" is present
    assert leaf(0, "is_missing", "anything") is False


def test_contains_any_folds_case_and_nfc():
    decomposed = unicodedata.normalize("NFD", "টাকা পাঠান")  # Bangla, decomposed form
    assert leaf(decomposed, "contains_any", ["টাকা"]) is True
    assert leaf("Win the LOTTERY now", "contains_any", ["lottery"]) is True
    assert leaf("CAFÉ", "contains_any", [unicodedata.normalize("NFD", "café")]) is True
    assert leaf("rent", "contains_any", ["lottery", "prize"]) is False


def test_contains_any_edges():
    assert leaf("rent", "contains_any", []) is False
    assert leaf("rent", "contains_any", [""]) is True  # "" matches any present string
    assert leaf("", "contains_any", [""]) is True
    assert leaf(123, "contains_any", ["1"]) is False  # fact must be a string
    assert leaf(True, "contains_any", ["true"]) is False


def test_unknown_operator_is_false():
    assert leaf(1, "between", [0, 2]) is False


# ---- conditions ----------------------------------------------------------------


def test_empty_all_true_empty_any_false():
    assert holds({"all": []}, {}) is True
    assert holds({"any": []}, {}) is False
    assert holds({"not": {"any": []}}, {}) is True


def test_not_turns_a_missing_fact_false_into_true():
    assert holds({"not": {"fact": "f.x", "op": "neq", "value": 1}}, {}) is True


def test_nested_condition_and_fact_names():
    cond = {"all": [{"fact": "a", "op": "eq", "value": 1},
                    {"any": [{"fact": "b", "op": "gte", "value": 2}, {"not": {"fact": "a", "op": "eq", "value": 3}}]}]}
    assert holds(cond, {"a": 1, "b": 0}) is True
    assert holds(cond, {"a": 3, "b": 0}) is False
    assert fact_names(cond) == ["a", "b"]


def test_malformed_condition_is_false():
    assert holds({"weird": 1}, {}) is False
    assert holds(None, {}) is False


# ---- evaluate: order, ties, stop, default, combine (D1) -----------------------


def rule(id_, priority, decision="HOLD", reason="ACCOUNT_TAKEOVER", stop=False, freeze=False, match=True):
    when = {"all": []} if match else {"any": []}
    return {"id": id_, "priority": priority, "when": when, "stop": stop,
            "then": {"decision": decision, "reason": reason, "freeze": freeze}}


def test_no_match_gives_the_default():
    outcome = evaluate([rule("R-1", 1, match=False)], {"decision": "HOLD", "reason": "MULE_ACTIVITY"}, {})
    assert (outcome.decision, outcome.reason_codes, outcome.matched_rules) == ("HOLD", ["MULE_ACTIVITY"], [])


def test_priority_then_id_in_code_point_order():
    rules = [rule("b", 5), rule("B", 5), rule("a", 5), rule("Z", 1)]
    assert evaluate(rules, DEFAULT, {}).matched_rules == ["Z", "B", "a", "b"]


def test_stop_ends_evaluation_and_non_matching_stop_has_no_effect():
    rules = [rule("R-1", 1, stop=True, match=False), rule("R-2", 2, "DECLINE", "MULE_ACTIVITY", stop=True),
             rule("R-3", 3, "HOLD")]
    outcome = evaluate(rules, DEFAULT, {})
    assert outcome.matched_rules == ["R-2"]
    assert (outcome.decision, outcome.reason_codes) == ("DECLINE", ["MULE_ACTIVITY"])


def test_combine_strictest_decision_and_only_its_reasons():
    """D1 (organizers): reasons come only from the matched rules with the winning decision."""
    rules = [rule("R-1", 1, "HOLD", "ACCOUNT_TAKEOVER"), rule("R-2", 2, "APPROVE", "NONE"),
             rule("R-3", 3, "DECLINE", "CARD_TESTING"), rule("R-4", 4, "HOLD", "ACCOUNT_TAKEOVER"),
             rule("R-5", 5, "DECLINE", "MULE_ACTIVITY"), rule("R-6", 6, "DECLINE", "CARD_TESTING")]
    outcome = evaluate(rules, DEFAULT, {})
    assert outcome.decision == "DECLINE"
    assert outcome.reason_codes == ["CARD_TESTING", "MULE_ACTIVITY"]  # DECLINE rules only, in order, deduped
    assert outcome.matched_rules == ["R-1", "R-2", "R-3", "R-4", "R-5", "R-6"]  # every matched rule


def test_hold_and_decline_both_match_gives_decline_with_the_decline_reason_only():
    rules = [rule("R-1", 1, "HOLD", "ACCOUNT_TAKEOVER"), rule("R-2", 2, "DECLINE", "MULE_ACTIVITY")]
    outcome = evaluate(rules, DEFAULT, {})
    assert (outcome.decision, outcome.reason_codes, outcome.matched_rules) == (
        "DECLINE", ["MULE_ACTIVITY"], ["R-1", "R-2"])


def test_none_rule_approve_with_a_real_reason_keeps_only_the_real_reason():
    """D1 NONE rule: two matched APPROVE rules, NONE + ACCOUNT_TAKEOVER → ["ACCOUNT_TAKEOVER"]."""
    rules = [rule("R-1", 1, "APPROVE", "NONE"), rule("R-2", 2, "APPROVE", "ACCOUNT_TAKEOVER")]
    outcome = evaluate(rules, DEFAULT, {})
    assert (outcome.decision, outcome.reason_codes, outcome.matched_rules) == (
        "APPROVE", ["ACCOUNT_TAKEOVER"], ["R-1", "R-2"])


def test_none_rule_single_approve_with_none_gives_none():
    """D1 NONE rule: one matched APPROVE rule with NONE → ["NONE"]."""
    outcome = evaluate([rule("R-1", 1, "APPROVE", "NONE")], DEFAULT, {})
    assert (outcome.decision, outcome.reason_codes, outcome.matched_rules) == ("APPROVE", ["NONE"], ["R-1"])


def test_winning_reasons_drop_none_only_when_another_is_present():
    both = combine([rule("R-1", 1, "HOLD", "NONE"), rule("R-2", 2, "HOLD", "CARD_TESTING")], DEFAULT)
    assert both.reason_codes == ["CARD_TESTING"]
    only_none = combine([rule("R-1", 1, "HOLD", "NONE"), rule("R-2", 2, "APPROVE", "MULE_ACTIVITY")], DEFAULT)
    assert (only_none.decision, only_none.reason_codes) == ("HOLD", ["NONE"])  # APPROVE's reason not used


def test_combine_only_none_reasons_gives_none():
    outcome = combine([rule("R-1", 1, "APPROVE", "NONE"), rule("R-2", 2, "APPROVE", "NONE")], DEFAULT)
    assert (outcome.decision, outcome.reason_codes) == ("APPROVE", ["NONE"])


def test_freeze_only_from_a_matched_decline_rule():
    assert combine([rule("R-1", 1, "DECLINE", "MULE_ACTIVITY", freeze=True)], DEFAULT).freeze is True
    assert combine([rule("R-1", 1, "HOLD", freeze=True)], DEFAULT).freeze is False
    assert combine([rule("R-1", 1, "DECLINE", "MULE_ACTIVITY")], DEFAULT).freeze is False
