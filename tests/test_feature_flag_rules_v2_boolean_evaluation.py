import calendar
import copy
import hashlib
import math
import operator
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from tests.test_feature_flag_rules_v2_contract import (
    CONTRACT_ROOT,
    NON_PERSON_OPERATORS,
    _load_json,
    _numeric_string_errors,
)
from tests.test_feature_flag_rules_v2_corpus import MAX_IDENTIFIER_SCALAR_VALUES, SCALE, _binary64_hex, _threshold

CORPUS = _load_json(CONTRACT_ROOT / "corpus/v2_boolean_evaluation.json")
CASES = CORPUS["cases"]
CONFIG = Draft202012Validator(_load_json(CONTRACT_ROOT / "schemas/config.schema.json"), format_checker=FormatChecker())
REGEX_OPERATORS = ("regex", "not_regex")
NUMBER_COMPARISONS = {"gt": operator.gt, "gte": operator.ge, "lt": operator.lt, "lte": operator.le}
DATE_OPERATORS = ("is_date_exact", "is_date_before", "is_date_after")
DATE_COMPARISONS = {"is_date_exact": operator.eq, "is_date_before": operator.lt, "is_date_after": operator.gt}
# jsonschema only checks "date-time" with the optional rfc3339-validator installed, so pin the format here.
RFC3339 = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})")
_WALL_CLOCK_STEP = {"h": timedelta(hours=1), "d": timedelta(days=1), "w": timedelta(weeks=1)}


def _predicates(case: dict) -> list[tuple[dict, dict]]:
    return [
        (rule, predicate)
        for rule in case["config"]["rules"]
        for predicate in rule.get("targeting", {}).get("properties", [])
    ]


def _only_predicate(case: dict, operators: tuple[str, ...]) -> tuple[dict, dict]:
    """Raises ValueError unless exactly one predicate in the case uses one of `operators`."""
    [(rule, predicate)] = [
        (rule, predicate) for rule, predicate in _predicates(case) if predicate.get("operator") in operators
    ]
    return rule, predicate


@pytest.mark.parametrize("reason", ["targeting_match", "rollout_miss", "no_rule_match"])
@pytest.mark.parametrize("include_rule", [False, True])
def test_boolean_schema_requires_rule_only_for_terminal_rule_reasons(reason: str, include_rule: bool) -> None:
    schema = Draft202012Validator(_load_json(CONTRACT_ROOT / "schemas/v2_boolean_evaluation.schema.json"))
    expected = {"status": "success", "value": False, "reason": reason}
    if include_rule:
        expected["rule"] = {
            "id": "00000000-0000-4000-8000-000000000001",
            "rule_type": "targeted_release",
            "index": 0,
        }
    corpus = {**CORPUS, "cases": [{**CASES[0], "expected": expected}]}
    assert schema.is_valid(corpus) == (include_rule == (reason != "no_rule_match"))


@pytest.mark.parametrize("value", [False, True, None])
def test_boolean_schema_success_value_is_true_or_false(value: object) -> None:
    # A boolean flag's default is never null, so neither is a successful result.
    schema = Draft202012Validator(_load_json(CONTRACT_ROOT / "schemas/v2_boolean_evaluation.schema.json"))
    expected = {"status": "success", "value": value, "reason": "no_rule_match"}
    corpus = {**CORPUS, "cases": [{**CASES[0], "expected": expected}]}
    assert schema.is_valid(corpus) == (value is not None)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_boolean_case_has_valid_inputs_and_complete_terminal_context(case: dict) -> None:
    expected = case["expected"]
    assert RFC3339.fullmatch(case["context"]["now"]), case["context"]["now"]
    errors = list(CONFIG.iter_errors(case["config"]))
    harness_errors = _numeric_string_errors(case["config"])
    assert bool(errors or harness_errors) == (expected["status"] == "parse_error"), (errors, harness_errors)
    if expected.get("kind") == "unsupported":
        assert {tuple(error.absolute_path) for error in errors} == {("version",)}, errors
    if expected["status"] == "success":
        if "rule" in expected:
            rule = case["config"]["rules"][expected["rule"]["index"]]
            assert expected["rule"]["id"] == rule["id"]
            assert expected["rule"]["rule_type"] == rule["rule_type"]
            if expected["reason"] == "targeting_match":
                assert expected["value"] is rule["value"]
            else:
                assert rule["rule_type"] == "percentage_rollout"
                assert rule["on_rollout_miss"] == "return_default"
                assert expected["value"] is case["config"]["default_value"]
        else:
            assert expected["value"] is case["config"]["default_value"]
    if expected["status"] == "omitted":
        flag = case["flag"]
        assert not flag["active"] or flag["deleted"] or not flag["requested"]
    assert (case["family"] == "white_box") == ("white_box" in case)
    assert (case["family"] == "hashing") == ("hash_evidence" in case)
    assert (case["family"] == "parser") == (expected["status"] == "parse_error")
    assert (case["family"] == "eligibility") == (expected["status"] == "omitted")
    assert "seed" not in str(expected)


