"""Analytics-v1 retry observations, including explicitly mock-authored responses.

These preserve the pinned source's selected-request and missing-field semantics;
they are not comprehensive delivery or per-event acknowledgement proofs.
"""

import json

from ..types import MockResponse
from .ai_steps import lane_requests, requests
from .analytics_wire_steps import STEPS as PREVIOUS_STEPS
from .analytics_wire_steps import first_request
from .contracts import BoundaryError, decode_json, json_equal
from .steps import Registry, expect, table

STEPS = Registry()
STEPS.definitions.extend(PREVIOUS_STEPS.definitions)
STEPS.requirements.update(PREVIOUS_STEPS.requirements)


RESPONSE_COLUMNS = {"status": "json", "headers": "json", "body": "json", "event_results": "json"}


def mock_response(row, path=None):
    """A row's ``body`` may key results by ``*`` to give every event in the request the same result."""
    body, event_results = row.get("body"), row.get("event_results")
    results = body.get("results") if isinstance(body, dict) else None
    if isinstance(results, dict) and list(results) == ["*"] and event_results is None:
        body, event_results = None, {"*": results["*"]}
    elif isinstance(body, (dict, list)):
        body = json.dumps(body)
    return MockResponse(
        status_code=row["status"],
        headers=row.get("headers") or {},
        body=body,
        v1_event_results=event_results,
        path=path,
    )


@STEPS.step("the mock serves these ordered analytics responses:", "dataTable")
async def responses(ctx, step):
    rows = table(step, RESPONSE_COLUMNS, optional=("headers", "body", "event_results"))
    ctx.server.state.set_response_queue([mock_response(r) for r in rows])


@STEPS.step("the mock serves these ordered AI responses:", "dataTable")
async def ai_responses(ctx, step):
    rows = table(step, RESPONSE_COLUMNS, optional=("headers", "body", "event_results"))
    ctx.server.state.set_response_queue([mock_response(r, "/i/v1/ai/events") for r in rows])


@STEPS.step(r'the SDK is initialized with token "([^"]*)" and maximum retries ([0-9]+)', routes=("/setup",))
async def setup_retries(ctx, step, token, count):
    await ctx.call("/setup", {"project_token": token, "config": {"host": ctx.server.url, "max_retries": int(count)}})


def retry_requests(ctx):
    """All requests, as in the pinned source, or only those that an ordered table in the same case compared."""
    observed = getattr(ctx, "ordered_requests", None) or requests(ctx)
    expect(len(observed) >= 2, "retry_requests", "Need at least two recorded requests")
    return observed


@STEPS.step(r'the present event "(uuid|timestamp)" lists in requests zero and one should be identical')
async def preserved_events(ctx, step, field):
    observed = retry_requests(ctx)
    values = [[event[field] for event in (request.parsed_events or []) if field in event] for request in observed[:2]]
    expect(values[0] == values[1], "retry_event_" + field, f"First two requests differ in present {field} lists")


@STEPS.step("every received batch should have no duplicate nonempty UUIDs")
async def no_duplicates(ctx, step):
    observed = requests(ctx)
    expect(bool(observed), "missing_request", "No requests recorded")
    for request in observed:
        values = [event["uuid"] for event in (request.parsed_events or []) if event.get("uuid")]
        expect(len(values) == len(set(values)), "batch_duplicate_uuid", "Duplicate nonempty UUID in a batch")


@STEPS.step("all recorded request attempts should be consecutive integers starting at one")
async def attempts(ctx, step):
    for index, request in enumerate(retry_requests(ctx), 1):
        value = request.headers.get("posthog-attempt")
        try:
            actual = int(value) if value is not None else None
        except ValueError:
            actual = None
        expect(actual == index, "retry_attempt", f"Request {index - 1} attempt is not {index}")


@STEPS.step("all recorded request IDs should equal the nonempty first request ID")
async def preserved_request_id(ctx, step):
    observed = retry_requests(ctx)
    identity = observed[0].headers.get("posthog-request-id")
    expect(bool(identity), "retry_request_id", "First request ID is missing")
    expect(
        all(r.headers.get("posthog-request-id") == identity for r in observed[1:]),
        "retry_request_id",
        "Request ID changed on retry",
    )


@STEPS.step(
    r'the first two request headers "(posthog-request-id|posthog-request-timestamp)" should be nonempty and different'
)
async def different_headers(ctx, step, name):
    observed = retry_requests(ctx)
    first, second = [r.headers.get(name) for r in observed[:2]]
    expect(
        bool(first) and bool(second) and first != second,
        "different_request_header",
        f"First two {name} values must differ",
    )


@STEPS.step("at least one recorded response should have status 200")
async def any_success(ctx, step):
    expect(any(r.response_status == 200 for r in requests(ctx)), "retry_success", "No recorded response has status 200")


def created_at(request):
    try:
        body = json.loads(request.body_decompressed or "")
    except json.JSONDecodeError:
        body = None
    return body.get("created_at") if isinstance(body, dict) else None


