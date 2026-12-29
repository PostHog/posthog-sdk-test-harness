"""Test actions for contract-based testing.

To add a new action, simply create a class that inherits from Action
and implements the execute method. The action will be automatically
registered and available in CONTRACT.yaml tests.

Example:

    class MyCustomAction(Action):
        @property
        def name(self) -> str:
            return "my_custom_action"

        async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
            # Your action logic here
            value = params.get("some_param")
            # Do something with ctx.sdk_adapter or ctx.mock_server
            return result

That's it! Your action is now available for use in CONTRACT.yaml:

    steps:
      - action: my_custom_action
        some_param: value
"""

import asyncio
import json
import re
import uuid as uuid_module
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from time import monotonic
from typing import TYPE_CHECKING, Any, Dict

from . import flags_v4, local_evaluation_v2, otlp_logs
from .assertions import assert_request_count
from .mock_server.endpoints.logs import LOGS_PATH
from .types import CaptureLogRequest, CaptureRequest, FeatureFlagRequest, InitRequest, MockResponse

_RFC3339_UTC_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|\+00:00)")


def _is_rfc3339(value: Any) -> bool:
    """Check if a value is a canonical RFC 3339 timestamp in UTC."""
    if not isinstance(value, str) or not _RFC3339_UTC_PATTERN.fullmatch(value):
        return False

    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _rfc3339_utc_instant_key(value: str) -> tuple[str, str]:
    """Return a lossless comparison key for an already-validated UTC timestamp."""
    timestamp = value[:-1] if value.endswith("Z") else value[:-6]
    base, separator, fraction = timestamp.partition(".")
    return base, fraction.rstrip("0") if separator else ""


def _is_valid_uuid(value: str) -> bool:
    """Check if a string is a valid UUID."""
    try:
        uuid_module.UUID(value)
        return True
    except (ValueError, AttributeError):
        return False


if TYPE_CHECKING:
    from .tests.context import TestContext


def _capture_events(ctx: "TestContext") -> list[dict]:
    """Return events from every recorded request that is not a /flags request.

    Centralised so the skip policy (e.g. excluding /flags or future endpoints)
    only needs to change in one place.
    """
    return [
        event
        for req in ctx.mock_server.get_requests()
        if "/flags" not in req.path
        for event in (req.parsed_events or [])
    ]


def _requests_on_path(ctx: "TestContext", path: Any) -> list:
    """Return recorded requests, limited to ``path`` when one is given."""
    requests = ctx.mock_server.get_requests()
    if path is None:
        return requests
    return [r for r in requests if r.path.rstrip("/") == path.rstrip("/")]


class Action(ABC):
    """Base class for test actions."""

    # Opt-in: only adapter calls whose return value is meant to be asserted on
    # via `assert_action_result` should set this to True. The contract executor
    # uses it to decide whether to overwrite `ctx.last_action_result`, so that
    # incidental actions (init, flush, configure_mock_responses, ...) cannot
    # silently clobber a value the next assertion is about to read.
    records_result: bool = False

    @property
    @abstractmethod
    def name(self) -> str:
        """Action name (e.g., 'init', 'capture', 'assert_request_count')."""
        pass

    @abstractmethod
    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        """
        Execute the action.

        Args:
            params: Action parameters from CONTRACT.yaml
            ctx: Test context

        Returns:
            Action result (if any)

        Raises:
            AssertionError: If assertion fails
            ValueError: If parameters are invalid
        """
        pass


# ============================================================================
# Adapter Interaction Actions
# ============================================================================


class InitAction(Action):
    """Initialize the SDK adapter."""

    @property
    def name(self) -> str:
        return "init"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        return await ctx.sdk_adapter.init(
            InitRequest(
                api_key=params.get("api_key", "phc_test_key"),
                host=params.get("host", ctx.mock_server_url),
                flush_at=params.get("flush_at"),
                flush_interval_ms=params.get("flush_interval_ms"),
                max_retries=params.get("max_retries"),
                enable_compression=params.get("enable_compression"),
                disable_geoip=params.get("disable_geoip"),
                historical_migration=params.get("historical_migration"),
                personal_api_key=params.get("personal_api_key"),
                feature_flags_polling_interval_ms=params.get("feature_flags_polling_interval_ms"),
                feature_flags_polling_default=params.get("feature_flags_polling_default"),
                super_properties=params.get("super_properties"),
                before_send=params.get("before_send"),
                logs=params.get("logs"),
            )
        )


class CaptureAction(Action):
    """Capture a single event via the adapter."""

    @property
    def name(self) -> str:
        return "capture"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        return await ctx.sdk_adapter.capture(
            CaptureRequest(
                distinct_id=params["distinct_id"],
                event=params["event"],
                properties=params.get("properties"),
                timestamp=params.get("timestamp"),
                options=params.get("options"),
                uuid=params.get("uuid"),
                pad_properties_to_bytes=params.get("pad_properties_to_bytes"),
                marker=params.get("marker"),
            )
        )


class CaptureAiAction(Action):
    """Capture a single event on the dedicated AI capture endpoint via the adapter."""

    records_result = True

    @property
    def name(self) -> str:
        return "capture_ai"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        return await ctx.sdk_adapter.capture_ai(
            CaptureRequest(
                distinct_id=params["distinct_id"],
                event=params["event"],
                properties=params.get("properties"),
                timestamp=params.get("timestamp"),
                options=params.get("options"),
                uuid=params.get("uuid"),
                pad_properties_to_bytes=params.get("pad_properties_to_bytes"),
                marker=params.get("marker"),
            )
        )


class CaptureMultipleAction(Action):
    """Capture multiple events."""

    @property
    def name(self) -> str:
        return "capture_multiple"

    async def _capture(self, ctx: "TestContext", request: CaptureRequest) -> Any:
        return await ctx.sdk_adapter.capture(request)

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        count = params["count"]
        template = params["params"]
        results = []

        for i in range(count):
            # Replace {index} placeholder in template
            event_params = {}
            for key, value in template.items():
                if isinstance(value, str):
                    event_params[key] = value.format(index=i)
                else:
                    event_params[key] = value

            result = await self._capture(
                ctx,
                CaptureRequest(
                    distinct_id=event_params["distinct_id"],
                    event=event_params["event"],
                    properties=event_params.get("properties"),
                    timestamp=event_params.get("timestamp"),
                    options=event_params.get("options"),
                    uuid=event_params.get("uuid"),
                ),
            )
            results.append(result)

        return results


class CaptureAiMultipleAction(CaptureMultipleAction):
    """Capture multiple events on the dedicated AI capture endpoint."""

    @property
    def name(self) -> str:
        return "capture_ai_multiple"

    async def _capture(self, ctx: "TestContext", request: CaptureRequest) -> Any:
        return await ctx.sdk_adapter.capture_ai(request)


class GetFeatureFlagAction(Action):
    """Evaluate a feature flag via the adapter."""

    records_result = True

    @property
    def name(self) -> str:
        return "get_feature_flag"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        # Harness-only: never part of the adapter request.
        expect_inconclusive = params.get("expect_inconclusive", False)
        expected_reason = params.get("expected_unresolved_reason")
        if expect_inconclusive and not params.get("only_evaluate_locally"):
            raise ValueError("expect_inconclusive requires only_evaluate_locally=true")
        if expected_reason is not None and not expect_inconclusive:
            raise ValueError("expected_unresolved_reason requires expect_inconclusive=true")
        request = FeatureFlagRequest(
            key=params["key"],
            distinct_id=params["distinct_id"],
            person_properties=params.get("person_properties"),
            groups=params.get("groups"),
            group_properties=params.get("group_properties"),
            disable_geoip=params.get("disable_geoip"),
            force_remote=params.get("force_remote"),
            only_evaluate_locally=params.get("only_evaluate_locally"),
            person_property_keys_known_absent=params.get("person_property_keys_known_absent"),
            group_property_keys_known_absent=params.get("group_property_keys_known_absent"),
            allow_remote_fallback=params.get("allow_remote_fallback"),
            device_id=params.get("device_id"),
        )
        result = await ctx.sdk_adapter.get_feature_flag(request)
        if params.get("only_evaluate_locally"):
            # Check the whole test window, including initialization and reloads.
            remote = [r for r in ctx.mock_server.get_requests() if r.path.rstrip("/") == "/flags"]
            if remote:
                raise AssertionError("Local-only evaluation made a remote /flags request")
            if expect_inconclusive:
                if not isinstance(result, dict):
                    raise AssertionError("Local-only evaluation returned a non-object result")
                if not isinstance(result.get("success"), bool) or result.get("error") is not None:
                    raise AssertionError(f"Local-only evaluation returned a malformed response: {result!r}")
                if result["success"] and result.get("locally_evaluated") is not True:
                    raise AssertionError(f"Local-only evaluation succeeded without locally_evaluated: {result!r}")
                if result.get("value") is not None:
                    raise AssertionError(
                        f"Local-only evaluation should be inconclusive, got value {result.get('value')!r}"
                    )
                if expected_reason is not None and result.get("unresolved_reason") != expected_reason:
                    raise AssertionError(
                        f"Expected unresolved_reason {expected_reason!r}, got {result.get('unresolved_reason')!r}"
                    )
                return result
            if (
                not isinstance(result, dict)
                or result.get("success") is not True
                or result.get("locally_evaluated") is not True
            ):
                raise AssertionError("Local-only evaluation must report success and locally_evaluated=true")
            if not isinstance(result.get("value"), (bool, str)):
                raise AssertionError("Local-only evaluation was inconclusive or returned an invalid flag value")
        return result


class ReloadFeatureFlagDefinitionsAction(Action):
    """Bounded fresh-load readiness barrier for opt-in local evaluation."""

    @property
    def name(self) -> str:
        return "reload_feature_flag_definitions"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        timeout_ms = params.get("timeout_ms", 5000)
        if not 0 < timeout_ms <= 30000:
            raise ValueError("timeout_ms must be between 1 and 30000")
        before = len(ctx.mock_server.get_definition_requests())
        result = await asyncio.wait_for(
            ctx.sdk_adapter.reload_feature_flag_definitions(timeout_ms), timeout=timeout_ms / 1000
        )
        if not isinstance(result, dict) or result.get("success") is not True or result.get("ready") is not True:
            raise AssertionError("Definitions reload did not report success and ready=true")
        requests = ctx.mock_server.get_definition_requests()[before:]
        if params.get("expect_not_modified"):
            # A conditional reload: the SDK sent the ETag it holds and keeps its snapshot.
            if not requests or any(r.response_status != 304 for r in requests):
                statuses = [r.response_status for r in requests]
                raise AssertionError(f"Definitions reload was not answered only with 304, got statuses {statuses}")
            return result
        if not any(r.response_status == 200 for r in requests):
            raise AssertionError("Definitions reload did not fetch a fresh successful snapshot")
        return result


class ConfigureLocalEvaluationDefinitionsAction(Action):
    """Replace the isolated definitions envelope without consuming capture responses."""

    @property
    def name(self) -> str:
        return "configure_local_evaluation_definitions"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        ctx.mock_server.set_definitions(
            params["definitions"],
            api_key=params.get("api_key", "phc_test_key"),
            personal_api_key=params.get("personal_api_key", "phx_test_key"),
        )


class FlushAction(Action):
    """Flush pending events via the adapter."""

    @property
    def name(self) -> str:
        return "flush"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        return await ctx.sdk_adapter.flush()


class ResetAction(Action):
    """Reset adapter state."""

    @property
    def name(self) -> str:
        return "reset"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        return await ctx.reset()


# ============================================================================
# Mock Server Configuration Actions
# ============================================================================


