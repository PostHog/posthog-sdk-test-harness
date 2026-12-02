"""Opt-in device-id bucketing: suite gating, contents and the device_id adapter param."""

import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from posthog_test_harness.actions import GetFeatureFlagAction
from posthog_test_harness.contract import ContractExecutor
from posthog_test_harness.mock_server.state import MockServerState
from posthog_test_harness.sdk_adapter.client import SDKAdapterClient
from posthog_test_harness.tests.suites.contract_suite import ContractTestSuite
from posthog_test_harness.types import FeatureFlagRequest

SUITE = "feature_flags_device_bucketing"
LOCAL = "feature_flags_local_evaluation_v1"
DEVICE = "feature_flags_device_bucketing_v1"
MIXED = "feature_flags_device_bucketing_mixed_conditions_v1"
REASONS = "feature_flags_unresolved_reasons_v1"
MIXED_TESTS = {
    "mixed_conditions.group_condition_matches_without_device_id",
    "mixed_conditions.person_condition_stays_inconclusive_when_group_condition_does_not_match",
}
REASON_TESTS = {
    "unresolved_reason.missing_device_id_reports_missing_context",
    "unresolved_reason.empty_device_id_reports_missing_context",
}
LONG_SCALE = 0xFFFFFFFFFFFFFFF


def _collect(capabilities):
    return dict(ContractTestSuite(SUITE, ContractExecutor()).collect_tests(capabilities=capabilities))


def _evaluations(test):
    return [s["params"] for s in test["steps"] if s["action"] == "get_feature_flag"]


def _definitions(test):
    return next(
        s["params"]["definitions"] for s in test["steps"] if s["action"] == "configure_local_evaluation_definitions"
    )


def _hash(key, identifier, salt=""):
    digest = hashlib.sha1(f"{key}.{identifier}{salt}".encode()).hexdigest()
    return int(digest[:15], 16) / LONG_SCALE


def _person_rollout(flag):
    # The first condition is the person-aggregated one in every flag of this suite.
    return flag["filters"]["groups"][0]["rollout_percentage"] / 100


@pytest.mark.parametrize("capabilities", [None, [], [LOCAL], [DEVICE], [DEVICE, MIXED, REASONS]])
def test_suite_requires_both_capabilities(capabilities):
    assert _collect(capabilities) == {}
    assert _collect([LOCAL, DEVICE])


def test_optional_cases_require_their_own_capability():
    base = set(_collect([LOCAL, DEVICE]))
    assert set(_collect([LOCAL, DEVICE, MIXED])) - base == MIXED_TESTS
    assert set(_collect([LOCAL, DEVICE, REASONS])) - base == REASON_TESTS


def test_every_flag_is_device_bucketed_and_only_this_suite_sends_device_id():
    for name, test in _collect([LOCAL, DEVICE, MIXED, REASONS]).items():
        assert all(f["bucketing_identifier"] == "device_id" for f in _definitions(test)["flags"]), name
    for name, definition in ContractExecutor().get_test_suites().items():
        if name == SUITE:
            continue
        for category in definition.get("categories", {}).values():
            for test in category.get("tests", []):
                for step in test.get("steps", []):
                    assert "device_id" not in step.get("params", {}), (name, test["name"])


def test_missing_device_cases_would_fail_an_sdk_that_falls_back():
    """Each inconclusive person read must get a definite answer from the distinct id and from ""."""
    checked = 0
    for name, test in _collect([LOCAL, DEVICE, MIXED, REASONS]).items():
        flags = {f["key"]: f for f in _definitions(test)["flags"]}
        for evaluation in _evaluations(test):
            if evaluation.get("device_id") or not (
                evaluation.get("expect_inconclusive") or evaluation.get("allow_remote_fallback")
            ):
                continue
            flag = flags[evaluation["key"]]
            if flag["filters"].get("multivariate"):
                # A variant split always gives a value, whatever identifier is hashed.
                assert _person_rollout(flag) == 1, name
            else:
                rollout = _person_rollout(flag)
                for identifier in (evaluation["distinct_id"], ""):
                    assert abs(_hash(flag["key"], identifier) - rollout) > 0.05, (name, identifier)
            checked += 1
    assert checked == 9


def test_device_cases_hash_the_expected_identifier():
    tests = _collect([LOCAL, DEVICE])
    rollout = tests["device_id_supplied.device_id_decides_partial_rollout"]
    values = [s["params"]["expected"] for s in rollout["steps"] if s["action"] == "assert_action_result"]
    reads = _evaluations(rollout)
    assert values == [_hash("device-rollout", e["device_id"]) <= 0.5 for e in reads] == [True, False]
    # The distinct id would give the opposite answer each time.
    assert [_hash("device-rollout", e["distinct_id"]) <= 0.5 for e in reads] == [False, True]

    group = tests["group_flag.group_flag_ignores_device_id"]
    [read] = _evaluations(group)
    assert _hash("device-group", read["groups"]["company"]) <= 0.5 < _hash("device-group", read["device_id"])


def test_fallback_case_expects_the_remote_value():
    test = _collect([LOCAL, DEVICE])["missing_device_id.default_getter_falls_back_without_device_id"]
    local, fallback = _evaluations(test)
    # A local read first, so an adapter that always calls /flags fails the zero count.
    assert local == {**fallback, "device_id": "device-2"}
    assert _hash("device-rollout", "device-2") <= 0.5
    assert fallback == {"key": "device-rollout", "distinct_id": "user-1", "allow_remote_fallback": True}
    # Bucketing on user-1 locally would return false.
    assert _hash("device-rollout", "user-1") > 0.5
    counts = [s["params"]["expected"] for s in test["steps"] if s["action"] == "assert_flags_request_count"]
    assert counts == [0, 1]

    empty = _collect([LOCAL, DEVICE])["missing_device_id.default_getter_falls_back_with_empty_device_id"]
    [read] = _evaluations(empty)
    assert read == {**fallback, "device_id": ""}
    assert _hash("device-rollout", "") <= 0.5
    assert [s["params"]["expected"] for s in empty["steps"] if s["action"] == "assert_flags_request_count"] == [1]


@pytest.mark.parametrize("device_id", ["device-1", ""])
def test_client_sends_device_id_unchanged(device_id):
    request = FeatureFlagRequest(key="k", distinct_id="u", device_id=device_id)
    assert SDKAdapterClient("http://adapter")._feature_flag_payload(request)["device_id"] == device_id


def test_client_omits_device_id_when_unset():
    payload = SDKAdapterClient("http://adapter")._feature_flag_payload(FeatureFlagRequest(key="k", distinct_id="u"))
    assert "device_id" not in payload


@pytest.mark.asyncio
async def test_get_feature_flag_action_forwards_device_id():
    adapter = SimpleNamespace(get_feature_flag=AsyncMock(return_value={"success": True, "value": True}))
    ctx = SimpleNamespace(sdk_adapter=adapter, mock_server=MockServerState())
    await GetFeatureFlagAction().execute({"key": "k", "distinct_id": "u", "device_id": ""}, ctx)
    assert adapter.get_feature_flag.await_args.args[0].device_id == ""
