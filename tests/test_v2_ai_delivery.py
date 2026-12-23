"""Capture v1 AI delivery steps: sizes, batches, reported drops and log lines."""

from types import SimpleNamespace

import pytest

from posthog_test_harness.v2.ai_steps import ABOUT_BYTES, AI_BATCH_TARGET_BYTES, STEPS, logs_size
from posthog_test_harness.v2.contracts import BoundaryError, Contracts
from posthog_test_harness.v2.report import strict_exit_code
from posthog_test_harness.v2.runner import run
from tests.v2_ai_delivery_host import SDK_PROPERTIES, AIDeliveryHost, json_bytes, padded
from tests.v2_flush_host import serve

FEATURE = "migration/yaml-parity-v1/capture-ai-v1-delivery.feature"
AI_PATH = "/i/v1/ai/events"
MISROUTE, SIZE_CAP, BATCHES = 0, 2, 3
BODY_LIMIT = 5 * 1024 * 1024 + 64 * 1024


def request(*events, path=AI_PATH, body="{}"):
    return SimpleNamespace(path=path, parsed_events=list(events), body_decompressed=body)


def ai_event(name, event="$ai_generation", uuid="sent"):
    return {"event": event, "uuid": uuid, "properties": {"case": name}}


async def check(text, requests=(), named=None, calls=None, sizes=None, **answers):
    """Run one step against recorded requests and the adapter's answers by route name."""

    async def call(route, args):
        if calls is not None:
            calls.append((route, args))
        return {"kind": "value", "value": answers.get(route.removeprefix("/"))}

    ctx = SimpleNamespace(
        call=call,
        named_ai_events=named or {},
        ai_event_sizes=sizes or {},
        server=SimpleNamespace(state=SimpleNamespace(get_requests=lambda: list(requests))),
    )
    step = SimpleNamespace(text=text, argument={}, source={"path": FEATURE, "line": 1})
    handler, args = STEPS.bind(step)
    await handler(ctx, step, *args)
    return ctx


async def fails(code, *args, **kwargs):
    with pytest.raises(BoundaryError) as error:
        await check(*args, **kwargs)
    assert error.value.code == code, error.value


async def test_sized_calls_ask_the_adapter_to_build_the_payload():
    calls = []
    prefix = 'capture_ai is called with event "$ai_generation" named'
    ctx = await check(f'{prefix} "at-cap" whose properties serialize to exactly 12000000 bytes', calls=calls)
    assert ctx.named_ai_events == {"at-cap": ("$ai_generation", 12000000)}
    await check(
        f'{prefix} "over-cap" whose properties serialize to 12500000 bytes, none of them content properties, '
        'and contain the marker "SECRET-MARKER"',
        calls=calls,
    )
    ctx = await check(
        'capture_ai is called sequentially 2 times with an event named "gen-{index}" '
        "whose properties serialize to about 3 MiB",
        calls=calls,
    )
    assert ctx.ai_event_sizes == {"gen-0": 3145728, "gen-1": 3145728}
    common = {"distinct_id": "test_user", "event": "$ai_generation"}
    assert calls == [
        ("/capture_ai", {**common, "properties": {"case": "at-cap"}, "pad_sent_properties_to_bytes": 12000000}),
        (
            "/capture_ai",
            {
                **common,
                "properties": {"case": "over-cap"},
                "pad_sent_properties_to_bytes": 12500000,
                "marker": "SECRET-MARKER",
            },
        ),
        ("/capture_ai", {**common, "event": "gen-0", "pad_sent_properties_to_bytes": 3145728}),
        ("/capture_ai", {**common, "event": "gen-1", "pad_sent_properties_to_bytes": 3145728}),
    ]


def test_controlled_adapter_pads_the_properties_the_sdk_sends():
    args = padded({"properties": {"case": "a"}, "pad_sent_properties_to_bytes": 1000, "marker": "MARK"})
    assert json_bytes({**SDK_PROPERTIES, **args["properties"]}) == 1000
    assert args["properties"]["$test_padding"].startswith("MARK")


async def test_ai_event_count_and_name_read_only_the_ai_endpoint():
    count, name = "the AI batch endpoint should receive exactly 1 event", 'the received event should be "at-cap"'
    named = {"at-cap": ("$ai_generation", 100), "over-cap": ("$ai_generation", 200)}
    good = [request(ai_event("at-cap")), request(ai_event("over-cap"), path="/i/v1/analytics/events")]
    await check(count, good)
    await check(name, good, named)
    for bad in ([], [request(ai_event("at-cap"), ai_event("over-cap"))], good + [request(ai_event("over-cap"))]):
        await fails("lane_event_count", count, bad)
        await fails("lane_event", name, bad, named)
    await fails("lane_event", name, [request(ai_event("over-cap"))], named)
    await fails("lane_event", name, [request(ai_event("at-cap", event="renamed"))], named)
    await fails("invalid_state", name, good)