class ConfigureMockResponsesAction(Action):
    """Configure mock server to return specific responses.

    ``v1_event_results`` accepts a list of per-event results. Each entry
    can be a string shorthand (``"ok"``, ``"retry"``, ``"drop"``,
    ``"warning"``) or a dict with ``result`` and optional ``details``.
    ``path`` limits a response to requests on that path. ``retry_after_date_ms``
    adds a ``Retry-After`` HTTP date that far from now.
    """

    @staticmethod
    def _headers(response: Dict[str, Any]) -> Dict[str, str]:
        headers = dict(response.get("headers", {}))
        if "retry_after_date_ms" in response:
            at = datetime.now(timezone.utc) + timedelta(milliseconds=response["retry_after_date_ms"])
            headers["Retry-After"] = format_datetime(at, usegmt=True)
        return headers

    @property
    def name(self) -> str:
        return "configure_mock_responses"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        responses = [
            MockResponse(
                status_code=r.get("status_code", 200),
                headers=self._headers(r),
                body=r.get("body"),
                v1_event_results=r.get("v1_event_results"),
                path=r.get("path"),
            )
            for r in params["responses"]
        ]
        ctx.mock_server.set_response_queue(responses)


# ============================================================================
# Timing Actions
# ============================================================================


class WaitAction(Action):
    """Wait for a specified duration."""

    @property
    def name(self) -> str:
        return "wait"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        await asyncio.sleep(params["duration_ms"] / 1000.0)


class WaitForRequestCountAction(Action):
    """Wait for a minimum request count within a monotonic deadline."""

    @property
    def name(self) -> str:
        return "wait_for_request_count"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        expected = params["expected"]
        deadline = monotonic() + params.get("timeout_ms", 60000) / 1000.0
        while True:
            actual = len(_requests_on_path(ctx, params.get("path")))
            if actual >= expected:
                return
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise AssertionError(f"Timed out waiting for at least {expected} requests, got {actual}")
            await asyncio.sleep(min(0.1, remaining))


class AssertDefinitionPollingAction(Action):
    """Watch the background definitions poll schedule in real time.

    Times every definitions request from the first one, the initial load, using the
    mock server's arrival times. Waits for ``polls`` background polls and requires
    each gap between consecutive requests to be no more than ``early_tolerance_ms``
    shorter or ``tolerance_ms`` longer than ``interval_ms``.
    """

    @property
    def name(self) -> str:
        return "assert_definition_polling"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        interval_ms = params["interval_ms"]
        first_ms = await _wait_for_initial_definitions_load(ctx, params)
        polls = params.get("polls", 1)
        tolerance_ms = params.get("tolerance_ms", 1500)
        early_tolerance_ms = params.get("early_tolerance_ms", 250)
        deadline_ms = first_ms + polls * (interval_ms + tolerance_ms)
        while True:
            requests = ctx.mock_server.get_definition_requests()
            failed = [r.response_status for r in requests if r.response_status not in (200, 304)]
            if failed:
                raise AssertionError(f"A definitions poll was answered with {failed[0]}, not 200 or 304")
            times = [_arrival_ms(r) for r in requests]
            self._check_gaps(times, interval_ms, early_tolerance_ms, tolerance_ms)
            if len(times) > polls:
                return
            if _now_ms() >= deadline_ms:
                raise AssertionError(
                    f"Expected {polls} definitions poll(s) every {interval_ms}ms after the initial load, "
                    f"got {len(times) - 1}"
                )
            await asyncio.sleep(0.05)

    @staticmethod
    def _check_gaps(times: list, interval_ms: int, early_tolerance_ms: int, tolerance_ms: int) -> None:
        for previous, current in zip(times, times[1:]):
            gap = current - previous
            if gap < interval_ms - early_tolerance_ms or gap > interval_ms + tolerance_ms:
                raise AssertionError(
                    f"Expected definitions polls every {interval_ms}ms "
                    f"(-{early_tolerance_ms}ms/+{tolerance_ms}ms), got a {gap:.0f}ms gap"
                )


class AssertNoDefinitionPollingAction(Action):
    """Require disabled polling: no definitions request may follow the expected ones within ``quiet_ms``.

    ``allowed_requests`` counts the expected requests: the initial load and any manual reloads
    before this step. The quiet window starts at the last of them.
    """

    @property
    def name(self) -> str:
        return "assert_no_definition_polling"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        quiet_ms = params["quiet_ms"]
        allowed_requests = params.get("allowed_requests", 1)
        await _wait_for_initial_definitions_load(ctx, params)
        requests = ctx.mock_server.get_definition_requests()
        if len(requests) < allowed_requests:
            raise AssertionError(
                f"Expected {allowed_requests} definitions requests before the quiet window, got {len(requests)}"
            )
        failed = [r.response_status for r in requests[1:allowed_requests] if r.response_status not in (200, 304)]
        if failed:
            raise AssertionError(f"A manual definitions reload was answered with {failed[0]}, not 200 or 304")
        last_allowed_ms = _arrival_ms(requests[allowed_requests - 1])
        while True:
            requests = ctx.mock_server.get_definition_requests()
            if len(requests) > allowed_requests:
                raise AssertionError(
                    f"Expected no definitions poll after the last expected request, got one after "
                    f"{_arrival_ms(requests[allowed_requests]) - last_allowed_ms:.0f}ms"
                )
            if _now_ms() - last_allowed_ms >= quiet_ms:
                return
            await asyncio.sleep(0.05)


async def _wait_for_initial_definitions_load(ctx: "TestContext", params: Dict[str, Any]) -> float:
    """Wait for the SDK's own initial definitions load and return its monotonic arrival time."""
    initial_deadline = monotonic() + params.get("initial_load_timeout_ms", 10000) / 1000.0
    while not ctx.mock_server.get_definition_requests():
        if monotonic() >= initial_deadline:
            raise AssertionError("The SDK did not load flag definitions after init")
        await asyncio.sleep(0.05)
    initial = ctx.mock_server.get_definition_requests()[0]
    if initial.response_status != 200:
        raise AssertionError(f"The initial definitions load was answered with {initial.response_status}, not 200")
    return _arrival_ms(initial)


def _now_ms() -> float:
    return monotonic() * 1000


def _arrival_ms(request: Any) -> float:
    """Monotonic arrival time, so a wall-clock step cannot skew polling gaps or deadlines."""
    if request.monotonic_ms is None:
        raise AssertionError("Definitions requests must record a monotonic arrival time")
    return float(request.monotonic_ms)


# ============================================================================
# Assertion Actions - Request Level
# ============================================================================


class AssertRequestCountAction(Action):
    """Assert exact number of HTTP requests made to mock server."""

    @property
    def name(self) -> str:
        return "assert_request_count"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        assert_request_count(_requests_on_path(ctx, params.get("path")), params["expected"])


class AssertRequestCountGteAction(Action):
    """Assert number of requests is greater than or equal to expected."""

    @property
    def name(self) -> str:
        return "assert_request_count_gte"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, params.get("path"))
        actual = len(requests)
        expected = params["expected"]
        if actual < expected:
            raise AssertionError(f"Expected at least {expected} requests, got {actual}")


# ============================================================================
# Assertion Actions - Event Level
# ============================================================================


class AssertEventFieldAction(Action):
    """Assert a specific field value in the first captured event."""

    @property
    def name(self) -> str:
        return "assert_event_field"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        events = requests[0].parsed_events
        if not events:
            raise AssertionError("No events in request")

        field = params["field"]
        expected = params["expected"]
        actual = events[0].get(field)

        if actual != expected:
            raise AssertionError(f"Expected {field}='{expected}', got '{actual}'")


class AssertEventHasFieldAction(Action):
    """Assert that an event has a specific field."""

    @property
    def name(self) -> str:
        return "assert_event_has_field"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        events = requests[0].parsed_events
        if not events:
            raise AssertionError("No events in request")

        field = params["field"]
        if field not in events[0]:
            raise AssertionError(f"Event missing '{field}' field")


class AssertEventPropertyAction(Action):
    """Assert event properties."""

    @property
    def name(self) -> str:
        return "assert_event_property"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests or not requests[0].parsed_events:
            raise AssertionError("No events found")

        event = requests[0].parsed_events[0]
        properties = event.get("properties", {})
        prop_name = params["property"]

        if params.get("exists"):
            if prop_name not in properties:
                # Debug: show what properties actually exist
                available_props = list(properties.keys())[:10]  # First 10 to avoid huge output
                raise AssertionError(f"Event missing '{prop_name}' property. Available properties: {available_props}")

        if params.get("absent") and prop_name in properties:
            raise AssertionError(f"Event property '{prop_name}' should be absent, got {properties[prop_name]!r}")

        if "expected" in params:
            actual = properties.get(prop_name)
            expected = params["expected"]
            if actual != expected:
                # Debug: show what properties actually exist
                available_props = list(properties.keys())[:10]
                raise AssertionError(
                    f"Expected {prop_name}='{expected}', got '{actual}'. Available properties: {available_props}"
                )


class AssertEventOptionAction(Action):
    """Assert a value (or absence) inside an event's V1 ``options`` object.

    The V1 wire format carries control-plane EventOptions (cookieless_mode,
    disable_skew_correction, process_person_profile, product_tour_id) in a
    per-event ``options`` object distinct from ``properties``.

    ``request_index`` defaults to ``0`` (the first request). Supports negative
    indexing.
    """

    @property
    def name(self) -> str:
        return "assert_event_option"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        index = params.get("request_index", 0)
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")
        try:
            target = requests[index]
        except IndexError as exc:
            raise AssertionError(
                f"request_index {index} out of range ({len(requests)} requests recorded)"
            ) from exc
        if not target.parsed_events:
            raise AssertionError("No events found")

        event = target.parsed_events[0]
        options = event.get("options") or {}
        option_name = params["option"]

        if params.get("absent"):
            if option_name in options:
                raise AssertionError(
                    f"Event option '{option_name}' should be absent, "
                    f"but options={options}"
                )
            return

        if params.get("exists"):
            if option_name not in options:
                raise AssertionError(
                    f"Event missing '{option_name}' option. Present options: {list(options.keys())}"
                )

        if "expected" in params:
            actual = options.get(option_name)
            expected = params["expected"]
            # Python treats False == 0 and True == 1, which would hide an SDK converting a value.
            if actual != expected or isinstance(actual, bool) != isinstance(expected, bool):
                raise AssertionError(
                    f"Expected option {option_name}='{expected}', got '{actual}'. "
                    f"Present options: {list(options.keys())}"
                )


# ============================================================================
# Assertion Actions - UUID Validation
# ============================================================================


class AssertUuidFormatAction(Action):
    """Assert that a field contains a valid UUID."""

    @property
    def name(self) -> str:
        return "assert_uuid_format"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests or not requests[0].parsed_events:
            raise AssertionError("No events found")

        event = requests[0].parsed_events[0]
        field = params["field"]
        uuid_val = event.get(field)

        if not uuid_val:
            raise AssertionError(f"Event missing '{field}' field")

        if not _is_valid_uuid(uuid_val):
            raise AssertionError(f"Invalid UUID format: {uuid_val}")


class AssertActionResultUuidMatchesEventAction(Action):
    """Assert the last action result's uuid field equals the uuid on the wire event.

    Confirms the adapter response is not just well-formed but reports the same
    identity as the event the mock server actually received (e.g. capture_ai's
    returned uuid must match the uuid in the captured event).
    """

    @property
    def name(self) -> str:
        return "assert_action_result_uuid_matches_event"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        actual = ctx.last_action_result
        if not isinstance(actual, dict):
            raise AssertionError(
                f"assert_action_result_uuid_matches_event requires dict result, "
                f"got {type(actual).__name__}: {actual!r}"
            )
        if "uuid" not in actual:
            raise AssertionError(f"Last action result missing 'uuid' field. Keys: {list(actual.keys())}")
        result_uuid = actual["uuid"]

        requests = ctx.mock_server.get_requests()
        if not requests or not requests[0].parsed_events:
            raise AssertionError("No events found")
        event_uuid = requests[0].parsed_events[0].get("uuid")
        if not event_uuid:
            raise AssertionError("Event missing 'uuid' field")

        if result_uuid != event_uuid:
            raise AssertionError(
                f"Action result uuid '{result_uuid}' != event uuid on the wire '{event_uuid}'"
            )


