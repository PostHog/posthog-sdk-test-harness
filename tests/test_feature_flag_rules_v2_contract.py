import importlib.util
import json
import math
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError

CONTRACT_ROOT = Path(__file__).parents[1] / "contracts" / "feature_flag_rules_v2"
MANIFEST_PATH = CONTRACT_ROOT / "manifest.json"
SCHEMA_PATH = CONTRACT_ROOT / "schemas" / "config.schema.json"
REGISTRY_PATH = CONTRACT_ROOT / "registries" / "literals.json"
SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
BIN_ROOT = Path(__file__).parents[1] / "bin"
V2_EVALUATION_CORPUS_KINDS = (
    "boolean_evaluation_corpus",
    "value_evaluation_corpus",
    "experiment_evaluation_corpus",
    "group_evaluation_corpus",
    "local_evaluation_corpus",
)
CORPUS_KINDS = ("corpus", *V2_EVALUATION_CORPUS_KINDS)
FIXTURE_SET_KINDS = ("fixture_set", "definitions_feed_fixture")
# The value shape each operator of a person or group predicate reads; an absent or null operator means exact.
EXACT_OPERATORS = ("exact", "is_not")
STRING_OPERATORS = (
    "icontains",
    "not_icontains",
    "starts_with",
    "not_starts_with",
    "ends_with",
    "not_ends_with",
    "regex",
    "not_regex",
    "semver_gt",
    "semver_gte",
    "semver_lt",
    "semver_lte",
    "semver_eq",
    "semver_neq",
    "semver_tilde",
    "semver_caret",
    "semver_wildcard",
    "is_date_exact",
    "is_date_after",
    "is_date_before",
)
MULTI_OPERATORS = ("icontains_multi", "not_icontains_multi")
NUMERIC_OPERATORS = ("gt", "gte", "lt", "lte")
# Cohort predicates use in and not_in, and flag predicates use flag_evaluates_to. A person predicate uses neither.
NON_PERSON_OPERATORS = ("in", "not_in", "flag_evaluates_to")
ABSENT = object()


def _bin_module(name: str) -> Any:
    """Import a hyphenated bin/ script so tests exercise the same code the maintainers run."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), BIN_ROOT / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _manifest() -> dict[str, Any]:
    return _load_json(MANIFEST_PATH)


def _artifact_paths(manifest: dict[str, Any]) -> set[str]:
    return {artifact["path"] for artifact in manifest["artifacts"]}


def _fixture_entries(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    return [artifact for artifact in manifest["artifacts"] if artifact["kind"] == "fixture"]


def _walk_json(value: Any) -> Iterator[Any]:
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _all_errors(error: ValidationError) -> Iterator[ValidationError]:
    yield error
    for child in error.context:
        yield from _all_errors(child)


def _json_pointer(path: Any) -> str:
    parts = [str(part).replace("~", "~0").replace("/", "~1") for part in path]
    return "" if not parts else "/" + "/".join(parts)


def _property_literals(schema: dict[str, Any], name: str) -> set[Any]:
    literals: set[Any] = set()
    for node in _walk_json(schema):
        if not isinstance(node, dict):
            continue
        properties = node.get("properties")
        if not isinstance(properties, dict):
            continue
        property_schema = properties.get(name)
        if not isinstance(property_schema, dict):
            continue
        if "const" in property_schema:
            literals.add(property_schema["const"])
        for child in _walk_json(property_schema):
            if isinstance(child, dict):
                literals.update(child.get("enum", []))
    return literals


def _schema_fields(value: Any) -> set[str]:
    """Collect field names without mistaking targeting.properties for a schema properties block."""
    fields: set[str] = set()
    if isinstance(value, dict):
        properties = value.get("properties")
        if isinstance(properties, dict):
            fields.update(properties)
            for property_schema in properties.values():
                fields.update(_schema_fields(property_schema))
        for key, child in value.items():
            if key != "properties":
                fields.update(_schema_fields(child))
    elif isinstance(value, list):
        for child in value:
            fields.update(_schema_fields(child))
    return fields


def _config_predicates(config: Any) -> Iterator[dict[str, Any]]:
    """Every predicate of a config's rules, skipping the parts a malformed document lacks."""
    rules = config.get("rules") if isinstance(config, dict) else None
    for rule in rules if isinstance(rules, list) else []:
        targeting = rule.get("targeting") if isinstance(rule, dict) else None
        properties = targeting.get("properties") if isinstance(targeting, dict) else None
        yield from (p for p in (properties if isinstance(properties, list) else []) if isinstance(p, dict))


