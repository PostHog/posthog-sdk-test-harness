"""AI YAML-parity public calls and received-wire assertions.

The native string/null capture_ai result replaces the old adapter result envelope;
no synthetic success field is supplied by the binding. Observations include capture
traffic from initialization through flush, not only the flush call window.
"""

import re
from datetime import datetime
from uuid import UUID

from .contracts import encode_json, json_equal, require
from .data import doc_string
from .probe_steps import STEPS as PREVIOUS_STEPS
from .steps import Registry, expect, table

STEPS = Registry()
STEPS.definitions.extend(PREVIOUS_STEPS.definitions)
STEPS.requirements.update(PREVIOUS_STEPS.requirements)


def json_arguments(step):
    doc = step.argument["docString"]
    value = doc_string(doc["content"], doc.get("mediaType"))
    require(isinstance(value, dict), "invalid_step_data", "Expected JSON argument object")
    return value


@STEPS.step("an isolated SDK instance")
async def isolated_instance(ctx, step):
    require(ctx.fixture is None, "invalid_state", "A case can allocate only one fixture")
    ctx.fixture = await ctx.client.allocate(
        ctx.diagnostics["fixture_id"], ctx.case.id, ctx.profile["id"], ctx.timeout_ms
    )


@STEPS.step("an isolated SDK with empty persistent storage", fixtures=("storage.empty.v1",))
async def isolated(ctx, step):
    await isolated_instance(ctx, step)


@STEPS.step(r'the SDK is initialized with token "([^"]*)" and flush threshold ([0-9]+)', routes=("/setup",))
async def setup(ctx, step, token, threshold):
    await ctx.call("/setup", {"project_token": token, "config": {"host": ctx.server.url, "flush_at": int(threshold)}})


@STEPS.step(r'the SDK is initialized with token "([^"]*)" and JSON configuration:', "docString", routes=("/setup",))
async def setup_configuration(ctx, step, token):
    await ctx.call("/setup", {"project_token": token, "config": {"host": ctx.server.url, **json_arguments(step)}})


@STEPS.step("capture_ai is called with JSON arguments:", "docString", routes=("/capture_ai",))
async def capture_ai(ctx, step):
    ctx.ai_outcome = await ctx.call("/capture_ai", json_arguments(step))


async def call_capture(ctx, arguments):
    # Counted before the call: a retry sent before the adapter answers was still waiting when the event was captured.
    ctx.analytics_requests_at_capture = len(lane_requests(ctx, "analytics"))
    await ctx.call("/capture", arguments)


@STEPS.step("capture is called with JSON arguments:", "docString", routes=("/capture",))
async def capture(ctx, step):
    await call_capture(ctx, json_arguments(step))


@STEPS.step(r'capture_ai is called with distinct id "([^"]*)" and event "([^"]*)"', routes=("/capture_ai",))
async def capture_ai_named(ctx, step, distinct_id, event):
    ctx.ai_outcome = await ctx.call("/capture_ai", {"distinct_id": distinct_id, "event": event})


@STEPS.step(r'capture is called with distinct id "([^"]*)" and event "([^"]*)"', routes=("/capture",))
async def capture_named(ctx, step, distinct_id, event):
    await call_capture(ctx, {"distinct_id": distinct_id, "event": event})


@STEPS.step("identify is called with JSON arguments:", "docString", routes=("/identify",))
async def identify(ctx, step):
    await ctx.call("/identify", json_arguments(step))


@STEPS.step("alias is called with JSON arguments:", "docString", routes=("/alias",))
async def alias(ctx, step):
    await ctx.call("/alias", json_arguments(step))


@STEPS.step("group identify is called with JSON arguments:", "docString", routes=("/group_identify",))
async def group_identify(ctx, step):
    await ctx.call("/group_identify", json_arguments(step))


@STEPS.step("capture exception is called with JSON arguments:", "docString", routes=("/capture_exception",))
async def capture_exception(ctx, step):
    await ctx.call("/capture_exception", json_arguments(step))


@STEPS.step("pending captures are flushed", routes=("/flush",))
async def flush(ctx, step):
    # YAML flush actions do not assert delivery success or a native return value.
    # Keep rejected flushes observable so the following retry/delivery assertions run.
    await ctx.call("/flush", {}, check_result=False)


