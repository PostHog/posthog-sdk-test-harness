"""The logs suite passes for a conforming client, and each of its tests fails for the bug it names."""

import asyncio
import json
import sys
import threading
from email.utils import parsedate_to_datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from werkzeug.serving import make_server

from posthog_test_harness.actions import get_all_actions
from posthog_test_harness.contract import ContractExecutor
from posthog_test_harness.mock_server import MockServer, MockServerState
from posthog_test_harness.otlp_logs import decode_any_value, decode_attributes, decode_batch, same_value
from posthog_test_harness.sdk_adapter.client import _capture_log_payload, _init_payload
from posthog_test_harness.tests.context import TestContext as HarnessContext
from posthog_test_harness.tests.suites import ContractTestSuite
from posthog_test_harness.types import CaptureLogRequest, InitRequest, MockResponse

sys.path.insert(0, str(Path(__file__).parents[1] / "examples/minimal_adapter"))

import logs as example_logs  # noqa: E402

ALL = [
    "encoding_gzip",
    "logs_v1",
    "logs_before_send",
    "logs_before_send_throws",
    "logs_call_context",
    "logs_flush_interval",
    "logs_kept_after_retries",
    "logs_monotonic_timestamps",
    "logs_queue_limit",
]
SUITE = ContractTestSuite("logs", ContractExecutor())
SERVER_TESTS = dict(SUITE.collect_tests("server", ALL))


class ExampleAdapter:
    """The minimal adapter's logs routes in process, with a client class that a test can break."""

    def __init__(self, client_class=example_logs.LogsClient, *, separate_flush=False, identity=None):
        self.client_class, self.separate_flush, self.identity = client_class, separate_flush, identity
        self.client = None
        self.events = []

    async def reset(self):
        if self.client:
            self.client.close()
        self.client = None

    async def init(self, config):
        init = _init_payload(config)
        logs = init.get("logs") or {}
        hook = example_logs.before_send_hook(logs["before_send"]) if logs.get("before_send") else None
        self.client = self.client_class(
            init["api_key"],
            init["host"],
            logs,
            before_send=hook,
            compress=bool(init.get("enable_compression")),
            max_retries=init.get("max_retries", 3),
        )

    async def capture(self, event):
        self.events.append({"event": event.event, "distinct_id": event.distinct_id})

    async def capture_log(self, log):
        data = _capture_log_payload(log)
        if self.identity:
            data["distinct_id"] = self.identity
        await asyncio.to_thread(example_logs.capture_log, self.client, data)
        return {"success": True}

    async def flush(self):
        def send():
            if self.events:
                payload = json.dumps({"api_key": "phc_test_key", "batch": self.events}).encode()
                self.events = []
                example_logs.post(f"{self.client.host}/batch", payload, {"Content-Type": "application/json"})
            if not self.separate_flush:
                self.client.flush()

        await asyncio.to_thread(send)


@pytest.fixture
def harness():
    state = MockServerState()
    server = make_server("127.0.0.1", 0, MockServer(state).app, threaded=True)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()

    async def run(name, adapter, tests=SERVER_TESTS):
        ctx = HarnessContext(adapter, state, f"http://127.0.0.1:{server.server_port}")
        try:
            return await SUITE.run_single_test(name, tests[name], ctx)
        finally:
            await adapter.reset()

    yield run
    server.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("name", SERVER_TESTS)
async def test_conforming_client_passes(harness, name):
    result = await harness(name, ExampleAdapter())
    assert result.passed, result.message


def change_record(change):
    class Changed(example_logs.LogsClient):
        def _otlp(self, record, at):
            out = super()._otlp(record, at)
            change(out, record)
            return out

    return Changed


def change_post(change):
    """A client whose requests go out with the ``(url, body, headers)`` that ``change`` returns."""

    class Changed(example_logs.LogsClient):
        def _post(self, records):
            original = example_logs.post
            example_logs.post = lambda *request: original(*change(*request))
            try:
                return super()._post(records)
            finally:
                example_logs.post = original

    return Changed


def with_status(rewrite):
    """A client that takes one response status for another."""

    class Changed(example_logs.LogsClient):
        def _post(self, records):
            status, retry_after = super()._post(records)
            return rewrite(status), retry_after

    return Changed


def with_config(**config):
    class Changed(example_logs.LogsClient):
        def __init__(self, api_key, host, given, **kwargs):
            super().__init__(api_key, host, {**given, **config}, **kwargs)

    return Changed


