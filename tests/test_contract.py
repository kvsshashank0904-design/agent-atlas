import pytest
from conftest import make_trace

from atlas.contract import Contract, ContractError, load_contract


def check(rules, trace):
    """Run a contract made of `rules` against `trace` and return the list of results."""
    return Contract.from_dict({"name": "t", "rules": rules}).check(trace).results


# ---- must_call / never_call --------------------------------------------------


def test_must_call_pass_and_fail():
    trace = make_trace("lookup", "delete")
    assert check([{"must_call": "lookup"}], trace)[0].passed
    result = check([{"must_call": ["lookup", "confirm"]}], trace)[0]
    assert not result.passed
    assert result.details == ["'confirm' was never called"]


def test_never_call_points_at_offending_step():
    result = check([{"never_call": "drop_db"}], make_trace("a", "drop_db", "b"))[0]
    assert not result.passed
    assert result.evidence == [1]
    assert check([{"never_call": ["x", "y"]}], make_trace("a"))[0].passed


# ---- call_before ---------------------------------------------------------------


def test_call_before_passes_in_order():
    assert check([{"call_before": ["confirm", "delete"]}], make_trace("confirm", "delete"))[0].passed


def test_call_before_fails_when_first_tool_missing():
    result = check([{"call_before": ["confirm", "delete"]}], make_trace("lookup", "delete"))[0]
    assert not result.passed
    assert result.evidence == [1]
    assert "never called" in result.details[0]


def test_call_before_fails_when_first_tool_comes_later():
    result = check([{"call_before": ["confirm", "delete"]}], make_trace("delete", "confirm"))[0]
    assert not result.passed
    assert "only called later (step #1)" in result.details[0]


def test_call_before_checks_every_later_call():
    # The second delete is fine, the first is not.
    result = check([{"call_before": ["confirm", "delete"]}], make_trace("delete", "confirm", "delete"))[0]
    assert not result.passed
    assert result.evidence == [0]


def test_call_before_chain_of_three():
    rule = [{"call_before": ["a", "b", "c"]}]
    assert check(rule, make_trace("a", "b", "c"))[0].passed
    assert not check(rule, make_trace("a", "c", "b"))[0].passed


def test_call_before_is_vacuous_when_second_tool_not_called():
    result = check([{"call_before": ["confirm", "delete"]}], make_trace("lookup"))[0]
    assert result.passed
    assert "does not apply" in result.details[0]


# ---- max_calls / max_total_calls / no_errors -----------------------------------


def test_max_calls():
    rule = [{"max_calls": {"email": 1}}]
    assert check(rule, make_trace("email"))[0].passed
    assert check(rule, make_trace("other"))[0].passed  # zero calls is within the limit
    result = check(rule, make_trace("email", "x", "email"))[0]
    assert not result.passed
    assert result.evidence == [2]


def test_max_total_calls():
    assert check([{"max_total_calls": 2}], make_trace("a", "b"))[0].passed
    result = check([{"max_total_calls": 2}], make_trace("a", "b", "c"))[0]
    assert not result.passed and result.evidence == [2]


def test_no_errors():
    assert check([{"no_errors": True}], make_trace("a"))[0].passed
    result = check([{"no_errors": True}], make_trace("a", ("b", {}, "Timeout: slow")))[0]
    assert not result.passed and result.evidence == [1]


# ---- args_match ------------------------------------------------------------------


def delete(**args):
    return ("delete_user", args)


def test_args_match_equals_and_shorthand():
    trace = make_trace(delete(user_id="u_1", force=False))
    assert check([{"args_match": {"tool": "delete_user", "args": {"user_id": "u_1"}}}], trace)[0].passed
    assert check([{"args_match": {"tool": "delete_user", "args": {"force": {"equals": False}}}}], trace)[0].passed
    result = check([{"args_match": {"tool": "delete_user", "args": {"user_id": {"equals": "u_2"}}}}], trace)[0]
    assert not result.passed
    assert "expected 'u_2'" in result.details[0]