def requests(ctx):
    return ctx.server.state.get_requests()


def first_events(ctx):
    observed = requests(ctx)
    expect(bool(observed) and bool(observed[0].parsed_events), "missing_event", "No events in first capture request")
    return observed[0].parsed_events


@STEPS.step(r"exactly ([0-9]+) capture request should have been received")
async def count(ctx, step, expected):
    expect(len(requests(ctx)) == int(expected), "request_count", f"Expected {expected} capture requests")


@STEPS.step("every capture request path should be one of:", "dataTable")
async def paths(ctx, step):
    allowed = {r["path"].rstrip("/") for r in table(step, {"path": "string"})}
    observed = requests(ctx)
    expect(bool(observed), "request_path", "No capture requests received")
    expect(all(r.path.rstrip("/") in allowed for r in observed), "request_path", "Unexpected capture request path")


@STEPS.step(r'no capture request should use "([^"]*)"')
async def forbidden_path(ctx, step, path):
    expect(all(r.path.rstrip("/") != path.rstrip("/") for r in requests(ctx)), "request_path", "Forbidden capture path")


@STEPS.step(r'the first received event field "([^"]*)" should equal "([^"]*)"')
async def event_field(ctx, step, key, value):
    expect(json_equal(first_events(ctx)[0].get(key), value), "event_field", f"Received event field differs: {key}")


@STEPS.step(r'the first received event field "([^"]*)" should be a UUID')
async def event_field_uuid(ctx, step, key):
    value = first_events(ctx)[0].get(key)
    try:
        valid = isinstance(value, str) and str(UUID(value)) == value.lower()
    except ValueError:
        valid = False
    expect(valid, "event_field_uuid", f"Received event field is not a UUID: {key}")


@STEPS.step("the first received identify event disables person-profile processing")
async def identify_personless(ctx, step):
    event = first_events(ctx)[0]
    path = requests(ctx)[0].path
    properties = event.get("properties")
    expect(isinstance(properties, dict), "identify_personless", "Received event properties are not an object")
    if path in ("/batch", "/batch/"):
        expect(
            json_equal(properties.get("$process_person_profile"), False),
            "identify_personless",
            "Legacy identify event does not disable person-profile processing",
        )
    elif path == "/i/v1/analytics/events":
        options = event.get("options")
        expect(
            isinstance(options, dict) and json_equal(options.get("process_person_profile"), False),
            "identify_personless",
            "Capture v1 identify event does not disable person-profile processing",
        )
        expect(
            "$process_person_profile" not in properties,
            "identify_personless",
            "Capture v1 identify event retains the legacy person-profile sentinel",
        )
    else:
        expect(False, "identify_personless", f"Unexpected identify capture path: {path}")


@STEPS.step(r'the first received event property "([^"]*)" should be absent')
async def event_property_absent(ctx, step, key):
    properties = first_events(ctx)[0].get("properties")
    expect(
        isinstance(properties, dict) and key not in properties,
        "event_property",
        f"Received property is present: {key}",
    )


LANE_PATHS = {"analytics": "/i/v1/analytics/events", "AI": "/i/v1/ai/events"}


def lane_requests(ctx, lane):
    return [request for request in requests(ctx) if request.path.rstrip("/") == LANE_PATHS[lane]]


def lane_events(ctx, lane):
    return [event for request in lane_requests(ctx, lane) for event in (request.parsed_events or [])]


@STEPS.step(r'the mock delays every request to "([^"]*)" until released')
async def hold_path(ctx, step, path):
    ctx.server.hold_path(path)


@STEPS.step("the delayed AI request is released and succeeds")
async def release_ai(ctx, step):
    ctx.server.release_path(LANE_PATHS["AI"])


@STEPS.step(r'the (analytics|AI) batch endpoint should have received "([^"]*)"')
async def lane_received(ctx, step, lane, event):
    expect(
        any(e.get("event") == event for e in lane_events(ctx, lane)),
        "lane_event",
        f"The {lane} endpoint did not receive {event}",
    )


