"""Opt-in definition polling schedule: suite gating, the /init fields and the polling assertion."""

import time
from types import SimpleNamespace
from unittest import mock

import pytest

from posthog_test_harness.actions import AssertDefinitionPollingAction, AssertNoDefinitionPollingAction, InitAction
from posthog_test_harness.contract import ContractExecutor
from posthog_test_harness.mock_server.state import MockServerState
from posthog_test_harness.sdk_adapter.client import _init_payload
from posthog_test_harness.tests.suites.contract_suite import ContractTestSuite
from posthog_test_harness.types import InitRequest

SUITE = "feature_flags_definition_polling"
LOCAL = "feature_flags_local_evaluation_v1"
POLLING = "feature_flags_definition_polling_v1"
NEGATIVE = "feature_flags_definition_polling_negative_interval_v1"


def _collect(capabilities):
    return dict(ContractTestSuite(SUITE, ContractExecutor()).collect_tests(capabilities=capabilities))


@pytest.mark.parametrize("capabilities", [None, [], [LOCAL], [POLLING]])
def test_suite_requires_both_capabilities(capabilities):
    assert _collect(capabilities) == {}
    assert _collect([LOCAL, POLLING])


def test_negative_interval_case_requires_its_own_capability():
    negative = "polling_interval.negative_interval_polls_every_5_seconds"
    without = _collect([LOCAL, POLLING])
    assert negative not in without
    assert "polling_interval.interval_below_minimum_polls_every_5_seconds" in without
    assert negative in _collect([LOCAL, POLLING, NEGATIVE])


def test_only_this_suite_sends_the_polling_fields():
    for name, definition in ContractExecutor().get_test_suites().items():
        if name == SUITE:
            continue
        for category in definition.get("categories", {}).values():
            for test in category.get("tests", []):
                for step in test.get("steps", []):
                    params = step.get("params", {})
                    assert "feature_flags_polling_interval_ms" not in params
                    assert "feature_flags_polling_default" not in params


def test_init_request_keeps_existing_positional_arguments():
    request = InitRequest("phc", "http://mock", None, None, None, None, None, None, None, {"tier": "pro"}, {"a": 1})
    assert request.super_properties == {"tier": "pro"}
    assert request.before_send == {"a": 1}
    assert request.feature_flags_polling_interval_ms is None
    assert request.feature_flags_polling_default is None


def test_mock_server_records_monotonic_arrival_times():
    state = MockServerState()
    with (
        mock.patch("time.time", side_effect=[1_000_000.0, 0.0]),
        mock.patch("time.monotonic", side_effect=[10.0, 15.0]),
    ):
        state.record_definition_request("/flags/definitions", {}, {"token": "phc_test_key"})
        state.record_definition_request("/flags/definitions", {}, {"token": "phc_test_key"})
    first, second = state.get_definition_requests()
    # The wall clock went back 1,000,000 seconds; the gap still comes from the monotonic clock.
    assert second.monotonic_ms - first.monotonic_ms == 5000


def test_init_payload_sends_polling_fields_only_when_set():
    base = InitRequest(api_key="phc", host="http://mock")
    assert "feature_flags_polling_interval_ms" not in _init_payload(base)
    assert "feature_flags_polling_default" not in _init_payload(base)
    payload = _init_payload(
        InitRequest(
            api_key="phc", host="http://mock", feature_flags_polling_interval_ms=0, feature_flags_polling_default=True
        )
    )
    assert payload["feature_flags_polling_interval_ms"] == 0
    assert payload["feature_flags_polling_default"] is True


async def test_init_action_forwards_polling_fields():
    captured = {}

    async def init(request):
        captured["request"] = request
        return {"success": True}

    ctx = SimpleNamespace(sdk_adapter=SimpleNamespace(init=init), mock_server_url="http://mock")
    await InitAction().execute({"feature_flags_polling_interval_ms": 1000, "feature_flags_polling_default": True}, ctx)
    assert captured["request"].feature_flags_polling_interval_ms == 1000
    assert captured["request"].feature_flags_polling_default is True


class _FakeServer:
    """Definitions requests that arrive at the given offsets after the test starts."""

    def __init__(self, offsets_ms, statuses=None):
        self.start_ms = time.monotonic() * 1000
        self.offsets_ms = offsets_ms
        self.statuses = statuses or [200] * len(offsets_ms)

    def get_definition_requests(self):
        now_ms = time.monotonic() * 1000
        return [
            SimpleNamespace(monotonic_ms=self.start_ms + offset, response_status=status)
            for offset, status in zip(self.offsets_ms, self.statuses)
            if self.start_ms + offset <= now_ms
        ]


def _ctx(offsets_ms, statuses=None):
    return SimpleNamespace(mock_server=_FakeServer(offsets_ms, statuses))