def _numeric_string_pattern() -> str:
    """The config schema's pattern for the string value of gt, gte, lt and lte."""
    [branch] = [
        branch
        for branch in _load_json(SCHEMA_PATH)["$defs"]["propertyFilter"]["allOf"]
        if branch["if"]["properties"].get("operator", {}).get("enum") == list(NUMERIC_OPERATORS)
    ]
    return str(branch["then"]["properties"]["value"]["pattern"])


def _numeric_string_errors(config: Any) -> list[str]:
    """What the Python schema validator does not check in the string value of a gt, gte, lt or lte predicate.

    JSON Schema reads a pattern as ECMA-262, where `$` matches only at the end of the string. jsonschema uses
    Python's `re.search`, where `$` also matches before a final newline, so `"5\\n"` passes there; `re.fullmatch`
    reads the pattern as ECMA-262 does. No pattern can check that the number is finite (the registry's
    `numeric_string_finite`): `"1e999"` matches and reads as infinity.
    """
    pattern = re.compile(_numeric_string_pattern())
    errors = []
    for predicate in _config_predicates(config):
        value = predicate.get("value")
        if predicate.get("type") not in ("person", "group") or predicate.get("operator") not in NUMERIC_OPERATORS:
            continue
        if not isinstance(value, str):
            continue
        if not pattern.fullmatch(value):
            errors.append("pattern")
        elif not math.isfinite(float(value)):
            errors.append("numeric_string_finite")
    return errors


def test_manifest_carries_one_version_and_no_derived_data() -> None:
    manifest = _manifest()
    assert set(manifest) == {"contract", "artifacts"}
    assert set(manifest["contract"]) == {"name", "version", "config_version"}
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", manifest["contract"]["version"])
    for artifact in manifest["artifacts"]:
        keys = {"path", "kind"}
        if artifact["kind"] == "fixture":
            keys |= {"fixture_id", "expected"} | ({"expected_failure"} if artifact["expected"] == "invalid" else set())
        assert set(artifact) == keys, artifact


def test_manifest_references_every_contract_file_once() -> None:
    manifest = _manifest()
    artifact_paths = [artifact["path"] for artifact in manifest["artifacts"]]
    assert len(artifact_paths) == len(set(artifact_paths))

    actual_paths = {
        path.relative_to(CONTRACT_ROOT).as_posix() for path in CONTRACT_ROOT.rglob("*") if path.is_file()
    }
    expected_paths = _artifact_paths(manifest) | {"manifest.json"}
    assert actual_paths == expected_paths


def test_fixture_ids_are_unique_and_match_fixture_files() -> None:
    fixtures = _fixture_entries(_manifest())
    fixture_ids = [fixture["fixture_id"] for fixture in fixtures]
    assert len(fixture_ids) == len(set(fixture_ids))

    manifest_fixture_paths = {fixture["path"] for fixture in fixtures} | {
        artifact["path"] for artifact in _manifest()["artifacts"] if artifact["kind"] in FIXTURE_SET_KINDS
    }
    actual_fixture_paths = {
        path.relative_to(CONTRACT_ROOT).as_posix()
        for path in (CONTRACT_ROOT / "fixtures").rglob("*.json")
    }
    assert manifest_fixture_paths == actual_fixture_paths


def test_schema_is_valid_draft_2020_12_and_has_no_wire_defaults() -> None:
    schema = _load_json(SCHEMA_PATH)

    assert schema["$schema"] == SCHEMA_DIALECT
    Draft202012Validator.check_schema(schema)
    assert all("default" not in node for node in _walk_json(schema) if isinstance(node, dict))


def test_semantic_objects_are_closed() -> None:
    schema = _load_json(SCHEMA_PATH)
    for node in _walk_json(schema):
        if not isinstance(node, dict) or node.get("type") != "object":
            continue
        if "x-posthog-open-object" in node:
            assert node.get("additionalProperties") is not False
        else:
            assert node.get("additionalProperties") is False


def test_literal_registry_matches_config_schema() -> None:
    manifest = _manifest()
    schema = _load_json(SCHEMA_PATH)
    registry = _load_json(REGISTRY_PATH)

    assert registry["config_versions"]["v2"] == manifest["contract"]["config_version"]
    assert _property_literals(schema, "version") == {registry["config_versions"]["v2"]}
    assert _property_literals(schema, "rule_type") == {
        item["value"] for item in registry["rule_types"]
    }
    assert _property_literals(schema, "return_type") == {
        item["value"] for item in registry["return_types"]
    }
    assert _property_literals(schema, "on_rollout_miss") == set(registry["rollout_miss_policies"])
    assert _property_literals(schema, "assignment_algorithm") == set(registry["assignment_algorithms"])
    assert _property_literals(schema, "assign_by") == set(registry["assignment_targets"])
    assert _property_literals(schema, "type") == set(registry["property_types"])
    assert _property_literals(schema, "operator") == set(registry["property_operators"])

    assert _schema_fields(schema) == set(registry["fields"])