async def test_received_event_has_the_size_it_was_captured_with():
    name, named = 'the received event should be "at-cap"', {"at-cap": ("$ai_generation", 5000)}

    def received(size):
        event = ai_event("at-cap")
        event["properties"]["$test_padding"] = "é" * ((size - 36) // 2)
        assert json_bytes(event["properties"]) == size
        return [request(event)]

    # JSON written with spaces or escapes is a little larger than the harness's own.
    for size in (5000, 5000 - 1024, 5000 + 1024):
        await check(name, received(size), named)
    for size in (5000 - 1026, 5000 + 1026):
        await fails("event_size", name, received(size), named)


async def test_ai_batch_steps_count_and_measure_ai_requests():
    at_least = "at least 2 capture request should have been received on the AI batch endpoint"
    size = "no received request body should exceed the SDK's byte target plus envelope overhead"
    all_received = (
        'the events "gen-0", "gen-1" and "gen-2" should all have been received, in any order across the requests'
    )
    gen = [ai_event(None, event=f"gen-{index}") for index in range(3)]
    await check(at_least, [request(), request()])
    await fails("request_count", at_least, [request(), request(path="/i/v1/analytics/events")])

    await check(size, [request(body="x" * BODY_LIMIT)])
    await fails("request_body_size", size, [request(), request(body="x" * (BODY_LIMIT + 1))])
    await fails("request_body_size", size, [request(body="é" * (BODY_LIMIT // 2 + 1))])
    await fails("request_body_size", size, [request(body=None)])
    # The step names no lane, so it also covers a case that batches analytics events.
    await check(size, [request(path="/i/v1/analytics/events", body="x" * BODY_LIMIT)])
    await fails("request_body_size", size, [request(path="/i/v1/analytics/events", body="x" * (BODY_LIMIT + 1))])
    await fails("missing_request", size, [request(path="/flags/")])

    await check(all_received, [request(gen[2]), request(gen[1], gen[0])])
    await fails("lane_event", all_received, [request(gen[2]), request(gen[0])])
    size = json_bytes(gen[0]["properties"])
    await check(all_received, [request(*gen)], sizes={"gen-0": size, "gen-1": size + ABOUT_BYTES})
    await fails("event_size", all_received, [request(*gen)], sizes={"gen-0": size, "gen-1": size + ABOUT_BYTES + 1})
    # Two events at the low end of "about 3 MiB" still do not fit in one batch.
    assert 2 * (3 * 1024 * 1024 - ABOUT_BYTES) > AI_BATCH_TARGET_BYTES


async def test_reported_drop_needs_the_event_and_its_details():
    text = 'the SDK should report the event "button_clicked" as dropped with details "misrouted_event"'
    drop = {"uuid": "sent", "event": "button_clicked", "details": "misrouted_event"}
    sent = [request(ai_event("misrouted", event="button_clicked"))]
    await check(text, sent, reported_drops=[{**drop, "event": "other"}, drop])
    for change in ({"event": "other"}, {"details": "invalid_options"}, {"uuid": "another"}, {"uuid": None}):
        await fails("reported_drop", text, sent, reported_drops=[{**drop, **change}])
    await fails("reported_drop", text, sent, reported_drops=[])
    for unsent in ({"event": "renamed"}, {"uuid": None}):
        await fails("dropped_event", text, [request({**sent[0].parsed_events[0], **unsent})], reported_drops=[drop])
    for invalid in (None, {}, ["button_clicked"], [{"event": "button_clicked"}]):
        await fails("invalid_observation", text, sent, reported_drops=invalid)


async def test_named_drop_is_reported_or_logged():
    text = 'the SDK should report "over-cap" as dropped or log its event name and byte size'
    named = {"at-cap": ("$ai_generation", 12000000), "over-cap": ("$ai_generation", 12500000)}
    sent = [request(ai_event("at-cap"))]
    drop = {"uuid": "dropped", "event": "$ai_generation", "details": "event_too_large"}
    line = "Dropping AI event $ai_generation of 12500000 bytes"
    await check(text, sent, named, reported_drops=[drop], log_lines=[])
    await check(text, sent, named, reported_drops=[{**drop, "uuid": None}], log_lines=[])
    await check(text, sent, named, reported_drops=[], log_lines=["Started", line])
    await check(text, sent, named, reported_drops=[], log_lines=["$ai_generation is over 12000000 bytes"])
    for drops, lines in (
        ([], []),
        ([{**drop, "event": "other"}], []),
        # The endpoint received this one, so it is not the over-cap event.
        ([{**drop, "uuid": "sent"}], []),
        ([], ["Dropping an AI event of 12500000 bytes"]),
        ([], ["Dropping AI event $ai_generation"]),
        ([], ["Dropping AI event $ai_generation", "12500000 bytes"]),
        # The SDK sent an event of 12000000 bytes, so this is about the batch target and not about its cap.
        ([], ["Sending $ai_generation alone: over 5242880 bytes"]),
    ):
        await fails("unreported_drop", text, sent, named, reported_drops=drops, log_lines=lines)
    await fails("invalid_observation", text, sent, named, reported_drops=[], log_lines=[{"message": line}])


@pytest.mark.parametrize(
    "line,expected",
    [
        ("$ai_trace is 12500000 bytes", True),
        # The SDK logs compact JSON and sends JSON with spaces.
        ("$ai_trace is 12498976 bytes", True),
        ("$ai_trace is 12498975 bytes", False),
        ("$ai_trace is 12,500,321 bytes, whole event", True),
        ("$ai_trace of more than 12065536 bytes", True),
        ("$ai_trace is over 12000000 bytes", True),
        ("Dropped $ai_trace. Over 12000000 bytes", True),
        ("Dropped $ai_trace. More than 12000000 Bytes", True),
        ("$ai_trace is over the 12000000 byte limit", True),
        # posthog-go and posthog-python
        ('AI: event "$ai_trace" exceeds maximum size (12500000 > 12000000)', True),
        ("Event $ai_trace (12500000 bytes) exceeds the 12000000 byte limit for /i/v1/ai/events, dropping.", True),
        ("queued $ai_trace, 12000000 bytes", False),
        ("$ai_trace took 99999999 ns", False),
        ("$ai_trace is over 99999999 bytes", False),
        ("$ai_trace is too large", False),
        ("$ai_span is 12500000 bytes", False),
        ("$AI_TRACE is 12500000 bytes", False),
    ],
)
def test_logged_size_is_the_events_own_or_a_limit_it_is_over(line, expected):
    assert logs_size(line, "$ai_trace", 12500000) is expected


async def test_log_output_must_not_contain_the_marker():
    text = 'the log output should not contain "SECRET-MARKER"'
    await check(text, log_lines=[])
    await check(text, log_lines=["Dropping $ai_generation of 12500000 bytes"])
    await fails("log_content", text, log_lines=["ok", 'Dropping {"$test_padding":"SECRET-MARKERxxx'])


async def run_case(specs, case_ids, index, **options):
    contracts = Contracts()
    async with serve(contracts, host_type=AIDeliveryHost, **options) as (host, url):
        report, _ = await run(contracts, specs, [FEATURE], url, host.profile["id"], case_ids=[case_ids[index]])
    return report["results"][index]["result"], strict_exit_code(contracts, report)


@pytest.mark.parametrize(
    "index,defect", [(MISROUTE, None), (SIZE_CAP, None), (SIZE_CAP, "report_local_drop"), (BATCHES, None)]
)
async def test_conforming_lane_passes_over_http(specs, case_ids, index, defect):
    result, exit_code = await run_case(specs, case_ids, index, defect=defect)
    assert (result["status"], exit_code) == ("passed", 0), result


async def test_client_with_its_own_device_properties_passes_the_batch_case(specs, case_ids):
    result, exit_code = await run_case(specs, case_ids, BATCHES, runtime="browser", defect="device_properties")
    assert (result["status"], exit_code) == ("passed", 0), result


@pytest.mark.parametrize(
    "index,defect,code",
    [
        (MISROUTE, "silent_drop", "reported_drop"),
        (MISROUTE, "wrong_details", "reported_drop"),
        (MISROUTE, "rename_event", "dropped_event"),
        (SIZE_CAP, "low_cap", "lane_event_count"),
        (SIZE_CAP, "high_cap", "lane_event_count"),
        (SIZE_CAP, "silent_drop", "unreported_drop"),
        (SIZE_CAP, "log_content", "log_content"),
        (SIZE_CAP, "truncate_properties", "event_size"),
        (BATCHES, "count_batches", "request_count"),
        (BATCHES, "truncate_and_split", "event_size"),
        (BATCHES, "large_batches", "request_body_size"),
        (BATCHES, "lose_last_batch", "lane_event"),
    ],
)
async def test_lane_defects_fail_over_http(specs, case_ids, index, defect, code):
    result, exit_code = await run_case(specs, case_ids, index, defect=defect)
    assert (result["status"], exit_code) == ("failed_assertion", 1), result
    assert result["failure"]["code"] == code, result


async def test_adapter_without_drop_reports_is_a_visible_gap(specs, case_ids):
    result, exit_code = await run_case(specs, case_ids, MISROUTE, missing_route="/reported_drops")
    assert (result["status"], exit_code) == ("unsupported_binding", 1), result