class AssertAllUuidsUniqueAction(Action):
    """Assert all captured events have unique UUIDs."""

    @property
    def name(self) -> str:
        return "assert_all_uuids_unique"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        all_uuids = []

        for req in requests:
            if req.parsed_events:
                for event in req.parsed_events:
                    if "uuid" in event:
                        all_uuids.append(event["uuid"])

        unique_uuids = set(all_uuids)
        if len(unique_uuids) != len(all_uuids):
            raise AssertionError(f"UUIDs not unique: {len(all_uuids)} total, {len(unique_uuids)} unique")


class AssertUuidPreservedOnRetryAction(Action):
    """Assert that UUIDs are the same across retry attempts."""

    @property
    def name(self) -> str:
        return "assert_uuid_preserved_on_retry"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if len(requests) < 2:
            raise AssertionError("Need at least 2 requests to check retry")

        first_uuids = [e.get("uuid") for e in (requests[0].parsed_events or []) if "uuid" in e]
        second_uuids = [e.get("uuid") for e in (requests[1].parsed_events or []) if "uuid" in e]

        if first_uuids != second_uuids:
            raise AssertionError(f"UUIDs changed on retry: {first_uuids} != {second_uuids}")


class AssertTimestampPreservedOnRetryAction(Action):
    """Assert that timestamps are the same across retry attempts."""

    @property
    def name(self) -> str:
        return "assert_timestamp_preserved_on_retry"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if len(requests) < 2:
            raise AssertionError("Need at least 2 requests to check retry")

        first_timestamps = [e.get("timestamp") for e in (requests[0].parsed_events or []) if "timestamp" in e]
        second_timestamps = [e.get("timestamp") for e in (requests[1].parsed_events or []) if "timestamp" in e]

        if first_timestamps != second_timestamps:
            raise AssertionError(f"Timestamps changed on retry: {first_timestamps} != {second_timestamps}")


class AssertEventIdentityPreservedOnRetryAction(Action):
    """Require one captured event on every attempt, including successful recovery.

    Compare only event identity, not mutable request envelopes or incidental
    properties. Legacy first-two-request assertions keep their existing behavior.
    """

    @property
    def name(self) -> str:
        return "assert_event_identity_preserved_on_retry"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, params.get("path"))
        if len(requests) < 2:
            raise AssertionError("Need at least 2 requests to check retry identity")
        original_identity = None
        for index, request in enumerate(requests):
            events = request.parsed_events or []
            if len(events) != 1:
                raise AssertionError(f"Retry attempt {index + 1}: expected exactly one event, got {len(events)}")
            event = events[0]
            distinct_id = event.get("distinct_id", (event.get("properties") or {}).get("distinct_id"))
            if event.get("event") != params["event"] or distinct_id != params["distinct_id"]:
                raise AssertionError(f"Retry attempt {index + 1}: captured event name or distinct_id changed")
            uuid = event.get("uuid")
            timestamp = event.get("timestamp")
            if not isinstance(uuid, str) or not _is_valid_uuid(uuid):
                raise AssertionError(f"Retry attempt {index + 1}: missing or invalid event UUID")
            if not _is_rfc3339(timestamp):
                raise AssertionError(f"Retry attempt {index + 1}: missing or invalid event timestamp")
            identity = (uuid, timestamp)
            if original_identity is None:
                original_identity = identity
            elif identity != original_identity:
                raise AssertionError(f"Retry attempt {index + 1}: event UUID or timestamp changed from initial attempt")
        success_statuses = params.get("success_statuses", [200])
        if requests[-1].response_status not in success_statuses:
            raise AssertionError("Final retry request did not successfully deliver the captured event")


class AssertNoDuplicateEventsInBatchAction(Action):
    """Assert that no duplicate events exist within a single batch request."""

    @property
    def name(self) -> str:
        return "assert_no_duplicate_events_in_batch"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        for i, req in enumerate(requests):
            if not req.parsed_events:
                continue

            seen = set()
            for event in req.parsed_events:
                uuid = event.get("uuid")
                if not uuid:
                    continue
                if uuid in seen:
                    raise AssertionError(f"Duplicate event UUID '{uuid}' found in request {i}")
                seen.add(uuid)


class AssertDifferentUuidsAction(Action):
    """Assert that multiple events have different UUIDs."""

    @property
    def name(self) -> str:
        return "assert_different_uuids"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        all_uuids = []

        for req in requests:
            if req.parsed_events:
                for event in req.parsed_events:
                    if "uuid" in event:
                        all_uuids.append(event["uuid"])

        if len(all_uuids) < 2:
            raise AssertionError("Need at least 2 events")

        if all_uuids[0] == all_uuids[1]:
            raise AssertionError("Different events should have different UUIDs")


# ============================================================================
# Assertion Actions - Token/Auth
# ============================================================================


class AssertTokenPresentAction(Action):
    """Assert that API token is present in requests."""

    @property
    def name(self) -> str:
        return "assert_token_present"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        expected_token = params["expected"]
        token_found = False

        # Check event level
        if requests[0].parsed_events:
            for event in requests[0].parsed_events:
                if event.get("token") == expected_token:
                    token_found = True
                    break

        # Check batch level
        if not token_found and requests[0].body_decompressed:
            try:
                body = json.loads(requests[0].body_decompressed)
                if body.get("api_key") == expected_token or body.get("token") == expected_token:
                    token_found = True
            except json.JSONDecodeError:
                pass

        if not token_found:
            raise AssertionError("API token not found in request")


# ============================================================================
# Assertion Actions - Retry Behavior
# ============================================================================


class AssertFinalSuccessAction(Action):
    """Assert that at least one request succeeded.

    By default checks for 200. Pass success_statuses to override
    (e.g. [204] for V1 capture).
    """

    @property
    def name(self) -> str:
        return "assert_final_success"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, params.get("path"))
        ok = set(params.get("success_statuses", [200]))
        success_count = sum(1 for r in requests if r.response_status in ok)
        if success_count == 0:
            statuses = [r.response_status for r in requests]
            raise AssertionError(f"No successful request (expected one of {sorted(ok)}). " f"Got statuses: {statuses}")


class AssertRetryDelayAction(Action):
    """Assert that retry delay meets minimum requirement."""

    @property
    def name(self) -> str:
        return "assert_retry_delay"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if len(requests) < 2:
            raise AssertionError("Need at least 2 requests")

        delay_ms = requests[1].timestamp_ms - requests[0].timestamp_ms
        min_delay = params["min_delay_ms"]

        if delay_ms < min_delay:
            raise AssertionError(f"Retry delay too short: {delay_ms}ms < {min_delay}ms")


class AssertBackoffImplementedAction(Action):
    """Assert that exponential backoff is implemented.

    ``min_delays_ms`` gives a lower bound for each gap between consecutive
    requests, in order; ``min_first_delay_ms`` checks only the first gap.
    """

    @property
    def name(self) -> str:
        return "assert_backoff_implemented"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        min_delays = params.get("min_delays_ms") or [params["min_first_delay_ms"]]
        if len(requests) < len(min_delays) + 1:
            raise AssertionError(f"Need at least {len(min_delays) + 1} requests, got {len(requests)}")

        for i, min_delay in enumerate(min_delays):
            delay = requests[i + 1].timestamp_ms - requests[i].timestamp_ms
            if delay < min_delay:
                raise AssertionError(f"Retry delay {i + 1} too short: {delay}ms < {min_delay}ms")


# ============================================================================
# Assertion Actions - Error Responses
# ============================================================================


class AssertResponseStatusAction(Action):
    """Assert that the adapter returns a specific HTTP status code."""

    @property
    def name(self) -> str:
        return "assert_response_status"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        # This action expects the previous action to have failed
        # We check the last error from the SDK state
        state = await ctx.sdk_adapter.get_state()
        last_error = state.last_error

        if not last_error:
            raise AssertionError("Expected an error but none was recorded")

        expected_status = params["expected"]
        # Parse status code from error message (format: "500, message='...'")
        if str(expected_status) not in str(last_error):
            raise AssertionError(f"Expected status {expected_status} in error, got: {last_error}")


class AssertCaptureFailsAction(Action):
    """Assert that a capture attempt fails (for testing validation)."""

    @property
    def name(self) -> str:
        return "assert_capture_fails"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        # Previous capture should have failed
        # This is a marker action that does nothing - the test framework
        # will catch the exception from the previous action
        pass


class AssertRequestHasHeaderAction(Action):
    """Assert that requests contain a specific header."""

    @property
    def name(self) -> str:
        return "assert_request_has_header"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        header_name = params["header"].lower()
        expected_value = params.get("expected")

        # Check if header exists in any request
        found = False
        for req in requests:
            # Headers are case-insensitive
            headers_lower = {k.lower(): v for k, v in req.headers.items()}
            if header_name in headers_lower:
                if expected_value is None:
                    found = True
                    break
                elif headers_lower[header_name] == expected_value:
                    found = True
                    break

        if not found:
            if expected_value:
                raise AssertionError(f"Header '{params['header']}' with value '{expected_value}' not found in requests")
            else:
                raise AssertionError(f"Header '{params['header']}' not found in requests")


class AssertBatchFormatAction(Action):
    """Assert that requests use proper batch format."""

    @property
    def name(self) -> str:
        return "assert_batch_format"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body = requests[0].body_decompressed
        if not body:
            raise AssertionError("No body in request")

        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            raise AssertionError("Body is not valid JSON")

        if params.get("has_api_key_field"):
            if "api_key" not in data:
                raise AssertionError("Batch format missing 'api_key' field at root level")

        if params.get("has_batch_array"):
            if "batch" not in data or not isinstance(data["batch"], list):
                raise AssertionError("Batch format missing 'batch' array field")


# ============================================================================
# Assertion Actions - Flags (Feature Flags)
# ============================================================================


class AssertFlagsRequestCountAction(Action):
    """Assert exact number of /flags requests made to mock server."""

    @property
    def name(self) -> str:
        return "assert_flags_request_count"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        flags_requests = [r for r in requests if "/flags" in r.path]
        actual = len(flags_requests)
        expected = params["expected"]
        if actual != expected:
            raise AssertionError(f"Expected {expected} /flags requests, got {actual}")


class AssertFlagsRequestFieldAction(Action):
    """Assert a field value in the /flags request body, with dot notation for nested fields."""

    @property
    def name(self) -> str:
        return "assert_flags_request_field"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        flags_requests = [r for r in requests if "/flags" in r.path]
        if not flags_requests:
            raise AssertionError("No /flags requests recorded")

        body_str = flags_requests[0].body_decompressed
        if not body_str:
            raise AssertionError("No body in /flags request")

        try:
            body = json.loads(body_str)
        except json.JSONDecodeError:
            raise AssertionError("Body of /flags request is not valid JSON")

        field = params["field"]
        expected = params["expected"]

        # Support dot notation for nested fields (e.g., "person_properties.$device_id")
        parts = field.split(".")
        current = body
        for index, part in enumerate(parts):
            if not isinstance(current, dict):
                raise AssertionError(
                    f"Cannot traverse into non-dict at '{part}' in field path '{field}'. "
                    f"Value is: {current!r}"
                )
            if part not in current:
                # The /flags endpoint accepts api_key as an alias for token.
                # Keep the contract's default assertion on token while allowing
                # SDKs that send api_key to satisfy the same check.
                if index == 0 and part == "token" and "api_key" in current:
                    current = current["api_key"]
                    continue
                raise AssertionError(
                    f"Field '{part}' not found in /flags request body at path '{field}'. "
                    f"Available keys: {list(current.keys())}"
                )
            current = current[part]

        if current != expected:
            raise AssertionError(
                f"Expected {field}={expected!r}, got {current!r}"
            )