def _js_string(value: object) -> str:
    """JavaScript's String(value) for a JSON value."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(int(value)) if float(value).is_integer() else repr(value)
    if isinstance(value, list):
        return ",".join("" if item is None else _js_string(item) for item in value)
    if isinstance(value, dict):
        return "[object Object]"
    assert isinstance(value, str)
    return value


def _js_number(value: object) -> float:
    """JavaScript's Number(value) for a JSON scalar."""
    if value is None:
        return 0.0
    if isinstance(value, bool | int | float):
        return float(value)
    assert isinstance(value, str)
    try:
        return float(value.strip() or "0")
    except ValueError:
        return math.nan


def _lenient_match(operator: str, value: object, supplied: object) -> bool:
    """A reader that coerces any filter value the way JavaScript does instead of rejecting it.

    It reads `in` on a person predicate as list membership.
    """
    if operator in ("exact", "is_not", "in"):
        items = value if isinstance(value, list) else [value]
        equal = any(_js_string(item).lower() == _js_string(supplied).lower() for item in items)
        return not equal if operator == "is_not" else equal
    if operator == "icontains":
        return _js_string(value).lower() in _js_string(supplied).lower()
    if operator in NUMBER_COMPARISONS:
        return NUMBER_COMPARISONS[operator](_js_number(supplied), _js_number(value))
    raise AssertionError(f"Add {operator} to the lenient reader")


def _lenient_repair(operator: str, value: object) -> object:
    """The valid value that holds what the lenient reader compared.

    No valid value holds an infinite number, so the largest finite number of the same sign stands in for it: it
    compares with a finite property the same way.
    """
    if operator in NUMBER_COMPARISONS:
        number = _js_number(value)
        return number if math.isfinite(number) else math.copysign(sys.float_info.max, number)
    if isinstance(value, list):
        return [_js_string(item) for item in value]
    return _js_string(value)


def _invalid(config: dict) -> bool:
    return not CONFIG.is_valid(config) or bool(_numeric_string_errors(config))


@pytest.mark.parametrize(
    "case",
    [case for case in CASES if case["family"] == "parser" and _predicates(case)],
    ids=lambda c: c["id"],
)
def test_boolean_parser_cases_would_match_a_lenient_reader(case: dict) -> None:
    """The document has one defect, and a reader that accepted it would match the context.

    The defect is the predicate value, a person predicate's operator, or a boolean flag's null default. So a
    reader that accepts it returns the rule's value where it must fall back. Repairing only the defect the way
    that reader read it gives a valid document that matches the same context.
    """
    config = copy.deepcopy(case["config"])
    [rule] = config["rules"]
    [(_, predicate)] = _predicates({"config": config})
    operator = predicate.get("operator") or "exact"
    supplied = case["context"]["properties"][predicate["key"]]
    assert not predicate.get("negation")
    assert rule["value"] is True and config["default_value"] in (False, None)
    assert _invalid(config)
    assert _lenient_match(operator, predicate["value"], supplied)
    if config["default_value"] is None:
        # A legacy getter reads a null boolean default as false.
        config["default_value"] = False
    elif operator in NON_PERSON_OPERATORS:
        predicate["operator"] = operator = "exact"
    else:
        predicate["value"] = _lenient_repair(operator, predicate["value"])
    assert not _invalid(config), config
    assert _lenient_match(operator, predicate["value"], supplied)


@pytest.mark.parametrize("case", [case for case in CASES if "hash_evidence" in case], ids=lambda case: case["id"])
def test_boolean_real_hash_evidence_is_independent(case: dict) -> None:
    rule = next(rule for rule in case["config"]["rules"] if rule["rule_type"] == "percentage_rollout")
    evidence = case["hash_evidence"]
    subject = case["context"]["identifier"][:MAX_IDENTIFIER_SCALAR_VALUES]
    text = rule["seed"] + "." + subject
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
    n = int(digest[:15], 16)
    hash01 = float(n) / float(SCALE)
    threshold = _threshold(rule["rollout_percentage"])
    assert evidence == {
        "identifier": subject,
        "input_utf8_hex": text.encode("utf-8").hex(),
        "sha1_hex": digest,
        "first_15_hex": digest[:15],
        "n": str(n),
        "hash01_binary64_hex": _binary64_hex(hash01),
        "threshold_binary64_hex": _binary64_hex(threshold),
    }
    included = bool(subject) and (rule["rollout_percentage"] == 100 or hash01 <= threshold)
    miss = "rollout_miss" if rule["on_rollout_miss"] == "return_default" else "no_rule_match"
    assert case["expected"]["reason"] == ("targeting_match" if included else miss)