@STEPS.step("the analytics capture requests should be, in order:", "dataTable")
async def ordered_analytics_requests(ctx, step):
    """The rows are all the analytics capture requests.

    Request ID and created_at cells are labels: rows that share a label share one
    nonempty value, and rows with different labels have different values.

    A server SDK's flush may return only after its retries. A client SDK has to keep
    newer events out of a waiting retry, so when the rows have a retry, its last capture
    must come after the first attempt and before the retry.
    """
    rows = table(
        step, {"events": "json", "posthog-attempt": "json", "posthog-request-id": "string", "created_at": "string"}
    )
    observed = ctx.ordered_requests = lane_requests(ctx, "analytics")
    sent = [[event.get("event") for event in (request.parsed_events or [])] for request in observed]
    expect(
        json_equal(sent, [row["events"] for row in rows]),
        "ordered_request_events",
        f"Analytics capture requests carried these events, in order: {sent}",
    )
    attempts = [request.headers.get("posthog-attempt") for request in observed]
    expect(
        attempts == [str(row["posthog-attempt"]) for row in rows],
        "ordered_request_attempt",
        f"Analytics capture requests had these attempts, in order: {attempts}",
    )
    for name, values in (
        ("posthog-request-id", [request.headers.get("posthog-request-id") for request in observed]),
        ("created_at", [created_at(request) for request in observed]),
    ):
        expect(
            all(isinstance(value, str) and bool(value) for value in values),
            "ordered_request_identity",
            f"An analytics capture request has no {name}",
        )
        for index, (row, value) in enumerate(zip(rows, values)):
            for earlier in range(index):
                same = rows[earlier][name] == row[name]
                expect(
                    (values[earlier] == value) == same,
                    "ordered_request_identity",
                    f"Analytics capture requests {earlier} and {index} should have "
                    f"{'the same' if same else 'different'} {name} values",
                )
    retry = next((index for index, row in enumerate(rows) if row["posthog-attempt"] > 1), None)
    if retry is not None and ctx.profile["sdk_type"] == "client":
        if getattr(ctx, "analytics_requests_at_capture", 0) != retry:
            raise BoundaryError(
                "no_retry_overlap", "No retry was waiting when the new event was captured", "blocked_fixture"
            )


@STEPS.step(r"the first inter-request delay should be at least ([0-9]+) milliseconds")
async def first_delay(ctx, step, minimum):
    observed = retry_requests(ctx)
    delay = observed[1].timestamp_ms - observed[0].timestamp_ms
    expect(delay >= int(minimum), "retry_delay", f"First inter-request delay {delay}ms is below {minimum}ms")


@STEPS.step("exactly one recorded request excluding paths containing /flags should have been received")
async def no_retry(ctx, step):
    observed = [r for r in requests(ctx) if "/flags" not in r.path]
    expect(len(observed) == 1, "terminal_request_count", "Expected exactly one request excluding /flags paths")


def response_body(ctx, request=None):
    body = (request or first_request(ctx)).response_body
    expect(bool(body), "mock_response_body", "First mock-authored response has no body")
    try:
        return decode_json(body)
    except (ValueError, TypeError):
        expect(False, "mock_response_body", "First mock-authored response is not JSON")


def response_results(ctx, request=None):
    body = response_body(ctx, request)
    results = body.get("results") if isinstance(body, dict) else None
    expect(isinstance(results, dict), "mock_results_map", "First mock-authored response results is not an object")
    return results


@STEPS.step(r"the first mock-authored response should have status ([0-9]+)")
async def response_status(ctx, step, status):
    expect(
        first_request(ctx).response_status == int(status), "mock_response_status", "First mock response status differs"
    )


@STEPS.step("the first mock-authored response should contain a results object")
async def results_map(ctx, step):
    response_results(ctx)


@STEPS.step(r'every first mock-authored response result should equal "([^"]*)"')
async def results_equal(ctx, step, expected):
    for entry in response_results(ctx).values():
        expect(
            (entry.get("result") if isinstance(entry, dict) else entry) == expected,
            "mock_result_value",
            "First mock response result differs",
        )


@STEPS.step(r"the first mock-authored response should contain exactly ([0-9]+) results")
async def results_count(ctx, step, count):
    body = response_body(ctx)
    expect(
        len(body.get("results", {})) == int(count), "mock_results_count", "First mock response results count differs"
    )


@STEPS.step(r"the first mock-authored response Retry-After should be (present|absent)")
async def response_retry_after(ctx, step, presence):
    headers = first_request(ctx).response_headers
    value = headers.get("Retry-After") or headers.get("retry-after")
    expect(
        (value is not None) == (presence == "present"),
        "mock_retry_after",
        f"First mock Retry-After should be {presence}",
    )


@STEPS.step("the first mock-authored response should echo the nonempty sent request ID")
async def response_echo(ctx, step):
    request = first_request(ctx)
    sent = request.headers.get("posthog-request-id")
    headers = request.response_headers
    echoed = headers.get("PostHog-Request-Id") or headers.get("posthog-request-id")
    expect(
        bool(sent) and echoed is not None and echoed == sent,
        "mock_request_id_echo",
        "Mock response does not echo sent request ID",
    )
