"""Mock server state management."""

import gzip
import json
import logging
import re
import threading
import time
import uuid as uuid_module
from collections import deque
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from typing import Any, Deque, Dict, List, Optional, Tuple

from ..types import MockResponse, RecordedRequest
from .endpoints.capture import is_v1_capture_path
from .endpoints.logs import is_logs_path, logs_content_encoding

logger = logging.getLogger(__name__)

TEST_ID_HEADER = "x-test-id"

_LEGACY_DEFINITIONS = "legacy"
_V2_DEFINITIONS = "v2"
_EMPTY_DEFINITIONS: Dict[str, Any] = {"flags": [], "cohorts": {}, "group_type_mapping": {}}


# One If-None-Match list member: ``*``, or an entity tag whose quoted part may hold commas.
# An unquoted tag, as the Gherkin steps serve, runs to the next comma or space.
_IF_NONE_MATCH_MEMBER = re.compile(r'\s*(\*|(?:W/)?"[^"]*"|[^\s,]+)\s*(?:,|$)')


def _etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    """``If-None-Match`` weak comparison: ``*`` or any listed tag, ignoring a ``W/`` prefix."""
    if if_none_match is None:
        return False
    tags: List[str] = []
    position = 0
    while position < len(if_none_match) and (member := _IF_NONE_MATCH_MEMBER.match(if_none_match, position)):
        tags.append(member.group(1))
        position = member.end()
    return "*" in tags or etag.removeprefix("W/") in [tag.removeprefix("W/") for tag in tags]


_V1_RETRYABLE_STATUSES = {408, 500, 503, 504}

_V1_ERROR_TAGS: Dict[int, str] = {
    400: "request_parsing_error",
    401: "missing_authorization",
    402: "billing_limit_exceeded",
    408: "body_read_timeout",
    413: "payload_too_large",
    415: "unsupported_content_type",
    500: "internal_error",
    503: "service_unavailable",
    504: "gateway_timeout",
}


# Default ``details`` capture sends with each shorthand result.
_V1_SHORTHAND_DETAILS: Dict[str, str] = {
    "retry": "not_persisted",
    "drop": "invalid_event",
    "warning": "person_processing_disabled",
    # Legacy shorthand kept for pinned sdk-specs features; capture never sends "limited".
    "limited": "person_processing_disabled",
}


def _same_path(a: str, b: str) -> bool:
    return a.rstrip("/") == b.rstrip("/")


def _take_response(queue: Deque[MockResponse], default: MockResponse, path: str) -> MockResponse:
    """Pop the first queued response for ``path``; responses without a path match any request."""
    for i, response in enumerate(queue):
        if response.path is None or _same_path(response.path, path):
            del queue[i]
            return response
    return default


def _uuid_key(raw: Any, index: int) -> str:
    """Capture keys results by the parsed uuid, so two spellings of one uuid are the same event."""
    if not isinstance(raw, str):
        return f"unknown-{index}"
    try:
        return str(uuid_module.UUID(raw))
    except ValueError:
        return raw


def _v1_results(events: List[Dict[str, Any]], result_values: Any) -> tuple[Dict[str, Any], bool]:
    """Build capture's UUID-keyed results map for one request.

    ``result_values`` apply by event position, or ``{"*": result}`` applies one result to
    every event. Like capture, a repeated uuid keeps the first copy's result and adds
    ``duplicates_dropped`` to it; later copies get no entry.
    """
    results: Dict[str, Any] = {}
    has_retry = False
    for i, ev in enumerate(events):
        key = _uuid_key(ev.get("uuid"), i)
        if key in results:
            results[key]["duplicates_dropped"] = results[key].get("duplicates_dropped", 0) + 1
            continue
        if isinstance(result_values, dict):
            raw = result_values["*"]
        else:
            raw = result_values[i] if i < len(result_values) else "ok"
        if isinstance(raw, dict):
            entry = dict(raw)
        else:
            entry = {"result": raw}
            if raw in _V1_SHORTHAND_DETAILS:
                entry["details"] = _V1_SHORTHAND_DETAILS[raw]
        if entry.get("result") == "retry":
            has_retry = True
        results[key] = entry
    return results, has_retry