class AssertFlagsRequestFieldAbsentAction(Action):
    """Assert root-level fields are absent (or JSON null) in the first /flags request body."""

    @property
    def name(self) -> str:
        return "assert_flags_request_field_absent"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        flags_requests = [r for r in ctx.mock_server.get_requests() if r.path.rstrip("/") == "/flags"]
        if not flags_requests:
            raise AssertionError("No /flags requests recorded")
        try:
            body = json.loads(flags_requests[0].body_decompressed or "")
        except json.JSONDecodeError:
            raise AssertionError("Body of /flags request is not valid JSON")
        if not isinstance(body, dict):
            raise AssertionError("Body of /flags request is not a JSON object")
        present = [field for field in params["fields"] if body.get(field) is not None]
        if present:
            raise AssertionError(f"/flags request body should not contain {present}")


class AssertFlagsRequestQueryParamAction(Action):
    """Assert a query parameter value on the first /flags request."""

    @property
    def name(self) -> str:
        return "assert_flags_request_query_param"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        flags_requests = [r for r in requests if "/flags" in r.path]
        if not flags_requests:
            raise AssertionError("No /flags requests recorded")

        param = params["param"]
        expected = params["expected"]
        actual = flags_requests[0].query_params.get(param)

        if actual != expected:
            raise AssertionError(
                f"Expected /flags query param {param}={expected!r}, "
                f"got {actual!r}. All query params: {flags_requests[0].query_params}"
            )


class AssertEventCountWithNameAction(Action):
    """Assert exact count of captured events whose `event` field equals the given name.

    Iterates across ALL recorded capture-path requests (not just the first
    batch), useful for de-duplication and side-effect-event tests.
    """

    @property
    def name(self) -> str:
        return "assert_event_count_with_name"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        name = params["name"]
        expected = params["expected"]

        count = sum(1 for event in _capture_events(ctx) if event.get("event") == name)

        if count != expected:
            raise AssertionError(
                f"Expected {expected} events with name {name!r}, got {count}"
            )


class AssertEventPropertyInNamedEventAction(Action):
    """Find the first captured event with a matching `event` name and assert a property on it.

    Searches across all capture-path requests. Skips /flags requests.
    """

    @property
    def name(self) -> str:
        return "assert_event_property_in_named_event"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        event_name = params["event_name"]
        prop_name = params["property"]
        expected = params["expected"]

        for event in _capture_events(ctx):
            if event.get("event") != event_name:
                continue
            properties = event.get("properties", {})
            if not isinstance(properties, dict):
                raise AssertionError(
                    f"Event {event_name!r} has non-dict properties: {properties!r}"
                )
            if prop_name not in properties:
                available = list(properties.keys())[:10]
                raise AssertionError(
                    f"Event {event_name!r} missing property {prop_name!r}. "
                    f"Available: {available}"
                )
            actual = properties[prop_name]
            if actual != expected:
                raise AssertionError(
                    f"Event {event_name!r} property {prop_name!r}: "
                    f"expected {expected!r}, got {actual!r}"
                )
            return

        raise AssertionError(f"No captured event with name {event_name!r}")


class AssertActionResultAction(Action):
    """Assert the return value of the most recent (non-assert) adapter action.

    The return value is set by ContractExecutor.execute_action whenever a
    non-assertion action runs, so this assertion compares against the
    immediately preceding adapter call (e.g. get_feature_flag).
    """

    @property
    def name(self) -> str:
        return "assert_action_result"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        expected = params["expected"]
        actual = ctx.last_action_result

        if "field" in params:
            field = params["field"]
            if not isinstance(actual, dict):
                raise AssertionError(
                    f"assert_action_result with field={field!r} requires dict result, "
                    f"got {type(actual).__name__}: {actual!r}"
                )
            if field not in actual:
                raise AssertionError(
                    f"Last action result missing field {field!r}. "
                    f"Keys: {list(actual.keys())}"
                )
            actual = actual[field]

        if actual != expected:
            raise AssertionError(
                f"Expected last action result {expected!r}, got {actual!r}"
            )


# ============================================================================
# Client SDK Specific Assertions
# ============================================================================


class AssertEventFieldClientAction(Action):
    """Assert a specific field value in client SDK events (checks properties with $ prefix)."""

    @property
    def name(self) -> str:
        return "assert_event_field_client"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        events = requests[0].parsed_events
        if not events:
            raise AssertionError("No events in request")

        field = params["field"]
        expected = params["expected"]

        event = events[0]

        # Client SDKs put distinct_id in properties.$distinct_id
        if field == "distinct_id":
            properties = event.get("properties") or {}
            actual = properties.get("$distinct_id") or properties.get("distinct_id")
        else:
            # Check root level first, then properties with $ prefix
            actual = event.get(field)
            if actual is None and "properties" in event:
                actual = event["properties"].get(f"${field}") or event["properties"].get(field)

        if actual != expected:
            raise AssertionError(f"Expected {field}='{expected}', got '{actual}'")


class AssertTokenPresentClientAction(Action):
    """Assert that API token is present in client SDK requests (array format)."""

    @property
    def name(self) -> str:
        return "assert_token_present_client"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        expected_token = params["expected"]

        # Client SDKs send token in properties
        if requests[0].parsed_events:
            for event in requests[0].parsed_events:
                # Check root level and properties
                token = (
                    event.get("token")
                    or event.get("api_key")
                    or event.get("properties", {}).get("token")
                    or event.get("properties", {}).get("api_key")
                )
                if token == expected_token:
                    return  # Token found!

        raise AssertionError(f"Token '{expected_token}' not found in any events")


# ============================================================================
# V1 Path Assertions
# ============================================================================


class AssertRequestPathAction(Action):
    """Assert every capture request hits one of the explicitly allowed paths."""

    @property
    def name(self) -> str:
        return "assert_request_path"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        expected = params["expected"]
        paths = [expected] if isinstance(expected, str) else expected
        allowed = {path.rstrip("/") for path in paths}
        for i, req in enumerate(requests):
            actual = req.path.rstrip("/")
            if actual not in allowed:
                raise AssertionError(f"Request {i} path '{req.path}' != expected '{params['expected']}'")


class AssertRequestReceivedBeforeAction(Action):
    """Assert the first request on ``path`` arrived before request ``other_index`` on ``other_path``."""

    @property
    def name(self) -> str:
        return "assert_request_received_before"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        first = _requests_on_path(ctx, params["path"])
        others = _requests_on_path(ctx, params["other_path"])
        other_index = params.get("other_index", 0)
        if not first:
            raise AssertionError(f"No request to '{params['path']}'")
        if len(others) <= other_index:
            raise AssertionError(
                f"Expected at least {other_index + 1} requests to '{params['other_path']}', got {len(others)}"
            )

        if first[0].timestamp_ms > others[other_index].timestamp_ms:
            raise AssertionError(
                f"First request to '{params['path']}' arrived "
                f"{first[0].timestamp_ms - others[other_index].timestamp_ms}ms after request "
                f"{other_index} to '{params['other_path']}'"
            )


class AssertReportedDropAction(Action):
    """Assert the SDK reported a dropped event matching every given field (``event``, ``uuid``, ``details``)."""

    @property
    def name(self) -> str:
        return "assert_reported_drop"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        wanted = {key: params[key] for key in ("event", "uuid", "details") if key in params}
        drops = (await ctx.sdk_adapter.get_state()).reported_drops
        if not any(all(drop.get(key) == value for key, value in wanted.items()) for drop in drops):
            raise AssertionError(f"No reported drop matches {wanted}; reported: {drops}")


class AssertLogOutputAction(Action):
    """Assert the SDK's log lines contain every ``contains`` string and no ``not_contains`` string."""

    @property
    def name(self) -> str:
        return "assert_log_output"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        output = "\n".join((await ctx.sdk_adapter.get_state()).log_lines)
        for text in params.get("contains", []):
            if text not in output:
                raise AssertionError(f"Log output does not contain {text!r}")
        for text in params.get("not_contains", []):
            if text in output:
                raise AssertionError(f"Log output contains {text!r}")


class AssertDropReportedOrLoggedAction(Action):
    """Assert the SDK reported ``event`` as dropped, or named it in a log line (either surface is allowed)."""

    @property
    def name(self) -> str:
        return "assert_drop_reported_or_logged"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        state = await ctx.sdk_adapter.get_state()
        event = params["event"]
        if any(drop.get("event") == event for drop in state.reported_drops):
            return
        if any(event in line for line in state.log_lines):
            return
        raise AssertionError(f"{event} was neither reported as dropped nor named in a log line")


class AssertRequestBodyMaxBytesAction(Action):
    """Assert every request to ``path`` has an uncompressed body of at most ``max_bytes``."""

    @property
    def name(self) -> str:
        return "assert_request_body_max_bytes"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, params["path"])
        if not requests:
            raise AssertionError(f"No request to '{params['path']}'")
        for i, req in enumerate(requests):
            size = len((req.body_decompressed or "").encode("utf-8"))
            if size > params["max_bytes"]:
                raise AssertionError(f"Request {i} body is {size} bytes, over {params['max_bytes']}")


class AssertEventsPropertyValuesAction(Action):
    """Assert the values of one property across every event sent to ``path``, in send order.

    With ``any_order: true`` the values only have to match as a multiset: an SDK may send
    batches in parallel, so separate requests can arrive in any order.
    """

    @property
    def name(self) -> str:
        return "assert_events_property_values"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        values = [
            (event.get("properties") or {}).get(params["property"])
            for req in _requests_on_path(ctx, params["path"])
            for event in (req.parsed_events or [])
        ]
        expected = params["expected"]
        if params.get("any_order"):
            matched = sorted(values, key=json.dumps) == sorted(expected, key=json.dumps)
        else:
            matched = values == expected
        if not matched:
            raise AssertionError(f"Property {params['property']!r} values {values} != {expected}")


class AssertNoRequestsToPathsAction(Action):
    """Assert no requests were made to any of the listed paths."""

    @property
    def name(self) -> str:
        return "assert_no_requests_to_paths"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        forbidden = {p.rstrip("/") for p in params["paths"]}

        for req in requests:
            normalized = req.path.rstrip("/")
            if normalized in forbidden:
                raise AssertionError(f"Unexpected request to forbidden path '{req.path}'")


# ============================================================================
# V1 Header Assertions
# ============================================================================


class AssertHeaderValueMatchesAction(Action):
    """Assert a header value matches a regex pattern."""

    @property
    def name(self) -> str:
        return "assert_header_value_matches"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        header_name = params["header"].lower()
        pattern = params["pattern"]
        optional = params.get("optional", False)

        headers = requests[0].headers
        value = headers.get(header_name)
        if value is None:
            if optional:
                return
            raise AssertionError(f"Header '{params['header']}' not found in request")
        if not re.match(pattern, value):
            raise AssertionError(f"Header '{params['header']}' value '{value}' " f"does not match pattern '{pattern}'")


class AssertHeaderIsUuidAction(Action):
    """Assert a header value is a valid UUID."""

    @property
    def name(self) -> str:
        return "assert_header_is_uuid"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        header_name = params["header"].lower()
        value = requests[0].headers.get(header_name)
        if value is None:
            raise AssertionError(f"Header '{params['header']}' not found")
        if not _is_valid_uuid(value):
            raise AssertionError(f"Header '{params['header']}' value '{value}' " f"is not a valid UUID")


class AssertHeaderIsRfc3339Action(Action):
    """Assert a header value uses canonical RFC 3339 UTC format."""

    @property
    def name(self) -> str:
        return "assert_header_is_rfc3339"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        header_name = params["header"].lower()
        value = requests[0].headers.get(header_name)
        if value is None:
            raise AssertionError(f"Header '{params['header']}' not found")
        if not _is_rfc3339(value):
            raise AssertionError(f"Header '{params['header']}' value '{value}' " f"is not canonical RFC 3339 UTC")


class AssertHeaderIsIntegerAction(Action):
    """Assert a header value is a valid integer, optionally check exact value."""

    @property
    def name(self) -> str:
        return "assert_header_is_integer"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        header_name = params["header"].lower()
        value = requests[0].headers.get(header_name)
        if value is None:
            raise AssertionError(f"Header '{params['header']}' not found")
        try:
            int_val = int(value)
        except ValueError:
            raise AssertionError(f"Header '{params['header']}' value '{value}' " f"is not a valid integer")

        if "expected" in params and int_val != params["expected"]:
            raise AssertionError(f"Header '{params['header']}' = {int_val}, " f"expected {params['expected']}")


