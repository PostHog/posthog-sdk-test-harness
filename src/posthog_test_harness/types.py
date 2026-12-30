"""Shared types for the test harness."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class InitRequest:
    """SDK initialization request."""

    api_key: str
    host: str
    flush_at: Optional[int] = None
    flush_interval_ms: Optional[int] = None
    max_retries: Optional[int] = None
    enable_compression: Optional[bool] = None
    disable_geoip: Optional[bool] = None
    historical_migration: Optional[bool] = None
    personal_api_key: Optional[str] = None
    super_properties: Optional[Dict[str, Any]] = None
    before_send: Optional[Dict[str, Any]] = None
    feature_flags_polling_interval_ms: Optional[int] = None
    feature_flags_polling_default: Optional[bool] = None
    logs: Optional[Dict[str, Any]] = None


@dataclass
class CaptureRequest:
    """Event capture request.

    UTC is preferred for ``timestamp``; adapters must convert non-UTC offsets
    to the equivalent UTC instant before sending the event.
    """

    distinct_id: str
    event: str
    properties: Optional[Dict[str, Any]] = None
    timestamp: Optional[str] = None
    options: Optional[Dict[str, Any]] = None
    uuid: Optional[str] = None
    pad_properties_to_bytes: Optional[int] = None
    marker: Optional[str] = None


@dataclass
class CaptureLogRequest:
    """Log capture request. Unset fields are left out of the adapter request.

    ``non_finite_attributes`` maps keys to ``NaN``, ``Infinity`` or ``-Infinity``, which JSON
    cannot carry as numbers; the adapter passes the native floats to the SDK.
    """

    body: str
    level: Optional[str] = None
    attributes: Optional[Dict[str, Any]] = None
    non_finite_attributes: Optional[Dict[str, str]] = None
    distinct_id: Optional[str] = None
    session_id: Optional[str] = None
    trace_id: Optional[str] = None
    span_id: Optional[str] = None
    trace_flags: Optional[int] = None
    use_logger: Optional[bool] = None


@dataclass
class FeatureFlagRequest:
    """Feature flag evaluation request."""

    key: str
    distinct_id: str
    person_properties: Optional[Dict[str, Any]] = None
    groups: Optional[Dict[str, Any]] = None
    group_properties: Optional[Dict[str, Any]] = None
    disable_geoip: Optional[bool] = None
    force_remote: Optional[bool] = None
    only_evaluate_locally: Optional[bool] = None
    person_property_keys_known_absent: Optional[List[str]] = None
    group_property_keys_known_absent: Optional[Dict[str, List[str]]] = None
    allow_remote_fallback: Optional[bool] = None
    device_id: Optional[str] = None

    def __post_init__(self) -> None:
        if self.only_evaluate_locally and self.force_remote:
            raise ValueError("only_evaluate_locally and force_remote cannot both be true")
        if self.allow_remote_fallback and (self.only_evaluate_locally or self.force_remote):
            raise ValueError("allow_remote_fallback conflicts with only_evaluate_locally and force_remote")


@dataclass
class HealthResponse:
    """SDK adapter health response."""

    sdk_name: str
    sdk_version: str
    adapter_version: str
    supports_parallel: bool = False
    capabilities: List[str] = field(default_factory=list)


@dataclass
class StateResponse:
    """SDK adapter state response."""

    pending_events: int
    total_events_captured: int
    total_events_sent: int
    total_retries: int
    last_error: Optional[str]
    requests_made: List[Dict[str, Any]]
    reported_drops: List[Dict[str, Any]] = field(default_factory=list)
    log_lines: List[str] = field(default_factory=list)


@dataclass
class MockResponse:
    """Configured mock server response.

    When v1_event_results is set, the mock server generates a V1 partial
    batch response (HTTP 200) with per-event results keyed by event UUID.
    Each entry can be a string shorthand ("ok", "retry", "drop", "warning")
    or a dict with explicit ``result`` and optional ``details`` keys.
    "limited" is a legacy shorthand; capture never sends it.

    When path is set, the response serves only requests to that path.

    When retry_after_date_ms is set, the response has a Retry-After HTTP date
    that many milliseconds after the request, rounded down to whole seconds.

    When raw_body is true, the body is sent byte for byte, without merging in
    the endpoint's default success fields.
    """

    status_code: int = 200
    headers: Dict[str, str] = field(default_factory=dict)
    body: Optional[str] = None
    v1_event_results: Optional[List[Any]] = None
    path: Optional[str] = None
    raw_body: bool = False
    retry_after_date_ms: Optional[int] = None


@dataclass
class RecordedRequest:
    """A request recorded by the mock server."""

    timestamp_ms: int
    method: str
    path: str
    headers: Dict[str, str]
    query_params: Dict[str, str]
    body_raw: bytes
    body_decompressed: Optional[str]
    parsed_events: Optional[List[Dict[str, Any]]]
    response_status: int
    response_headers: Dict[str, str]
    response_body: Optional[str]
    response_raw: bool = False
    # Every value of each query parameter, in request order; set for definitions requests.
    query_param_lists: Optional[Dict[str, List[str]]] = None
    # Monotonic arrival time in milliseconds, for elapsed-time checks that a wall-clock step must not skew.
    monotonic_ms: Optional[float] = None


@dataclass
class TestResult:
    """Result of a single test."""

    name: str
    passed: bool
    duration_ms: int
    message: Optional[str] = None
    details: Optional[Dict[str, Any]] = None


@dataclass
class TestSuiteResult:
    """Result of a test suite."""

    name: str
    results: List[TestResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if not r.passed)


@dataclass
class TestSummary:
    """Summary of all test results."""

    suites: List[TestSuiteResult] = field(default_factory=list)
    duration_ms: int = 0

    @property
    def total(self) -> int:
        return sum(suite.total for suite in self.suites)

    @property
    def passed(self) -> int:
        return sum(suite.passed for suite in self.suites)

    @property
    def failed(self) -> int:
        return sum(suite.failed for suite in self.suites)

    def add_suite(self, suite: TestSuiteResult) -> None:
        self.suites.append(suite)
