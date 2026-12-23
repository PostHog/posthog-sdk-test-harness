"""Contract meta-tests only: these do not execute an SDK or an evaluator."""

import copy
import re
from collections import Counter
from datetime import datetime
from typing import Any, Optional

import pytest

from tests.test_feature_flag_rules_v2_boolean_evaluation import DATE_OPERATORS, _date_predicate_matches
from tests.test_feature_flag_rules_v2_contract import (
    CONTRACT_ROOT,
    V2_EVALUATION_CORPUS_KINDS,
    _load_json,
    _manifest,
    _walk_json,
)
from tests.test_feature_flag_rules_v2_corpus import _hash01
from tests.test_feature_flag_rules_v2_experiment_evaluation import CONFIG, _evaluate, _json, _semantic_errors
from tests.test_feature_flag_rules_v2_group_evaluation import MISSING_KEY, _group_type, _unsupported_targeting
from tests.test_feature_flag_rules_v2_value_evaluation import _legacy
from tests.test_feature_flag_rules_v2_wire import CALLED_SCHEMA, LITERALS, SCHEMAS, assert_failure, schema_errors

OUTCOMES = _load_json(CONTRACT_ROOT / "rules/local_outcomes.json")
FIXTURE = _load_json(CONTRACT_ROOT / "fixtures/wire/definitions_feed.json")
FEED = FIXTURE["feed"]
ENTRIES = list(zip(FEED["flags"], FIXTURE["expectations"]))
DISABLED = {"status": "success", "value": None, "reason": "flag_disabled"}
MISSING_CONTEXT = {"status": "error", "error": "missing_context"}
UNSUPPORTED = {"status": "parse_error", "kind": "unsupported"}
REGEX_OPERATORS = ("regex", "not_regex")
NUMERIC_OPERATORS = ("gt", "gte", "lt", "lte")
ENTRY_SCHEMA = "schemas/definitions_entry.schema.json"
RELATIVE_DATE = re.compile(r"-?[0-9]+[hdwmy]")


def _cases(path: str) -> list[dict[str, Any]]:
    """Every case of a corpus with the flag and context it takes from the corpus defaults."""
    corpus = _load_json(CONTRACT_ROOT / path)
    defaults = corpus.get("defaults", {})
    return [
        {
            **case,
            "flag": case.get("flag", defaults.get("flag")),
            "context": defaults.get("context", {}) | case.get("context", {}),
        }
        for case in corpus["cases"]
    ]


CASES = [case for path in OUTCOMES["corpora"] for case in _cases(path)]
LOCAL_CASES = _cases("corpus/v2_local_evaluation.json")
BY_ID = {case["id"]: case for case in CASES}


