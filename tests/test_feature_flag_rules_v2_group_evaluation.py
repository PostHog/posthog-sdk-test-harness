"""Contract meta-tests only: these do not execute an SDK or an evaluator."""

from collections import Counter
from typing import Any, Optional

import pytest

from tests.test_feature_flag_rules_v2_contract import (
    CONTRACT_ROOT,
    NON_PERSON_OPERATORS,
    _config_predicates,
    _load_json,
)
from tests.test_feature_flag_rules_v2_corpus import SAFE_INTEGER, _binary64_hex, _hash01
from tests.test_feature_flag_rules_v2_experiment_evaluation import (
    CONFIG,
    _evaluate,
    _json,
    _real_hashes,
    _semantic_errors,
    _v4_response,
)
from tests.test_feature_flag_rules_v2_wire import response_errors

CORPUS = _load_json(CONTRACT_ROOT / "corpus/v2_group_evaluation.json")
DEFAULTS = CORPUS["defaults"]
# Each case with the flag and context it takes from the defaults.
CASES = [
    {**case, "flag": DEFAULTS["flag"], "context": DEFAULTS["context"] | case.get("context", {})}
    for case in CORPUS["cases"]
]
BY_ID = {case["id"]: case for case in CASES}
MISSING_KEY = {"status": "success", "value": None, "reason": "missing_group_key"}
MISSING_CONTEXT = {"status": "error", "error": "missing_context"}
# Stand-ins for targeting that is already decided, and the value of a rule whose targeting cannot be decided.
EVERYONE: dict[str, Any] = {"properties": []}
NOBODY = {"properties": [{"key": "plan", "type": "person", "operator": "exact", "value": []}]}
UNDECIDED = "undecided"


def _group_type(case: dict[str, Any]) -> Optional[str]:
    return case["context"]["group_type_mapping"].get(str(case["config"]["aggregation_group_type_index"]))


def _group_key(case: dict[str, Any]) -> Optional[str]:
    """The targeting key: a non-empty string, or a safe integer as decimal text. None when there is no usable key."""
    key = case["context"]["groups"].get(_group_type(case))
    if isinstance(key, str):
        return key or None
    if isinstance(key, bool) or not isinstance(key, int | float):
        return None
    return str(int(key)) if float(key).is_integer() and abs(key) <= SAFE_INTEGER else None


def _unsupported_targeting(config: dict[str, Any]) -> bool:
    """Whether a predicate reads anything but the subject that the flag is assigned by."""
    index = config.get("aggregation_group_type_index")
    if index is None:
        return any(p["type"] != "person" for p in _config_predicates(config))
    return any(
        p["type"] != "group" or p.get("group_type_index") != index or p.get("operator") in NON_PERSON_OPERATORS
        for p in _config_predicates(config)
    )


def _targets(rule: dict[str, Any], key: str, properties: Optional[dict[str, Any]], complete: bool) -> Optional[bool]:
    """Whether a rule targets the group, or None when a predicate reads a property that is not known."""
    known = {**(properties or {}), "$group_key": key}
    for predicate in rule["targeting"]["properties"]:
        name = predicate["key"]
        if name not in known and (properties is None or not complete):
            return None
        if predicate["operator"] == "exact":
            matched = known.get(name) in predicate["value"]
        else:
            assert predicate["operator"] == "is_not_set"
            matched = known.get(name) is None
        if matched == bool(predicate.get("negation")):
            return False
    return True


def _as_person_case(case: dict[str, Any], key: str) -> dict[str, Any]:
    """The same flag for a person whose distinct ID is the group key, with each rule's targeting already decided."""
    context, rules = case["context"], []
    properties = (context["group_properties"] or {}).get(_group_type(case))
    for rule in case["config"]["rules"]:
        targets = _targets(rule, key, properties, context["group_properties_complete"])
        if targets is None:
            rules.append({**rule, "rule_type": "targeted_release", "targeting": EVERYONE, "value": UNDECIDED})
        else:
            rules.append({**rule, "targeting": EVERYONE if targets else NOBODY})
    return {"config": {**case["config"], "rules": rules}, "context": {"identifier": key, "properties": {}}}


def _group_result(case: dict[str, Any]) -> tuple[dict[str, Any], list[tuple[str, str, str, str]]]:
    """An independent walk of a group flag: its result, and the hashes that it draws."""
    config = case["config"]
    if list(CONFIG.iter_errors(config)) or _semantic_errors(config):
        return {"status": "parse_error", "kind": "malformed"}, []
    if _unsupported_targeting(config):
        return {"status": "parse_error", "kind": "unsupported"}, []
    if "aggregation_group_type_index" not in config:
        return _real_hashes(case)  # A person flag, whatever groups the request has.
    key = _group_key(case)
    if key is None:
        return MISSING_KEY, []
    result, drawn = _real_hashes(_as_person_case(case, key))
    return (MISSING_CONTEXT if result["value"] == UNDECIDED else result), drawn


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_group_case_matches_an_independent_walk(case: dict[str, Any]) -> None:
    assert case["id"].split(".")[1] == case["family"]
    result, drawn = _group_result(case)
    assert (case["family"] == "parser") == (result["status"] == "parse_error")
    assert _json(case["expected"]) == _json(result)
    assert case.get("hash_evidence", []) == [
        {
            "use": use,
            "prefix": prefix,
            "identifier": subject,
            "salt": salt,
            "hash01_binary64_hex": _binary64_hex(_hash01(prefix + subject + salt)),
        }
        for use, prefix, subject, salt in drawn
    ]