class AssertAuthorizationBearerTokenAction(Action):
    """Assert Authorization header uses Bearer scheme with the expected token.

    V1 capture uses ``Authorization: Bearer <project-api-key>`` only. The
    Bearer prefix is case-insensitive and the token is whitespace-trimmed,
    matching the Rust service behaviour.
    """

    @property
    def name(self) -> str:
        return "assert_authorization_bearer_token"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        headers = requests[0].headers
        auth = headers.get("authorization")
        if auth is None:
            raise AssertionError("Authorization header is missing")

        if not auth.lower().startswith("bearer "):
            raise AssertionError(
                f"Authorization header not using Bearer scheme: '{auth}'"
            )

        bearer_value = auth.split(None, 1)[1].strip()
        expected = params.get("expected")
        if expected is not None and bearer_value != expected:
            raise AssertionError(
                f"Bearer token '{bearer_value}' != expected '{expected}'"
            )


# ============================================================================
# V1 Body Assertions
# ============================================================================


class AssertV1BodyFormatAction(Action):
    """Assert V1 batch body has created_at (RFC 3339) and batch (non-empty array)."""

    @property
    def name(self) -> str:
        return "assert_v1_body_format"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body = requests[0].body_decompressed
        if not body:
            raise AssertionError("No body in request")

        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise AssertionError("Body is not valid JSON") from exc

        if "created_at" not in data:
            raise AssertionError("V1 body missing 'created_at' field")

        if not _is_rfc3339(str(data["created_at"])):
            raise AssertionError(f"V1 body 'created_at' is not canonical RFC 3339 UTC: " f"{data['created_at']}")

        if "batch" not in data:
            raise AssertionError("V1 body missing 'batch' field")

        if not isinstance(data["batch"], list) or len(data["batch"]) == 0:
            raise AssertionError("V1 body 'batch' must be a non-empty array")


class AssertBodyFieldAbsentAction(Action):
    """Assert specific fields are absent from the request body root."""

    @property
    def name(self) -> str:
        return "assert_body_field_absent"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body = requests[0].body_decompressed
        if not body:
            return  # No body means fields are absent

        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return  # Not JSON means fields are absent

        fields = params["fields"]
        for field in fields:
            if field in data:
                raise AssertionError(f"Body should not contain '{field}' field")


class AssertBodyFieldAction(Action):
    """Assert a root-level request body field is present (and optionally equals a value).

    ``request_index`` defaults to ``0`` (the first request). Supports negative
    indexing.
    """

    @property
    def name(self) -> str:
        return "assert_body_field"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        index = params.get("request_index", 0)
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")
        try:
            target = requests[index]
        except IndexError as exc:
            raise AssertionError(
                f"request_index {index} out of range ({len(requests)} requests recorded)"
            ) from exc

        body = target.body_decompressed
        if not body:
            raise AssertionError("No body in request")
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise AssertionError("Request body is not valid JSON") from exc

        field = params["field"]
        if field not in data:
            raise AssertionError(
                f"Body missing '{field}' field. Body keys: {list(data.keys())}"
            )

        if "expected" in params:
            actual = data.get(field)
            expected = params["expected"]
            if actual != expected:
                raise AssertionError(
                    f"Expected body {field}='{expected}', got '{actual}'"
                )


class AssertV1CreatedAtRecentAction(Action):
    """Assert V1 body created_at is within max_age_seconds of current time."""

    @property
    def name(self) -> str:
        return "assert_v1_created_at_recent"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body = requests[0].body_decompressed
        if not body:
            raise AssertionError("No body in request")

        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise AssertionError("Body is not valid JSON") from exc

        created_at_str = data.get("created_at")
        if not created_at_str:
            raise AssertionError("V1 body missing 'created_at'")

        if not _is_rfc3339(created_at_str):
            raise AssertionError(f"Invalid UTC created_at: {created_at_str}")

        created_at = datetime.fromisoformat(created_at_str.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        diff = abs((now - created_at).total_seconds())
        max_age = params.get("max_age_seconds", 5)

        if diff > max_age:
            raise AssertionError(f"created_at is {diff:.1f}s from now, " f"exceeds max {max_age}s")


# ============================================================================
# V1 Event Assertions
# ============================================================================


class AssertV1EventFormatAction(Action):
    """Assert all events have V1 required root fields."""

    @property
    def name(self) -> str:
        return "assert_v1_event_format"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        events = requests[0].parsed_events
        if not events:
            raise AssertionError("No events in request")

        required = {"event", "uuid", "distinct_id", "timestamp"}
        for i, event in enumerate(events):
            missing = required - set(event.keys())
            if missing:
                raise AssertionError(f"Event {i} missing required V1 fields: " f"{sorted(missing)}")


class AssertEventFieldIsRfc3339Action(Action):
    """Assert an event field uses canonical RFC 3339 UTC format."""

    @property
    def name(self) -> str:
        return "assert_event_field_is_rfc3339"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests or not requests[0].parsed_events:
            raise AssertionError("No events found")

        field = params["field"]
        expected = params.get("expected")
        if expected is not None and not _is_rfc3339(str(expected)):
            raise AssertionError(f"Expected value '{expected}' is not canonical RFC 3339 UTC")

        for i, event in enumerate(requests[0].parsed_events):
            value = event.get(field)
            if value is None:
                raise AssertionError(f"Event {i} missing '{field}' field")
            if not _is_rfc3339(str(value)):
                raise AssertionError(f"Event {i} field '{field}' value '{value}' " f"is not canonical RFC 3339 UTC")
            if expected is not None:
                actual_instant = _rfc3339_utc_instant_key(str(value))
                expected_instant = _rfc3339_utc_instant_key(str(expected))
                if actual_instant != expected_instant:
                    raise AssertionError(f"Event {i} field '{field}' instant '{value}' != expected '{expected}'")


class AssertEventFieldIsStringAction(Action):
    """Assert an event field is a string."""

    @property
    def name(self) -> str:
        return "assert_event_field_is_string"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests or not requests[0].parsed_events:
            raise AssertionError("No events found")

        field = params["field"]
        event = requests[0].parsed_events[0]
        value = event.get(field)
        if value is None:
            raise AssertionError(f"Event missing '{field}' field")
        if not isinstance(value, str):
            raise AssertionError(f"Event field '{field}' is {type(value).__name__}, " f"expected string")


class AssertEventFieldNotInPropertiesAction(Action):
    """Assert a field exists at event root but not inside properties."""

    @property
    def name(self) -> str:
        return "assert_event_field_not_in_properties"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests or not requests[0].parsed_events:
            raise AssertionError("No events found")

        field = params["field"]
        event = requests[0].parsed_events[0]

        if field not in event:
            raise AssertionError(f"Event missing '{field}' at root level")

        props = event.get("properties", {})
        if isinstance(props, dict) and field in props:
            raise AssertionError(f"'{field}' should be at event root, " f"not in properties")


class AssertEventPropertyIsObjectAction(Action):
    """Assert an event property value is an object (dict)."""

    @property
    def name(self) -> str:
        return "assert_event_property_is_object"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests or not requests[0].parsed_events:
            raise AssertionError("No events found")

        prop_name = params["property"]
        event = requests[0].parsed_events[0]
        props = event.get("properties", {})

        if prop_name not in props:
            raise AssertionError(f"Event missing property '{prop_name}'")
        if not isinstance(props[prop_name], dict):
            raise AssertionError(f"Property '{prop_name}' is " f"{type(props[prop_name]).__name__}, expected object")


# ============================================================================
# V1 Header Retry Assertions
# ============================================================================


class AssertAttemptHeaderIncrementsAction(Action):
    """Assert PostHog-Attempt increments across retry attempts (1, 2, 3...)."""

    @property
    def name(self) -> str:
        return "assert_attempt_header_increments"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if len(requests) < 2:
            raise AssertionError("Need at least 2 requests to check retry")

        for i, req in enumerate(requests):
            value = req.headers.get("posthog-attempt")
            if value is None:
                raise AssertionError(f"Request {i} missing PostHog-Attempt header")
            expected = i + 1
            actual = int(value)
            if actual != expected:
                raise AssertionError(f"Request {i} PostHog-Attempt = {actual}, " f"expected {expected}")


class AssertRequestIdPreservedOnRetryAction(Action):
    """Assert PostHog-Request-Id is identical across retry attempts."""

    @property
    def name(self) -> str:
        return "assert_request_id_preserved_on_retry"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if len(requests) < 2:
            raise AssertionError("Need at least 2 requests to check retry")

        first_id = requests[0].headers.get("posthog-request-id")
        if not first_id:
            raise AssertionError("First request missing PostHog-Request-Id")

        for i, req in enumerate(requests[1:], start=1):
            rid = req.headers.get("posthog-request-id")
            if rid != first_id:
                raise AssertionError(f"Request {i} PostHog-Request-Id '{rid}' != " f"first request '{first_id}'")


class AssertRequestTimestampChangesOnRetryAction(Action):
    """Assert PostHog-Request-Timestamp differs between retry attempts."""

    @property
    def name(self) -> str:
        return "assert_request_timestamp_changes_on_retry"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if len(requests) < 2:
            raise AssertionError("Need at least 2 requests to check retry")

        first_ts = requests[0].headers.get("posthog-request-timestamp")
        if not first_ts:
            raise AssertionError("First request missing PostHog-Request-Timestamp")

        second_ts = requests[1].headers.get("posthog-request-timestamp")
        if not second_ts:
            raise AssertionError("Second request missing PostHog-Request-Timestamp")

        if first_ts == second_ts:
            raise AssertionError(
                f"PostHog-Request-Timestamp should change on retry, "
                f"but both are '{first_ts}'"
            )


class AssertDifferentRequestIdsAction(Action):
    """Assert two independent requests have different PostHog-Request-Id values."""

    @property
    def name(self) -> str:
        return "assert_different_request_ids"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if len(requests) < 2:
            raise AssertionError("Need at least 2 requests")

        first_id = requests[0].headers.get("posthog-request-id")
        second_id = requests[1].headers.get("posthog-request-id")

        if not first_id or not second_id:
            raise AssertionError("Requests missing PostHog-Request-Id headers")

        if first_id == second_id:
            raise AssertionError(
                f"Different requests should have different " f"PostHog-Request-Id, but both are '{first_id}'"
            )


class AssertHeaderAbsentAction(Action):
    """Assert a specific header is NOT present in the request."""

    @property
    def name(self) -> str:
        return "assert_header_absent"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        header_name = params["header"].lower()
        value = requests[0].headers.get(header_name)
        if value is not None:
            raise AssertionError(f"Header '{params['header']}' should be absent " f"but has value '{value}'")


class AssertCompressedBodyDecompressibleAction(Action):
    """Assert the mock server could decompress the body and parse events."""

    @property
    def name(self) -> str:
        return "assert_compressed_body_decompressible"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        req = requests[0]
        encoding = req.headers.get("content-encoding")
        if not encoding:
            raise AssertionError("No Content-Encoding header found")

        if not req.body_decompressed:
            raise AssertionError(f"Body with Content-Encoding '{encoding}' " f"could not be decompressed")

        if not req.parsed_events:
            raise AssertionError("Decompressed body did not contain parseable events")


class AssertPartialBatchRetryPruningAction(Action):
    """Assert the retried batch only contains events whose first response had ``result: retry``.

    Supports both UUID-keyed results (v1: ``{"results": {"uuid": {...}}}``)
    and legacy array results (``{"results": [...]}``) for backward
    compatibility.
    """

    @property
    def name(self) -> str:
        return "assert_partial_batch_retry_pruning"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if len(requests) < 2:
            raise AssertionError("Need at least 2 requests for partial batch retry check")

        first_response_body = requests[0].response_body
        if not first_response_body:
            raise AssertionError("First response has no body (expected partial batch)")

        try:
            partial = json.loads(first_response_body)
        except json.JSONDecodeError as exc:
            raise AssertionError("First response body is not valid JSON") from exc

        results = partial.get("results")
        if not results:
            raise AssertionError("First response has no 'results'")

        retry_uuids: set[str] = set()
        no_retry_uuids: set[str] = set()

        if isinstance(results, dict):
            for uuid, status in results.items():
                if isinstance(status, dict) and status.get("result") == "retry":
                    retry_uuids.add(uuid)
                else:
                    no_retry_uuids.add(uuid)
        elif isinstance(results, list):
            first_events = requests[0].parsed_events or []
            for i, r in enumerate(results):
                event_uuid = first_events[i].get("uuid", "") if i < len(first_events) else ""
                if r.get("result") == "retry":
                    retry_uuids.add(event_uuid)
                else:
                    no_retry_uuids.add(event_uuid)

        second_events = requests[1].parsed_events or []
        second_uuids = {e.get("uuid") for e in second_events}

        unexpected = second_uuids & no_retry_uuids
        if unexpected:
            raise AssertionError(
                f"Retried batch contains events that should not be "
                f"retried (ok/drop): {unexpected}"
            )

        missing = retry_uuids - second_uuids
        if missing:
            raise AssertionError(
                f"Retried batch is missing events that should be "
                f"retried: {missing}"
            )


class AssertEventsInBatchCountAction(Action):
    """Assert the number of events in a chosen request's batch.

    ``request_index`` defaults to ``0`` (the first request), matching the
    convention used by the other per-event/body assertions. Supports negative
    indexing (e.g. ``-1`` for the most recent / retried batch).
    """

    @property
    def name(self) -> str:
        return "assert_events_in_batch_count"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, params.get("path"))
        if not requests:
            raise AssertionError("No requests recorded")

        index = params.get("request_index", 0)
        try:
            target = requests[index]
        except IndexError as exc:
            raise AssertionError(
                f"request_index {index} out of range ({len(requests)} requests recorded)"
            ) from exc

        events = target.parsed_events or []
        expected = params["expected"]
        operator = params.get("operator", "eq")

        if operator == "gte":
            if len(events) < expected:
                raise AssertionError(f"Expected >= {expected} events in batch, " f"got {len(events)}")
        elif len(events) != expected:
            raise AssertionError(f"Expected {expected} events in batch, " f"got {len(events)}")


