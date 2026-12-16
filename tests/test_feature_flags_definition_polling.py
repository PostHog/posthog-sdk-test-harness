"""Opt-in definition polling schedule: suite gating, the /init fields and the polling assertion."""

from types import SimpleNamespace

import pytest

from posthog_test_harness.actions import AssertDefinitionPollingAction, InitAction
from posthog_test_harness.contract import ContractExecutor
from posthog_test_harness.sdk_adapter.client import _init_payload
from posthog_test_harness.tests.suites.contract_suite import ContractTestSuite
from posthog_test_harness.types import InitRequest

SUITE = "feature_flags_definition_polling"
LOCAL = "feature_flags_local_evaluation_v1"
POLLING = "feature_flags_definition_polling_v1"


def _collect(capabilities):
    return dict(ContractTestSuite(SUITE, ContractExecutor()).collect_tests(capabilities=capabilities))


@pytest.mark.parametrize("capabilities", [None, [], [LOCAL], [POLLING]])
def test_suite_requires_both_capabilities(capabilities):
    assert _collect(capabilities) == {}
    assert _collect([LOCAL, POLLING])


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
    await InitAction().execute({"feature_flags_polling_interval_ms": 1000}, ctx)
    assert captured["request"].feature_flags_polling_interval_ms == 1000
    assert captured["request"].feature_flags_polling_default is None


class _FakeServer:
    def __init__(self, schedule):
        self.schedule = schedule
        self.start = None

    def get_definition_requests(self):
        import time

        if self.start is None:
            self.start = time.monotonic()
        elapsed_ms = (time.monotonic() - self.start) * 1000
        return [object() for at in self.schedule if at <= elapsed_ms]


async def test_assert_definition_polling_accepts_a_poll_after_the_quiet_window():
    ctx = SimpleNamespace(mock_server=_FakeServer([0, 300]))
    await AssertDefinitionPollingAction().execute({"quiet_ms": 200, "poll_within_ms": 400}, ctx)


async def test_assert_definition_polling_rejects_an_early_poll():
    ctx = SimpleNamespace(mock_server=_FakeServer([0, 100]))
    with pytest.raises(AssertionError, match="no definitions request"):
        await AssertDefinitionPollingAction().execute({"quiet_ms": 300, "poll_within_ms": 400}, ctx)


async def test_assert_definition_polling_rejects_a_missing_poll():
    ctx = SimpleNamespace(mock_server=_FakeServer([0]))
    with pytest.raises(AssertionError, match="Expected a definitions poll"):
        await AssertDefinitionPollingAction().execute({"quiet_ms": 100, "poll_within_ms": 200}, ctx)


async def test_assert_definition_polling_without_window_expects_no_poll():
    ctx = SimpleNamespace(mock_server=_FakeServer([0]))
    await AssertDefinitionPollingAction().execute({"quiet_ms": 200}, ctx)


async def test_assert_definition_polling_requires_the_initial_load():
    ctx = SimpleNamespace(mock_server=_FakeServer([]))
    with pytest.raises(AssertionError, match="did not load flag definitions"):
        await AssertDefinitionPollingAction().execute({"quiet_ms": 100, "initial_load_timeout_ms": 100}, ctx)