@pytest.mark.parametrize(
    ("case", "other_use"),
    [(case, drawn["use"]) for case in CASES for drawn in case.get("hash_evidence", [])],
    ids=lambda value: value if isinstance(value, str) else value["id"],
)
def test_one_hash_of_the_other_subject_would_give_another_result(case: dict[str, Any], other_use: str) -> None:
    """The other subject is the person of a group flag, and the group of a person flag."""
    if "aggregation_group_type_index" in case["config"]:
        key, other = _group_key(case), case["context"]["identifier"]
        assert key is not None
        as_person = _as_person_case(case, key)
    else:
        [other], as_person = case["context"]["groups"].values(), case

    def hash_at(use: str, prefix: str, subject: str, salt: str) -> float:
        return _hash01(prefix + (other if use == other_use else subject) + salt)

    assert _evaluate(as_person, hash_at) != case["expected"]


def test_a_missing_key_is_found_before_the_holdout_and_the_rules() -> None:
    missing = [case for case in CASES if case["expected"] == MISSING_KEY]
    assert all(case["config"]["default_value"] is not None for case in missing)
    # Any key would be held out. A reader that went on without one would pass the holdout, and then a rule would match
    # or need a property that is not known.
    assert {_real_hashes(_as_person_case(case, "org-example"))[0]["reason"] for case in missing} == {"holdout"}
    assert {_real_hashes(_as_person_case(case, ""))[0]["value"] for case in missing} == {"compact", UNDECIDED}


def test_named_edges_hold() -> None:
    integral = BY_ID["v2_group.key.integral_number"]
    [rule] = integral["config"]["rules"]
    # The key is the integer's decimal text, not the text that some languages print for a float.
    assert isinstance(integral["context"]["groups"]["organization"], float)
    assert _hash01(rule["seed"] + ".42.0") > rule["rollout_percentage"] / 100
    assert BY_ID["v2_group.key.max_safe_integer"]["context"]["groups"] == {"organization": SAFE_INTEGER}
    # Written as an integer: a reader that takes any integer's text, as version 1 does, would find a key.
    assert _json(BY_ID["v2_group.key.unsafe_integer"]["context"]["groups"]) == _json({"organization": SAFE_INTEGER + 1})
    long_key = BY_ID["v2_group.assignment.key_201_characters"]
    key = long_key["context"]["groups"]["organization"]
    [rule] = long_key["config"]["rules"]
    # The hash takes the first 200 characters, and the predicate compares all 201.
    assert len(key) == 201 and rule["targeting"]["properties"][0]["value"] == [key]
    assert long_key["hash_evidence"][0]["identifier"] == key[:200]
    assert _hash01(rule["seed"] + "." + key) > rule["rollout_percentage"] / 100
    # Only the index makes a flag a group flag: the same flag without it is assigned by the person.
    of_group, of_person = BY_ID["v2_group.assignment.rollout_out"], BY_ID["v2_group.assignment.person_flag"]
    assert of_group["config"] == {**of_person["config"], "aggregation_group_type_index": 0}
    assert of_group["context"] == of_person["context"] and of_group["expected"] != of_person["expected"]
    # The first rule targets everyone, so a reader that checks a rule only when it gets there misses the second.
    first, _ = BY_ID["v2_group.parser.other_group_type"]["config"]["rules"]
    assert first["rule_type"] == "targeted_release" and first["targeting"] == EVERYONE


def _lenient_match(predicate: dict[str, Any], context: dict[str, Any]) -> bool:
    """A reader that takes each predicate as it stands, infers a missing group type and skips a cohort."""
    if predicate["type"] == "cohort":
        return True
    properties = context["properties"]
    if predicate["type"] == "group":
        group_type = context["group_type_mapping"][str(predicate.get("group_type_index", 0))]
        properties = context["group_properties"][group_type]
    value = predicate["value"]
    return str(properties[predicate["key"]]) in map(str, value if isinstance(value, list) else [value])


@pytest.mark.parametrize("case", [case for case in CASES if case["family"] == "parser"], ids=lambda case: case["id"])
def test_group_parser_cases_would_match_a_lenient_reader(case: dict[str, Any]) -> None:
    [predicate] = _config_predicates(case["config"])
    assert _lenient_match(predicate, case["context"])


@pytest.mark.parametrize(
    "case", [case for case in CASES if case["expected"]["status"] == "success"], ids=lambda case: case["id"]
)
def test_every_group_result_projects_to_a_valid_v4_record(case: dict[str, Any]) -> None:
    assert response_errors(_v4_response(case)) == []


def test_group_family_counts_make_consumer_scope_explicit() -> None:
    assert Counter(case["family"] for case in CASES) == {
        "key": 8,
        "holdout": 2,
        "properties": 6,
        "assignment": 4,
        "parser": 7,
    }