@pytest.mark.parametrize("case", [case for case in CASES if "white_box" in case], ids=lambda case: case["id"])
def test_boolean_white_box_edges_use_exact_binary64(case: dict) -> None:
    seam = case["white_box"]
    rule = case["config"]["rules"][0]
    threshold = _threshold(rule["rollout_percentage"])
    assert seam["threshold_binary64_hex"] == _binary64_hex(threshold)
    expected_hash = {
        "equal": threshold,
        "below": math.nextafter(threshold, 0.0),
        "above": math.nextafter(threshold, math.inf),
    }[seam["relation"]]
    assert seam["hash01_binary64_hex"] == _binary64_hex(expected_hash)
    included = rule["rollout_percentage"] == 100 or expected_hash <= threshold
    assert (case["expected"]["reason"] == "targeting_match") == included


def test_boolean_regex_cases_stay_within_the_documented_portable_subset() -> None:
    for case in CASES:
        for _, predicate in _predicates(case):
            if predicate.get("operator") not in REGEX_OPERATORS:
                continue
            pattern = predicate["value"]
            if pattern == "[":
                with pytest.raises(re.error):
                    re.compile(pattern)
            else:
                # Keep engine extensions and execution-budget assumptions out of shared cases.
                assert re.fullmatch(r"[A-Za-z^$()]+", pattern), case["id"]
                re.compile(pattern)


@pytest.mark.parametrize(
    "case",
    [
        case
        for case in CASES
        if case["family"] == "properties" and any(p.get("operator") in REGEX_OPERATORS for _, p in _predicates(case))
    ],
    ids=lambda case: case["id"],
)
def test_boolean_regex_search_expectations(case: dict) -> None:
    _, predicate = _only_predicate(case, REGEX_OPERATORS)
    matched = re.search(predicate["value"], case["context"]["properties"][predicate["key"]]) is not None
    if predicate["operator"] == "not_regex":
        matched = not matched
    if predicate.get("negation"):
        matched = not matched
    assert (case["expected"]["reason"] == "targeting_match") == matched


def _subtract_relative(wall_clock: datetime, magnitude: int, unit: str) -> datetime:
    if unit in _WALL_CLOCK_STEP:
        return wall_clock - magnitude * _WALL_CLOCK_STEP[unit]
    for _ in range(magnitude):  # one calendar step at a time, clamping the day at each step
        if unit == "y":
            year, month = wall_clock.year - 1, wall_clock.month
        else:
            year, month = (wall_clock.year, wall_clock.month - 1) if wall_clock.month > 1 else (wall_clock.year - 1, 12)
        wall_clock = wall_clock.replace(
            year=year, month=month, day=min(wall_clock.day, calendar.monthrange(year, month)[1])
        )
    return wall_clock


def _corpus_date_instant(value: object, context: dict) -> datetime | None:
    """Independent oracle for the date formats exercised by this corpus."""
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", value):
        value = float(value)  # numeric strings are epoch seconds too
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    assert isinstance(value, str)
    zone = ZoneInfo(context["timezone"])
    relative = re.fullmatch(r"-?([0-9]+)([hdwmy])", value)
    if relative:
        now = datetime.fromisoformat(context["now"]).astimezone(zone).replace(tzinfo=None)
        wall_clock = _subtract_relative(now, int(relative[1]), relative[2])
    else:
        try:
            wall_clock = datetime.fromisoformat(value)
        except ValueError:
            return None
        if wall_clock.tzinfo is not None:
            return wall_clock.astimezone(timezone.utc)

    # Round-trip both offsets: a gap has no valid instant, an overlap has two.
    instants = [wall_clock.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc) for fold in (0, 1)]
    valid = [instant for instant in instants if instant.astimezone(zone).replace(tzinfo=None) == wall_clock]
    return min(valid, default=None)


def _date_predicate_matches(predicate: dict, supplied: object, context: dict) -> bool:
    subject = _corpus_date_instant(supplied, context)
    target = _corpus_date_instant(predicate["value"], context)
    matched = subject is not None and target is not None and DATE_COMPARISONS[predicate["operator"]](subject, target)
    return matched != bool(predicate.get("negation"))


@pytest.mark.parametrize(
    "case",
    [case for case in CASES if any(p.get("operator") in DATE_OPERATORS for _, p in _predicates(case))],
    ids=lambda case: case["id"],
)
def test_boolean_date_expectations_match_independent_instant_arithmetic(case: dict) -> None:
    rule, predicate = _only_predicate(case, DATE_OPERATORS)
    matched = _date_predicate_matches(predicate, case["context"]["properties"][predicate["key"]], case["context"])
    assert (case["expected"]["reason"] == "targeting_match") == matched
    assert case["expected"]["value"] == (rule["value"] if matched else case["config"]["default_value"])


def test_boolean_family_counts_make_consumer_scope_explicit() -> None:
    assert Counter(case["family"] for case in CASES) == {
        "ordering": 15,
        "properties": 67,
        "context": 8,
        "errors": 6,
        "hashing": 21,
        "white_box": 10,
        "eligibility": 3,
        "parser": 14,
    }
