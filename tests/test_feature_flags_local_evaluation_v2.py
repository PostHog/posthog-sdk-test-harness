"""The local evaluation suite for config version 2 flags, and the contract helpers behind it."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from posthog_test_harness import flags_v4
from posthog_test_harness import local_evaluation_v2 as lev2
from posthog_test_harness.actions import (
    AssertDefinitionsKeptAfter304Action,
    AssertDefinitionsRequestQueryAction,
    AssertFeedSiblingsEvaluateLocallyAction,
    AssertLastDefinitionsRequestAction,
    AssertLocalCaseEventsAction,
    AssertLocalCasePayloadAction,
    AssertLocalCaseValueAction,
    ConfigureLocalEvaluationV2DefinitionsAction,
    ConfigureLocalEvaluationV2FallbackResponseAction,
    GetFeatureFlagForLocalCaseAction,
    ReloadFeatureFlagDefinitionsAction,
    get_all_actions,
)
from posthog_test_harness.contract import ContractExecutor
from posthog_test_harness.mock_server.server import MockServer
from posthog_test_harness.mock_server.state import MockServerState
from posthog_test_harness.tests.context import TestContext as HarnessContext
from posthog_test_harness.tests.suites import ContractTestSuite
from tests.test_feature_flag_rules_v2_group_evaluation import _group_result, _group_type
from tests.test_feature_flag_rules_v2_local_evaluation import _json, _local_result, _read_context

SUITE = "feature_flags_local_evaluation_v2"
V1 = "feature_flags_local_evaluation_v1"
V2 = "feature_flags_local_evaluation_v2"
PAYLOADS = "feature_flag_payloads"
REASONS = "feature_flags_unresolved_reasons_v1"
JSON_GROUP_KEYS = "feature_flags_json_group_keys_v1"
PATH = "/flags/definitions"


def _names(capabilities, sdk_type="server") -> set:
    return {name for name, _ in ContractTestSuite(SUITE, ContractExecutor()).collect_tests(sdk_type, capabilities)}


def _schema(name):
    # Resolve the contract's cross-schema references offline, from the package itself.
    schemas = [
        flags_v4._load(str(path.relative_to(flags_v4.contract_root())))
        for path in sorted((flags_v4.contract_root() / "schemas").glob("*.json"))
    ]
    registry = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in schemas)
    return Draft202012Validator(flags_v4._load(f"schemas/{name}"), registry=registry, format_checker=FormatChecker())


# --- Selection ---------------------------------------------------------------


@pytest.mark.parametrize(
    "capabilities", [None, [], [V1], [V2], [V1, PAYLOADS, REASONS], ["feature_flags_local_evaluation"]]
)
def test_the_suite_needs_both_local_evaluation_capabilities(capabilities):
    assert _names(capabilities) == set()


def test_existing_suites_are_unchanged_by_the_new_capability():
    for suite in set(ContractExecutor().get_test_suites()) - {SUITE}:
        tests = ContractTestSuite(suite, ContractExecutor())
        before = {name for name, _ in tests.collect_tests("server", [V1, PAYLOADS, REASONS, "flags_response_v4"])}
        after = {name for name, _ in tests.collect_tests("server", [V1, V2, PAYLOADS, REASONS, "flags_response_v4"])}
        assert before == after, suite


def test_payload_reason_and_json_group_key_tests_need_their_capabilities():
    base = _names([V1, V2])
    with_payloads = _names([V1, V2, PAYLOADS]) - base
    with_reasons = _names([V1, V2, REASONS]) - base
    with_json_group_keys = _names([V1, V2, JSON_GROUP_KEYS]) - base
    assert with_json_group_keys == {
        f"corpus.conclusive_case_with_a_json_group_key[v2_group.key.{name}]"
        for name in ("max_safe_integer", "integral_number", "boolean", "fraction", "unsafe_integer")
    }
    assert with_payloads == {f"feed.v2_entry_payload[{k}]" for k in lev2.case_ids("feed_v2_payloads")} | {
        f"corpus.conclusive_case_payload[{c}]" for c in lev2.case_ids("corpus_payloads")
    }
    assert with_reasons == (
        {f"feed.unsupported_entry_reports_unsupported_definition[{k}]" for k in lev2.case_ids("feed_unsupported")}
        | {f"corpus.inconclusive_case_reports_its_reason[{c}]" for c in lev2.case_ids("corpus_inconclusive")}
        | {
            f"project_timezone.{test}[{c}]"
            for test in (
                "date_without_timezone_reports_missing_context",
                "unresolvable_timezone_reports_missing_context",
                "non_string_timezone_reports_missing_context",
            )
            for c in lev2.case_ids("no_timezone_inconclusive")
        }
    )


def test_every_step_is_a_known_action_and_every_case_resolves():
    actions = get_all_actions()
    capabilities = [V1, V2, PAYLOADS, REASONS, JSON_GROUP_KEYS]
    for name, test in ContractTestSuite(SUITE, ContractExecutor()).collect_tests("server", capabilities):
        for step in test["steps"]:
            assert step["action"] in actions, (name, step["action"])
            params = step.get("params", {})
            assert "{case}" not in json.dumps(params), name
            if "source" in params:
                assert params["source"] in lev2.SOURCES
                case = params.get("case")
                if case is not None:
                    assert case in lev2.case_ids(params["source"]) or params["source"].startswith("feed"), name


# --- Sources and expectations ------------------------------------------------


def test_only_the_json_group_key_source_passes_a_group_key_that_is_not_a_string():
    for source in lev2.SOURCES:
        for case in lev2.case_ids(source):
            strings = [isinstance(key, str) for key in lev2.read(source, case).get("groups", {}).values()]
            assert all(strings) == (source != "corpus_json_group_keys"), (source, case)


def test_feed_sources_partition_the_feed():
    entries = [entry["key"] for entry in lev2._feed()["feed"]["flags"]]
    v1, v2, unsupported = (lev2.case_ids(s) for s in ("feed_v1", "feed_v2", "feed_unsupported"))
    # The group flag is the one entry no source reads; see the next test.
    assert sorted(v1 + v2 + unsupported + ["legacy-workspace-beta"]) == sorted(entries)
    assert set(lev2.case_ids("feed_v2_payloads")) <= set(v2)
    # The two entries contract 10.2.0 added are read anyway: inactive wins, the unknown entry field is ignored.
    assert {"retired-future-rule-type", "future-entry-field"} <= set(v2)
    assert len(unsupported) == 3


def test_feed_v1_leaves_out_a_group_flag_that_the_feed_context_cannot_decide():
    # The feed's context names no group. Whether a version 1 evaluator returns false for a group flag
    # without its group or leaves it unresolved is feature_flags_unusable_group_key_v1, not this suite.
    entry, expectation = lev2._feed_entry("legacy-workspace-beta")
    assert expectation["evaluator"] == "v1" and entry["filters"]["aggregation_group_type_index"] == 0
    assert "groups" not in lev2._feed()["context"]
    assert set(lev2.case_ids("feed_v1")) == {"legacy-banner", "legacy-retired-banner", "legacy-cohort-offer"}


def test_every_mapped_case_is_run_or_has_a_reason():
    reasons = {}
    for case_id, _ in lev2._corpus_cases():
        reasons[case_id] = lev2.black_box_reason(case_id)
    run = {c for c, r in reasons.items() if r is None}
    sources = ("corpus_conclusive", "corpus_json_group_keys", "corpus_inconclusive")
    assert run == {case for source in sources for case in lev2.case_ids(source)}
    assert set(reasons.values()) - {None} <= {
        "white_box",
        "not_applicable",
        "identifier",
        "relative_date",
        "complete_map",
    }
    # Every local corpus case runs, and every parse error does.
    for case_id, corpus in lev2._corpus_cases():
        if (
            corpus.endswith("v2_local_evaluation.json")
            or lev2._corpus_case(case_id)["expected"]["status"] == "parse_error"
        ):
            assert reasons[case_id] is None, case_id


@pytest.mark.parametrize(
    "case_id,reason",
    [
        ("v2_boolean.threshold.p0_equal", "white_box"),
        ("v2_boolean.context.unavailable", None),
        ("v2_boolean.context.unneeded_false_default", None),
    ],
)
def test_black_box_reasons(case_id, reason):
    assert lev2.black_box_reason(case_id) == reason


def test_every_case_with_another_timezone_or_none_runs_unless_it_reads_a_relative_date():
    for case_id, _ in lev2._corpus_cases():
        case = lev2._corpus_case(case_id)
        if case["context"]["timezone"] == "UTC" or case.get("white_box"):
            continue
        relative = any(lev2._RELATIVE_DATE.match(str(p.get("value"))) for p in lev2._predicates(case["config"]))
        expected = "relative_date" if relative and case["context"]["timezone"] is not None else None
        assert lev2.black_box_reason(case_id) == expected, case_id


def test_a_complete_map_missing_a_read_key_is_left_out():
    for case_id, _ in lev2._corpus_cases():
        case = lev2._corpus_case(case_id)
        if lev2.black_box_reason(case_id) is not None or case["expected"]["status"] == "parse_error":
            continue
        context = _read_context(case)
        if context.get("properties_complete") and isinstance(context.get("properties"), dict):
            # $group_key reads the group key, which no map has to hold.
            keys = {p.get("key") for p in lev2._predicates(case["config"])} - {"$group_key"}
            assert keys <= set(context["properties"]), case_id
    group_cases = [case_id for case_id, _ in lev2._corpus_cases() if case_id.startswith("v2_group.")]
    assert {c: r for c in group_cases if (r := lev2.black_box_reason(c))} == {
        "v2_group.key.unknown_group_type": "not_applicable",
        "v2_group.properties.complete_without_key": "complete_map",
    }


def _reason_with(monkeypatch, predicate, *, expected=None, context=None):
    """The black-box reason of a selected case whose one rule has ``predicate``, uncached."""
    case = lev2._corpus_case("v2_boolean.context.unneeded_false_default")
    assert case["context"]["properties"] is None and lev2.black_box_reason(case["id"]) is None
    case["config"]["rules"] = [
        {
            "id": "11111111-1111-4111-8111-111111111111",
            "rule_type": "targeted_release",
            "targeting": {"properties": [predicate]},
            "value": True,
        }
    ]
    case["context"].update(context or {})
    case["expected"] = expected or case["expected"]
    monkeypatch.setattr(lev2, "_corpus_case", lambda case_id: case)
    return lev2.black_box_reason.__wrapped__(case["id"])


@pytest.mark.parametrize(
    "operator,reason",
    [
        ("is_date_after", "relative_date"),
        ("is_date_before", "relative_date"),
        ("is_date_exact", "relative_date"),
        ("exact", None),
        ("icontains", None),
        ("regex", None),
    ],
)
def test_only_a_date_operator_reads_a_relative_date(monkeypatch, operator, reason):
    # "1d" is a relative date only where the operator reads a date; elsewhere it is a plain string.
    predicate = {"key": "signup", "type": "person", "operator": operator, "value": "1d"}
    assert _reason_with(monkeypatch, predicate) == reason
    # Without a timezone the SDK cannot resolve it at any time, so the case runs.
    assert _reason_with(monkeypatch, predicate, context={"timezone": None}) is None


@pytest.mark.parametrize(
    "predicate,context",
    [
        ({"key": "signup", "type": "person", "operator": "is_date_after", "value": "-1d"}, None),
        ({"key": "plan", "type": "person", "operator": "exact", "value": "pro"}, {"properties": {}}),
        ({"key": ["plan"], "type": "person", "operator": "exact", "value": "pro"}, {"properties": {}}),
    ],
    ids=["relative_date", "complete_map", "unhashable_key"],
)
def test_a_parse_error_runs_whatever_its_predicates_would_read(monkeypatch, predicate, context):
    # A closed parser rejects the config before it reads a date or a property.
    expected = {"status": "parse_error", "kind": "malformed"}
    assert _reason_with(monkeypatch, predicate, expected=expected, context=context) is None


@pytest.mark.parametrize("source", ["feed_v2", "corpus_conclusive", "corpus_json_group_keys"])
def test_event_projections_satisfy_the_contract_schemas(source):
    called, exposure = _schema("feature_flag_called_context.schema.json"), _schema(
        "experiment_exposure_properties.schema.json"
    )
    for case in lev2.case_ids(source):
        expected = lev2.expectation(source, case)
        assert not list(called.iter_errors(expected["called"])), case
        assert lev2.called_projection(expected["called"]) == expected["called"]
        if expected["exposure"] is not None:
            assert expected["called"]["$feature_flag_reason_code"] == "experiment_split"
            assert not list(exposure.iter_errors(expected["exposure"])), case
        else:
            assert expected["called"]["$feature_flag_reason_code"] != "experiment_split"


def test_feed_expectations_come_from_the_fixture():
    assert lev2.expectation("feed_v2", "results-per-page") == {
        "key": "results-per-page",
        "local_evaluation": "conclusive",
        "legacy_value": True,
        "legacy_payload": 20,
        "called": {
            "$feature_flag": "results-per-page",
            "$feature_flag_response": True,
            "$feature_flag_config_version": 2,
            "$feature_flag_reason_code": "experiment_split",
            "$feature_flag_rule_id": "11111111-1111-4111-8111-111111111111",
            "$feature_flag_rule_type": "experiment",
            "$feature_flag_variant_key": "control",
        },
        "exposure": {
            "$feature_flag": "results-per-page",
            "$feature_flag_response": True,
            "$feature_flag_variant_key": "control",
            "$feature_flag_rule_id": "11111111-1111-4111-8111-111111111111",
            "locally_evaluated": True,
        },
        "flag_id": 308,
        "flag_version": 5,
    }
    disabled = lev2.expectation("feed_v2", "retired-future-rule-type")
    assert disabled["legacy_value"] is False
    assert disabled["called"] == {
        "$feature_flag": "retired-future-rule-type",
        "$feature_flag_response": False,
        "$feature_flag_config_version": 2,
        "$feature_flag_reason_code": "flag_disabled",
    }
    assert lev2.expectation("feed_unsupported", "future-rule-type") == {
        "key": "future-rule-type",
        "local_evaluation": "inconclusive",
        "unresolved_reason": "unsupported_definition",
    }
    assert lev2.expectation("feed_v1", "legacy-banner") == {"key": "legacy-banner", "local_evaluation": "conclusive"}


def _return_type(source, case):
    config = lev2._expected_and_identity(source, case)[1]["filters"]
    return config.get("return_type") if isinstance(config, dict) else None


def test_payload_sources_hold_every_number_and_object_flag():
    # The legacy payload accessor returns a number or object value, and no payload for a null result,
    # even when the flag's default is a number or an object.
    for payloads, conclusive in (("feed_v2_payloads", "feed_v2"), ("corpus_payloads", "corpus_conclusive")):
        wanted = [c for c in lev2.case_ids(conclusive) if _return_type(conclusive, c) in ("number", "object")]
        assert lev2.case_ids(payloads) == wanted
    assert lev2._corpus_case("v2_local.flag_disabled.number")["config"]["default_value"] == 20
    assert lev2.expectation("corpus_payloads", "v2_local.flag_disabled.number")["legacy_payload"] is None
    assert lev2.expectation("corpus_payloads", "v2_value.number.no_match_null")["legacy_payload"] is None
    # A payload read passes the groups too: the variant of the person has another value.
    assert lev2.expectation("corpus_payloads", "v2_group.assignment.split")["legacy_payload"] == 40


def test_corpus_unresolved_reasons_follow_the_local_outcomes():
    reasons = {
        lev2.expectation("corpus_inconclusive", c)["unresolved_reason"] for c in lev2.case_ids("corpus_inconclusive")
    }
    assert reasons == {"missing_context", "unsupported_definition"}
    assert lev2.expectation("corpus_inconclusive", "v2_local.context.miss_before_missing")["unresolved_reason"] == (
        "missing_context"
    )


def test_corpus_documents_satisfy_the_producer_schema_and_select_the_matching_version():
    schema = _schema("definitions_v2.schema.json")
    for source in ("corpus_conclusive", "corpus_json_group_keys", "corpus_inconclusive"):
        for case in lev2.case_ids(source):
            legacy, v2 = lev2.documents(source, case)
            corpus_case = lev2._corpus_case(case)
            context = corpus_case["context"]
            assert legacy["flags"] == []
            if source != "corpus_inconclusive":
                assert not list(schema.iter_errors(v2)), case
            explicit = context.get("explicit_exact_matching", True)
            assert v2["property_matching_version"] == (2 if explicit else 1)
            assert v2["flags"][0]["active"] is corpus_case["flag"].get("active", True)
            # Both documents name the case's timezone, as the flags service names the project's, or none.
            for document in (legacy, v2):
                assert document.get("timezone") == context["timezone"], case
                assert ("timezone" in document) == (context["timezone"] is not None), case
    assert lev2.documents("corpus_conclusive", "v2_boolean.property.timezone")[1]["timezone"] == "Europe/Oslo"


def test_the_document_without_a_timezone_holds_each_such_case_as_its_own_flag():
    schema = _schema("definitions_v2.schema.json")
    conclusive, inconclusive = lev2.case_ids("no_timezone_conclusive"), lev2.case_ids("no_timezone_inconclusive")
    without = [c for c, _ in lev2._corpus_cases() if lev2._corpus_case(c)["context"]["timezone"] is None]
    assert sorted(conclusive + inconclusive) == sorted(without) and conclusive and inconclusive
    legacy, v2 = lev2.documents("no_timezone_inconclusive")
    assert (legacy, v2) == lev2.documents("no_timezone_conclusive", conclusive[0])
    assert "timezone" not in legacy and "timezone" not in v2 and legacy["flags"] == []
    assert not list(schema.iter_errors(v2))
    keys = [flag["key"] for flag in v2["flags"]]
    ids = [flag["id"] for flag in v2["flags"]]
    assert len(set(keys)) == len(keys) == len(without) and len(set(ids)) == len(ids)
    for source in lev2.NO_TIMEZONE:
        for case in lev2.case_ids(source):
            # A read takes its own case's context, and the expectation names the shared document's flag.
            expected, entry, _ = lev2._expected_and_identity(source, case)
            assert entry in v2["flags"] and expected == lev2._corpus_case(case)["expected"]
            context = lev2._corpus_case(case)["context"]
            assert lev2.read(source, case) == {
                "key": entry["key"],
                "distinct_id": context["identifier"],
                "person_properties": context["properties"],
            }
            assert lev2.expectation(source, case)["key"] == entry["key"]
    first = lev2.expectation("no_timezone_conclusive", conclusive[0])
    assert first["flag_id"] == lev2.NO_TIMEZONE_FLAG_ID + without.index(conclusive[0])
    assert {lev2.expectation("no_timezone_inconclusive", c)["unresolved_reason"] for c in inconclusive} == {
        "missing_context"
    }
    with pytest.raises(ValueError, match="has a timezone"):
        lev2.read("no_timezone_conclusive", "v2_boolean.property.timezone")
    with pytest.raises(ValueError, match="no siblings"):
        lev2.sibling_sources("corpus_conclusive")


def test_timezone_dependent_cases_read_a_date_without_an_offset_in_another_timezone():
    dependent = lev2.case_ids("corpus_timezone_dependent")
    assert dependent == ["v2_boolean.property.timezone", "v2_boolean.property.wall_clock_no_offset"]
    assert lev2.case_ids("corpus_timezone_removed") == dependent
    # A UTC case with naive dates needs a timezone too, but reloading it into UTC changes nothing.
    assert lev2.needs_timezone("v2_boolean.property.date_after")
    assert not lev2.needs_timezone("v2_boolean.property.date_exact")
    # A property that is not a date is read first, and is a no-match in every timezone.
    assert not lev2.needs_timezone("v2_local.context.unknown_timezone_bad_subject")
    assert lev2.needs_timezone("v2_local.context.unknown_timezone_naive_filter")
    for case in dependent:
        with_timezone = lev2.documents("corpus_timezone_dependent", case)
        without = lev2.documents("corpus_timezone_removed", case)
        # Only the feed's timezone differs between the two loads.
        assert with_timezone[1]["timezone"] == lev2._corpus_case(case)["context"]["timezone"] == "Europe/Oslo"
        assert "timezone" not in without[0] and "timezone" not in without[1]
        assert with_timezone[1] == {**without[1], "timezone": "Europe/Oslo"}
        assert lev2.expectation("corpus_timezone_dependent", case) == lev2.expectation("corpus_conclusive", case)
        assert lev2.expectation("corpus_timezone_removed", case) == {
            "key": "example-display-key",
            "local_evaluation": "inconclusive",
            "unresolved_reason": "missing_context",
        }
        assert lev2.fallback_response("corpus_timezone_removed", case)["flags"]
        removed, _, _ = lev2._expected_and_identity("corpus_timezone_removed", case)
        assert removed == lev2.MISSING_CONTEXT and removed is not lev2.MISSING_CONTEXT
    with pytest.raises(ValueError, match="does not depend"):
        lev2.expectation("corpus_timezone_removed", "v2_boolean.property.date_exact")
    with pytest.raises(ValueError, match="conclusive"):
        lev2.fallback_response("corpus_timezone_dependent", dependent[0])


def test_timezone_dependent_cases_reach_their_date_and_decide_otherwise_in_utc():
    # An independent local walk. Without a timezone the evaluation must stop at the date, so the
    # removed-timezone tests may expect a fallback; in UTC the flag must decide differently, so an
    # SDK that keeps the first timezone or assumes UTC fails the reload and 304 tests.
    for case in lev2.case_ids("corpus_timezone_dependent"):
        corpus_case = lev2._corpus_case(case)
        # The walk takes a partial map; a black-box case supplies every key its rules read.
        context = {**corpus_case["context"], "properties_complete": False}

        def walk(zone):
            return _json(_local_result(True, corpus_case["config"], {**context, "timezone": zone}))

        assert walk(context["timezone"]) == _json(corpus_case["expected"]), case
        assert walk(None) == _json(lev2.MISSING_CONTEXT), case
        assert walk("UTC") != walk(context["timezone"]), case


@pytest.mark.parametrize("timezone", ["UTC", "Invalid/Timezone", 5, "", None])
def test_a_timezone_override_is_served_as_it_is_in_both_documents(timezone):
    for source, case in (
        ("corpus_timezone_dependent", "v2_boolean.property.timezone"),
        ("no_timezone_inconclusive", None),
    ):
        base = lev2.documents(source, case)
        legacy, v2 = lev2.documents(source, case, timezone=timezone)
        assert "timezone" in legacy and legacy["timezone"] == v2["timezone"] == timezone
        assert v2 == {**base[1], "timezone": timezone}
    with pytest.raises(ValueError, match="feed's own timezone"):
        lev2.documents("feed_v2", "checkout-copy", timezone=timezone)


def test_the_document_without_a_timezone_needs_one_matching_version(monkeypatch):
    without = lev2._no_timezone_cases()
    monkeypatch.setattr(lev2, "_no_timezone_cases", lambda: [*without, "v2_boolean.property.legacy_exact_setting"])
    with pytest.raises(ValueError, match="explicit_exact_matching value; found .*legacy_exact_setting"):
        lev2.documents("no_timezone_inconclusive")
    monkeypatch.setattr(lev2, "_no_timezone_cases", lambda: [])
    with pytest.raises(ValueError, match="no cases"):
        lev2.documents("no_timezone_inconclusive")


async def test_configure_serves_a_timezone_override_only_when_given():
    state = MockServerState()
    case = "v2_boolean.property.timezone"
    params = {"source": "corpus_timezone_dependent", "case": case}
    for override, served in (
        ({}, "Europe/Oslo"),
        ({"timezone": "Invalid/Timezone"}, "Invalid/Timezone"),
        ({"timezone": None}, None),
    ):
        await ConfigureLocalEvaluationV2DefinitionsAction().execute({**params, **override}, _ctx(state))
        client = MockServer(state).app.test_client()
        for query in ((), (("v", "2"),)):
            document = _get(client, query).get_json()
            assert "timezone" in document and document["timezone"] == served


def test_the_feed_legacy_document_has_only_its_config_version_1_entries():
    legacy, v2 = lev2.documents("feed_unsupported", "future-rule-type")
    assert [e["key"] for e in legacy["flags"]] == [
        entry["key"] for entry, expectation in lev2._feed_entries() if expectation.get("evaluator") == "v1"
    ]
    assert v2 == lev2._feed()["feed"]
    assert {k: v for k, v in legacy.items() if k != "flags"} == {k: v for k, v in v2.items() if k != "flags"}


@pytest.mark.parametrize("source", ["feed_unsupported", "corpus_inconclusive", "no_timezone_inconclusive"])
def test_fallback_responses_satisfy_the_producer_schema_and_differ_from_a_lenient_answer(source):
    schema = _schema("flags_response_v4.schema.json")
    for case in lev2.case_ids(source):
        body = lev2.fallback_response(source, case)
        assert not list(schema.iter_errors(body)), case
        [record] = body["flags"].values()
        config = lev2._expected_and_identity(source, case)[1]["filters"]
        default = config.get("default_value") if isinstance(config, dict) else None
        if isinstance(default, (bool, str)):
            assert record["value"] != default, case
        values = (
            [r.get("value") for r in config.get("rules", []) if isinstance(r, dict)] if isinstance(config, dict) else []
        )
        if isinstance(record["value"], (bool, str)) and record["value"] is not True:
            assert record["value"] not in values, case


GROUP_CASES = [
    (source, case)
    for source in ("corpus_conclusive", "corpus_json_group_keys", "corpus_inconclusive")
    for case in lev2.case_ids(source)
    if "groups" in lev2.read(source, case)
]


@pytest.mark.parametrize("source,case", GROUP_CASES, ids=[case for _, case in GROUP_CASES])
def test_a_group_case_is_decided_by_what_the_suite_serves_and_passes(source, case):
    # An SDK knows only the feed and the read, and takes every property map as partial.
    legacy, v2 = lev2.documents(source, case)
    read = lev2.read(source, case)
    context = {
        "identifier": read["distinct_id"],
        "properties": read["person_properties"],
        "group_type_mapping": v2["group_type_mapping"],
        "groups": read["groups"],
        "group_properties": read["group_properties"],
        "group_properties_complete": False,
    }
    served = {"config": v2["flags"][0]["filters"], "context": context}
    result, _ = _group_result(served)
    if "aggregation_group_type_index" in served["config"] and _group_type(served) is None:
        # The flags service may know a group type that the feed does not name.
        result = {"status": "parse_error", "kind": "unsupported"}
    assert _json(result) == _json(lev2._corpus_case(case)["expected"])
    assert legacy["group_type_mapping"] == v2["group_type_mapping"]


def test_a_conclusive_case_has_no_fallback():
    with pytest.raises(ValueError, match="conclusive"):
        lev2.fallback_response("feed_v2", "layout-preview")


def test_reads_take_the_case_context():
    assert lev2.read("feed_v2", "checkout-copy") == {
        "key": "checkout-copy",
        "distinct_id": "person-example",
        "person_properties": {"plan": "pro"},
    }
    assert lev2.read("feed_unsupported", "future-rule-type", entry="layout-preview")["key"] == "layout-preview"
    assert lev2.read("corpus_conclusive", "v2_boolean.context.unneeded_false_default")["person_properties"] is None
    with pytest.raises(ValueError):
        lev2.read("feed_v2", "no-such-entry")
    with pytest.raises(ValueError):
        lev2.case_ids("readers")


# --- Actions -----------------------------------------------------------------


def _ctx(state=None, **adapter):
    return SimpleNamespace(
        mock_server=state or MockServerState(),
        sdk_adapter=SimpleNamespace(**{k: AsyncMock(**v) for k, v in adapter.items()}),
        last_action_result=None,
    )


def _get(client, query=(), headers=None):
    return client.get(
        PATH,
        query_string=[("token", "phc_test_key"), *query],
        headers={"Authorization": "Bearer phx_test_key", **(headers or {})},
    )


async def test_configure_serves_the_case_documents_by_v():
    ctx = _ctx()
    await ConfigureLocalEvaluationV2DefinitionsAction().execute(
        {"source": "corpus_conclusive", "case": "v2_local.flag_disabled.number", "etag": '"e"'}, ctx
    )
    client = MockServer(ctx.mock_server).app.test_client()
    assert _get(client).get_json()["flags"] == []
    v2 = _get(client, [("v", "2")])
    assert v2.headers["ETag"] == '"e"'
    assert v2.get_json()["flags"][0]["key"] == "example-display-key"
    ctx.mock_server.reset()
    await ConfigureLocalEvaluationV2DefinitionsAction().execute({"source": "feed_v1", "serve_v2": False}, ctx)
    assert _get(client, [("v", "2")]).get_json()["flags"] == lev2.documents("feed_v1")[0]["flags"]


@pytest.mark.parametrize(
    "params,sent",
    [
        ({"mode": "local_only"}, {"only_evaluate_locally": True}),
        ({"mode": "default"}, {"allow_remote_fallback": True}),
    ],
)
async def test_case_reads_send_the_case_context_and_mode(params, sent):
    ctx = _ctx(get_feature_flag={"return_value": {"success": True, "value": "short", "locally_evaluated": True}})
    await GetFeatureFlagForLocalCaseAction().execute({"source": "feed_v2", "case": "checkout-copy", **params}, ctx)
    request = ctx.sdk_adapter.get_feature_flag.await_args.args[0]
    assert (request.key, request.distinct_id, request.person_properties) == (
        "checkout-copy",
        "person-example",
        {"plan": "pro"},
    )
    for field, value in sent.items():
        assert getattr(request, field) is value


async def test_an_inconclusive_case_read_checks_the_unresolved_reason():
    ctx = _ctx(
        get_feature_flag={
            "return_value": {
                "success": False,
                "value": None,
                "locally_evaluated": False,
                "unresolved_reason": "missing_context",
            }
        }
    )
    params = {"source": "feed_unsupported", "case": "future-rule-type", "expect_inconclusive": True}
    await GetFeatureFlagForLocalCaseAction().execute(params, ctx)
    with pytest.raises(AssertionError, match="unsupported_definition"):
        await GetFeatureFlagForLocalCaseAction().execute({**params, "check_unresolved_reason": True}, ctx)
    with pytest.raises(ValueError):
        await GetFeatureFlagForLocalCaseAction().execute({**params, "mode": "default"}, ctx)


@pytest.mark.parametrize("value,passes", [(True, True), (1, False), ("true", False), (None, False)])
async def test_value_assertion_is_type_strict(value, passes):
    ctx = _ctx()
    ctx.last_action_result = {"success": True, "value": value}
    action = AssertLocalCaseValueAction().execute({"source": "feed_v2", "case": "search-ranking"}, ctx)
    if passes:
        await action
    else:
        with pytest.raises(AssertionError):
            await action


async def test_value_assertion_reads_the_fallback_and_refuses_an_unstated_value():
    ctx = _ctx()
    ctx.last_action_result = {"success": True, "value": "remote-fallback"}
    await AssertLocalCaseValueAction().execute(
        {"source": "feed_unsupported", "case": "future-rule-field", "fallback": True}, ctx
    )
    with pytest.raises(ValueError, match="no value"):
        await AssertLocalCaseValueAction().execute({"source": "feed_v1", "case": "legacy-banner"}, ctx)
    ctx.last_action_result = {"success": False, "value": True}
    with pytest.raises(AssertionError, match="success"):
        await AssertLocalCaseValueAction().execute({"source": "feed_v2", "case": "layout-preview"}, ctx)


async def test_payload_assertion_requires_no_flags_request():
    state = MockServerState()
    ctx = _ctx(state)
    ctx.last_action_result = {"success": True, "value": {"boost": 1.5, "model": "semantic"}}
    await AssertLocalCasePayloadAction().execute({"source": "feed_v2_payloads", "case": "search-ranking"}, ctx)
    state.record_request("POST", "/flags/", {}, {"v": "4"}, b"{}")
    with pytest.raises(AssertionError, match="/flags"):
        await AssertLocalCasePayloadAction().execute({"source": "feed_v2_payloads", "case": "search-ranking"}, ctx)


async def test_fallback_response_is_queued_for_flags_only():
    ctx = _ctx()
    await ConfigureLocalEvaluationV2FallbackResponseAction().execute(
        {"source": "corpus_inconclusive", "case": "v2_local.context.miss_before_missing"}, ctx
    )
    client = MockServer(ctx.mock_server).app.test_client()
    assert client.post("/batch", json={"batch": []}).status_code == 200
    body = client.post("/flags/?v=4", json={}).get_json()
    assert body == lev2.fallback_response("corpus_inconclusive", "v2_local.context.miss_before_missing")


def _events(state, *events):
    state.record_request("POST", "/batch", {}, {}, json.dumps({"api_key": "k", "batch": list(events)}).encode())


def _called(expected, **changes):
    properties = {
        **expected["called"],
        "locally_evaluated": True,
        "$feature_flag_id": expected["flag_id"],
        "$feature_flag_version": expected["flag_version"],
        "$lib": "test",
    }
    properties.update(changes)
    return {"event": "$feature_flag_called", "properties": {k: v for k, v in properties.items() if v is not None}}


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"locally_evaluated": False},
        {"$feature_flag_rule_id": "22222222-2222-4222-8222-222222222222"},
        {"$feature_flag_reason": "Matched condition set 1"},
        {"$feature_flag_reason_code": None},
        {"$feature_flag_version": 6},
        # Contract 10.0.0 renamed it to $feature_flag_variant_key; the closed projection rejects it.
        {"$feature_flag_variant": "control"},
    ],
)
async def test_event_assertion_checks_the_whole_called_context(change):
    state = MockServerState()
    expected = lev2.expectation("feed_v2", "results-per-page")
    _events(
        state,
        _called(expected, **change),
        {"event": "$experiment_exposure", "properties": {**expected["exposure"], "$lib": "test"}},
    )
    action = AssertLocalCaseEventsAction().execute({"source": "feed_v2", "case": "results-per-page"}, _ctx(state))
    if not change:
        await action
    else:
        with pytest.raises(AssertionError):
            await action


@pytest.mark.parametrize("exposures", [0, 2])
async def test_event_assertion_counts_exposures(exposures):
    state = MockServerState()
    expected = lev2.expectation("feed_v2", "results-per-page")
    _events(
        state, _called(expected), *[{"event": "$experiment_exposure", "properties": expected["exposure"]}] * exposures
    )
    with pytest.raises(AssertionError, match="experiment_exposure"):
        await AssertLocalCaseEventsAction().execute({"source": "feed_v2", "case": "results-per-page"}, _ctx(state))


@pytest.mark.parametrize("event", ["$feature_flag_called", "$experiment_exposure"])
@pytest.mark.parametrize("groups", ["passed", {"organization": "org-other"}, {}, None])
async def test_event_assertion_checks_the_groups_that_the_read_passed(event, groups):
    params = {"source": "corpus_conclusive", "case": "v2_group.assignment.split"}
    expected, passed = lev2.expectation(**params), lev2.read(**params)["groups"]
    called, exposure = _called(expected), {"event": "$experiment_exposure", "properties": dict(expected["exposure"])}
    for captured in (called, exposure):
        captured["properties"]["$groups"] = groups if captured["event"] == event and groups != "passed" else passed
    state = MockServerState()
    _events(state, called, exposure)
    action = AssertLocalCaseEventsAction().execute(params, _ctx(state))
    if groups == "passed":
        await action
    else:
        with pytest.raises(AssertionError, match=f"\\{event} \\$groups"):
            await action


async def test_event_assertion_refuses_an_exposure_without_a_split():
    state = MockServerState()
    expected = lev2.expectation("feed_v2", "layout-preview")
    _events(
        state, _called(expected), {"event": "$experiment_exposure", "properties": {"$feature_flag": "layout-preview"}}
    )
    with pytest.raises(AssertionError, match="no \\$experiment_exposure"):
        await AssertLocalCaseEventsAction().execute({"source": "feed_v2", "case": "layout-preview"}, _ctx(state))


@pytest.mark.parametrize("case", ["seasonal-theme", "results-per-page"])
@pytest.mark.parametrize(
    "stray",
    [
        # An exposure with a seed and no flag key.
        {"event": "$experiment_exposure", "properties": {"$feature_flag_variant_key": "control", "seed": "s"}},
        {"event": "$experiment_exposure", "properties": {"$feature_flag": "layout-preview"}},
        {"event": "$experiment_exposure"},
        {"event": "$feature_flag_called", "properties": {"$feature_flag_response": False}},
        {"event": "$feature_flag_called", "properties": {"$feature_flag": "layout-preview"}},
    ],
)
async def test_event_assertion_refuses_a_flag_event_without_the_read_flag_key(case, stray):
    # The test reads one flag, so every flag event in the window must name it.
    state = MockServerState()
    expected = lev2.expectation("feed_v2", case)
    exposure = [{"event": "$experiment_exposure", "properties": expected["exposure"]}] if expected["exposure"] else []
    _events(state, _called(expected), *exposure, stray)
    with pytest.raises(AssertionError, match="\\$feature_flag"):
        await AssertLocalCaseEventsAction().execute({"source": "feed_v2", "case": case}, _ctx(state))


@pytest.mark.parametrize(
    "queries,passes",
    [
        ([[("v", "2")]], True),
        ([[("v", "2")], [("v", "2")]], True),
        ([], False),
        ([[("v", "2")], []], False),
        ([[("v", "1")]], False),
        ([[("v", "2"), ("v", "2")]], False),
    ],
)
async def test_definitions_query_assertion_reads_every_request(queries, passes):
    state = MockServerState()
    client = MockServer(state).app.test_client()
    for query in queries:
        _get(client, query)
    action = AssertDefinitionsRequestQueryAction().execute({"param": "v", "expected": "2"}, _ctx(state))
    if passes:
        await action
    else:
        with pytest.raises(AssertionError):
            await action


async def test_last_definitions_request_assertion():
    state = MockServerState()
    state.set_v2_definitions({"flags": []}, etag='"e"')
    client = MockServer(state).app.test_client()
    _get(client, [("v", "2")])
    _get(client, [("v", "2")], {"If-None-Match": '"e"'})
    await AssertLastDefinitionsRequestAction().execute({"status": 304, "if_none_match": '"e"'}, _ctx(state))
    with pytest.raises(AssertionError, match="status"):
        await AssertLastDefinitionsRequestAction().execute({"status": 200}, _ctx(state))
    with pytest.raises(AssertionError, match="If-None-Match"):
        await AssertLastDefinitionsRequestAction().execute({"if_none_match": '"other"'}, _ctx(state))


@pytest.mark.parametrize(
    "statuses,passes",
    [
        ([200, 304], True),
        # A poll that sends the ETag it kept gets 304 again.
        ([200, 200, 304, 304, 304], True),
        # Downloaded again after the 304, also when a later poll gets 304.
        ([200, 304, 200], False),
        ([200, 304, 200, 304], False),
        ([200, 304, 401], False),
        ([200, 200], False),
        ([], False),
    ],
)
async def test_definitions_kept_after_304_assertion(statuses, passes):
    state = MockServerState()
    for status in statuses:
        state.record_definition_request(PATH, {}, {"token": "phc_test_key"}).response_status = status
    action = AssertDefinitionsKeptAfter304Action().execute({}, _ctx(state))
    if passes:
        await action
    else:
        with pytest.raises(AssertionError, match="304"):
            await action


@pytest.mark.parametrize("statuses,passes", [([304], True), ([200], False), ([304, 200], False), ([], False)])
async def test_a_not_modified_reload_needs_only_304_answers(statuses, passes):
    state = MockServerState()

    async def reload(timeout_ms):
        for status in statuses:
            request = state.record_definition_request(PATH, {}, {"token": "phc_test_key"})
            request.response_status = status
        return {"success": True, "ready": True}

    ctx = _ctx(state)
    ctx.sdk_adapter.reload_feature_flag_definitions = AsyncMock(side_effect=reload)
    action = ReloadFeatureFlagDefinitionsAction().execute({"expect_not_modified": True}, ctx)
    if passes:
        await action
    else:
        with pytest.raises(AssertionError, match="304"):
            await action


async def test_siblings_assertion_allows_an_earlier_fallback_but_not_a_new_one():
    state = MockServerState()
    state.record_request("POST", "/flags/", {}, {"v": "4"}, b"{}")

    async def local(request):
        expected = lev2.expectation("feed_v2" if request.key in lev2.case_ids("feed_v2") else "feed_v1", request.key)
        return {"success": True, "value": expected.get("legacy_value", True), "locally_evaluated": True}

    ctx = _ctx(state)
    ctx.sdk_adapter.get_feature_flag = AsyncMock(side_effect=local)
    params = {"source": "feed_unsupported", "case": "future-rule-type"}
    await AssertFeedSiblingsEvaluateLocallyAction().execute(params, ctx)
    keys = [call.args[0].key for call in ctx.sdk_adapter.get_feature_flag.await_args_list]
    assert keys == lev2.case_ids("feed_v1") + lev2.case_ids("feed_v2")

    async def escapes(request):
        state.record_request("POST", "/flags/", {}, {"v": "4"}, b"{}")
        return await local(request)

    ctx.sdk_adapter.get_feature_flag = AsyncMock(side_effect=escapes)
    with pytest.raises(AssertionError, match="/flags"):
        await AssertFeedSiblingsEvaluateLocallyAction().execute(params, ctx)

    async def wrong(request):
        return {"success": True, "value": "wrong", "locally_evaluated": True}

    ctx.sdk_adapter.get_feature_flag = AsyncMock(side_effect=wrong)
    with pytest.raises(AssertionError, match="legacy value"):
        await AssertFeedSiblingsEvaluateLocallyAction().execute(params, ctx)


async def test_siblings_of_a_date_without_a_timezone_are_the_cases_that_decide():
    conclusive = lev2.case_ids("no_timezone_conclusive")
    keys = {lev2.read("no_timezone_conclusive", case)["key"]: case for case in conclusive}

    async def local(request):
        expected = lev2.expectation("no_timezone_conclusive", keys[request.key])
        return {"success": True, "value": expected["legacy_value"], "locally_evaluated": True}

    ctx = _ctx()
    ctx.sdk_adapter.get_feature_flag = AsyncMock(side_effect=local)
    case = lev2.case_ids("no_timezone_inconclusive")[0]
    await AssertFeedSiblingsEvaluateLocallyAction().execute({"source": "no_timezone_inconclusive", "case": case}, ctx)
    requests = [call.args[0] for call in ctx.sdk_adapter.get_feature_flag.await_args_list]
    assert [r.key for r in requests] == list(keys)
    # Each sibling is read with its own case's properties.
    assert [r.person_properties for r in requests] == [
        lev2._corpus_case(c)["context"]["properties"] for c in conclusive
    ]
    assert all(r.only_evaluate_locally for r in requests)


@pytest.mark.parametrize(
    "change",
    [
        # Capture fields outside the projection.
        {"$feature_flag_id": 308, "$feature_flag_version": 5, "$feature_flag_request_id": "request", "$lib": "test"},
        # What the closed exposure rejects: the call's attribution, the source marker, the renamed variant.
        {"$feature_flag_config_version": 2},
        {"$feature_flag_rule_type": "experiment"},
        {"$feature_flag_reason_code": "experiment_split"},
        {"$experiment_exposure_source": "sdk"},
        {"$feature_flag_experiment_id": 7},
        {"$feature_flag_variant": "control"},
        {"$feature_flag_forced_variant": True},
    ],
)
async def test_event_assertion_checks_the_closed_exposure(change):
    state = MockServerState()
    expected = lev2.expectation("feed_v2", "results-per-page")
    _events(
        state, _called(expected), {"event": "$experiment_exposure", "properties": {**expected["exposure"], **change}}
    )
    action = AssertLocalCaseEventsAction().execute({"source": "feed_v2", "case": "results-per-page"}, _ctx(state))
    if "$lib" in change:
        await action
    else:
        with pytest.raises(AssertionError, match="experiment_exposure properties"):
            await action


@pytest.mark.parametrize(
    "event,change",
    [
        ("$feature_flag_called", {"properties": {"diagnostic": [None, {"rule": {"seed": "results-per-page-test"}}]}}),
        ("$feature_flag_called", {"properties": {"$feature_flag_assignment_seed": "results-per-page-test"}}),
        ("$feature_flag_called", {"properties": {"$set": {"plan": {"holdoutSeed": "invented"}}}}),
        ("$feature_flag_called", {"seed": "results-per-page-test"}),
        ("$experiment_exposure", {"properties": {"variantSeed": "results-per-page-test"}}),
    ],
)
async def test_event_assertion_refuses_an_assignment_seed_anywhere_in_an_event(event, change):
    state = MockServerState()
    expected = lev2.expectation("feed_v2", "results-per-page")
    events = {"$feature_flag_called": _called(expected), "$experiment_exposure": {"properties": expected["exposure"]}}
    events["$experiment_exposure"]["event"] = "$experiment_exposure"
    target = events[event]
    target.update({k: v for k, v in change.items() if k != "properties"})
    target["properties"] = {**target["properties"], **change.get("properties", {})}
    _events(state, *events.values())
    with pytest.raises(AssertionError, match="assignment seed"):
        await AssertLocalCaseEventsAction().execute({"source": "feed_v2", "case": "results-per-page"}, _ctx(state))


async def test_event_assertion_allows_customer_keys_named_seed():
    # The immediate keys of $groups, $set and $set_once are customer-chosen names.
    state = MockServerState()
    expected = lev2.expectation("feed_v2", "results-per-page")
    named = {"$groups": {"seed": "garden"}, "$set": {"seed": 1}, "$set_once": {"seed": True}}
    _events(
        state,
        _called(expected, **named),
        {"event": "$experiment_exposure", "properties": {**expected["exposure"], **named}},
    )
    await AssertLocalCaseEventsAction().execute({"source": "feed_v2", "case": "results-per-page"}, _ctx(state))


async def test_configure_without_v2_removes_an_earlier_v2_document():
    ctx = _ctx()
    await ConfigureLocalEvaluationV2DefinitionsAction().execute({"source": "feed_v2", "etag": '"v2"'}, ctx)
    await ConfigureLocalEvaluationV2DefinitionsAction().execute({"source": "feed_v1", "serve_v2": False}, ctx)
    response = _get(MockServer(ctx.mock_server).app.test_client(), [("v", "2")])
    legacy, _ = lev2.documents("feed_v1")
    assert response.get_json()["flags"] == legacy["flags"]
    assert "ETag" not in response.headers


class _EtagAwareSdk:
    """A local evaluation SDK that sends the ETag it holds on every definitions request.

    ``load_at_init`` loads at initialization too. ``drops_v2_on_polls`` sends v=2 on the first
    request only. ``drops_definitions_on_304`` clears its definitions and ETag on a 304, so the
    next getter downloads them again, as an SDK that loads in the getter when it holds none.
    """

    def __init__(self, state, *, load_at_init, drops_v2_on_polls=False, drops_definitions_on_304=False):
        self._client = MockServer(state).app.test_client()
        self._load_at_init, self._drops_v2_on_polls = load_at_init, drops_v2_on_polls
        self._drops_definitions_on_304 = drops_definitions_on_304
        self._etag, self._flags, self._requests = None, None, 0

    async def reset(self):
        self._etag, self._flags, self._requests = None, None, 0

    async def init(self, request):
        if self._load_at_init:
            self._load()
        return {"success": True}

    async def reload_feature_flag_definitions(self, timeout_ms):
        self._load()
        return {"success": True, "ready": True}

    async def get_feature_flag(self, request):
        if self._flags is None:
            self._load()
        return {"success": True, "value": request.key in (self._flags or set()), "locally_evaluated": True}

    def _load(self):
        v2 = [("v", "2")] if self._requests == 0 or not self._drops_v2_on_polls else []
        headers = {"Authorization": "Bearer phx_test_key", **({"If-None-Match": self._etag} if self._etag else {})}
        response = self._client.get(PATH, query_string=[("token", "phc_test_key"), *v2], headers=headers)
        self._requests += 1
        if response.status_code == 200:
            self._flags = {flag["key"] for flag in response.get_json()["flags"]}
            self._etag = response.headers.get("ETag")
        elif response.status_code == 304 and self._drops_definitions_on_304:
            self._etag, self._flags = None, None


async def _run_suite_test(name, sdk, state):
    tests = dict(ContractTestSuite(SUITE, ContractExecutor()).collect_tests("server", [V1, V2]))
    await ContractExecutor().run_test(tests[name], HarnessContext(sdk, state, "http://mock.invalid"))


@pytest.mark.parametrize("load_at_init", [False, True])
async def test_the_conditional_reload_test_passes_whether_or_not_init_loads(load_at_init):
    state = MockServerState()
    sdk = _EtagAwareSdk(state, load_at_init=load_at_init)
    await _run_suite_test("definitions_request.conditional_reload_keeps_v2", sdk, state)
    assert [r.response_status for r in state.get_definition_requests()][-1] == 304


@pytest.mark.parametrize("load_at_init", [False, True])
async def test_the_conditional_reload_test_fails_an_sdk_that_drops_v2_on_polls(load_at_init):
    state = MockServerState()
    sdk = _EtagAwareSdk(state, load_at_init=load_at_init, drops_v2_on_polls=True)
    with pytest.raises(AssertionError):
        await _run_suite_test("definitions_request.conditional_reload_keeps_v2", sdk, state)


@pytest.mark.parametrize("load_at_init", [False, True])
async def test_the_conditional_reload_test_fails_an_sdk_that_downloads_again_after_304(load_at_init):
    # The getter after the 304 finds no definitions and downloads them again: 200, 304, 200.
    state = MockServerState()
    sdk = _EtagAwareSdk(state, load_at_init=load_at_init, drops_definitions_on_304=True)
    with pytest.raises(AssertionError, match="304"):
        await _run_suite_test("definitions_request.conditional_reload_keeps_v2", sdk, state)
    assert [r.response_status for r in state.get_definition_requests()][-2:] == [304, 200]