class MockServerState:
    """Manages mock server state including request recording and response configuration.

    Supports optional partitioning by test_id for parallel test execution.
    When test_id is None, uses global (unpartitioned) state identical to the
    original behavior. When test_id is provided, state is isolated per test.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()

        # Global state (used when test_id is None)
        self._requests: List[RecordedRequest] = []
        self._response_queue: Deque[MockResponse] = deque()
        self._default_response = MockResponse()

        # Partitioned state (used when test_id is provided)
        self._partitioned_requests: Dict[str, List[RecordedRequest]] = {}
        self._partitioned_response_queue: Dict[str, Deque[MockResponse]] = {}
        self._partitioned_default_response: Dict[str, MockResponse] = {}

        # Definitions GETs have independent configuration/accounting, including
        # the global (None) partition; polling must not consume capture responses.
        # Each partition holds a legacy snapshot and, optionally, a v=2 snapshot,
        # each with an optional ETag.
        self._definitions: Dict[Optional[str], Dict[str, Tuple[Dict[str, Any], Optional[str]]]] = {}
        self._definition_auth: Dict[Optional[str], tuple[str, str]] = {}
        self._definition_requests: Dict[Optional[str], List[RecordedRequest]] = {}

    def set_definitions(
        self,
        definitions: Dict[str, Any],
        api_key: str = "phc_test_key",
        personal_api_key: str = "phx_test_key",
        test_id: Optional[str] = None,
        *,
        etag: Optional[str] = None,
    ) -> None:
        """Replace the legacy snapshot; omission must not retain an older version.

        The legacy snapshot answers every definitions request except one with exactly one
        ``v`` query parameter equal to ``2`` while a v=2 snapshot is set. With ``etag``, the
        response carries that ETag and a matching ``If-None-Match`` gets 304.
        """
        with self._lock:
            self._set_document(_LEGACY_DEFINITIONS, definitions, etag, test_id)
            self._definition_auth[test_id] = (api_key, personal_api_key)

    def set_v2_definitions(
        self,
        definitions: Dict[str, Any],
        api_key: Optional[str] = None,
        personal_api_key: Optional[str] = None,
        test_id: Optional[str] = None,
        *,
        etag: Optional[str] = None,
    ) -> None:
        """Replace the snapshot served to a definitions request with exactly one ``v=2``.

        Until one is set, such a request gets the legacy snapshot and its ETag, as the flags
        service answers a project without config version 2 flags. Credentials are shared with
        the legacy snapshot; given ones replace them, even when empty, and ``None`` keeps them.
        """
        with self._lock:
            self._set_document(_V2_DEFINITIONS, definitions, etag, test_id)
            if api_key is not None or personal_api_key is not None:
                current = self._definition_auth.get(test_id, ("phc_test_key", "phx_test_key"))
                self._definition_auth[test_id] = (
                    current[0] if api_key is None else api_key,
                    current[1] if personal_api_key is None else personal_api_key,
                )

    def remove_v2_definitions(self, test_id: Optional[str] = None) -> None:
        """Stop serving a v=2 snapshot, so a v=2 request gets the legacy snapshot again."""
        with self._lock:
            self._definitions.get(test_id, {}).pop(_V2_DEFINITIONS, None)

    def _set_document(
        self, feed: str, definitions: Dict[str, Any], etag: Optional[str], test_id: Optional[str]
    ) -> None:
        """Store one snapshot as a copy. Must be called with lock held."""
        document = deepcopy({**_EMPTY_DEFINITIONS, **definitions})
        self._definitions.setdefault(test_id, {})[feed] = (document, etag)

    def get_definition_requests(self, test_id: Optional[str] = None) -> List[RecordedRequest]:
        with self._lock:
            return list(self._definition_requests.get(test_id, []))

    def record_definition_request(
        self,
        path: str,
        headers: Dict[str, str],
        query_params: Dict[str, str],
        query_param_lists: Optional[Dict[str, List[str]]] = None,
    ) -> RecordedRequest:
        """Serve definitions with project token and privileged Bearer authentication.

        ``query_param_lists`` holds every value of each query parameter; without it each
        parameter has the single value in ``query_params``.
        """
        if query_param_lists is None:
            query_param_lists = {key: [value] for key, value in query_params.items()}
        with self._lock:
            test_id = headers.get(TEST_ID_HEADER)
            api_key, personal_api_key = self._definition_auth.get(test_id, ("phc_test_key", "phx_test_key"))
            authorized = (
                query_params.get("token") == api_key
                and headers.get("authorization", "").split() == ["Bearer", personal_api_key]
            )
            documents = self._definitions.get(test_id, {})
            feed = _V2_DEFINITIONS if query_param_lists.get("v") == ["2"] else _LEGACY_DEFINITIONS
            body, etag = documents.get(feed) or documents.get(_LEGACY_DEFINITIONS) or (_EMPTY_DEFINITIONS, None)
            response_body: Optional[str]
            if not authorized:
                status, response_headers = 401, {}
                response_body = json.dumps({"error": "Invalid definitions credentials"})
            elif etag is not None and _etag_matches(headers.get("if-none-match"), etag):
                status, response_headers, response_body = 304, {"ETag": etag}, None
            else:
                status, response_headers = 200, ({"ETag": etag} if etag is not None else {})
                response_body = json.dumps(body)
            recorded = RecordedRequest(
                timestamp_ms=int(time.time() * 1000),
                monotonic_ms=time.monotonic() * 1000,
                method="GET",
                path=path,
                headers=dict(headers),
                query_params=dict(query_params),
                body_raw=b"",
                body_decompressed=None,
                parsed_events=None,
                response_status=status,
                response_headers=response_headers,
                response_body=response_body,
                query_param_lists={key: list(values) for key, values in query_param_lists.items()},
            )
            self._definition_requests.setdefault(test_id, []).append(recorded)
            return recorded

    def _ensure_partition(self, test_id: str) -> None:
        """Ensure a partition exists for the given test_id. Must be called with lock held."""
        if test_id not in self._partitioned_requests:
            self._partitioned_requests[test_id] = []
        if test_id not in self._partitioned_response_queue:
            self._partitioned_response_queue[test_id] = deque()
        if test_id not in self._partitioned_default_response:
            self._partitioned_default_response[test_id] = MockResponse()

    def record_request(
        self,
        method: str,
        path: str,
        headers: Dict[str, str],
        query_params: Dict[str, str],
        body_raw: bytes,
        *,
        response_override: Optional[MockResponse] = None,
    ) -> RecordedRequest:
        """Record an incoming request and return the response to send.

        The test_id is extracted from the X-Test-Id header. When present,
        the request is recorded in the partition for that test_id and the
        response is taken from that partition's queue. When absent, uses
        global state. An explicit response_override applies to this request only
        and leaves the configured response queue untouched.
        """
        with self._lock:
            # Extract test_id from headers (already lowercased by server.py)
            test_id = headers.get(TEST_ID_HEADER)

            # Decompress body if needed
            body_decompressed = None
            if is_logs_path(path):
                encoding = logs_content_encoding(headers, query_params)
            else:
                encoding = headers.get("content-encoding")
            if encoding == "gzip":
                try:
                    body_decompressed = gzip.decompress(body_raw).decode("utf-8")
                except Exception:
                    body_decompressed = None
            else:
                try:
                    body_decompressed = body_raw.decode("utf-8")
                except Exception:
                    body_decompressed = None

            # Try to parse events from body. A log batch holds none.
            parsed_events = None if is_logs_path(path) else self._parse_events(body_decompressed)

            # Get response from the appropriate queue, unless this request has
            # its own response (for example, an isolated delayed fixture).
            if test_id is not None:
                self._ensure_partition(test_id)
            if response_override is not None:
                response_config = response_override
            elif test_id is not None:
                response_config = _take_response(
                    self._partitioned_response_queue[test_id], self._partitioned_default_response[test_id], path
                )
            else:
                response_config = _take_response(self._response_queue, self._default_response, path)

            if response_config.retry_after_date_ms is not None:
                at = datetime.now(timezone.utc) + timedelta(milliseconds=response_config.retry_after_date_ms)
                headers_with_date = {**response_config.headers, "Retry-After": format_datetime(at, usegmt=True)}
                response_config = replace(response_config, headers=headers_with_date)

            # Handle V1 partial batch response template
            if response_config.v1_event_results is not None and parsed_events:
                results, has_retry = _v1_results(parsed_events, response_config.v1_event_results)
                resp_headers = dict(response_config.headers)
                if has_retry:
                    resp_headers.setdefault("Retry-After", "1")
                response_config = MockResponse(
                    status_code=200,
                    headers=resp_headers,
                    body=json.dumps({"results": results}),
                )

            # Add V1-specific response headers and error bodies for
            # configured non-200 responses on the v1 capture path.
            if is_v1_capture_path(path):
                v1_headers = dict(response_config.headers)
                v1_headers.setdefault(
                    "Date",
                    datetime.now(timezone.utc).strftime(
                        "%a, %d %b %Y %H:%M:%S GMT"
                    ),
                )
                req_id = headers.get("posthog-request-id")
                if req_id:
                    v1_headers.setdefault("PostHog-Request-Id", req_id)

                status = response_config.status_code
                if status in _V1_RETRYABLE_STATUSES:
                    v1_headers.setdefault("Retry-After", "1")

                v1_body = response_config.body
                if v1_body is None and status >= 400:
                    tag = _V1_ERROR_TAGS.get(status, "server_error")
                    v1_body = json.dumps({
                        "error": tag,
                        "error_description": f"Mock server returned {status}",
                        "error_uri": "https://posthog.com/docs/api",
                    })
                elif v1_body is None and status == 200 and response_config.v1_event_results is None and parsed_events:
                    default_results, _ = _v1_results(parsed_events, [])
                    v1_body = json.dumps({"results": default_results})

                response_config = MockResponse(
                    status_code=status,
                    headers=v1_headers,
                    body=v1_body,
                    v1_event_results=response_config.v1_event_results,
                    raw_body=response_config.raw_body,
                )

            # Create recorded request
            request = RecordedRequest(
                timestamp_ms=int(time.time() * 1000),
                monotonic_ms=time.monotonic() * 1000,
                method=method,
                path=path,
                headers=dict(headers),
                query_params=dict(query_params),
                body_raw=body_raw,
                body_decompressed=body_decompressed,
                parsed_events=parsed_events,
                response_status=response_config.status_code,
                response_headers=dict(response_config.headers),
                response_body=response_config.body,
                response_raw=response_config.raw_body,
            )

            # Store in the appropriate partition
            if test_id is not None:
                self._partitioned_requests[test_id].append(request)
            else:
                self._requests.append(request)

            return request

    def _parse_events(self, body_decompressed: Optional[str]) -> Optional[List[Dict]]:
        """Parse events from a decompressed request body."""
        if not body_decompressed:
            return None

        try:
            data = json.loads(body_decompressed)
            logger.debug(
                f"Parsed body: type={type(data).__name__}, "
                f"keys={list(data.keys()) if isinstance(data, dict) else 'N/A'}"
            )

            # Handle multiple request formats (matches Rust capture service)
            if isinstance(data, list):
                # Array format (posthog-js batched): [{event1}, {event2}, ...]
                parsed_events = data
                logger.debug(f"Array of {len(parsed_events)} events")
                if parsed_events:
                    first_event = parsed_events[0]
                    logger.debug(f"First event keys: {list(first_event.keys())}")
                    logger.debug(f"First event has properties: {'properties' in first_event}")
                    props = first_event.get("properties")
                    logger.debug(f"Properties value: {props}")
                    logger.debug(f"Properties type: {type(props).__name__ if props else 'None'}")
                    if props and isinstance(props, dict):
                        logger.debug(f"Properties keys: {list(props.keys())[:5]}")
                        logger.debug(f"Properties has $distinct_id: {'$distinct_id' in props}")
                        logger.debug(f"Properties.$distinct_id: {props.get('$distinct_id')}")
                return parsed_events
            elif isinstance(data, dict):
                if "batch" in data:
                    # Batch format (server SDKs): {"api_key": "...", "batch": [...]}
                    parsed_events = data["batch"]
                    logger.debug(f"Found batch with {len(parsed_events)} events")
                    return parsed_events
                elif "data" in data and isinstance(data["data"], list):
                    # Data array format (if SDK wraps in data key): {"data": [...]}
                    parsed_events = data["data"]
                    logger.debug(f"Found data array with {len(parsed_events)} events")
                    return parsed_events
                else:
                    # Single event format: {event: "...", properties: {...}}
                    logger.debug("Single event format")
                    return [data]
        except Exception as e:
            logger.warning(f"Failed to parse events from body: {e}")
            logger.debug(f"Body preview: {body_decompressed[:200]}")

        return None

    def get_requests(self, test_id: Optional[str] = None) -> List[RecordedRequest]:
        """Get all recorded requests, optionally filtered by test_id."""
        with self._lock:
            if test_id is not None:
                return list(self._partitioned_requests.get(test_id, []))
            return list(self._requests)

    def clear_requests(self, test_id: Optional[str] = None) -> None:
        """Clear recorded requests, optionally for a specific test_id."""
        with self._lock:
            self._definition_requests.pop(test_id, None)
            if test_id is not None:
                if test_id in self._partitioned_requests:
                    self._partitioned_requests[test_id].clear()
            else:
                self._requests.clear()

    def set_response_queue(self, responses: List[MockResponse], test_id: Optional[str] = None) -> None:
        """Set a queue of responses to return for subsequent requests."""
        with self._lock:
            if test_id is not None:
                self._ensure_partition(test_id)
                self._partitioned_response_queue[test_id] = deque(responses)
            else:
                self._response_queue = deque(responses)

    def set_default_response(self, response: MockResponse, test_id: Optional[str] = None) -> None:
        """Set the default response when the queue is empty."""
        with self._lock:
            if test_id is not None:
                self._ensure_partition(test_id)
                self._partitioned_default_response[test_id] = response
            else:
                self._default_response = response

    def reset(self, test_id: Optional[str] = None) -> None:
        """Reset state. When test_id is provided, only resets that partition."""
        with self._lock:
            self._definitions.pop(test_id, None)
            self._definition_auth.pop(test_id, None)
            self._definition_requests.pop(test_id, None)
            if test_id is not None:
                self._partitioned_requests.pop(test_id, None)
                self._partitioned_response_queue.pop(test_id, None)
                self._partitioned_default_response.pop(test_id, None)
            else:
                self._requests.clear()
                self._response_queue.clear()
                self._default_response = MockResponse()
