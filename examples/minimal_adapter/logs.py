"""Minimal logs client for the example adapter.

A small stand-in for an SDK's logs pipeline: OTLP/HTTP JSON batches on /i/v1/logs with their own
queue, rate cap and retries. A real adapter calls its SDK instead of implementing any of this.
"""

import gzip
import json
import math
import threading
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlencode

SDK_NAME = "minimal-adapter"
SDK_VERSION = "1.0.0"
SEVERITIES = {"trace": 1, "debug": 5, "info": 9, "warn": 13, "error": 17, "fatal": 21}
MAX_BACKOFF_SECONDS = 30.0
MAX_RETRY_AFTER_SECONDS = 60.0

Record = Dict[str, Any]


def any_value(value: Any) -> Dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        if math.isnan(value):
            return {"stringValue": "NaN"}
        if math.isinf(value):
            return {"stringValue": "Infinity" if value > 0 else "-Infinity"}
        return {"doubleValue": value}
    if isinstance(value, list):
        return {"arrayValue": {"values": [any_value(item) for item in value if item is not None]}}
    if isinstance(value, dict):
        return {"kvlistValue": {"values": key_values(value)}}
    return {"stringValue": str(value)}


def key_values(attributes: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [{"key": k, "value": any_value(v)} for k, v in attributes.items() if k and v is not None]


def retry_after_seconds(header: Optional[str]) -> float:
    if not header:
        return 0.0
    if header.isdigit():
        return min(float(header), MAX_RETRY_AFTER_SECONDS)
    try:
        wait = parsedate_to_datetime(header).timestamp() - time.time()
    except ValueError:
        return 0.0
    return min(max(wait, 0.0), MAX_RETRY_AFTER_SECONDS)


def post(url: str, body: bytes, headers: Dict[str, str]) -> Tuple[int, Optional[str]]:
    """Return the status, or 0 without a response, and the Retry-After header."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, None
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers.get("Retry-After")
    except OSError:
        return 0, None


class LogsClient:
    def __init__(
        self,
        api_key: str,
        host: str,
        config: Dict[str, Any],
        *,
        before_send: Optional[Callable[[Record], Optional[Record]]] = None,
        compress: bool = False,
        max_retries: int = 3,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.api_key, self.host, self.config = api_key, host, config
        self.before_send, self.compress, self.max_retries = before_send, compress, max_retries
        self.headers = headers or {}
        self.max_batch_size = max(1, config.get("max_batch_size", 100))
        self.batch_limit = self.max_batch_size
        self.queue: List[Dict[str, Any]] = []
        self.lock = threading.Lock()
        self.flush_lock = threading.Lock()
        self.timer: Optional[threading.Timer] = None
        self.closed = threading.Event()
        self.last_time = 0
        self.retry_not_before = 0.0
        self.window_start, self.window_count = 0.0, 0

    def capture(self, record: Record) -> None:
        now = time.time_ns()
        if not (record.get("body") or "").strip():
            return
        if self.before_send is not None:
            try:
                changed = self.before_send(record)
            except Exception as exc:
                print(f"before_send raised {type(exc).__name__}; the log is dropped")
                return
            if changed is None or not (changed.get("body") or "").strip():
                return
            record = changed
        with self.lock:
            if not self._within_rate():
                return
            self.last_time = max(now, self.last_time + 1000)
            self.queue.append(self._otlp(record, self.last_time))
            self._drop_oldest()
            is_full = len(self.queue) >= self.config.get("flush_at", 100)
            # Only an explicit flush may send before the time that Retry-After named.
            send_now = is_full and time.monotonic() >= self.retry_not_before
            if not send_now:
                self._start_timer()
        if send_now:
            self.flush()

    def _start_timer(self) -> None:
        if self.timer is None and not self.closed.is_set():
            interval = self.config.get("flush_interval_ms", 3000) / 1000
            self.timer = threading.Timer(max(interval, self.retry_not_before - time.monotonic()), self.flush)
            self.timer.daemon = True
            self.timer.start()

    def _drop_oldest(self) -> None:
        excess = len(self.queue) - self.config.get("max_queue_size", 10000)
        if excess > 0:
            del self.queue[:excess]

    def _within_rate(self) -> bool:
        limit = self.config.get("rate_limit_max_logs", 10000)
        window = self.config.get("rate_limit_window_ms", 10000) / 1000
        if limit <= 0 or window <= 0:
            return True
        now = time.monotonic()
        if now - self.window_start >= window:
            self.window_start, self.window_count = now, 0
        self.window_count += 1
        return self.window_count <= limit

    def _otlp(self, record: Record, at: int) -> Dict[str, Any]:
        level = record.get("level") if record.get("level") in SEVERITIES else "info"
        context = {"posthogDistinctId": record.get("distinct_id"), "sessionId": record.get("session_id")}
        out: Dict[str, Any] = {
            "timeUnixNano": str(at),
            "observedTimeUnixNano": str(at),
            "severityNumber": SEVERITIES[level],
            "severityText": level.upper(),
            "body": any_value(record["body"]),
            "attributes": key_values({**context, **(record.get("attributes") or {})}),
        }
        for field, name in (("traceId", "trace_id"), ("spanId", "span_id"), ("flags", "trace_flags")):
            if record.get(name) is not None:
                out[field] = record[name]
        return out

    def _post(self, records: List[Dict[str, Any]]) -> Tuple[int, Optional[str]]:
        config = self.config
        resource = {
            **config.get("resource_attributes", {}),
            "service.name": config.get("service_name") or "unknown_service",
            "telemetry.sdk.name": SDK_NAME,
            "telemetry.sdk.version": SDK_VERSION,
        }
        if config.get("service_version"):
            resource["service.version"] = config["service_version"]
        if config.get("environment"):
            resource["deployment.environment"] = config["environment"]
        scope_logs = {"scope": {"name": SDK_NAME, "version": SDK_VERSION}, "logRecords": records}
        payload = {"resourceLogs": [{"resource": {"attributes": key_values(resource)}, "scopeLogs": [scope_logs]}]}
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json", **self.headers}
        if self.compress:
            body = gzip.compress(body)
            headers["Content-Encoding"] = "gzip"
        return post(f"{self.host}/i/v1/logs?{urlencode({'token': self.api_key})}", body, headers)

    def flush(self) -> None:
        with self.flush_lock:
            with self.lock:
                if self.timer is not None:
                    self.timer.cancel()
                    self.timer = None
                queued = self.queue
                self.queue = []
            unsent = self._drain(queued)
            with self.lock:
                self.queue = unsent + self.queue
                self._drop_oldest()
                if self.queue:
                    self._start_timer()

    def _drain(self, queued: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Send ``queued`` in batches and return the records to keep for a later flush."""
        attempt = 0
        while queued and not self.closed.is_set():
            batch = queued[: self.batch_limit]
            status, retry_after = self._post(batch)
            if 200 <= status < 300:
                queued, attempt = queued[len(batch) :], 0
                self.retry_not_before = 0.0
                self.batch_limit = min(self.batch_limit + 1, self.max_batch_size)
            elif status == 413 and len(batch) > 1:
                self.batch_limit = len(batch) // 2
            elif status in (0, 408, 429) or status >= 500:
                asked = retry_after_seconds(retry_after)
                if attempt >= self.max_retries:
                    self.retry_not_before = time.monotonic() + asked
                    return queued
                self.closed.wait(max(min(0.5 * 2**attempt, MAX_BACKOFF_SECONDS), asked))
                attempt += 1
            else:
                queued, attempt = queued[len(batch) :], 0
        return queued

    def close(self) -> None:
        self.closed.set()
        # A flush that is under way would put its records back, or reach the next test.
        with self.flush_lock, self.lock:
            if self.timer is not None:
                self.timer.cancel()
            self.queue = []


class Logger:
    """One method per level, each the same as a capture at that level."""

    def __init__(self, client: LogsClient) -> None:
        self.client = client

    def _log(self, level: str, body: str, attributes: Optional[Dict[str, Any]]) -> None:
        self.client.capture({"body": body, "level": level, "attributes": attributes})

    def trace(self, body: str, attributes: Optional[Dict[str, Any]] = None) -> None:
        self._log("trace", body, attributes)

    def debug(self, body: str, attributes: Optional[Dict[str, Any]] = None) -> None:
        self._log("debug", body, attributes)

    def info(self, body: str, attributes: Optional[Dict[str, Any]] = None) -> None:
        self._log("info", body, attributes)

    def warn(self, body: str, attributes: Optional[Dict[str, Any]] = None) -> None:
        self._log("warn", body, attributes)

    def error(self, body: str, attributes: Optional[Dict[str, Any]] = None) -> None:
        self._log("error", body, attributes)

    def fatal(self, body: str, attributes: Optional[Dict[str, Any]] = None) -> None:
        self._log("fatal", body, attributes)


def before_send_hook(spec: Dict[str, Any]) -> Callable[[Record], Optional[Record]]:
    """Build the hook that the harness describes in ``logs.before_send``."""

    def hook(record: Record) -> Optional[Record]:
        body = record["body"]
        if body == spec.get("throw_if_body"):
            raise RuntimeError("before_send failure requested by the harness")
        if body == spec.get("drop_if_body"):
            return None
        attributes = {**(record.get("attributes") or {}), **spec.get("set_attributes", {})}
        for key in spec.get("remove_attributes", []):
            attributes.pop(key, None)
        body = "  " if body == spec.get("blank_if_body") else spec.get("set_body", body)
        return {**record, "body": body, "attributes": attributes}

    return hook


def logs_client_for(init: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> LogsClient:
    """Configure a client from the harness's ``/init`` request."""
    config = init.get("logs") or {}
    return LogsClient(
        init["api_key"],
        init["host"],
        config,
        before_send=before_send_hook(config["before_send"]) if config.get("before_send") else None,
        compress=bool(init.get("enable_compression")),
        max_retries=init.get("max_retries", 3),
        headers=headers,
    )


def capture_log(client: LogsClient, data: Dict[str, Any]) -> None:
    """Pass the harness's ``/capture_log`` request to the client."""
    if data.get("use_logger"):
        getattr(Logger(client), data["level"])(data["body"], data.get("attributes"))
        return
    non_finite = {key: float(text) for key, text in (data.get("non_finite_attributes") or {}).items()}
    client.capture({**data, "attributes": {**(data.get("attributes") or {}), **non_finite}})