class SplitsNothing(example_logs.LogsClient):
    def _drain(self, queued):
        for record in queued:
            self._post([record])
        return []


class IgnoresRetryAfter(example_logs.LogsClient):
    def _post(self, records):
        return super()._post(records)[0], None


class StampsAtFlush(example_logs.LogsClient):
    def _drain(self, queued):
        now = str(example_logs.time.time_ns())
        return super()._drain([{**r, "timeUnixNano": now, "observedTimeUnixNano": now} for r in queued])


class RestampsOnRetry(example_logs.LogsClient):
    def _post(self, records):
        now = str(example_logs.time.time_ns())
        return super()._post([{**r, "timeUnixNano": now, "observedTimeUnixNano": now} for r in records])


class SendsOriginalToo(example_logs.LogsClient):
    def capture(self, record):
        super().capture(record)
        self.queue.append(self._otlp(record, self.last_time + 1000))


class ForgetsAfterRetries(example_logs.LogsClient):
    def _drain(self, queued):
        super()._drain(queued)
        return []


class SendsWhenHookThrows(example_logs.LogsClient):
    def __init__(self, *args, before_send=None, **kwargs):
        def hook(record):
            try:
                return before_send(record)
            except RuntimeError:
                return record

        super().__init__(*args, before_send=hook, **kwargs)


class HookThrowReachesCaller(example_logs.LogsClient):
    def capture(self, record):
        self.before_send(record)
        super().capture(record)


class CapsBeforeHook(example_logs.LogsClient):
    def capture(self, record):
        if self._within_rate():
            super().capture(record)


class SendsBlank(example_logs.LogsClient):
    def capture(self, record):
        with self.lock:
            self.queue.append(self._otlp(record, example_logs.time.time_ns()))


class ResourceWins(example_logs.LogsClient):
    def _post(self, records):
        self.config["service_name"] = self.config["resource_attributes"]["service.name"]
        return super()._post(records)


def set_field(field, value):
    return change_record(lambda out, _: out.update({field: value}))


def set_attribute(value):
    return change_record(lambda out, _: out.update(attributes=[{"key": "value", "value": value}]))


def add_attribute(key, value):
    return change_record(lambda out, _: out["attributes"].append({"key": key, "value": {"stringValue": value}}))


NOT_RETRIED = with_status(lambda status: 400 if status >= 300 else status)
RETRIED = with_status(lambda status: 503 if status >= 300 else status)
IGNORES_CONTEXT = change_record(lambda out, record: out.update(attributes=[]))
CONTEXT_WINS = change_record(
    lambda out, record: out.update(
        attributes=example_logs.key_values({"posthogDistinctId": record["distinct_id"], "sessionId": "s-1"})
    )
)