# ============================================================================
# V1 Response Assertions
# ============================================================================


class AssertV1ErrorResponseFormatAction(Action):
    """Assert a non-200 V1 response body has the structured error shape.

    Expected shape: ``{"error": str, "error_description": str, "error_uri": str}``
    """

    @property
    def name(self) -> str:
        return "assert_v1_error_response_format"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body_str = requests[0].response_body
        if not body_str:
            raise AssertionError("Response has no body")

        try:
            body = json.loads(body_str)
        except json.JSONDecodeError as exc:
            raise AssertionError("Response body is not valid JSON") from exc

        for field in ("error", "error_description", "error_uri"):
            if field not in body:
                raise AssertionError(
                    f"V1 error response missing '{field}'. "
                    f"Body keys: {list(body.keys())}"
                )
            if not isinstance(body[field], str):
                raise AssertionError(
                    f"V1 error response '{field}' should be string, "
                    f"got {type(body[field]).__name__}"
                )


class AssertV1ErrorTagAction(Action):
    """Assert the ``error`` field in a V1 error response matches an expected tag."""

    @property
    def name(self) -> str:
        return "assert_v1_error_tag"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body_str = requests[0].response_body
        if not body_str:
            raise AssertionError("Response has no body")

        body = json.loads(body_str)
        actual = body.get("error")
        expected = params["expected"]
        if actual != expected:
            raise AssertionError(
                f"V1 error tag: expected '{expected}', got '{actual}'"
            )


class AssertV1PerEventResultAction(Action):
    """Assert a per-event result in a V1 200 response.

    Looks up the event by ``uuid`` in the UUID-keyed results map and
    checks ``result`` and optionally ``details``.
    """

    @property
    def name(self) -> str:
        return "assert_v1_per_event_result"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body_str = requests[0].response_body
        if not body_str:
            raise AssertionError("Response has no body")

        body = json.loads(body_str)
        results = body.get("results")
        if not isinstance(results, dict):
            raise AssertionError(
                f"Expected 'results' dict, got {type(results).__name__}"
            )

        uuid = params["uuid"]
        if uuid not in results:
            raise AssertionError(
                f"UUID '{uuid}' not in results. "
                f"Available: {list(results.keys())}"
            )

        entry = results[uuid]
        expected_result = params["expected_result"]
        actual_result = entry.get("result")
        if actual_result != expected_result:
            raise AssertionError(
                f"UUID '{uuid}' result: expected '{expected_result}', "
                f"got '{actual_result}'"
            )

        if "expected_details" in params:
            expected_details = params["expected_details"]
            actual_details = entry.get("details")
            if actual_details != expected_details:
                raise AssertionError(
                    f"UUID '{uuid}' details: expected '{expected_details}', "
                    f"got '{actual_details}'"
                )


class AssertV1AllEventsResultAction(Action):
    """Assert every event in the V1 results map has the expected result value."""

    @property
    def name(self) -> str:
        return "assert_v1_all_events_result"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body_str = requests[0].response_body
        if not body_str:
            raise AssertionError("Response has no body")

        body = json.loads(body_str)
        results = body.get("results")
        if not isinstance(results, dict):
            raise AssertionError(
                f"Expected 'results' dict, got {type(results).__name__}"
            )

        expected_result = params["expected_result"]
        for uuid, entry in results.items():
            actual = entry.get("result") if isinstance(entry, dict) else entry
            if actual != expected_result:
                raise AssertionError(
                    f"UUID '{uuid}' result: expected '{expected_result}', "
                    f"got '{actual}'"
                )


class AssertV1RetryAfterPresentAction(Action):
    """Assert the first response includes a ``Retry-After`` header."""

    @property
    def name(self) -> str:
        return "assert_v1_retry_after_present"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        headers = requests[0].response_headers
        val = headers.get("Retry-After") or headers.get("retry-after")
        if val is None:
            raise AssertionError(
                "Response missing Retry-After header. "
                f"Response headers: {list(headers.keys())}"
            )


class AssertV1RetryAfterAbsentAction(Action):
    """Assert the first response does NOT include a ``Retry-After`` header."""

    @property
    def name(self) -> str:
        return "assert_v1_retry_after_absent"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        headers = requests[0].response_headers
        val = headers.get("Retry-After") or headers.get("retry-after")
        if val is not None:
            raise AssertionError(
                f"Response should not have Retry-After header, "
                f"but has value '{val}'"
            )


class AssertV1ResponseEchoesRequestIdAction(Action):
    """Assert the response ``PostHog-Request-Id`` matches the request header."""

    @property
    def name(self) -> str:
        return "assert_v1_response_echoes_request_id"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        req = requests[0]
        sent_id = req.headers.get("posthog-request-id")
        if not sent_id:
            raise AssertionError("Request missing PostHog-Request-Id header")

        resp_id = (
            req.response_headers.get("PostHog-Request-Id")
            or req.response_headers.get("posthog-request-id")
        )
        if resp_id is None:
            raise AssertionError(
                "Response missing PostHog-Request-Id header"
            )

        if resp_id != sent_id:
            raise AssertionError(
                f"Response PostHog-Request-Id '{resp_id}' != "
                f"request '{sent_id}'"
            )


class AssertSdkDidNotRetryAction(Action):
    """Assert exactly one request was made (SDK did not retry)."""

    @property
    def name(self) -> str:
        return "assert_sdk_did_not_retry"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        capture_requests = [
            r for r in requests if "/flags" not in r.path
        ]
        if len(capture_requests) != 1:
            raise AssertionError(
                f"Expected exactly 1 capture request (no retry), "
                f"got {len(capture_requests)}"
            )


class AssertV1ResponseHasResultsMapAction(Action):
    """Assert a V1 200 response body has a ``results`` key whose value is a dict."""

    @property
    def name(self) -> str:
        return "assert_v1_response_has_results_map"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body_str = requests[0].response_body
        if not body_str:
            raise AssertionError("Response has no body")

        body = json.loads(body_str)
        results = body.get("results")
        if results is None:
            raise AssertionError("Response body missing 'results' key")
        if not isinstance(results, dict):
            raise AssertionError(
                f"Expected 'results' to be a dict (UUID-keyed map), "
                f"got {type(results).__name__}"
            )


class AssertV1ResponseResultsCountAction(Action):
    """Assert the number of entries in the V1 results map."""

    @property
    def name(self) -> str:
        return "assert_v1_response_results_count"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        body_str = requests[0].response_body
        if not body_str:
            raise AssertionError("Response has no body")

        body = json.loads(body_str)
        results = body.get("results", {})
        expected = params["expected"]
        actual = len(results)
        if actual != expected:
            raise AssertionError(
                f"Expected {expected} results entries, got {actual}"
            )


class AssertV1ResponseStatusAction(Action):
    """Assert the HTTP status code recorded for the first capture request."""

    @property
    def name(self) -> str:
        return "assert_v1_response_status"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_requests()
        if not requests:
            raise AssertionError("No requests recorded")

        expected = params["expected"]
        actual = requests[0].response_status
        if actual != expected:
            raise AssertionError(
                f"Expected response status {expected}, got {actual}"
            )


# ============================================================================
# Remote /flags?v=4 Actions
# ============================================================================

FLAGS_V4_DISTINCT_ID = "flags-v4-person"
# A legacy accessor may make more than one /flags request (for example, one for the
# value and one for the payload); each gets the fixture.
FLAGS_V4_RESPONSE_REPEAT = 10


def _case_flag_request(params: Dict[str, Any]) -> FeatureFlagRequest:
    """A remote read of a fixture case's requested key."""
    return FeatureFlagRequest(
        key=_case_expectation(params)["key"],
        distinct_id=params.get("distinct_id", FLAGS_V4_DISTINCT_ID),
        force_remote=True,
    )


def _case_expectation(params: Dict[str, Any]) -> Dict[str, Any]:
    return flags_v4.expectation(params.get("source", "readers"), params["case"])


def _assert_json_equal(case: str, label: str, actual: Any, expected: Any) -> None:
    if not flags_v4.json_equal(actual, expected):
        raise AssertionError(f"[{case}] {label}: expected {json.dumps(expected)}, got {json.dumps(actual)}")


def _case_result(params: Dict[str, Any], ctx: "TestContext") -> Dict[str, Any]:
    """The adapter's successful result for a case read, after checking the SDK read the fixture over v4.

    A null expectation must not pass because the read failed or never reached the mock server.
    """
    case = params["case"]
    result = ctx.last_action_result
    if not isinstance(result, dict) or result.get("success") is not True:
        raise AssertionError(f"[{case}] the adapter did not report success: {result!r}")
    served = [r for r in ctx.mock_server.get_requests() if r.path.rstrip("/") == "/flags" and r.response_raw]
    if not served:
        raise AssertionError(f"[{case}] the SDK made no /flags request, so it never read the fixture")
    versions = sorted({str(r.query_params.get("v")) for r in served})
    if versions != ["4"]:
        raise AssertionError(f"[{case}] the fixture was read with /flags v={versions}, expected v=4 only")
    return result


class ConfigureFlagsV4ResponseAction(Action):
    """Queue the /flags response of a contract fixture case.

    ``source`` is ``readers`` (default) or ``values``; ``case`` is the case ID. The
    body is sent as is, with no default fields merged in. ``repeat`` queues it for
    that many /flags requests (default ``FLAGS_V4_RESPONSE_REPEAT``).
    """

    @property
    def name(self) -> str:
        return "configure_flags_v4_response"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        body = json.dumps(flags_v4.response(params.get("source", "readers"), params["case"]))
        response = MockResponse(status_code=200, body=body, path="/flags", raw_body=True)
        ctx.mock_server.set_response_queue([response] * params.get("repeat", FLAGS_V4_RESPONSE_REPEAT))