@pytest.mark.parametrize(
    "registry_key, pattern",
    [("reason_codes", r"^[a-z][a-z0-9_]*$"), ("warning_codes", r"^[A-Z][A-Z0-9_]*$")],
)
def test_registry_codes_are_unique_and_machine_readable(registry_key: str, pattern: str) -> None:
    values = _load_json(REGISTRY_PATH)[registry_key]
    assert len(values) == len(set(values))
    assert all(re.fullmatch(pattern, value) for value in values)


def test_openfeature_mapping_covers_every_reason_code() -> None:
    registry = _load_json(REGISTRY_PATH)
    mapping = registry["openfeature_mapping"]
    assert list(mapping["reason_codes"]) == registry["reason_codes"]
    for entry in [*mapping["reason_codes"].values(), *mapping["outcomes_without_reason_code"]]:
        assert entry["reason"]
        assert (entry["reason"] == "ERROR") == (entry["error_code"] is not None), entry


@pytest.mark.parametrize(
    "fixture",
    [entry for entry in _fixture_entries(_manifest()) if entry["expected"] == "valid"],
    ids=lambda fixture: fixture["fixture_id"],
)
def test_valid_config_fixtures_match_the_schema(fixture: dict[str, Any]) -> None:
    validator = Draft202012Validator(_load_json(SCHEMA_PATH), format_checker=FormatChecker())
    config = _load_json(CONTRACT_ROOT / fixture["path"])
    errors = list(validator.iter_errors(config))
    assert not errors, f"{fixture['fixture_id']}: {errors}"
    assert not _numeric_string_errors(config), fixture["fixture_id"]


@pytest.mark.parametrize(
    "fixture",
    [entry for entry in _fixture_entries(_manifest()) if entry["expected"] == "invalid"],
    ids=lambda fixture: fixture["fixture_id"],
)
def test_invalid_config_fixtures_fail_for_the_declared_reason(fixture: dict[str, Any]) -> None:
    validator = Draft202012Validator(_load_json(SCHEMA_PATH), format_checker=FormatChecker())
    errors = list(validator.iter_errors(_load_json(CONTRACT_ROOT / fixture["path"])))
    assert errors, f"{fixture['fixture_id']} unexpectedly passed"

    expected = fixture["expected_failure"]
    flattened_errors = [nested for error in errors for nested in _all_errors(error)]
    matches = [
        error
        for error in flattened_errors
        if error.validator == expected["keyword"]
        and _json_pointer(error.absolute_path) == expected["instance_path"]
        and expected.get("message_contains", "") in error.message
    ]
    assert matches, (
        f"{fixture['fixture_id']} did not fail as declared. "
        f"Actual errors: "
        f"{[(error.validator, _json_pointer(error.absolute_path), error.message) for error in flattened_errors]}"
    )


@pytest.mark.parametrize("depth, valid", [(20, True), (21, False), (150, False)])
@pytest.mark.parametrize("container", ["object", "array", "mixed"])
@pytest.mark.parametrize("location", ["default", "rule", "variant"])
def test_object_value_depth_limit(depth: int, valid: bool, container: str, location: str) -> None:
    """Bound nesting at every value location, including inputs that previously exhausted recursion."""
    value: Any = False
    for level in range(depth, 1, -1):
        if container == "object" or (container == "mixed" and level % 2 == 0):
            value = {"child": value}
        else:
            value = [value]
    value = {"child": value}

    config = _load_json(CONTRACT_ROOT / "fixtures/config/valid/reserved_object_value.json")
    if location == "default":
        config["default_value"] = value
    elif location == "rule":
        config["rules"][0]["value"] = value
    else:
        boolean_config = _load_json(CONTRACT_ROOT / "fixtures/config/valid/boolean_all_rule_types.json")
        rule = next(rule for rule in boolean_config["rules"] if rule["rule_type"] == "experiment")
        rule["variants"][0]["value"] = value
        rule["variants"][1]["value"] = {}
        config["rules"] = [rule]

    validator = Draft202012Validator(_load_json(SCHEMA_PATH), format_checker=FormatChecker())
    assert validator.is_valid(config) is valid