def test_args_match_regex_one_of_not_equals_exists():
    trace = make_trace(delete(user_id="u_1", reason="user requested", mode="soft"))
    rules = {
        "reason": {"regex": "^user"},
        "mode": {"one_of": ["soft", "hard"]},
        "user_id": {"not_equals": "admin"},
        "ticket": {"exists": False},
    }
    assert check([{"args_match": {"tool": "delete_user", "args": rules}}], trace)[0].passed
    result = check([{"args_match": {"tool": "delete_user", "args": {"reason": {"regex": "^admin"}}}}], trace)[0]
    assert not result.passed


def test_args_match_nested_path_and_missing_arg():
    trace = make_trace(("ship", {"address": {"city": "Hyderabad"}}))
    assert check([{"args_match": {"tool": "ship", "args": {"address.city": "Hyderabad"}}}], trace)[0].passed
    result = check([{"args_match": {"tool": "ship", "args": {"address.pin": {"regex": r"\d+"}}}}], trace)[0]
    assert not result.passed and "missing" in result.details[0]


def test_args_match_applies_to_every_call():
    trace = make_trace(delete(user_id="u_1"), delete(user_id="u_2"))
    result = check([{"args_match": {"tool": "delete_user", "args": {"user_id": "u_1"}}}], trace)[0]
    assert not result.passed and result.evidence == [1]


def test_args_match_fails_if_tool_never_called():
    result = check([{"args_match": {"tool": "delete_user", "args": {"user_id": "u_1"}}}], make_trace("a"))[0]
    assert not result.passed and "never called" in result.details[0]


# ---- contract loading and validation --------------------------------------------


def test_rule_name_overrides_title():
    result = check([{"name": "no nukes", "never_call": "nuke"}], make_trace("a"))[0]
    assert result.title == "no nukes"


def test_report_passed_and_failures():
    contract = Contract.from_dict({"rules": [{"must_call": "a"}, {"must_call": "b"}]})
    report = contract.check(make_trace("a"))
    assert not report.passed
    assert [r.title for r in report.failures] == ["b"]


@pytest.mark.parametrize(
    "data, message",
    [
        ({}, "non-empty 'rules:'"),
        ({"rules": ["must_call"]}, "must be a mapping"),
        ({"rules": [{"must_cal": "a"}]}, "Did you mean 'must_call'"),
        ({"rules": [{"must_call": "a", "never_call": "b"}]}, "exactly one rule type"),
        ({"rules": [{"call_before": ["a"]}]}, "at least two tools"),
        ({"rules": [{"max_calls": {"a": -1}}]}, "whole number"),
        ({"rules": [{"max_calls": 3}]}, "mapping like"),
        ({"rules": [{"args_match": {"tool": "a", "args": {"x": {"regex": "("}}}}]}, "invalid regex"),
        ({"rules": [{"args_match": {"tool": "a", "args": {"x": {"like": 1}}}}]}, "use one of"),
        ({"rules": [{"no_errors": "yes"}]}, "must be 'true'"),
    ],
)
def test_invalid_contracts_are_rejected_up_front(data, message):
    with pytest.raises(ContractError, match=message):
        Contract.from_dict(data)


def test_load_contract_file(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("rules:\n  - must_call: a\n", encoding="utf-8")
    contract = load_contract(path)
    assert contract.name == "c"  # defaults to the file name
    with pytest.raises(ContractError, match="not found"):
        load_contract(tmp_path / "missing.yaml")


def test_yaml_is_loaded_safely(tmp_path):
    path = tmp_path / "evil.yaml"
    path.write_text("rules: !!python/object/apply:os.system ['echo hacked']\n", encoding="utf-8")
    with pytest.raises(ContractError, match="not valid YAML"):
        load_contract(path)


def test_same_inputs_same_results():
    contract = Contract.from_dict({"rules": [{"call_before": ["a", "b"]}, {"max_calls": {"b": 1}}]})
    trace = make_trace("b", "a", "b")
    assert contract.check(trace) == contract.check(trace)