# The allowance for what surrounds ``properties`` in a whole event, or the events in a request body.
ENVELOPE_BYTES = 64 * 1024
AI_BATCH_TARGET_BYTES = 5 * 1024 * 1024
# An SDK may write spaces or escapes that the harness's own compact JSON leaves out.
JSON_FORMAT_BYTES = 1024
# "About" a size leaves room for properties a client SDK adds itself, whose size its adapter may not know.
ABOUT_BYTES = 64 * 1024


async def capture_named_ai(ctx, event, name, size, **extra):
    """The adapter builds the payload, because it is larger than an invoke body may be.

    ``name`` is a ``case`` property, which tells apart events that share an event name.
    """
    ctx.named_ai_events = {**getattr(ctx, "named_ai_events", {}), name: (event, int(size))}
    arguments = {"distinct_id": "test_user", "event": event, "properties": {"case": name}}
    ctx.ai_outcome = await ctx.call("/capture_ai", {**arguments, "pad_sent_properties_to_bytes": int(size), **extra})


@STEPS.step(
    r'capture_ai is called with event "([^"]*)" named "([^"]*)" whose properties serialize to exactly ([0-9]+) bytes',
    routes=("/capture_ai",),
)
async def capture_ai_exact_size(ctx, step, event, name, size):
    await capture_named_ai(ctx, event, name, size)


@STEPS.step(
    r'capture_ai is called with event "([^"]*)" named "([^"]*)" whose properties serialize to ([0-9]+) bytes, '
    r'none of them content properties, and contain the marker "([^"]+)"',
    routes=("/capture_ai",),
)
async def capture_ai_marked(ctx, step, event, name, size, marker):
    await capture_named_ai(ctx, event, name, size, marker=marker)


@STEPS.step(
    r'capture_ai is called sequentially ([0-9]+) times with an event named "([^"]*)" '
    r"whose properties serialize to about ([0-9]+) MiB",
    routes=("/capture_ai",),
)
async def capture_ai_sequence(ctx, step, count, name, mebibytes):
    size = int(mebibytes) * 1024 * 1024
    events = [name.format(index=index) for index in range(int(count))]
    ctx.ai_event_sizes = {**getattr(ctx, "ai_event_sizes", {}), **dict.fromkeys(events, size)}
    for event in events:
        await ctx.call(
            "/capture_ai", {"distinct_id": "test_user", "event": event, "pad_sent_properties_to_bytes": size}
        )


@STEPS.step(r"the AI batch endpoint should receive exactly ([0-9]+) events?")
async def ai_event_count(ctx, step, expected):
    received = len(lane_events(ctx, "AI"))
    expect(received == int(expected), "lane_event_count", f"The AI endpoint received {received} events")


def named_ai_event(ctx, name):
    named = getattr(ctx, "named_ai_events", {})
    require(name in named, "invalid_state", f"No AI event was captured with the name {name}")
    return named[name]


def expect_properties_size(event, size, name, difference=JSON_FORMAT_BYTES):
    sent = len(encode_json(event.get("properties") or {}))
    expect(
        abs(sent - size) <= difference,
        "event_size",
        f"The properties of {name} arrived with {sent} bytes instead of {size}",
    )


@STEPS.step(r'the received event should be "([^"]*)"')
async def received_named_event(ctx, step, name):
    event, size = named_ai_event(ctx, name)
    events = lane_events(ctx, "AI")
    received = [(observed.get("event"), (observed.get("properties") or {}).get("case")) for observed in events]
    expect(received == [(event, name)], "lane_event", f"The AI endpoint received {received}")
    expect_properties_size(events[0], size, name)


@STEPS.step(r"at least ([0-9]+) capture request should have been received on the AI batch endpoint")
async def ai_request_count_at_least(ctx, step, expected):
    received = len(lane_requests(ctx, "AI"))
    expect(received >= int(expected), "request_count", f"The AI endpoint received {received} requests")


@STEPS.step(r"no received request body should exceed the SDK's byte target plus envelope overhead")
async def ai_request_size(ctx, step):
    observed = [request for request in requests(ctx) if request.path.rstrip("/") in LANE_PATHS.values()]
    expect(bool(observed), "missing_request", "No capture v1 requests received")
    for index, request in enumerate(observed):
        expect(bool(request.body_decompressed), "request_body_size", f"Capture request {index} has no readable body")
        size = len(request.body_decompressed.encode("utf-8"))
        expect(
            size <= AI_BATCH_TARGET_BYTES + ENVELOPE_BYTES,
            "request_body_size",
            f"Capture request {index} has a body of {size} bytes",
        )