def _decimal_text(text: str) -> bool:
    """A decimal number as the flags service and the SDKs read one from a string, written without the schema's
    pattern: an optional sign, digits with at most one point and a digit on either side of it, and an optional
    exponent with an optional sign and at least one digit. Nothing else: no space, underscore, hexadecimal,
    infinity or NaN.
    """

    def digits(part: str) -> bool:
        return all(char in "0123456789" for char in part)

    def unsigned(part: str) -> str:
        return part[1:] if part[:1] in ("+", "-") else part

    mantissa, marker, exponent = text.partition("e") if "e" in text else text.partition("E")
    whole, _, fraction = unsigned(mantissa).partition(".")
    exponent = unsigned(exponent)
    return (
        bool(whole or fraction)
        and digits(whole)
        and digits(fraction)
        and (not marker or (bool(exponent) and digits(exponent)))
    )


def _accepts_value(predicate_type: str, operator: Any, value: Any) -> bool:
    """The value shape table, written independently of the schema."""

    def number(item: Any) -> bool:
        return isinstance(item, int | float) and not isinstance(item, bool)

    if predicate_type not in ("person", "group"):
        return True
    if operator in (*EXACT_OPERATORS, None, ABSENT):
        scalar = (str, bool)
        return isinstance(value, scalar) or (
            isinstance(value, list) and bool(value) and all(isinstance(item, scalar) for item in value)
        )
    if operator in STRING_OPERATORS:
        return isinstance(value, str)
    if operator in MULTI_OPERATORS:
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    if operator in NUMERIC_OPERATORS:
        return (isinstance(value, str) and _decimal_text(value)) or number(value)
    return True


@pytest.mark.parametrize(
    "operator",
    [*_load_json(REGISTRY_PATH)["property_operators"], None, ABSENT],
    ids=lambda operator: "absent" if operator is ABSENT else str(operator),
)
def test_a_predicate_value_has_the_shape_its_operator_reads(operator: Any) -> None:
    """Person and group predicates follow the value shape table; cohort and flag predicates accept any value."""
    schema = _load_json(SCHEMA_PATH)
    predicate_schema = Draft202012Validator({"$ref": "#/$defs/propertyFilter", "$defs": schema["$defs"]})
    values = [
        ABSENT,
        None,
        "7",
        "",
        True,
        False,
        7,
        7.0,
        -0.5,
        [],
        ["7"],
        ["7", True],
        ["7", 7],
        [7.0],
        ["7", None],
        ["7", ["7"]],
        ["7", {"build": "7"}],
        {"build": "7"},
        {},
    ]
    for predicate_type in _load_json(REGISTRY_PATH)["property_types"]:
        if predicate_type == "person" and operator in NON_PERSON_OPERATORS:
            # Rejected for its operator, whatever the value; see the next test.
            continue
        for value in values:
            predicate: dict[str, Any] = {"key": "app_build", "type": predicate_type}
            if operator is not ABSENT:
                predicate["operator"] = operator
            if value is not ABSENT:
                predicate["value"] = value
            expected = _accepts_value(predicate_type, operator, value)
            if operator in ("is_set", "is_not_set", "in", "not_in", "flag_evaluates_to"):
                assert expected
            errors = [(e.validator, _json_pointer(e.absolute_path)) for e in predicate_schema.iter_errors(predicate)]
            assert (not errors) == expected, (predicate, errors)
            # A rejected value fails at the value, at one of its items, or as missing.
            assert all(path.startswith("/value") or keyword == "required" for keyword, path in errors), errors


def _readable_value(operator: Any) -> Any:
    """A value of the shape `operator` reads, so that only the operator or the group type index can fail."""
    if operator in MULTI_OPERATORS:
        return ["pro"]
    if operator in NUMERIC_OPERATORS:
        return 7
    if operator in ("in", "not_in"):
        return 7
    if operator == "flag_evaluates_to":
        return True
    return "pro"