async def test_accepts_polls_at_the_interval():
    await AssertDefinitionPollingAction().execute(
        {"interval_ms": 200, "polls": 2, "early_tolerance_ms": 20, "tolerance_ms": 80}, _ctx([0, 200, 400])
    )


async def test_rejects_a_poll_before_the_interval():
    with pytest.raises(AssertionError, match="got a 100ms gap"):
        await AssertDefinitionPollingAction().execute(
            {"interval_ms": 300, "early_tolerance_ms": 20, "tolerance_ms": 80}, _ctx([0, 100])
        )


async def test_rejects_a_later_poll_that_breaks_the_interval():
    with pytest.raises(AssertionError, match="got a 50ms gap"):
        await AssertDefinitionPollingAction().execute(
            {"interval_ms": 200, "polls": 2, "early_tolerance_ms": 20, "tolerance_ms": 80}, _ctx([0, 200, 250])
        )


async def test_rejects_a_gap_longer_than_the_interval_within_the_deadline():
    # Two polls by the 560ms deadline, but the second one came 300ms after the first.
    with pytest.raises(AssertionError, match="got a 300ms gap"):
        await AssertDefinitionPollingAction().execute(
            {"interval_ms": 200, "polls": 2, "early_tolerance_ms": 20, "tolerance_ms": 80}, _ctx([0, 200, 500])
        )


async def test_rejects_a_consistent_schedule_just_under_the_interval():
    # An SDK that clamps to 4s instead of 5s polls consistently but too early.
    with pytest.raises(AssertionError, match="got a 160ms gap"):
        await AssertDefinitionPollingAction().execute(
            {"interval_ms": 200, "polls": 2, "early_tolerance_ms": 20, "tolerance_ms": 80}, _ctx([0, 160, 320])
        )


def test_default_tolerance_rejects_a_4_second_schedule_for_the_5_second_floor():
    with pytest.raises(AssertionError, match="got a 4000ms gap"):
        AssertDefinitionPollingAction._check_gaps([0, 4000, 8000], 5000, 250, 1500)
    AssertDefinitionPollingAction._check_gaps([0, 4900, 10100], 5000, 250, 1500)


async def test_rejects_a_duplicate_poll_seen_with_the_last_expected_one():
    # All requests already arrived, so the duplicate is observed together with the final expected poll.
    with pytest.raises(AssertionError, match="got a 1ms gap"):
        await AssertDefinitionPollingAction().execute(
            {"interval_ms": 200, "polls": 2, "early_tolerance_ms": 20, "tolerance_ms": 80},
            _ctx([-401, -201, -1, 0]),
        )


async def test_rejects_a_missing_poll():
    with pytest.raises(AssertionError, match="Expected 1 definitions poll"):
        await AssertDefinitionPollingAction().execute(
            {"interval_ms": 100, "early_tolerance_ms": 20, "tolerance_ms": 50}, _ctx([0])
        )


async def test_times_the_schedule_from_the_initial_load():
    # The initial load happened before the assertion started; the poll lands on schedule from it.
    ctx = _ctx([-150, 50])
    await AssertDefinitionPollingAction().execute(
        {"interval_ms": 200, "early_tolerance_ms": 20, "tolerance_ms": 50}, ctx
    )


async def test_disabled_polling_accepts_no_poll():
    await AssertNoDefinitionPollingAction().execute({"quiet_ms": 200}, _ctx([0]))


async def test_disabled_polling_rejects_any_poll():
    with pytest.raises(AssertionError, match="Expected no definitions poll"):
        await AssertNoDefinitionPollingAction().execute({"quiet_ms": 400}, _ctx([0, 200]))


async def test_rejects_a_failed_initial_load():
    with pytest.raises(AssertionError, match="answered with 401, not 200"):
        await AssertNoDefinitionPollingAction().execute({"quiet_ms": 100}, _ctx([0], [401]))


async def test_rejects_a_failed_poll():
    with pytest.raises(AssertionError, match="poll was answered with 401"):
        await AssertDefinitionPollingAction().execute(
            {"interval_ms": 200, "early_tolerance_ms": 20, "tolerance_ms": 80}, _ctx([0, 200], [200, 401])
        )


async def test_accepts_a_not_modified_poll():
    await AssertDefinitionPollingAction().execute(
        {"interval_ms": 200, "early_tolerance_ms": 20, "tolerance_ms": 80}, _ctx([0, 200], [200, 304])
    )


async def test_requires_the_initial_load():
    with pytest.raises(AssertionError, match="did not load flag definitions"):
        await AssertNoDefinitionPollingAction().execute({"quiet_ms": 100, "initial_load_timeout_ms": 100}, _ctx([]))


async def test_polling_assertion_requires_an_interval():
    with pytest.raises(KeyError, match="interval_ms"):
        await AssertDefinitionPollingAction().execute({"quiet_ms": 100}, _ctx([0]))


