"""Public behavior and deliberate defect regressions over the draft2 HTTP adapter."""

import json
from types import SimpleNamespace

import pytest

from posthog_test_harness.v2.analytics_outcome_steps import STEPS as OUTCOME_STEPS
from posthog_test_harness.v2.analytics_retry_steps import STEPS
from posthog_test_harness.v2.contracts import BoundaryError, Contracts
from posthog_test_harness.v2.report import strict_exit_code
from posthog_test_harness.v2.runner import run
from tests.v2_analytics_wire_host import AnalyticsWireHost
from tests.v2_flush_host import serve

FEATURE = "migration/yaml-parity-v1/capture-analytics-v1-retry.feature"


@pytest.fixture(scope="module")
def contracts():
    return Contracts()


def save_receipt(path, report, diagnostics):
    (path / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    (path / "diagnostics.json").write_text(json.dumps(diagnostics, indent=2) + "\n")


@pytest.mark.parametrize(
    "defect,index,code",
    [
        ("retry_uuid", 0, "retry_event_uuid"),
        ("retry_timestamp", 1, "retry_event_timestamp"),
        ("duplicate_uuids", 3, "batch_duplicate_uuid"),
        ("frozen_attempt", 5, "retry_attempt"),
        ("replace_request_id", 6, "retry_request_id"),
        ("reuse_request_id", 7, "different_request_header"),
        ("frozen_request_timestamp", 8, "different_request_header"),
        ("missing_header:PostHog-Request-Id", 14, "mock_request_id_echo"),
        ("no_retry", 15, "request_count"),
        ("ignore_retry_after", 20, "retry_delay"),
        ("retry_terminal", 21, "terminal_request_count"),
        ("no_backoff", 27, "retry_delay"),
        ("exceed_retry_budget", 28, "request_count"),
    ],
)
async def test_native_http_defects_fail_with_source_and_call_attribution(
    contracts, tmp_path, defect, index, code, specs, case_ids
):
    async with serve(contracts, host_type=AnalyticsWireHost, defect=defect) as (host, url):
        report, diagnostics = await run(
            contracts, specs, [FEATURE], url, host.profile["id"], case_ids=[case_ids[index]]
        )
    save_receipt(tmp_path, report, diagnostics)
    result = report["results"][index]["result"]
    assert result["status"] == "failed_assertion", result
    assert result["failure"]["code"] == code
    assert result["failure"]["failed_step"]["source"]["path"] == FEATURE
    assert len(host.closed) == 1 and strict_exit_code(contracts, report) == 1


def observation(events=None, **kwargs):
    return SimpleNamespace(
        parsed_events=events,
        path="/i/v1/analytics/events",
        headers={},
        response_headers={},
        response_body=None,
        response_status=503,
        timestamp_ms=0,
        **kwargs,
    )


@pytest.mark.parametrize("field", ["uuid", "timestamp"])
async def test_preservation_uses_only_first_two_filtered_lists_including_null(field):
    text = f'the present event "{field}" lists in requests zero and one should be identical'
    observed = [observation([{}, {field: None}]), observation([{field: None}, {}]), observation([{field: "different"}])]
    await check(text, observed)
    observed[1].parsed_events = [{}]
    with pytest.raises(BoundaryError, match="differ"):
        await check(text, observed)
    observed[0].parsed_events = []
    await check(text, observed)
    with pytest.raises(BoundaryError, match="at least two"):
        await check(text, observed[:1])


ORDERED_REQUESTS = (
    ("events", "posthog-attempt", "posthog-request-id", "created_at"),
    ('["first"]', "1", "A", "A"),
    ('["first"]', "2", "A", "A"),
    ('["new"]', "1", "B", "B"),
)


def ordered_requests(**changes):
    """Three analytics requests that match ORDERED_REQUESTS, with (index, value) changes by field."""
    values = {
        "events": [["first"], ["first"], ["new"]],
        "attempt": ["1", "2", "1"],
        "request_id": ["id-1", "id-1", "id-2"],
        "created_at": ["t-1", "t-1", "t-2"],
    }
    for field, (index, value) in changes.items():
        values[field][index] = value
    requests = []
    for events, attempt, request_id, created_at in zip(*values.values()):
        request = observation([{"event": name} for name in events])
        request.headers = {"posthog-attempt": attempt, "posthog-request-id": request_id}
        request.body_decompressed = json.dumps({"created_at": created_at, "batch": []})
        requests.append(request)
    return requests


async def capture_after(ctx, received, named=False):
    """Run a capture step at the moment the mock has received these requests."""
    received = list(received)

    async def call(route, args):
        assert route == "/capture"
        # Another request arrives before the adapter answers. It is not one that was sent before the capture.
        received.append(observation())

    text = "capture is called with JSON arguments:"
    argument = {"docString": {"mediaType": "application/json", "content": '{"distinct_id":"test_user","event":"new"}'}}
    if named:
        text, argument = 'capture is called with distinct id "test_user" and event "new"', {}
    step = SimpleNamespace(text=text, argument=argument, source={"path": FEATURE, "line": 1})
    handler, args = STEPS.bind(step)
    state = SimpleNamespace(get_requests=lambda: received)
    capturing = SimpleNamespace(call=call, server=SimpleNamespace(state=state))
    await handler(capturing, step, *args)
    ctx.analytics_requests_at_capture = capturing.analytics_requests_at_capture


async def check_ordered(observed, rows=ORDERED_REQUESTS, **options):
    argument = {"dataTable": {"rows": [{"cells": [{"value": value} for value in row]} for row in rows]}}
    return await check("the analytics capture requests should be, in order:", observed, argument, **options)


async def test_ordered_requests_match_events_attempts_and_identity_labels():
    observed = ordered_requests()
    await check_ordered(observed)
    other_lane = observation([{"event": "$ai_generation"}])
    other_lane.path = "/i/v1/ai/events"
    await check_ordered([other_lane, *observed])


@pytest.mark.parametrize(
    "changes,code",
    [
        # A new event joins the retry, or the retry leaves its event out.
        ({"events": (1, ["first", "new"])}, "ordered_request_events"),
        ({"events": (1, [])}, "ordered_request_events"),
        ({"attempt": (1, "1")}, "ordered_request_attempt"),
        ({"attempt": (2, "3")}, "ordered_request_attempt"),
        ({"attempt": (0, None)}, "ordered_request_attempt"),
        ({"request_id": (1, "id-3")}, "ordered_request_identity"),
        ({"request_id": (2, "id-1")}, "ordered_request_identity"),
        ({"request_id": (2, "")}, "ordered_request_identity"),
        ({"created_at": (1, "t-3")}, "ordered_request_identity"),
        ({"created_at": (2, "t-1")}, "ordered_request_identity"),
        ({"created_at": (2, None)}, "ordered_request_identity"),
    ],
)
async def test_ordered_requests_reject_each_difference(changes, code):
    with pytest.raises(BoundaryError) as error:
        await check_ordered(ordered_requests(**changes))
    assert error.value.code == code


@pytest.mark.parametrize("captured_after", [0, 2])
async def test_client_without_a_waiting_retry_at_the_new_event_is_blocked_not_passed(captured_after):
    await check_ordered(ordered_requests(), sdk_type="client", captured_after=1)
    # A server SDK's flush may wait for its retries, so its new event may come after them.
    await check_ordered(ordered_requests(), sdk_type="server", captured_after=captured_after)
    with pytest.raises(BoundaryError) as error:
        await check_ordered(ordered_requests(), sdk_type="client", captured_after=captured_after)
    assert (error.value.kind, error.value.code) == ("blocked_fixture", "no_retry_overlap")
    with pytest.raises(BoundaryError) as error:
        await check_ordered(ordered_requests(attempt=(1, "1")), sdk_type="client", captured_after=captured_after)
    assert error.value.kind == "failed_assertion"


async def test_client_overlap_is_checked_for_either_capture_step():
    ctx = SimpleNamespace(profile={"sdk_type": "client"})
    observed = ordered_requests()
    ctx.server = SimpleNamespace(state=SimpleNamespace(get_requests=lambda: observed))
    await capture_after(ctx, observed[:1], named=True)
    await check_ordered(observed, ctx=ctx)
    await capture_after(ctx, observed[:2], named=True)
    with pytest.raises(BoundaryError) as error:
        await check_ordered(observed, ctx=ctx)
    assert error.value.code == "no_retry_overlap"


async def test_ordered_requests_without_a_retry_need_no_overlap():
    first, _, new = ordered_requests()
    rows = (ORDERED_REQUESTS[0], ORDERED_REQUESTS[1], ORDERED_REQUESTS[3])
    await check_ordered([first, new], rows=rows, sdk_type="client", captured_after=1)


async def test_checks_after_an_ordered_table_read_the_requests_it_compared():
    flags = observation()
    flags.path, flags.response_body = "/flags/", '{"flags":{}}'
    observed = ordered_requests()
    for request, uuids in zip(observed, (["sent", "again"], ["again"], ["later"])):
        request.parsed_events = [{**request.parsed_events[0], "uuid": uuid} for uuid in uuids]
    observed[0].response_body = '{"results":{"sent":{"result":"ok"},"again":{"result":"retry"}}}'
    rows = [ORDERED_REQUESTS[0], ('["first","first"]', "1", "A", "A"), *ORDERED_REQUESTS[2:]]
    pruned = "the second request should retain first-response retry UUIDs and omit its terminal UUIDs"
    kept = 'the present event "uuid" lists in requests zero and one should be identical'

    ctx = await check_ordered([flags, *observed], rows=rows)
    await check(pruned, None, ctx=ctx, steps=OUTCOME_STEPS)
    with pytest.raises(BoundaryError, match="First two requests differ"):
        await check(kept, None, ctx=ctx)
    observed[1].parsed_events[0]["uuid"] = "sent"
    with pytest.raises(BoundaryError, match="terminal UUIDs"):
        await check(pruned, None, ctx=ctx, steps=OUTCOME_STEPS)
    observed[0].parsed_events = [observed[1].parsed_events[0]]
    await check(kept, None, ctx=await check_ordered([flags, *observed]))
    # Without the table, a /flags request still counts, as in the pinned source.
    with pytest.raises(BoundaryError, match="First two requests differ"):
        await check(kept, [flags, *observed])


async def test_ordered_requests_are_all_the_analytics_requests():
    observed = ordered_requests()
    for changed in ([], observed[:2], [*observed, observed[2]], [observed[2], *observed[:2]]):
        with pytest.raises(BoundaryError, match="these events, in order"):
            await check_ordered(changed)


@pytest.mark.parametrize(
    "name,defect,code",
    [
        ("a retry wait", "mix_new_events", "ordered_request_events"),
        ("a per-event retry wait", "fresh_created_at", "ordered_request_identity"),
    ],
)
async def test_mixed_retries_fail_over_http(contracts, specs, feature_cases, name, defect, code):
    case_id = next(case.id for case in feature_cases if case.name.startswith(f"Events captured during {name} "))
    async with serve(contracts, host_type=AnalyticsWireHost, defect=defect) as (host, url):
        # The host's flush blocks through the 5 second Retry-After.
        report, _ = await run(
            contracts, specs, [FEATURE], url, host.profile["id"], case_ids=[case_id], timeout_ms=20000
        )
    result = next(row["result"] for row in report["results"] if row["case_id"] == case_id)
    assert result["status"] == "failed_assertion", result
    assert result["failure"]["code"] == code, result


async def test_duplicate_check_skips_missing_falsey_values_but_inspects_later_requests():
    observed = [observation([{}, {"uuid": ""}, {"uuid": None}, {"uuid": "same"}]), observation([{"uuid": "same"}])]
    text = "every received batch should have no duplicate nonempty UUIDs"
    await check(text, observed)
    observed[1].parsed_events *= 2
    with pytest.raises(BoundaryError, match="Duplicate"):
        await check(text, observed)


async def test_attempts_and_preserved_request_id_inspect_all_requests_but_difference_only_first_two():
    observed = [observation() for _ in range(3)]
    for i, request in enumerate(observed):
        request.headers = {"posthog-attempt": f"+0{i + 1}", "posthog-request-id": "not-a-uuid"}
    for text in (
        "all recorded request attempts should be consecutive integers starting at one",
        "all recorded request IDs should equal the nonempty first request ID",
    ):
        await check(text, observed)
    observed[-1].headers = {"posthog-attempt": "1", "posthog-request-id": "different"}
    for text in (
        "all recorded request attempts should be consecutive integers starting at one",
        "all recorded request IDs should equal the nonempty first request ID",
    ):
        with pytest.raises(BoundaryError):
            await check(text, observed)
    observed[0].headers["posthog-request-timestamp"] = "not-a-date"
    observed[1].headers["posthog-request-timestamp"] = "different-not-a-date"
    await check('the first two request headers "posthog-request-timestamp" should be nonempty and different', observed)


async def test_any_200_is_not_last_success_and_terminal_count_excludes_flags_substrings():
    observed = [observation(), observation()]
    observed[0].response_status = 200
    await check("at least one recorded response should have status 200", observed)
    observed[0].path = "/anything/flags/other"
    await check("exactly one recorded request excluding paths containing /flags should have been received", observed)
    with pytest.raises(BoundaryError):
        await check("exactly 1 capture request should have been received", observed)


@pytest.mark.parametrize("minimum", [100, 2500])
async def test_delay_checks_first_pair_only_at_exact_floor_without_exponential_assertion(minimum):
    observed = [observation() for _ in range(3)]
    observed[1].timestamp_ms = minimum
    observed[2].timestamp_ms = minimum + 1
    text = f"the first inter-request delay should be at least {minimum} milliseconds"
    await check(text, observed)
    observed[1].timestamp_ms -= 1
    with pytest.raises(BoundaryError, match="below"):
        await check(text, observed)


async def test_mock_results_assertions_do_not_prove_uuid_keys_or_sdk_interpretation():
    first = observation()
    first.response_body = '{"results":{"not-a-uuid":"ok","other":{"result":"ok"},"third":"ok"}}'
    first.response_status = 200
    for text in (
        "the first mock-authored response should contain a results object",
        'every first mock-authored response result should equal "ok"',
        "the first mock-authored response should contain exactly 3 results",
        "the first mock-authored response should have status 200",
    ):
        await check(text, [first, observation()])
    first.response_body = '{"results":{}}'
    await check('every first mock-authored response result should equal "ok"', [first])
    for body, text, code in [
        ('{"results":[]}', "the first mock-authored response should contain a results object", "mock_results_map"),
        (
            '{"results":{"x":"drop"}}',
            'every first mock-authored response result should equal "ok"',
            "mock_result_value",
        ),
        ('{"results":{}}', "the first mock-authored response should contain exactly 3 results", "mock_results_count"),
    ]:
        first.response_body = body
        with pytest.raises(BoundaryError) as error:
            await check(text, [first])
        assert error.value.code == code


async def test_mock_header_checks_preserve_selected_first_response_and_casing():
    first = observation()
    first.response_headers = {"retry-after": "3", "posthog-request-id": "arbitrary-id"}
    first.headers = {"posthog-request-id": "arbitrary-id"}
    await check("the first mock-authored response Retry-After should be present", [first, observation()])
    await check("the first mock-authored response should echo the nonempty sent request ID", [first])
    for text in ("the first mock-authored response Retry-After should be absent",):
        with pytest.raises(BoundaryError):
            await check(text, [first])
    first.response_headers = {"Retry-After": ""}
    await check("the first mock-authored response Retry-After should be absent", [first])
    with pytest.raises(BoundaryError):
        await check("the first mock-authored response should echo the nonempty sent request ID", [first])
    with pytest.raises(BoundaryError):
        await check("the first mock-authored response Retry-After should be present", [first])


async def check(text, observed, argument=None, sdk_type="server", captured_after=None, steps=STEPS, ctx=None):
    ctx = ctx or SimpleNamespace(
        server=SimpleNamespace(state=SimpleNamespace(get_requests=lambda: observed)), profile={"sdk_type": sdk_type}
    )
    if captured_after is not None:
        await capture_after(ctx, observed[:captured_after])
    step = SimpleNamespace(text=text, argument=argument or {}, source={"path": FEATURE, "line": 1})
    handler, args = steps.bind(step)
    await handler(ctx, step, *args)
    return ctx