class GetFeatureFlagForCaseAction(Action):
    """Read a fixture case's requested flag remotely with the legacy get_feature_flag accessor."""

    records_result = True

    @property
    def name(self) -> str:
        return "get_feature_flag_for_case"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        return await ctx.sdk_adapter.get_feature_flag(_case_flag_request(params))


class GetFeatureFlagPayloadAction(Action):
    """Read a fixture case's requested flag payload remotely with the legacy payload accessor.

    Requires feature_flag_payloads.
    """

    records_result = True

    @property
    def name(self) -> str:
        return "get_feature_flag_payload"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        return await ctx.sdk_adapter.get_feature_flag_payload(_case_flag_request(params))


class AssertLegacyFlagValueForCaseAction(Action):
    """Assert the legacy rendering, allowing null as a no-result sentinel only for explicitly failed records."""

    @property
    def name(self) -> str:
        return "assert_legacy_flag_value_for_case"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        result = _case_result(params, ctx)
        expected = _case_expectation(params)
        actual = result.get("value")
        if actual is None and expected["legacy_value"] is False:
            record = (
                flags_v4.response(params.get("source", "readers"), params["case"]).get("flags", {}).get(expected["key"])
            )
            if isinstance(record, dict) and record.get("failed") is True:
                return
        _assert_json_equal(params["case"], "legacy value", actual, expected["legacy_value"])


class AssertLegacyFlagPayloadForCaseAction(Action):
    """Assert the legacy payload accessor returned the case's payload as the same parsed JSON value."""

    @property
    def name(self) -> str:
        return "assert_legacy_flag_payload_for_case"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        if params.get("source", "readers") == "readers" and not flags_v4.reader_payload_decided(params["case"]):
            raise ValueError(f"The contract does not decide the payload of reader case {params['case']}")
        result = _case_result(params, ctx)
        expected = _case_expectation(params)["legacy_payload"]
        _assert_json_equal(params["case"], "payload", result.get("value"), expected)


# ============================================================================
# Local Evaluation of Config Version 2 Flags
# ============================================================================


def _local_label(params: Dict[str, Any]) -> str:
    """A case label for messages: the case, and the sibling entry when one is read."""
    case = params.get("case") or params["source"]
    return f"{case} -> {params['entry']}" if params.get("entry") else case


def _local_expectation(params: Dict[str, Any]) -> Dict[str, Any]:
    case = params.get("entry") or params.get("case")
    if case is None:
        raise ValueError(f"source {params['source']} needs a case or an entry")
    return local_evaluation_v2.expectation(params["source"], case)


def _successful_result(params: Dict[str, Any], ctx: "TestContext") -> Dict[str, Any]:
    result = ctx.last_action_result
    if not isinstance(result, dict) or result.get("success") is not True:
        raise AssertionError(f"[{_local_label(params)}] the adapter did not report success: {result!r}")
    return result


class ConfigureLocalEvaluationV2DefinitionsAction(Action):
    """Serve a contract case's legacy and v=2 definitions documents.

    ``source`` is a ``local_evaluation_v2`` source and ``case`` a case ID (a corpus source
    needs one; every feed case serves the same feed). ``etag`` and ``legacy_etag`` give
    the v=2 and the legacy document an ETag, so a matching If-None-Match gets 304. With
    ``serve_v2: false`` only the legacy document is set, so a v=2 request gets it, as for a
    project without config version 2 flags. Except for a feed source, a ``timezone``
    replaces the ``timezone`` of both documents and is served as it is, null included; the
    case's expectations do not follow it.
    """

    @property
    def name(self) -> str:
        return "configure_local_evaluation_v2_definitions"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        override = {"timezone": params["timezone"]} if "timezone" in params else {}
        legacy, v2 = local_evaluation_v2.documents(params["source"], params.get("case"), **override)
        ctx.mock_server.set_definitions(legacy, etag=params.get("legacy_etag"))
        if params.get("serve_v2", True):
            ctx.mock_server.set_v2_definitions(v2, etag=params.get("etag"))
        else:
            ctx.mock_server.remove_v2_definitions()


class GetFeatureFlagForLocalCaseAction(Action):
    """Read a contract case's flag, or a feed sibling ``entry``, with the case's identity and properties.

    ``mode: local_only`` sends only_evaluate_locally=true and keeps get_feature_flag's
    local-only checks; ``expect_inconclusive`` and ``check_unresolved_reason`` require no
    value and, with the second, the case's unresolved reason. ``mode: default`` sends
    allow_remote_fallback=true: the SDK's default getter, local first, then /flags.
    """

    records_result = True

    @property
    def name(self) -> str:
        return "get_feature_flag_for_local_case"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        args: Dict[str, Any] = local_evaluation_v2.read(params["source"], params.get("case"), params.get("entry"))
        mode = params.get("mode", "local_only")
        if mode == "local_only":
            args["only_evaluate_locally"] = True
            if params.get("expect_inconclusive"):
                args["expect_inconclusive"] = True
                if params.get("check_unresolved_reason"):
                    args["expected_unresolved_reason"] = _local_expectation(params)["unresolved_reason"]
        elif mode == "default":
            if params.get("expect_inconclusive"):
                raise ValueError("expect_inconclusive requires mode: local_only")
            args["allow_remote_fallback"] = True
        else:
            raise ValueError(f"Unknown mode {mode!r}; expected local_only or default")
        return await GetFeatureFlagAction().execute(args, ctx)


class AssertLocalCaseValueAction(Action):
    """Assert the legacy getter returned the case's legacy value, or its fallback response's with ``fallback``."""

    @property
    def name(self) -> str:
        return "assert_local_case_value"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        result = _successful_result(params, ctx)
        if params.get("fallback"):
            expected = local_evaluation_v2.fallback_legacy_value(params["source"], params["case"])
        else:
            expectation = _local_expectation(params)
            if "legacy_value" not in expectation:
                raise ValueError(f"[{_local_label(params)}] the contract states no value for this case")
            expected = expectation["legacy_value"]
        _assert_json_equal(_local_label(params), "legacy value", result.get("value"), expected)


class GetFeatureFlagPayloadForLocalCaseAction(Action):
    """Read a contract case's payload locally with the legacy payload accessor; requires feature_flag_payloads."""

    records_result = True

    @property
    def name(self) -> str:
        return "get_feature_flag_payload_for_local_case"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        args = local_evaluation_v2.read(params["source"], params.get("case"), params.get("entry"))
        request = FeatureFlagRequest(only_evaluate_locally=True, **args)
        return await ctx.sdk_adapter.get_feature_flag_payload(request)


class AssertLocalCasePayloadAction(Action):
    """Assert the payload accessor returned the case's number or object value, or none, with no /flags request."""

    @property
    def name(self) -> str:
        return "assert_local_case_payload"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        result = _successful_result(params, ctx)
        if any("/flags" in r.path for r in ctx.mock_server.get_requests()):
            raise AssertionError(f"[{_local_label(params)}] the local payload read made a /flags request")
        expected = _local_expectation(params)["legacy_payload"]
        _assert_json_equal(_local_label(params), "payload", result.get("value"), expected)


class ConfigureLocalEvaluationV2FallbackResponseAction(Action):
    """Queue the /flags?v=4 response that answers an inconclusive case's fallback, byte for byte."""

    @property
    def name(self) -> str:
        return "configure_local_evaluation_v2_fallback_response"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        body = json.dumps(local_evaluation_v2.fallback_response(params["source"], params["case"]))
        response = MockResponse(status_code=200, body=body, path="/flags", raw_body=True)
        ctx.mock_server.set_response_queue([response] * params.get("repeat", FLAGS_V4_RESPONSE_REPEAT))


class AssertLocalCaseEventsAction(Action):
    """Assert the captured events of one locally evaluated read of the case's flag.

    Exactly one ``$feature_flag_called`` for the key, with ``locally_evaluated: true``, the
    definition's ``$feature_flag_id`` and ``$feature_flag_version``, and a context
    projection equal to the case's. An experiment split adds exactly one
    ``$experiment_exposure`` with the case's projection; any other result adds none.
    The test reads only this flag, so every event with either name must have it as
    ``$feature_flag``. Neither event may carry an assignment seed, at any depth.
    """

    @property
    def name(self) -> str:
        return "assert_local_case_events"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        label = _local_label(params)
        expected = _local_expectation(params)
        key = expected["key"]
        events = [e for e in _capture_events(ctx) if e.get("event") in ("$feature_flag_called", "$experiment_exposure")]
        for event in events:
            properties = event.get("properties")
            flag = properties.get("$feature_flag") if isinstance(properties, dict) else None
            if flag != key:
                raise AssertionError(f"[{label}] {event['event']} has $feature_flag {flag!r}; the test read only {key}")
        called = [e for e in events if e["event"] == "$feature_flag_called"]
        if len(called) != 1:
            raise AssertionError(f"[{label}] expected 1 $feature_flag_called event for {key}, got {len(called)}")
        exposures = [e for e in events if e["event"] == "$experiment_exposure"]
        for event in called + exposures:
            seeds = local_evaluation_v2.seed_paths(event)
            if seeds:
                raise AssertionError(f"[{label}] {event['event']} carries an assignment seed at {seeds}")
        properties = called[0]["properties"]
        _assert_json_equal(
            label, "$feature_flag_called context", local_evaluation_v2.called_projection(properties), expected["called"]
        )
        for prop, value in (
            ("locally_evaluated", True),
            ("$feature_flag_id", expected["flag_id"]),
            ("$feature_flag_version", expected["flag_version"]),
        ):
            _assert_json_equal(label, f"$feature_flag_called {prop}", properties.get(prop), value)
        if expected["exposure"] is None:
            if exposures:
                raise AssertionError(f"[{label}] expected no $experiment_exposure event, got {len(exposures)}")
            return
        if len(exposures) != 1:
            raise AssertionError(f"[{label}] expected 1 $experiment_exposure event, got {len(exposures)}")
        _assert_json_equal(
            label,
            "$experiment_exposure properties",
            local_evaluation_v2.exposure_projection(exposures[0]["properties"]),
            expected["exposure"],
        )


class AssertFeedSiblingsEvaluateLocallyAction(Action):
    """Read every other conclusive entry of the case's document in local-only mode.

    For a feed source these are the ``feed_v1`` and ``feed_v2`` entries, and for a source
    without a timezone the ``no_timezone_conclusive`` cases. A config version 1 entry must be
    conclusive, and a config version 2 entry must return its stated legacy value. The reads
    may follow a fallback, so they must add no /flags request rather than find none.
    """

    @property
    def name(self) -> str:
        return "assert_feed_siblings_evaluate_locally"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        source = params.get("source", "feed_v2")
        remote_before = len([r for r in ctx.mock_server.get_requests() if "/flags" in r.path])
        for sibling_source in local_evaluation_v2.sibling_sources(source):
            for key in local_evaluation_v2.case_ids(sibling_source):
                if key == params.get("case"):
                    continue
                label = f"{params.get('case')} -> {key}"
                request = FeatureFlagRequest(only_evaluate_locally=True, **local_evaluation_v2.read(source, entry=key))
                result = await ctx.sdk_adapter.get_feature_flag(request)
                if (
                    not isinstance(result, dict)
                    or result.get("success") is not True
                    or result.get("locally_evaluated") is not True
                    or not isinstance(result.get("value"), (bool, str))
                ):
                    raise AssertionError(f"[{label}] the local-only read was not conclusive: {result!r}")
                expected = local_evaluation_v2.expectation(sibling_source, key)
                if "legacy_value" in expected:
                    _assert_json_equal(label, "legacy value", result["value"], expected["legacy_value"])
        remote_after = len([r for r in ctx.mock_server.get_requests() if "/flags" in r.path])
        if remote_after != remote_before:
            raise AssertionError(
                f"[{params.get('case')}] local-only sibling reads made {remote_after - remote_before} /flags requests"
            )