@STEPS.step(
    r'the events ("[^"]*"(?:(?:, | and )"[^"]*")*) should all have been received, in any order across the requests'
)
async def ai_events_received(ctx, step, names):
    events = lane_events(ctx, "AI")
    received = [event.get("event") for event in events]
    missing = [name for name in re.findall(r'"([^"]*)"', names) if name not in received]
    expect(not missing, "lane_event", f"The AI endpoint did not receive {missing}")
    # Shortened events would fit the byte target without a split by bytes.
    sizes = getattr(ctx, "ai_event_sizes", {})
    for event in events:
        if event.get("event") in sizes:
            expect_properties_size(event, sizes[event["event"]], event["event"], ABOUT_BYTES)


async def observed_list(ctx, route, valid):
    """What the SDK told the application since setup, in order; an SDK with no such surface has an empty list."""
    outcome = await ctx.call(route, {})
    value = outcome.get("value")
    require(
        isinstance(value, list) and all(valid(item) for item in value),
        "invalid_observation",
        f"{route} did not return the list its contract describes",
    )
    return value


async def reported_drops(ctx):
    return await observed_list(
        ctx, "/reported_drops", lambda item: isinstance(item, dict) and {"uuid", "event", "details"} <= item.keys()
    )


async def log_lines(ctx):
    return await observed_list(ctx, "/log_lines", lambda item: isinstance(item, str))


@STEPS.step(r'the SDK should report the event "([^"]*)" as dropped with details "([^"]*)"', routes=("/reported_drops",))
async def drop_reported(ctx, step, event, details):
    """``details`` comes from capture, so the reported event is one that capture received."""
    events = [observed for request in requests(ctx) for observed in (request.parsed_events or [])]
    sent = [observed["uuid"] for observed in events if observed.get("event") == event and observed.get("uuid")]
    expect(bool(sent), "dropped_event", f"No capture request carried {event} with a uuid")
    drops = await reported_drops(ctx)
    expect(
        any(drop["event"] == event and drop["details"] == details and drop["uuid"] in sent for drop in drops),
        "reported_drop",
        f"The SDK did not report the {event} it sent as dropped with details {details}",
        details={"reported_drops": drops},
    )


def logs_size(line, event, size, sent=0):
    """The line names the event and its byte size, or says it is over a number of bytes.

    The size may be of ``properties`` or of the whole event, which adds the envelope.
    ``sent`` is the size of the largest event the SDK sent. Its cap is not lower, so "over"
    a smaller number, such as the batch target, does not say that the event was dropped.
    """
    number = r"[0-9][0-9,_]*"
    sizes = [int(re.sub("[,_]", "", text)) for text in re.findall(number, line)]
    over = re.findall(rf"\b(?:over|more than) (?:the )?({number})[ -]bytes?\b", line, re.IGNORECASE)
    return event in line and (
        any(size - JSON_FORMAT_BYTES <= value <= size + ENVELOPE_BYTES for value in sizes)
        or any(sent <= int(re.sub("[,_]", "", text)) <= size + ENVELOPE_BYTES for text in over)
    )


@STEPS.step(
    r'the SDK should report "([^"]*)" as dropped or log its event name and byte size',
    routes=("/reported_drops", "/log_lines"),
)
async def named_drop_reported_or_logged(ctx, step, name):
    event, size = named_ai_event(ctx, name)
    # Another event may share the name; a drop of an event the endpoint received is not this one's.
    events = lane_events(ctx, "AI")
    received = {observed.get("uuid") for observed in events}
    cases = [(observed.get("properties") or {}).get("case") for observed in events]
    sent = max((sent_size for case, (_, sent_size) in ctx.named_ai_events.items() if case in cases), default=0)
    drops = await reported_drops(ctx)
    lines = await log_lines(ctx)
    expect(
        any(drop["event"] == event and drop["uuid"] not in received for drop in drops)
        or any(logs_size(line, event, size, sent) for line in lines),
        "unreported_drop",
        f"The SDK neither reported {name} as dropped nor logged its event name and byte size",
        details={"reported_drops": drops},
    )