BUGS = {
    "transport.posts_json_with_token": change_post(lambda url, body, headers: (url.split("?")[0], body, headers)),
    "transport.gzips_body": change_post(lambda url, body, _: (url, body, {"Content-Type": "application/json"})),
    "transport.sends_plain_body_without_compression": change_post(
        lambda url, body, headers: (url, example_logs.gzip.compress(body), {**headers, "Content-Encoding": "gzip"})
    ),
    "envelope.one_batch_has_one_envelope": SplitsNothing,
    "envelope.resource_identifies_service_and_sdk": with_config(service_version=None),
    "envelope.service_name_is_always_sent": change_post(
        lambda url, body, headers: (url, body.replace(b'"service.name"', b'"service_name"'), headers)
    ),
    "envelope.resource_attributes_are_sent": with_config(resource_attributes={"region": "eu", "replica": "3"}),
    "envelope.resource_attributes_cannot_replace_identity": ResourceWins,
    **{
        f"severity.{name}_maps_to_{n}": set_field("severityNumber", n + 1)
        for name, n in example_logs.SEVERITIES.items()
    },
    "severity.missing_level_is_info": set_field("severityNumber", 5),
    "severity.logger_has_a_method_per_level": set_field("severityNumber", 9),
    "record.timestamp_is_capture_time": StampsAtFlush,
    "record.timestamps_increase": StampsAtFlush,
    "record.trace_context_is_sent": set_field("traceId", "0" * 32),
    "record.zero_trace_flags_are_sent": change_record(lambda out, _: out.pop("flags")),
    "record.absent_trace_context_is_left_out": set_field("traceId", ""),
    "record.body_keeps_its_text": change_record(
        lambda out, r: out.update(body={"stringValue": r["body"].encode("ascii", "replace").decode()})
    ),
    "attributes.string_attribute": set_attribute({"stringValue": "us"}),
    "attributes.boolean_attribute": set_attribute({"intValue": "0"}),
    "attributes.integer_attribute": set_attribute({"intValue": 4999}),
    "attributes.double_attribute": set_attribute({"stringValue": "1.5"}),
    "attributes.array_attribute": set_attribute({"stringValue": '["a",1,true]'}),
    "attributes.nested_object_attribute": set_attribute({"stringValue": "{}"}),
    "attributes.non_finite_numbers_are_text": IGNORES_CONTEXT,
    "attributes.null_attribute_is_left_out": add_attribute("gone", "null"),
    "attributes.empty_key_is_left_out": add_attribute("", "nameless"),
    "context.person_and_session_are_attached": IGNORES_CONTEXT,
    "context.absent_context_is_left_out": add_attribute("sessionId", ""),
    "context.caller_attributes_win_over_call_context": CONTEXT_WINS,
    "gating.blank_bodies_are_dropped": SendsBlank,
    "gating.before_send_changes_the_record": SendsOriginalToo,
    "gating.before_send_drops_the_record": SendsBlank,
    "gating.before_send_blank_body_drops_the_record": SendsBlank,
    "gating.before_send_that_throws_drops_the_record": SendsWhenHookThrows,
    "gating.rate_cap_drops_the_excess": with_config(rate_limit_max_logs=100),
    "gating.rate_cap_starts_again_with_the_window": with_config(rate_limit_window_ms=60000),
    "gating.rate_cap_does_not_count_dropped_records": CapsBeforeHook,
    "batching.max_batch_size_splits_requests": with_config(max_batch_size=100),
    "batching.below_flush_at_waits": with_config(flush_at=1),
    "batching.full_queue_drops_the_oldest": with_config(max_queue_size=100),
    **{f"errors.retries_on_{status}": RestampsOnRetry for status in (408, 429, 500, 503)},
    **{f"errors.does_not_retry_on_{status}": RETRIED for status in (400, 401)},
    "errors.splits_the_batch_on_413": NOT_RETRIED,
    "errors.drops_a_single_record_on_413": RETRIED,
    "errors.waits_for_retry_after_seconds": IgnoresRetryAfter,
    "errors.waits_for_retry_after_date": IgnoresRetryAfter,
}
# These wait for records that never come, so their bugs run with a short wait.
NEVER_DELIVERED = {
    "transport.flush_sends_events_and_logs_apart": lambda: ExampleAdapter(separate_flush=True),
    "gating.rate_cap_of_zero_is_no_cap": lambda: ExampleAdapter(with_config(rate_limit_max_logs=1)),
    "batching.flush_at_sends_without_flush": lambda: ExampleAdapter(with_config(flush_at=100)),
    "batching.flush_interval_sends_without_flush": lambda: ExampleAdapter(with_config(flush_interval_ms=15000)),
    "errors.later_flush_sends_logs_kept_through_an_outage": lambda: ExampleAdapter(ForgetsAfterRetries),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [*BUGS, *NEVER_DELIVERED])
async def test_each_test_fails_for_its_bug(harness, monkeypatch, name):
    wait = type(get_all_actions()["wait_for_logs"])
    original = wait.execute
    # A deadline that a test sets is part of what it checks, so it stays.
    monkeypatch.setattr(wait, "execute", lambda self, params, ctx: original(self, {"timeout_ms": 1500, **params}, ctx))
    adapter = NEVER_DELIVERED[name]() if name in NEVER_DELIVERED else ExampleAdapter(BUGS[name])
    result = await harness(name, adapter)
    assert not result.passed


def test_every_test_has_a_bug_that_fails_it():
    # Sending nothing is what an SDK does with an empty queue; no variant of the example breaks it.
    assert set(SERVER_TESTS) - {*BUGS, *NEVER_DELIVERED} == {"transport.flush_without_logs_sends_nothing"}


@pytest.mark.asyncio
@pytest.mark.parametrize("early_ms,passes", [(-100, True), (200, True), (900, False)])
async def test_retry_is_compared_with_the_date_that_was_sent(early_ms, passes):
    first = SimpleNamespace(
        path="/i/v1/logs",
        response_headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"},
    )
    second = SimpleNamespace(path="/i/v1/logs", timestamp_ms=1792567680000 - early_ms)
    ctx = SimpleNamespace(mock_server=SimpleNamespace(get_requests=lambda: [first, second]))
    check = get_all_actions()["assert_log_retry_delay"].execute({"until_retry_after_date": True}, ctx)
    if passes:
        await check
    else:
        with pytest.raises(AssertionError, match="early"):
            await check