@pytest.mark.parametrize("group_type_index", [ABSENT, None, 0, 1], ids=["absent", "null", "zero", "one"])
@pytest.mark.parametrize("predicate_type", _load_json(REGISTRY_PATH)["property_types"])
def test_a_person_predicate_has_no_operator_or_group_type_index_of_another_predicate_type(
    predicate_type: str, group_type_index: Any
) -> None:
    """A person predicate uses neither in, not_in nor flag_evaluates_to, and has no group type index.

    Cohort predicates use in and not_in, flag predicates use flag_evaluates_to, and a group predicate names its
    group type. A null group type index means none. Other predicate types do not change.
    """
    schema = _load_json(SCHEMA_PATH)
    predicate_schema = Draft202012Validator({"$ref": "#/$defs/propertyFilter", "$defs": schema["$defs"]})
    for operator in [*_load_json(REGISTRY_PATH)["property_operators"], None, ABSENT]:
        predicate: dict[str, Any] = {"key": "plan", "type": predicate_type, "value": _readable_value(operator)}
        if operator is not ABSENT:
            predicate["operator"] = operator
        if group_type_index is not ABSENT:
            predicate["group_type_index"] = group_type_index
        expected = []
        if predicate_type == "person" and operator in NON_PERSON_OPERATORS:
            expected.append(("not", "/operator"))
        if predicate_type == "person" and group_type_index not in (ABSENT, None):
            expected.append(("type", "/group_type_index"))
        errors = [(e.validator, _json_pointer(e.absolute_path)) for e in predicate_schema.iter_errors(predicate)]
        assert sorted(errors) == sorted(expected), predicate


@pytest.mark.parametrize("return_type", [item["value"] for item in _load_json(REGISTRY_PATH)["return_types"]])
def test_only_a_boolean_flag_rejects_a_null_default(return_type: str) -> None:
    """A boolean flag's default is true or false. Other flags may have a null default: the caller default."""
    validator = Draft202012Validator(_load_json(SCHEMA_PATH), format_checker=FormatChecker())
    config = {"version": 2, "return_type": return_type, "default_value": None, "rules": []}
    errors = [(e.validator, _json_pointer(e.absolute_path)) for e in validator.iter_errors(config)]
    assert errors == ([("type", "/default_value")] if return_type == "boolean" else [])
    if return_type == "boolean":
        for default in (False, True):
            assert validator.is_valid({**config, "default_value": default})


# Strings under gt, gte, lt and lte, and how each reads there. The flags service, posthog-python and posthog-node
# compare each "number" as a number. Each "text" is not a decimal number, although some language's number parser
# reads it: Python's float takes " 7", "1_000" and an Arabic-Indic digit, JavaScript's Number takes "", " 7" and
# "0x10", and all three readers read "Infinity" and "NaN".
NUMERIC_STRINGS = {
    "7": "number",
    "-0.5": "number",
    "+5": "number",
    ".5": "number",
    "5.": "number",
    "07": "number",
    "0": "number",
    "1e3": "number",
    "1E+3": "number",
    "-2.5e-3": "number",
    "1.7976931348623157e308": "number",
    "1e999": "infinite",
    "-1e999": "infinite",
    "": "text",
    "abc": "text",
    " 7": "text",
    "7 ": "text",
    "5\n": "text",
    "0x10": "text",
    "1_000": "text",
    "Infinity": "text",
    "-inf": "text",
    "NaN": "text",
    ".": "text",
    "+": "text",
    "e5": "text",
    "1e": "text",
    "1.2.3": "text",
    "٧": "text",
}


@pytest.mark.parametrize("value, reading", NUMERIC_STRINGS.items(), ids=[repr(value) for value in NUMERIC_STRINGS])
def test_a_numeric_operator_string_holds_a_finite_decimal_number(value: str, reading: str) -> None:
    """The schema's pattern is the decimal syntax that every reader compares as a number, and the number is finite.

    Read as ECMA-262 reads it, the pattern rejects a final newline. The schema cannot check that the number is
    finite, and Python's jsonschema reads `$` differently, so the harness checks both with _numeric_string_errors.
    """
    assert bool(re.fullmatch(_numeric_string_pattern(), value)) == (reading != "text")
    assert _decimal_text(value) == (reading != "text")
    validator = Draft202012Validator(_load_json(SCHEMA_PATH), format_checker=FormatChecker())
    for predicate_type in ("person", "group"):
        for operator in NUMERIC_OPERATORS:
            predicate = {"key": "build", "type": predicate_type, "operator": operator, "value": value}
            if predicate_type == "group":
                predicate["group_type_index"] = 0
            rule = {
                "id": "11111111-1111-4111-8111-111111111111",
                "rule_type": "targeted_release",
                "targeting": {"properties": [predicate]},
                "value": True,
            }
            config = {"version": 2, "return_type": "boolean", "default_value": False, "rules": [rule]}
            harness_errors = _numeric_string_errors(config)
            assert (validator.is_valid(config) and not harness_errors) == (reading == "number"), predicate
            if reading == "infinite":
                assert harness_errors == ["numeric_string_finite"]
    constraints = {item["id"] for item in _load_json(REGISTRY_PATH)["semantic_constraints"]}
    assert "numeric_string_finite" in constraints