@STEPS.step(r'the log output should not contain "([^"]+)"', routes=("/log_lines",))
async def log_omits(ctx, step, text):
    expect(
        not any(text in line for line in await log_lines(ctx)), "log_content", f"The SDK logged event content: {text}"
    )


@STEPS.step(r'the first received event property "([^"]*)" should equal "([^"]*)"')
async def event_property(ctx, step, key, value):
    expect(
        json_equal(first_events(ctx)[0].get("properties", {}).get(key), value),
        "event_property",
        f"Received property differs: {key}",
    )


def exception_list(ctx):
    properties = first_events(ctx)[0].get("properties")
    expect(isinstance(properties, dict), "exception_list", "Received event properties are not an object")
    exceptions = properties.get("$exception_list")
    expect(
        isinstance(exceptions, list) and bool(exceptions) and isinstance(exceptions[0], dict),
        "exception_list",
        "Received event has no primary exception",
    )
    return exceptions


def primary_exception(ctx):
    return exception_list(ctx)[0]


@STEPS.step(r'the first received event\'s primary exception should have type "([^"]*)" and message "([^"]*)"')
async def exception_summary(ctx, step, type_name, message):
    exception = primary_exception(ctx)
    expect(json_equal(exception.get("type"), type_name), "exception_type", "Primary exception type differs")
    expect(json_equal(exception.get("value"), message), "exception_message", "Primary exception message differs")


@STEPS.step(r'the first received event\'s primary exception message should contain "([^"]+)"')
async def exception_message_contains(ctx, step, message):
    value = primary_exception(ctx).get("value")
    expect(isinstance(value, str) and message in value, "exception_message", "Normalized exception message differs")


@STEPS.step("the first received event's primary exception should be handled")
async def exception_handled(ctx, step):
    mechanism = primary_exception(ctx).get("mechanism")
    expect(
        isinstance(mechanism, dict) and json_equal(mechanism.get("handled"), True),
        "exception_handled",
        "Primary exception is not marked handled",
    )


@STEPS.step("the first received event's primary exception should have stack frames")
async def exception_stack(ctx, step):
    stack = primary_exception(ctx).get("stacktrace")
    expect(
        isinstance(stack, dict)
        and isinstance(stack.get("frames"), list)
        and bool(stack["frames"])
        and all(isinstance(frame, dict) for frame in stack["frames"])
        and any(
            isinstance(frame.get(field), str) and bool(frame[field].strip())
            for frame in stack["frames"]
            for field in ("filename", "function", "instruction_addr")
        ),
        "exception_stacktrace",
        "Primary exception has no stack frames",
    )


@STEPS.step("the first received event's exception list should contain these types in order:", "dataTable")
async def exception_types(ctx, step):
    exceptions = exception_list(ctx)
    expected = [row["type"] for row in table(step, {"type": "string"})]
    expect(
        all(isinstance(entry, dict) for entry in exceptions)
        and json_equal([entry.get("type") for entry in exceptions], expected),
        "exception_order",
        "Exception list types or order differ",
    )
    expect(
        all(isinstance(entry.get("value"), str) for entry in exceptions), "exception_value", "Missing exception value"
    )


@STEPS.step("the first received event's exception list should have valid tree identifiers")
async def exception_tree_identifiers(ctx, step):
    seen = set()
    for index, entry in enumerate(exception_list(ctx)):
        expect(isinstance(entry, dict), "exception_mechanism", "Exception is not an object")
        mechanism = entry.get("mechanism")
        expect(isinstance(mechanism, dict), "exception_mechanism", "Exception has no mechanism")
        identifier = mechanism.get("exception_id")
        expect(
            type(identifier) in (int, float) and identifier >= 0 and identifier % 1 == 0 and identifier not in seen,
            "exception_mechanism",
            "Exception identifiers must be unique non-negative integers",
        )
        if index == 0:
            expect(
                identifier == 0 and "parent_id" not in mechanism,
                "exception_mechanism",
                "Outermost exception must have identifier zero and no parent",
            )
        else:
            parent = mechanism.get("parent_id")
            expect(
                type(parent) in (int, float) and parent in seen,
                "exception_mechanism",
                "Exception parent must identify an earlier entry",
            )
        seen.add(identifier)