def _rows(expected: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows with the status, and the error or kind, of an expected result."""
    return [row for row in OUTCOMES["rows"] if all(row.get(k) == expected.get(k) for k in ("status", "error", "kind"))]


def _outcome(case: dict[str, Any]) -> dict[str, Any]:
    """The local outcome of a case: its row, unless only the flags service runs the case."""
    [row] = _rows(case["expected"])
    return {"local_evaluation": "not_applicable"} if case["id"] in OUTCOMES["not_applicable_cases"] else row


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _compiles(pattern: str) -> bool:
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


def _needs_timezone(value: Any) -> bool:
    """A relative date, or a date without a UTC offset: only the project's timezone gives it an instant."""
    if not isinstance(value, str) or re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", value):
        return False  # not a date, or epoch seconds
    if RELATIVE_DATE.fullmatch(value):
        return True
    try:
        return datetime.fromisoformat(value).tzinfo is None
    except ValueError:
        return False


def _is_date(value: Any) -> bool:
    """A supplied value that a date operator reads: epoch seconds, a relative date or an ISO 8601 date."""
    if _number(value):
        return True
    if not isinstance(value, str):
        return False
    if re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", value) or RELATIVE_DATE.fullmatch(value):
        return True
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _reads_unknown_timezone(predicate: dict[str, Any], context: dict[str, Any]) -> bool:
    """A date predicate that compares a date that only the unknown timezone would resolve. The property is
    read first, as the flags service reads it: one that is not a date is a no-match in every timezone."""
    supplied = context["properties"].get(predicate["key"])
    return (
        context["timezone"] is None
        and predicate["operator"] in DATE_OPERATORS
        and _is_date(supplied)
        and (_needs_timezone(predicate["value"]) or _needs_timezone(supplied))
    )


def _has_unnamed_group_type(case: dict[str, Any]) -> bool:
    return "aggregation_group_type_index" in case["config"] and _group_type(case) is None


def _read_context(case: dict[str, Any]) -> dict[str, Any]:
    """The context with the property map that the flag's predicates read: the person's, or the one of the group that
    a group flag is assigned by."""
    context = case["context"]
    if "aggregation_group_type_index" not in case["config"]:
        return context
    return {
        **context,
        "properties": (context["group_properties"] or {}).get(_group_type(case)),
        "properties_complete": context["group_properties_complete"],
    }


def _unresolved_reason(case: dict[str, Any]) -> str:
    """Who can fix an inconclusive case, from its inputs alone: the flag's author or the caller."""
    expected = case["expected"]
    config = case["config"]
    if expected["status"] == "parse_error":
        rejected = list(CONFIG.iter_errors(config)) or _semantic_errors(config) or _unsupported_targeting(config)
        assert rejected or _has_unnamed_group_type(case)
        return "unsupported_definition"
    predicates = [p for rule in config["rules"] for p in rule["targeting"]["properties"]]
    context = _read_context(case)
    properties = context["properties"]
    if expected["error"] == "invalid_regex":
        assert any(p["operator"] in REGEX_OPERATORS and not _compiles(p["value"]) for p in predicates)
        return "unsupported_definition"
    if expected["error"] == "missing_context":
        # The map is unavailable, it is partial and lacks a key that a rule reads, or the timezone is unknown
        # and a rule compares a date that only the timezone resolves.
        partial = not context["properties_complete"]
        absent = properties is None or (partial and any(p["key"] not in properties for p in predicates))
        assert absent or any(_reads_unknown_timezone(p, context) for p in predicates)
        return "missing_context"
    # invalid_property: every key is supplied and every rule value is one its operator reads,
    # so the operand that cannot be read is the supplied property.
    numeric = [p for p in predicates if p["operator"] in NUMERIC_OPERATORS]
    assert all(p["key"] in properties for p in predicates)
    assert numeric and all(_number(p["value"]) for p in numeric)
    assert any(not _number(properties[p["key"]]) for p in numeric)
    return "missing_context"


def _walk(config: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    return _evaluate(
        {"config": config, "context": context}, lambda _use, prefix, subject, salt: _hash01(prefix + subject + salt)
    )


def _rule_targets(rule: dict[str, Any], context: dict[str, Any]) -> Optional[bool]:
    """Whether a rule's targeting matches, read in stored order, or None when a predicate cannot be decided."""
    properties = context["properties"]
    for predicate in rule["targeting"]["properties"]:
        if predicate["key"] not in properties:
            return None
        if _reads_unknown_timezone(predicate, context):
            return None
        if predicate["operator"] in DATE_OPERATORS:
            # Without a timezone neither value needs one, or the property is not a date, so every zone gives
            # the same result.
            resolving = {**context, "timezone": context["timezone"] or "UTC"}
            matched = _date_predicate_matches(predicate, properties[predicate["key"]], resolving)
        else:
            assert predicate["operator"] == "exact" and isinstance(predicate["value"], list)
            assert not predicate.get("negation")
            matched = properties[predicate["key"]] in predicate["value"]
        if not matched:
            return matched  # None, or a conclusive miss: the rule's later predicates are not read
    return True


def _local_result(active: bool, config: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Independent local walk: an inactive flag is disabled, a group flag of a group type that the feed does not name
    is unsupported, a held-out subject gets the default before any rule is read, and the evaluation stops at the first
    predicate that the context cannot decide, one that reads an absent key or a date that needs an unknown timezone."""
    if not active:
        return DISABLED
    if "aggregation_group_type_index" in config:
        # The group corpus has the cases of a group type that the feed names.
        assert _has_unnamed_group_type({"config": config, "context": context})
        return UNSUPPORTED
    assert context["properties_complete"] is False
    without_rules = _walk({**config, "rules": []}, context)
    if without_rules["reason"] == "holdout":
        return without_rules
    for index, rule in enumerate(config["rules"]):
        targets = _rule_targets(rule, context)
        if targets is None:
            return MISSING_CONTEXT
        if targets:
            # The rest of the rule decides as in the remote walk: a terminal result, or a miss that continues.
            result = _walk({**config, "rules": [{**rule, "targeting": {"properties": []}}]}, context)
            if result["reason"] != "no_rule_match":
                return {**result, "rule": {**result["rule"], "index": index}}
    return without_rules


def _blocked_rule(case: dict[str, Any]) -> Optional[int]:
    """The index of the first rule whose first predicate reads a key that a partial map lacks, when a later rule
    targets everyone. A rule with an absent key behind another predicate is not decided here: an earlier
    conclusive miss in the same rule means the key is never read."""
    context = _read_context(case)
    properties = context["properties"]
    if properties is None or context["properties_complete"]:
        return None
    rules = case["config"]["rules"]
    for index, rule in enumerate(rules):
        predicates = rule["targeting"]["properties"]
        if predicates and predicates[0]["key"] not in properties:
            later_match = any(not later["targeting"]["properties"] for later in rules[index + 1 :])
            return index if later_match else None
        if any(p["key"] not in properties for p in predicates):
            return None
    return None


def _evaluator(entry: dict[str, Any]) -> Optional[str]:
    """The registry's version rule, then the closed config schema for a version 2 document."""
    versions = LITERALS["config_versions"]
    version = entry["filters"].get("version", versions[versions["absent_version_selects"]])
    if not _number(version):
        return None
    if version == versions["v1"]:
        return "v1"
    if version == versions["v2"] and not entry["active"]:
        return "v2"  # an inactive entry is disabled before its document is read
    filters = entry["filters"]
    if version == versions["v2"] and not list(CONFIG.iter_errors(filters)) and not _semantic_errors(filters):
        return "v2"
    return None


def test_local_outcome_files_match_their_closed_schemas() -> None:
    assert schema_errors("schemas/local_outcomes.schema.json", OUTCOMES) == []
    assert schema_errors("schemas/definitions_feed_fixture.schema.json", FIXTURE) == []
    for path in ("schemas/local_outcomes.schema.json", "schemas/definitions_feed_fixture.schema.json"):
        for node in _walk_json(SCHEMAS[path]):
            if isinstance(node, dict) and node.get("type") == "object" and "x-posthog-open-object" not in node:
                assert node.get("additionalProperties") is False, (path, node)


def test_local_outcomes_cover_every_v2_evaluation_corpus() -> None:
    corpora = [a["path"] for a in _manifest()["artifacts"] if a["kind"] in V2_EVALUATION_CORPUS_KINDS]
    assert sorted(OUTCOMES["corpora"]) == sorted(corpora)
    assert {row["local_evaluation"] for row in OUTCOMES["rows"]} == set(OUTCOMES["outcomes"])
    keys = [(row["status"], row.get("error"), row.get("kind")) for row in OUTCOMES["rows"]]
    assert len(keys) == len(set(keys))
    # No row is dead: each one is the outcome of at least one case.
    assert all(any(_rows(case["expected"]) == [row] for case in CASES) for row in OUTCOMES["rows"])


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_every_case_has_one_local_outcome_that_its_inputs_support(case: dict[str, Any]) -> None:
    row = _outcome(case)
    outcome = row["local_evaluation"]
    only_the_service = case["id"] in OUTCOMES["not_applicable_cases"]
    assert (outcome == "conclusive") == (case["expected"]["status"] == "success" and not only_the_service)
    if outcome == "inconclusive":
        assert row["unresolved_reason"] == _unresolved_reason(case)
    if outcome == "not_applicable" and not only_the_service:
        # Only the request boundary leaves a flag out: it is inactive, deleted or not requested.
        flag = case["flag"]
        assert case["family"] == "eligibility"
        assert not flag["active"] or flag["deleted"] or not flag["requested"]


def test_a_group_type_without_a_name_has_a_case_for_the_service_and_one_for_a_local_evaluator() -> None:
    unnamed = [case["id"] for case in CASES if _has_unnamed_group_type(case)]
    assert unnamed == ["v2_group.key.unknown_group_type", "v2_local.context.unknown_group_type"]
    service, local = (BY_ID[case_id] for case_id in unnamed)
    # The service knows that the project does not have the group type. A local evaluator knows only that the feed does
    # not name it, also when the caller passes a key for it.
    assert OUTCOMES["not_applicable_cases"] == [service["id"]]
    assert (service["expected"], local["expected"]) == (MISSING_KEY, UNSUPPORTED)
    assert "workspace" in local["context"]["groups"]
    assert "workspace" not in local["context"]["group_type_mapping"].values()


def test_local_outcome_counts_make_consumer_scope_explicit() -> None:
    outcomes: Counter[tuple[str, Optional[str]]] = Counter()
    for case in CASES:
        row = _outcome(case)
        outcomes[(row["local_evaluation"], row.get("unresolved_reason"))] += 1
    assert outcomes == {
        ("conclusive", None): 247,
        ("inconclusive", "missing_context"): 12,
        ("inconclusive", "unsupported_definition"): 49,
        ("not_applicable", None): 4,
    }


def test_an_absent_property_stops_the_evaluation_before_a_later_rule_that_would_match() -> None:
    blocked = {case["id"]: index for case in CASES if (index := _blocked_rule(case)) is not None}
    for case_id in blocked:
        expected = BY_ID[case_id]["expected"]
        if expected.get("reason") == "holdout":
            continue  # The holdout is checked before any rule.
        # Any other conclusive result can only come from a rule before the one that reads the absent key.
        assert expected == MISSING_CONTEXT or expected["rule"]["index"] < blocked[case_id], case_id
    stopped = {case_id: index for case_id, index in blocked.items() if BY_ID[case_id]["expected"] == MISSING_CONTEXT}
    # The absent key is read in the first rule, and in a rule after a conclusive targeting miss.
    assert stopped["v2_boolean.context.partial_exact"] == 0
    assert stopped["v2_local.context.miss_before_missing"] == 1
    for case_id in stopped:
        [row] = _rows(BY_ID[case_id]["expected"])
        assert (row["local_evaluation"], row["unresolved_reason"]) == ("inconclusive", "missing_context")
    # The same config is conclusive when an earlier rule matches first.
    terminal = BY_ID["v2_local.context.terminal_before_missing"]
    assert terminal["config"] == BY_ID["v2_local.context.miss_before_missing"]["config"]
    assert blocked[terminal["id"]] == 1 and terminal["expected"]["rule"]["index"] == 0
    # It is also conclusive for a held-out subject without any property: no rule is read, not even the first.
    held_out = BY_ID["v2_local.context.holdout_before_missing"]
    missed = BY_ID["v2_local.context.miss_before_missing"]
    assert {key: value for key, value in held_out["config"].items() if key != "holdout"} == missed["config"]
    assert held_out["context"]["properties"] == {}
    assert blocked[held_out["id"]] == 0 and held_out["expected"]["reason"] == "holdout"


@pytest.mark.parametrize("case", LOCAL_CASES, ids=lambda case: case["id"])
def test_local_case_matches_an_independent_walk(case: dict[str, Any]) -> None:
    config = case["config"]
    assert not list(CONFIG.iter_errors(config)) and not _semantic_errors(config)
    assert case["id"].split(".")[1] == case["family"]
    assert _json(case["expected"]) == _json(_local_result(case["flag"]["active"], config, case["context"]))
    assert "seed" not in str(case["expected"])


def test_an_inactive_flag_returns_no_value_whatever_its_rules_say() -> None:
    disabled = [case for case in LOCAL_CASES if case["family"] == "flag_disabled"]
    assert {case["config"]["return_type"] for case in disabled} == {r["value"] for r in LITERALS["return_types"]}
    when_active = {}
    for case in disabled:
        assert case["flag"]["active"] is False and case["expected"] == DISABLED
        # Neither the flag default nor a rule value is returned: the same flag, when active, has a
        # non-null default and either returns a value or stops for missing context.
        assert case["config"]["default_value"] is not None
        active = when_active[case["id"]] = _local_result(True, case["config"], case["context"])
        assert active == MISSING_CONTEXT or active["value"] is not None, case["id"]
    assert when_active["v2_local.flag_disabled.experiment"]["reason"] == "experiment_split"
    assert when_active["v2_local.flag_disabled.before_missing_context"] == MISSING_CONTEXT
    # The legacy rendering of no value is what an inactive version 1 flag returns today: false, with no payload.
    assert _legacy(DISABLED["value"]) == {"enabled": False, "variant": None, "value": False, "payload": None}
    call = {
        "$feature_flag": disabled[0]["flag"]["key"],
        "$feature_flag_response": _legacy(DISABLED["value"])["value"],
        "$feature_flag_config_version": 2,
        "$feature_flag_reason_code": DISABLED["reason"],
    }
    assert schema_errors(CALLED_SCHEMA, call) == []
    # The remote corpora leave an inactive flag out; every return type they do so for has a local case.
    omitted_inactive = [c for c in CASES if c["expected"]["status"] == "omitted" and not c["flag"]["active"]]
    assert omitted_inactive
    assert {c["config"]["return_type"] for c in omitted_inactive} <= {c["config"]["return_type"] for c in disabled}


RULE = {"id": "00000000-0000-4000-8000-000000000001", "rule_type": "targeted_release", "index": 0}


@pytest.mark.parametrize(
    "active, expected, extra, valid",
    [
        (False, DISABLED, {}, True),
        (False, {**DISABLED, "value": False}, {}, False),
        (False, {**DISABLED, "rule": RULE}, {}, False),
        (False, {"status": "success", "value": True, "reason": "targeting_match", "rule": RULE}, {}, False),
        (False, MISSING_CONTEXT, {}, False),
        (True, DISABLED, {}, False),
        (False, DISABLED, {"properties_complete": True}, False),
        (False, DISABLED, {"group_properties_complete": False}, True),
        (False, DISABLED, {"group_properties_complete": True}, False),
    ],
)
def test_local_schema_pins_the_disabled_result_and_the_partial_maps(
    active: bool, expected: dict[str, Any], extra: dict[str, bool], valid: bool
) -> None:
    corpus = _load_json(CONTRACT_ROOT / "corpus/v2_local_evaluation.json")
    template = corpus["cases"][0]
    case = {**template, "flag": {**template["flag"], "active": active}, "expected": expected}
    context = {**corpus["defaults"]["context"], **extra}
    mutated = {**corpus, "defaults": {"context": context}, "cases": [case]}
    assert (schema_errors("schemas/v2_local_evaluation.schema.json", mutated) == []) == valid


def test_local_family_counts_make_consumer_scope_explicit() -> None:
    assert Counter(case["family"] for case in LOCAL_CASES) == {"flag_disabled": 6, "context": 11}


UNKNOWN_TIMEZONE = [case for case in LOCAL_CASES if case["context"]["timezone"] is None]


@pytest.mark.parametrize("case", UNKNOWN_TIMEZONE, ids=lambda case: case["id"])
def test_an_unknown_timezone_leaves_only_a_date_that_needs_it_undecided(case: dict[str, Any]) -> None:
    config, context = case["config"], case["context"]
    in_zone = {zone: _local_result(True, config, {**context, "timezone": zone}) for zone in ("UTC", "Europe/Oslo")}
    # Every key is supplied, so a known timezone decides each case.
    assert MISSING_CONTEXT not in in_zone.values()
    if case["expected"] == MISSING_CONTEXT:
        # The result depends on the timezone, so a reader that assumed UTC would return a wrong value.
        assert in_zone["UTC"] != in_zone["Europe/Oslo"]
        return
    assert _json(in_zone["UTC"]) == _json(in_zone["Europe/Oslo"]) == _json(case["expected"])
    # A date that needs the timezone sits only in a rule after the one that ends the evaluation.
    for index, rule in enumerate(config["rules"]):
        if any(_reads_unknown_timezone(p, context) for p in rule["targeting"]["properties"]):
            assert case["expected"]["rule"]["index"] < index


def test_unknown_timezone_cases_cover_each_date_form() -> None:
    def form(value: Any) -> str:
        if not _is_date(value):
            return "invalid"
        if not isinstance(value, str):
            return "epoch"
        return "relative" if RELATIVE_DATE.fullmatch(value) else "naive" if _needs_timezone(value) else "offset"

    def pairs(case: dict[str, Any]) -> list[tuple[str, str]]:
        """The (filter, property) form of each date predicate."""
        predicates = [p for rule in case["config"]["rules"] for p in rule["targeting"]["properties"]]
        properties = case["context"]["properties"]
        return [(form(p["value"]), form(properties[p["key"]])) for p in predicates if p["operator"] in DATE_OPERATORS]

    undecided = sorted(pair for case in UNKNOWN_TIMEZONE if case["expected"] == MISSING_CONTEXT for pair in pairs(case))
    decided = {pair for case in UNKNOWN_TIMEZONE if case["expected"] != MISSING_CONTEXT for pair in pairs(case)}
    # A filter date without an offset, a property date without one and a relative filter are each undecided...
    assert undecided == [("naive", "offset"), ("offset", "naive"), ("relative", "offset")]
    # ...while dates with an offset and an epoch property decide, as does a rule before an undecided date and a
    # property that is not a date.
    assert {("offset", "offset"), ("offset", "epoch"), ("naive", "offset"), ("naive", "invalid")} <= decided


def test_feed_carries_the_timezone_of_its_context() -> None:
    # A reader evaluates the feed's entries in the timezone the feed names.
    assert FEED["timezone"] == FIXTURE["context"]["timezone"]


def test_feed_expectations_follow_the_feed_entries() -> None:
    keys = [entry["key"] for entry in FEED["flags"]]
    assert keys == [expectation["key"] for expectation in FIXTURE["expectations"]]
    assert len(keys) == len(set(keys))
    ids = [entry["id"] for entry in FEED["flags"]]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("entry, expectation", ENTRIES, ids=[entry["key"] for entry, _ in ENTRIES])
def test_feed_entry_is_valid_or_fails_as_declared(entry: dict[str, Any], expectation: dict[str, Any]) -> None:
    errors = schema_errors(ENTRY_SCHEMA, entry)
    if expectation["producer_expected"] == "valid":
        assert errors == []
    else:
        assert_failure(errors, expectation["producer_failure"])


def _at(document: Any, pointer: str) -> Any:
    for part in pointer.split("/")[1:]:
        document = document[int(part)] if isinstance(document, list) else document[part]
    return document


def _registered(pointer: str) -> list[Any]:
    """The registry's values for the field that a `const` producer failure names."""
    if pointer == "/filters/version":
        return [LITERALS["config_versions"]["v1"], LITERALS["config_versions"]["v2"]]
    assert pointer.endswith("/rule_type"), pointer
    return [rule_type["value"] for rule_type in LITERALS["rule_types"]]


INVALID_ENTRIES = [(entry, x) for entry, x in ENTRIES if x["producer_expected"] == "invalid"]


@pytest.mark.parametrize("entry, expectation", INVALID_ENTRIES, ids=[entry["key"] for entry, _ in INVALID_ENTRIES])
def test_invalid_feed_entry_has_no_defect_but_its_declared_one(
    entry: dict[str, Any], expectation: dict[str, Any]
) -> None:
    # Undoing the declared failure leaves a valid entry, so the failure is not one diagnostic among several.
    failure = expectation["producer_failure"]
    if failure["keyword"] == "additionalProperties":
        repaired = copy.deepcopy(entry)
        del _at(repaired, failure["instance_path"])[failure["message_contains"]]
        assert schema_errors(ENTRY_SCHEMA, repaired) == []
        return
    assert failure["keyword"] == "const"
    parent, _, field = failure["instance_path"].rpartition("/")
    registered = _registered(failure["instance_path"])
    assert _at(entry, parent)[field] not in registered
    repairs = []
    for value in registered:
        repaired = copy.deepcopy(entry)
        _at(repaired, parent)[field] = value
        repairs.append(schema_errors(ENTRY_SCHEMA, repaired) == [])
    assert any(repairs)


def test_feed_matches_the_feed_schema_without_its_unsupported_entries() -> None:
    supported = [entry for entry, expectation in ENTRIES if expectation["producer_expected"] == "valid"]
    assert 0 < len(supported) < len(ENTRIES)
    assert schema_errors(FIXTURE["schema"], {**FEED, "flags": supported}) == []
    assert schema_errors(FIXTURE["schema"], FEED) != []


@pytest.mark.parametrize("entry, expectation", ENTRIES, ids=[entry["key"] for entry, _ in ENTRIES])
def test_feed_reader_outcome_follows_the_entry_alone(entry: dict[str, Any], expectation: dict[str, Any]) -> None:
    evaluator = _evaluator(entry)
    assert expectation.get("evaluator") == evaluator
    # An entry that the producer schema rejects is one that no evaluator arm reads, and the reverse, except an
    # unknown entry field outside filters, which the reader ignores, and an inactive version 2 entry, whose
    # document the reader does not read.
    failure = expectation.get("producer_failure", {})
    unknown_entry_field = failure.get("keyword") == "additionalProperties" and failure.get("instance_path") == ""
    inactive_v2 = not entry["active"] and entry["filters"].get("version") == LITERALS["config_versions"]["v2"]
    read_anyway = unknown_entry_field or inactive_v2
    assert (expectation["producer_expected"] == "invalid" and not read_anyway) == (evaluator is None)
    if evaluator is None:
        assert expectation["reader"] == {"auto": "remote_fallback", "local_only": "unsupported"}
    else:
        assert expectation["reader"] == {"auto": "local_evaluation", "local_only": "local_evaluation"}
    if evaluator == "v2":
        # The result depends on the entry and the context only, so no other entry can change it.
        expected = expectation["expected"]
        assert _json(expected) == _json(_local_result(entry["active"], entry["filters"], FIXTURE["context"]))
        [row] = _rows(expected)
        assert row["local_evaluation"] == "conclusive"


def test_feed_covers_both_config_versions_and_every_unsupported_kind() -> None:
    read = Counter((x.get("evaluator"), entry["active"]) for entry, x in ENTRIES if "evaluator" in x)
    assert set(read) == {("v1", True), ("v1", False), ("v2", True), ("v2", False)}
    v2 = [entry for entry, expectation in ENTRIES if expectation.get("evaluator") == "v2"]
    assert {entry["filters"]["return_type"] for entry in v2} == {r["value"] for r in LITERALS["return_types"]}
    assert {x["expected"]["reason"] for _, x in ENTRIES if "expected" in x} == {
        "targeting_match",
        "experiment_split",
        "flag_disabled",
    }
    # An absent version and an explicit 1 both select the version 1 evaluator.
    v1 = [entry for entry, expectation in ENTRIES if expectation.get("evaluator") == "v1"]
    assert {entry["filters"].get("version") for entry in v1} == {None, 1}
    # The cohort map and the group type mapping hold what the version 1 entries refer to.
    predicates = [p for entry in v1 for group in entry["filters"]["groups"] for p in group["properties"]]
    cohorts = {str(p["value"]) for p in predicates if p["type"] == "cohort"}
    assert cohorts and cohorts == set(FEED["cohorts"])
    indexes = [entry["filters"].get("aggregation_group_type_index") for entry in v1]
    groups = {str(index) for index in indexes if index is not None}
    assert groups and groups == set(FEED["group_type_mapping"])
    # Three kinds of document make an active entry unsupported, so the reader falls back...
    unsupported = [(entry, x["producer_failure"]) for entry, x in ENTRIES if "evaluator" not in x]
    assert all(entry["active"] for entry, _ in unsupported)
    assert {failure["instance_path"]: failure["keyword"] for _, failure in unsupported} == {
        "/filters/version": "const",
        "/filters/rules/1/rule_type": "const",
        "/filters/rules/1": "additionalProperties",
    }
    # ...and the reader reads two entries that the producer never sends: an inactive one with an unknown rule
    # type, and one with an unknown entry field.
    read_invalid = [
        (entry, x["producer_failure"]) for entry, x in ENTRIES if "evaluator" in x and "producer_failure" in x
    ]
    assert {(f["instance_path"], f["keyword"], entry["active"]) for entry, f in read_invalid} == {
        ("/filters/rules/0/rule_type", "const", False),
        ("", "additionalProperties", True),
    }


def test_unsupported_feed_entries_sit_between_supported_ones_and_would_tempt_a_lenient_reader() -> None:
    supported = ["evaluator" in expectation for _, expectation in ENTRIES]
    for index, (entry, expectation) in enumerate(ENTRIES):
        if "evaluator" in expectation:
            continue
        assert 0 < index < len(ENTRIES) - 1 and supported[index - 1] and supported[index + 1], entry["key"]
        # Its first rule alone is a valid config version 2 rule that matches the context, so a reader
        # that ignored the unsupported part would have returned a value instead of falling back.
        filters = entry["filters"]
        first = {
            "version": 2,
            "return_type": filters["return_type"],
            "default_value": filters["default_value"],
            "rules": filters["rules"][:1],
        }
        assert not list(CONFIG.iter_errors(first))
        lenient = _local_result(entry["active"], first, FIXTURE["context"])
        assert lenient["status"] == "success" and lenient["rule"]["index"] == 0, entry["key"]