@pytest.mark.asyncio
async def test_hook_failure_that_reaches_the_caller_fails(harness):
    result = await harness("gating.before_send_that_throws_drops_the_record", ExampleAdapter(HookThrowReachesCaller))
    assert not result.passed


@pytest.mark.parametrize("sdk_type", ["server", "client"])
def test_suite_is_opt_in_and_capabilities_gate_its_tests(sdk_type):
    assert SUITE.collect_tests(sdk_type, [c for c in ALL if c != "logs_v1"]) == []
    core = {name for name, _ in SUITE.collect_tests(sdk_type, ["logs_v1"])}
    everything = {name for name, _ in SUITE.collect_tests(sdk_type, ALL)}
    assert everything - core == {
        "transport.gzips_body",
        "record.timestamps_increase",
        "context.person_and_session_are_attached",
        "context.absent_context_is_left_out",
        "context.caller_attributes_win_over_call_context",
        "gating.before_send_changes_the_record",
        "gating.before_send_drops_the_record",
        "gating.before_send_blank_body_drops_the_record",
        "gating.before_send_that_throws_drops_the_record",
        "gating.rate_cap_does_not_count_dropped_records",
        "batching.flush_interval_sends_without_flush",
        "batching.full_queue_drops_the_oldest",
        "errors.later_flush_sends_logs_kept_through_an_outage",
    }


def test_other_suites_send_no_logs_config():
    assert "logs" not in _init_payload(InitRequest(api_key="phc", host="http://mock"))


def test_unset_log_fields_are_left_out_but_null_attributes_are_not():
    request = CaptureLogRequest(body="", attributes={"gone": None}, trace_flags=0)
    assert _capture_log_payload(request) == {"body": "", "attributes": {"gone": None}, "trace_flags": 0}


def test_log_batches_are_not_events():
    recorded = MockServerState().record_request("POST", "/i/v1/logs", {}, {"token": "phc"}, b'{"resourceLogs": []}')
    assert recorded.parsed_events is None


@pytest.mark.parametrize(
    "value",
    [
        {"intValue": 1},
        {"intValue": "9223372036854775808"},
        {"doubleValue": "1.5"},
        {"doubleValue": float("inf")},
        {"boolValue": 1},
        {"stringValue": None},
        {"stringValue": "a", "intValue": "1"},
        {"bytesValue": ""},
        {},
        None,
    ],
)
def test_malformed_any_values_are_rejected(value):
    with pytest.raises(AssertionError):
        decode_any_value(value, "value")


def test_duplicate_attribute_keys_are_rejected():
    entry = {"key": "a", "value": {"stringValue": "b"}}
    with pytest.raises(AssertionError, match="twice"):
        decode_attributes([entry, entry], "attributes")


def test_empty_containers_may_leave_out_values():
    assert decode_any_value({"arrayValue": {}}, "value") == []
    assert decode_any_value({"kvlistValue": {}}, "value") == {}


def test_values_compare_with_their_types():
    assert same_value({"a": [1, True]}, {"a": [1, True]})
    assert not same_value(1, True)
    assert not same_value(1.0, 1)
    assert not same_value([1], [1, 2])


@pytest.mark.parametrize("body", ["", "[]", "{}", '{"resourceLogs": [{}, {}]}', '{"resourceLogs": NaN}'])
def test_malformed_batches_are_rejected(body):
    with pytest.raises(AssertionError):
        decode_batch(SimpleNamespace(body_decompressed=body))


def test_example_logger_is_used_only_when_asked(monkeypatch):
    calls = []
    monkeypatch.setattr(example_logs.Logger, "warn", lambda self, body, attributes: calls.append((body, attributes)))
    client = example_logs.LogsClient("phc", "http://mock", {})
    example_logs.capture_log(client, {"body": "a", "level": "warn", "attributes": {"n": 1}, "use_logger": True})
    assert calls == [("a", {"n": 1})] and client.queue == []
    example_logs.capture_log(client, {"body": "b", "level": "warn"})
    assert len(calls) == 1 and len(client.queue) == 1
    client.close()


def test_example_queue_limit_holds_for_records_returned_after_a_failure(monkeypatch):
    client = example_logs.LogsClient("phc", "http://mock", {"max_queue_size": 3}, max_retries=0)
    for i in range(3):
        client.capture({"body": f"log {i}"})

    def refuse(records):
        client.capture({"body": "captured while sending"})
        return 503, None

    monkeypatch.setattr(client, "_post", refuse)
    client.flush()
    assert [r["body"]["stringValue"] for r in client.queue] == ["log 1", "log 2", "captured while sending"]
    client.close()