async def test_disabled_polling_rejects_a_failed_manual_reload():
    with pytest.raises(AssertionError, match="manual definitions reload was answered with 401"):
        await AssertNoDefinitionPollingAction().execute(
            {"quiet_ms": 100, "allowed_requests": 2}, _ctx([-50, 0], [200, 401])
        )


async def test_disabled_polling_accepts_a_not_modified_manual_reload():
    await AssertNoDefinitionPollingAction().execute(
        {"quiet_ms": 100, "allowed_requests": 2}, _ctx([-50, 0], [200, 304])
    )


def test_disabled_case_checks_a_full_quiet_window_without_a_reload():
    # Zero must disable polling on its own, not only once a manual reload cancels a poller.
    steps = _collect([LOCAL, POLLING])["polling_interval.zero_disables_polling"]["steps"]
    assert [s["action"] for s in steps] == ["init", "assert_no_definition_polling"]
    assert steps[-1]["params"]["quiet_ms"] > 30000 + 1500


def test_reload_case_waits_for_the_initial_load_before_reloading():
    steps = _collect([LOCAL, POLLING])["polling_interval.zero_disables_polling_after_a_manual_reload"]["steps"]
    checks = [s["params"] for s in steps if s["action"] == "assert_no_definition_polling"]
    assert checks[0]["quiet_ms"] > 0


async def test_no_polling_assertion_requires_quiet_ms():
    with pytest.raises(KeyError, match="quiet_ms"):
        await AssertNoDefinitionPollingAction().execute({"interval_ms": 100}, _ctx([0]))


def test_cases_tell_the_minimum_apart_from_the_default_and_a_custom_interval():
    tests = _collect([LOCAL, POLLING, NEGATIVE])
    # The last polling assertion of each case holds the schedule it checks.
    params = {
        name.split(".")[-1]: [
            s["params"]
            for s in t["steps"]
            if s["action"] in ("assert_definition_polling", "assert_no_definition_polling")
        ][-1]
        for name, t in tests.items()
    }
    floor = params["interval_below_minimum_polls_every_5_seconds"]
    assert params["negative_interval_polls_every_5_seconds"] == floor
    custom = params["interval_at_or_above_minimum_is_used_as_given"]
    disabled = params["zero_disables_polling"]
    default_tolerance = 1500
    assert floor["polls"] >= 2
    assert custom["polls"] >= 2
    assert params["omitted_interval_polls_every_30_seconds"]["polls"] >= 2
    # A 6s schedule must not pass for the 5s floor.
    assert floor["interval_ms"] + floor["tolerance_ms"] < 6000
    assert custom["interval_ms"] - default_tolerance > 5000 + default_tolerance
    assert disabled["quiet_ms"] > 30000 + default_tolerance


@pytest.mark.asyncio
async def test_sequential_reset_drops_definitions_requests_sent_during_adapter_reset():
    from posthog_test_harness.tests.context import TestContext

    state = MockServerState()

    class _DrainingAdapter:
        async def reset(self):
            # The previous test's SDK polls once more while /reset shuts it down.
            state.record_definition_request("/flags/definitions", {}, {"token": "phc_test_key"})
            return {"success": True}

    ctx = TestContext(_DrainingAdapter(), state, "http://mock")
    await ctx.reset()
    assert state.get_definition_requests() == []


def test_disabled_case_reloads_before_the_quiet_window():
    test = _collect([LOCAL, POLLING])["polling_interval.zero_disables_polling_after_a_manual_reload"]
    actions = [s["action"] for s in test["steps"]]
    assert actions == [
        "init",
        "assert_no_definition_polling",
        "reload_feature_flag_definitions",
        "assert_no_definition_polling",
    ]
    quiet_window = test["steps"][-1]["params"]
    assert quiet_window["allowed_requests"] == 2
    assert quiet_window["quiet_ms"] > 30000


async def test_disabled_polling_starts_the_quiet_window_at_the_reload():
    # The initial load, then a manual reload that already finished; nothing after it.
    await AssertNoDefinitionPollingAction().execute({"quiet_ms": 200, "allowed_requests": 2}, _ctx([-50, 0]))


async def test_disabled_polling_rejects_a_reload_that_starts_the_poller():
    # The disabled case scaled down: the initial load, a manual reload that already finished,
    # then a poll every 5s (here 100ms) inside the 33s (here 330ms) quiet window.
    ctx = _ctx([-50, 0, 100, 200, 300])
    with pytest.raises(AssertionError, match="Expected no definitions poll after the last expected request"):
        await AssertNoDefinitionPollingAction().execute({"quiet_ms": 330, "allowed_requests": 2}, ctx)


async def test_disabled_polling_requires_the_allowed_requests():
    with pytest.raises(AssertionError, match="Expected 2 definitions requests before the quiet window, got 1"):
        await AssertNoDefinitionPollingAction().execute({"quiet_ms": 100, "allowed_requests": 2}, _ctx([0]))