class AssertDefinitionsRequestQueryAction(Action):
    """Assert at least one definitions request, each with exactly one ``param`` query value equal to ``expected``."""

    @property
    def name(self) -> str:
        return "assert_definitions_request_query"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        param, expected = params.get("param", "v"), params["expected"]
        requests = ctx.mock_server.get_definition_requests()
        if not requests:
            raise AssertionError("No flag definitions request was received")
        values = [(r.query_param_lists or {}).get(param, []) for r in requests]
        if any(v != [expected] for v in values):
            raise AssertionError(
                f"Every flag definitions request must carry {param}={expected} exactly once; got {values}"
            )


class AssertLastDefinitionsRequestAction(Action):
    """Assert the latest definitions request's ``status`` and ``If-None-Match`` header, when given."""

    @property
    def name(self) -> str:
        return "assert_last_definitions_request"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = ctx.mock_server.get_definition_requests()
        if not requests:
            raise AssertionError("No flag definitions request was received")
        last = requests[-1]
        if "status" in params and last.response_status != params["status"]:
            raise AssertionError(f"Expected definitions status {params['status']}, got {last.response_status}")
        if "if_none_match" in params and last.headers.get("if-none-match") != params["if_none_match"]:
            raise AssertionError(
                f"Expected If-None-Match {params['if_none_match']!r}, got {last.headers.get('if-none-match')!r}"
            )


class AssertDefinitionsKeptAfter304Action(Action):
    """Assert a definitions request got 304, and every later one did too.

    After a 304 the SDK keeps its definitions and ETag, so a poll sends the ETag and gets 304
    again. An SDK that drops them downloads the definitions again and gets 200.
    """

    @property
    def name(self) -> str:
        return "assert_definitions_kept_after_304"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        statuses = [r.response_status for r in ctx.mock_server.get_definition_requests()]
        if 304 not in statuses:
            raise AssertionError(f"No flag definitions request was answered with 304, got statuses {statuses}")
        if any(status != 304 for status in statuses[statuses.index(304) :]):
            raise AssertionError(
                f"A flag definitions request after the first 304 was not answered with 304, got statuses {statuses}"
            )


# ============================================================================
# Logs Actions (logs_v1)
# ============================================================================


def _delivered_logs(ctx: "TestContext") -> list[otlp_logs.LogRecord]:
    """Return the records of every log batch that got a 2xx, in the order they arrived."""
    return [
        record
        for request in _requests_on_path(ctx, LOGS_PATH)
        if 200 <= request.response_status < 300
        for record in otlp_logs.decode_batch(request).records
    ]


def _delivered_log(params: Dict[str, Any], ctx: "TestContext") -> otlp_logs.LogRecord:
    index = params.get("index", 0)
    records = _delivered_logs(ctx)
    if index >= len(records):
        raise AssertionError(f"No delivered log record {index}, got {len(records)}")
    return records[index]


def _check_attributes(actual: Dict[str, Any], params: Dict[str, Any], what: str) -> None:
    """Check ``attributes`` (exact values), ``present`` and ``absent`` keys."""
    for key, expected in params.get("attributes", {}).items():
        if key not in actual:
            raise AssertionError(f"{what} has no attribute {key!r}, only {sorted(actual)}")
        if not otlp_logs.same_value(actual[key], expected):
            raise AssertionError(f"Expected {what} attribute {key!r} to be {expected!r}, got {actual[key]!r}")
    for key in params.get("present", []):
        if actual.get(key) in (None, "", []):
            raise AssertionError(f"Expected {what} attribute {key!r} to have a value, got {actual.get(key)!r}")
    for key in params.get("absent", []):
        if key in actual:
            raise AssertionError(f"Expected {what} to have no attribute {key!r}, got {actual[key]!r}")


class CaptureLogAction(Action):
    """Capture a log record via the adapter."""

    records_result = True

    @property
    def name(self) -> str:
        return "capture_log"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        result = await ctx.sdk_adapter.capture_log(CaptureLogRequest(**params))
        if not isinstance(result, dict) or result.get("success") is not True:
            raise AssertionError(f"capture_log did not return normally: {result!r}")
        return result


class CaptureLogMultipleAction(Action):
    """Capture several log records, with ``{index}`` replaced in ``body``."""

    @property
    def name(self) -> str:
        return "capture_log_multiple"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        for i in range(params["count"]):
            log = {**params["params"], "body": params["params"]["body"].replace("{index}", str(i))}
            await CaptureLogAction().execute(log, ctx)


class WaitForLogsAction(Action):
    """Wait until at least ``expected`` log records were delivered, for SDKs that retry in the background."""

    @property
    def name(self) -> str:
        return "wait_for_logs"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        deadline = monotonic() + params.get("timeout_ms", 60000) / 1000.0
        while (actual := len(_delivered_logs(ctx))) < params["expected"]:
            if monotonic() >= deadline:
                raise AssertionError(f"Timed out waiting for {params['expected']} delivered log records, got {actual}")
            await asyncio.sleep(0.05)


class AssertLogBodiesAction(Action):
    """Assert the bodies of all delivered log records, in order and without duplicates."""

    @property
    def name(self) -> str:
        return "assert_log_bodies"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        actual = [record.body for record in _delivered_logs(ctx)]
        if not otlp_logs.same_value(actual, params["expected"]):
            raise AssertionError(f"Expected delivered log bodies {params['expected']!r}, got {actual!r}")


class AssertLogBatchSizesAction(Action):
    """Assert how many records each logs request had, refused requests included."""

    @property
    def name(self) -> str:
        return "assert_log_batch_sizes"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        actual = [len(otlp_logs.decode_batch(r).records) for r in _requests_on_path(ctx, LOGS_PATH)]
        if actual != params["expected"]:
            raise AssertionError(f"Expected log batches of {params['expected']} records, got {actual}")


class AssertLogsTransportAction(Action):
    """Assert the token, content type and encoding of every logs request."""

    @property
    def name(self) -> str:
        return "assert_logs_transport"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, LOGS_PATH)
        if not requests:
            raise AssertionError("No logs requests recorded")
        for request in requests:
            otlp_logs.decode_batch(request)
            token = request.query_params.get("token")
            if token != params.get("token", ctx.api_key):
                raise AssertionError(f"Expected ?token={params.get('token', ctx.api_key)}, got {token!r}")
            content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type != "application/json":
                raise AssertionError(f"Expected Content-Type application/json, got {content_type!r}")
            encoding = request.headers.get("content-encoding")
            if "content_encoding" in params and encoding != params["content_encoding"]:
                raise AssertionError(f"Expected Content-Encoding {params['content_encoding']!r}, got {encoding!r}")


class AssertLogResourceAction(Action):
    """Assert resource attributes of every log batch."""

    @property
    def name(self) -> str:
        return "assert_log_resource"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, LOGS_PATH)
        if not requests:
            raise AssertionError("No logs requests recorded")
        for request in requests:
            resource = otlp_logs.decode_batch(request).resource
            _check_attributes(resource, params, "the resource")
            for key, value in params.get("not_equal", {}).items():
                if resource.get(key) == value:
                    raise AssertionError(f"Expected the resource attribute {key!r} not to be {value!r}")


class AssertLogRecordAction(Action):
    """Assert one delivered log record. ``fields`` are raw wire fields, ``absent_fields`` must be left out."""

    @property
    def name(self) -> str:
        return "assert_log_record"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        record = _delivered_log(params, ctx)
        if "body" in params and not otlp_logs.same_value(record.body, params["body"]):
            raise AssertionError(f"Expected log body {params['body']!r}, got {record.body!r}")
        if "severity_number" in params and record.severity_number != params["severity_number"]:
            raise AssertionError(f"Expected severityNumber {params['severity_number']}, got {record.severity_number}")
        # The service lowercases the text, so its case carries no meaning.
        if "severity_text" in params and record.severity_text.upper() != params["severity_text"]:
            raise AssertionError(f"Expected severityText {params['severity_text']!r}, got {record.severity_text!r}")
        for field, expected in params.get("fields", {}).items():
            if not otlp_logs.same_value(record.raw.get(field), expected):
                raise AssertionError(f"Expected log field {field} to be {expected!r}, got {record.raw.get(field)!r}")
        for field in params.get("absent_fields", []):
            if field in record.raw:
                raise AssertionError(f"Expected log field {field} to be left out, got {record.raw[field]!r}")
        _check_attributes(record.attributes, params, "the log record")


class AssertLogAgeAction(Action):
    """Assert how long before its request arrived a log record was stamped."""

    @property
    def name(self) -> str:
        return "assert_log_age"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, LOGS_PATH)
        if not requests:
            raise AssertionError("No logs requests recorded")
        stamped_ms = otlp_logs.decode_batch(requests[0]).records[0].time_unix_nano / 1_000_000
        age_ms = requests[0].timestamp_ms - stamped_ms
        if not params["min_ms"] <= age_ms <= params["max_ms"]:
            raise AssertionError(
                f"Expected a log {params['min_ms']}-{params['max_ms']}ms older than its request, got {age_ms:.0f}ms"
            )


class AssertLogTimestampsIncreaseAction(Action):
    """Assert that each delivered log record is at least ``min_step_ns`` after the one before it."""

    @property
    def name(self) -> str:
        return "assert_log_timestamps_increase"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        times = [record.time_unix_nano for record in _delivered_logs(ctx)]
        if len(times) < 2:
            raise AssertionError(f"Need at least 2 delivered log records, got {len(times)}")
        for previous, current in zip(times, times[1:]):
            step = current - previous
            if step < params["min_step_ns"]:
                raise AssertionError(f"Expected log timestamps {params['min_step_ns']}ns apart, got {step}ns")


class AssertLogsPreservedOnRetryAction(Action):
    """Assert that the second logs request carries the records of the refused first one unchanged."""

    @property
    def name(self) -> str:
        return "assert_logs_preserved_on_retry"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, LOGS_PATH)
        if len(requests) < 2:
            raise AssertionError(f"Need at least 2 logs requests, got {len(requests)}")
        first, second = ([record.raw for record in otlp_logs.decode_batch(r).records] for r in requests[:2])
        if first != second:
            raise AssertionError(f"Log records changed between attempts: {first!r} became {second!r}")


class AssertLogRetryDelayAction(Action):
    """Assert when the second logs request came: ``min_ms`` after the first, or not before its Retry-After date."""

    # The SDK can run on another machine, whose clock differs a little.
    DATE_TOLERANCE_MS = 250
    # Shorter waits could be the SDK's own backoff.
    MIN_DATE_WAIT_MS = 3000

    @property
    def name(self) -> str:
        return "assert_log_retry_delay"

    async def execute(self, params: Dict[str, Any], ctx: "TestContext") -> Any:
        requests = _requests_on_path(ctx, LOGS_PATH)
        if len(requests) < 2:
            raise AssertionError(f"Need at least 2 logs requests, got {len(requests)}")
        if params.get("until_retry_after_date"):
            date = requests[0].response_headers["Retry-After"]
            date_ms = parsedate_to_datetime(date).timestamp() * 1000
            if date_ms - requests[0].timestamp_ms < self.MIN_DATE_WAIT_MS:
                raise AssertionError(f"The first logs request came too late to test a wait until {date}")
            early_ms = date_ms - requests[1].timestamp_ms
            if early_ms > self.DATE_TOLERANCE_MS:
                raise AssertionError(f"Expected no retry before {date}, got one {early_ms:.0f}ms early")
            return
        delay_ms = _arrival_ms(requests[1]) - _arrival_ms(requests[0])
        if delay_ms < params["min_ms"]:
            raise AssertionError(f"Expected at least {params['min_ms']}ms before the retry, got {delay_ms:.0f}ms")


# ============================================================================
# Action Registry
# ============================================================================


def get_all_actions() -> Dict[str, Action]:
    """
    Get all registered actions.

    Returns:
        Dictionary mapping action names to Action instances.
    """
    # Automatically discover all Action subclasses in this module
    import inspect
    import sys

    current_module = sys.modules[__name__]
    actions = {}

    for name, obj in inspect.getmembers(current_module, inspect.isclass):
        if issubclass(obj, Action) and obj is not Action:
            action_instance = obj()
            actions[action_instance.name] = action_instance

    return actions