def test_example_timer_sends_records_returned_after_a_failure(monkeypatch):
    client = example_logs.LogsClient("phc", "http://mock", {"flush_interval_ms": 50}, max_retries=0)
    answers = [(503, None), (200, None)]
    sent = threading.Event()

    def answer(records):
        status = answers.pop(0)
        if not answers:
            sent.set()
        return status

    monkeypatch.setattr(client, "_post", answer)
    client.capture({"body": "a"})
    assert sent.wait(5)
    client.close()


def test_example_close_waits_for_a_flush_under_way(monkeypatch):
    client = example_logs.LogsClient("phc", "http://mock", {"flush_interval_ms": 1})
    sending, answer = threading.Event(), threading.Event()

    def refuse(records):
        sending.set()
        answer.wait(5)
        return 503, None

    monkeypatch.setattr(client, "_post", refuse)
    client.capture({"body": "a"})
    assert sending.wait(5)
    closing = threading.Thread(target=client.close)
    closing.start()
    closing.join(0.1)
    assert closing.is_alive()
    answer.set()
    closing.join(5)
    assert not closing.is_alive() and client.queue == [] and client.timer is None


def test_retry_after_date_counts_from_the_request():
    state = MockServerState()
    state.set_response_queue([MockResponse(status_code=503, retry_after_date_ms=6000)])
    recorded = state.record_request("POST", "/i/v1/logs", {}, {}, b"{}")
    date_ms = parsedate_to_datetime(recorded.response_headers["Retry-After"]).timestamp() * 1000
    assert 4900 <= date_ms - recorded.timestamp_ms <= 6000


class MalformedUntilAccepted(example_logs.LogsClient):
    first = True

    def _post(self, records):
        if self.first:
            self.first = False
            return example_logs.post(f"{self.host}/i/v1/logs?token={self.api_key}", b"{}", {})
        return super()._post(records)


class DiscardsAfterMoreRetries(ForgetsAfterRetries):
    def __init__(self, *args, max_retries, **kwargs):
        super().__init__(*args, max_retries=max_retries + 1, **kwargs)


@pytest.mark.asyncio
async def test_logs_discarded_after_more_retries_than_allowed_fail(harness, monkeypatch):
    wait = type(get_all_actions()["wait_for_logs"])
    original = wait.execute
    monkeypatch.setattr(wait, "execute", lambda self, params, ctx: original(self, {"timeout_ms": 1500, **params}, ctx))
    name = "errors.later_flush_sends_logs_kept_through_an_outage"
    result = await harness(name, ExampleAdapter(DiscardsAfterMoreRetries))
    assert not result.passed and "Timed out" in result.message


def test_example_timer_honors_retry_after_of_the_last_attempt(monkeypatch):
    client = example_logs.LogsClient("phc", "http://mock", {"flush_interval_ms": 1000}, max_retries=0)
    monkeypatch.setattr(client, "_post", lambda records: (503, "5"))
    client.capture({"body": "a"})
    client.flush()
    assert client.timer.interval > 4
    client.close()


@pytest.mark.asyncio
async def test_a_malformed_refused_batch_fails(harness):
    result = await harness("errors.does_not_retry_on_400", ExampleAdapter(MalformedUntilAccepted))
    assert not result.passed and "resourceLogs" in result.message


class KeepsWhatItRetried(example_logs.LogsClient):
    refused = False

    def _post(self, records):
        status, retry_after = super()._post(records)
        self.refused = self.refused or status >= 300
        return status, retry_after

    def _drain(self, queued):
        kept = super()._drain(queued)
        return queued if self.refused else kept


@pytest.mark.asyncio
async def test_records_sent_again_after_a_retry_fail(harness):
    result = await harness("errors.retries_on_503", ExampleAdapter(KeepsWhatItRetried))
    assert not result.passed and "Expected delivered log bodies" in result.message


class SendsAgainInTheBackground(example_logs.LogsClient):
    """Its second flush returns at once and then delivers the retried records a second time."""

    delivered = None

    def flush(self):
        if self.delivered:
            threading.Timer(0.5, self._post, [self.delivered]).start()
        super().flush()

    def _post(self, records):
        status, retry_after = super()._post(records)
        if status == 200:
            self.delivered = records
        return status, retry_after


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [408, 429, 500, 503])
async def test_records_sent_again_after_the_flush_returned_fail(harness, status):
    result = await harness(f"errors.retries_on_{status}", ExampleAdapter(SendsAgainInTheBackground))
    assert not result.passed and "Expected delivered log bodies" in result.message