def indexed_exception(ctx, index):
    exceptions = exception_list(ctx)
    index = int(index)
    expect(index < len(exceptions) and isinstance(exceptions[index], dict), "exception_list", "Missing exception")
    return exceptions[index]


@STEPS.step(r'the first received event\'s exception at index ([0-9]+) should have message "([^"]*)"')
async def indexed_exception_message(ctx, step, index, message):
    expect(
        json_equal(indexed_exception(ctx, index).get("value"), message),
        "exception_message",
        "Exception message differs",
    )


@STEPS.step(r'the first received event\'s exception at index ([0-9]+) mechanism should omit "([^"]*)"')
async def absent_exception_mechanism_field(ctx, step, index, field):
    mechanism = indexed_exception(ctx, index).get("mechanism")
    expect(
        isinstance(mechanism, dict) and field not in mechanism,
        "exception_mechanism",
        f"Exception mechanism should omit {field}",
    )


@STEPS.step(r"the first received event\'s exception at index ([0-9]+) mechanism should include JSON (.+)")
async def exception_mechanism(ctx, step, index, value):
    expected = doc_string(value, "application/json")
    require(isinstance(expected, dict), "invalid_step_data", "Expected a mechanism object")
    mechanism = indexed_exception(ctx, index).get("mechanism")
    expect(
        isinstance(mechanism, dict)
        and all(key in mechanism and json_equal(mechanism[key], item) for key, item in expected.items()),
        "exception_mechanism",
        "Exception mechanism differs",
    )


@STEPS.step("the first received event's primary exception frames should contain these functions in order:", "dataTable")
async def exception_frames(ctx, step):
    await exception_stack(ctx, step)
    frames = primary_exception(ctx)["stacktrace"]["frames"]
    expected = [row["function"] for row in table(step, {"function": "string"})]
    expect(json_equal([frame.get("function") for frame in frames], expected), "exception_frames", "Stack frames differ")


def ai_result(ctx):
    outcome = getattr(ctx, "ai_outcome", None)
    require(outcome is not None, "invalid_state", "No AI capture result retained")
    expect(
        outcome["kind"] == "value" and isinstance(outcome["value"], str) and bool(outcome["value"]),
        "ai_not_admitted",
        "AI capture did not return an admitted event UUID",
    )
    return outcome["value"]


@STEPS.step("AI capture should return an admitted event UUID")
async def admitted(ctx, step):
    ai_result(ctx)


@STEPS.step(r'the AI capture return should equal "([^"]*)"')
async def returned_uuid(ctx, step, expected):
    expect(ai_result(ctx) == expected, "returned_uuid", "AI capture returned a different UUID")


@STEPS.step("the first received event UUID should be valid")
async def valid_uuid(ctx, step):
    value = first_events(ctx)[0].get("uuid")
    try:
        valid = isinstance(value, str) and bool(UUID(value))
    except ValueError:
        valid = False
    expect(valid, "event_uuid", "Received event UUID is missing or invalid")


@STEPS.step("the AI capture return should equal the first received event UUID")
async def uuid_equal(ctx, step):
    expect(
        ai_result(ctx) == first_events(ctx)[0].get("uuid"), "uuid_mismatch", "Returned UUID differs from received UUID"
    )


def utc_instant(value):
    """Legacy UTC syntax and lossless fractional equality (no microsecond truncation)."""
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|\+00:00)", value
    ):
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    base, _, fraction = (value[:-1] if value.endswith("Z") else value[:-6]).partition(".")
    return base, fraction.rstrip("0")


@STEPS.step(r'every event in the first capture request should have UTC timestamp "([^"]*)"')
async def timestamp(ctx, step, expected):
    instant = utc_instant(expected)
    require(instant is not None, "invalid_step_data", "Expected a canonical UTC timestamp")
    for event in first_events(ctx):
        expect(
            utc_instant(event.get("timestamp")) == instant,
            "event_timestamp",
            "Received timestamp is not the expected UTC instant",
        )