def test_example_full_batch_waits_for_retry_after(monkeypatch):
    client = example_logs.LogsClient("phc", "http://mock", {"flush_at": 2}, max_retries=0)
    sent = []
    monkeypatch.setattr(client, "_post", lambda records: sent.append(len(records)) or (503, "5"))
    client.capture({"body": "a"})
    client.flush()
    client.capture({"body": "b"})
    assert sent == [1] and client.timer.interval > 4
    client.flush()
    assert sent == [1, 2]
    monkeypatch.setattr(client, "_post", lambda records: sent.append(len(records)) or (200, None))
    client.flush()
    for body in ("c", "d"):
        client.capture({"body": body})
    assert sent == [1, 2, 2, 2]
    client.close()


def signals_gzip_in_the_query(value):
    def change(url, body, headers):
        kept = {key: text for key, text in headers.items() if key != "Content-Encoding"}
        return f"{url}&compression={value}", body, kept

    return change_post(change)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["gzip", "gzip-js"])
async def test_gzip_may_be_signaled_in_the_query(harness, value):
    result = await harness("transport.gzips_body", ExampleAdapter(signals_gzip_in_the_query(value)))
    assert result.passed, result.message


@pytest.mark.asyncio
async def test_plain_body_that_claims_gzip_in_the_query_fails(harness):
    name = "transport.sends_plain_body_without_compression"
    result = await harness(name, ExampleAdapter(signals_gzip_in_the_query("gzip-js")))
    assert not result.passed


@pytest.mark.asyncio
async def test_content_encoding_ignores_case(harness):
    client = change_post(lambda url, body, headers: (url, body, {**headers, "Content-Encoding": "GZip"}))
    result = await harness("transport.gzips_body", ExampleAdapter(client))
    assert result.passed, result.message


@pytest.mark.asyncio
async def test_trailing_slash_path_fails(harness, monkeypatch):
    wait = type(get_all_actions()["wait_for_logs"])
    original = wait.execute
    monkeypatch.setattr(wait, "execute", lambda self, params, ctx: original(self, {"timeout_ms": 500, **params}, ctx))
    client = change_post(lambda url, body, headers: (url.replace("/i/v1/logs?", "/i/v1/logs/?"), body, headers))
    result = await harness("transport.posts_json_with_token", ExampleAdapter(client))
    assert not result.passed


def changes_attributes_on_retry(change):
    class Changed(example_logs.LogsClient):
        attempts = 0

        def _otlp(self, record, at):
            nested = {"a": 1, "b": 2}
            return super()._otlp({**record, "attributes": {"first": "x", "second": nested}}, at)

        def _post(self, records):
            self.attempts += 1
            if self.attempts > 1:
                records = [{**r, "attributes": change(r["attributes"])} for r in records]
            return super()._post(records)

    return Changed


def reversed_attributes(attributes):
    first, second = attributes
    values = second["value"]["kvlistValue"]["values"]
    return [{"key": "second", "value": {"kvlistValue": {"values": values[::-1]}}}, first]


@pytest.mark.asyncio
async def test_attribute_order_may_change_on_retry(harness):
    result = await harness("errors.retries_on_503", ExampleAdapter(changes_attributes_on_retry(reversed_attributes)))
    assert result.passed, result.message


@pytest.mark.asyncio
async def test_attribute_values_may_not_change_on_retry(harness):
    client = changes_attributes_on_retry(lambda attributes: attributes[:1])
    result = await harness("errors.retries_on_503", ExampleAdapter(client))
    assert not result.passed and "changed between attempts" in result.message


@pytest.mark.asyncio
@pytest.mark.parametrize("sdk_type", ["server", "client"])
async def test_sdk_with_its_own_identity_passes_for_either_wire_format(harness, sdk_type):
    shared = [c for c in ALL if c != "logs_call_context"]
    tests = dict(SUITE.collect_tests(sdk_type, [*shared, "logs_client_identity"]))
    context = [name for name in tests if name.startswith("context.")]
    assert context == ["context.client_identity_is_attached", "context.caller_attributes_win"]
    for name in context:
        result = await harness(name, ExampleAdapter(identity="device-1"), tests)
        assert result.passed, result.message
