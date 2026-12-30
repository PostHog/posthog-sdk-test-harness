"""Strict reader for the OTLP/HTTP JSON log batches that SDKs send to /i/v1/logs.

The rules are those of the sdk-specs ``logs`` capability. Every reader raises
``AssertionError`` with the location of the first violation, so an assertion about
one field also rejects a batch that PostHog could not ingest.
"""

import json
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, List

from .types import RecordedRequest

_NANOS = re.compile(r"[1-9][0-9]{18}")
_INT64 = re.compile(r"-?(0|[1-9][0-9]*)")
_ANY_VALUE_KINDS = {"stringValue", "boolValue", "intValue", "doubleValue", "arrayValue", "kvlistValue"}


@dataclass(frozen=True)
class LogRecord:
    """One decoded log record. ``raw`` keeps the wire object, to tell absent fields apart."""

    body: Any
    severity_number: int
    severity_text: str
    time_unix_nano: int
    attributes: Dict[str, Any]
    raw: Dict[str, Any]


@dataclass(frozen=True)
class LogBatch:
    """One decoded request body: its resource, its scope and its records in order."""

    resource: Dict[str, Any]
    scope_name: str
    scope_version: str
    records: List[LogRecord]


def _expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def decode_any_value(value: Any, where: str) -> Any:
    """Decode an OTLP ``AnyValue``, requiring the canonical JSON encoding of each kind."""
    _expect(isinstance(value, dict) and len(value) == 1, f"{where} must be an object with one value, got {value!r}")
    kind, content = next(iter(value.items()))
    _expect(kind in _ANY_VALUE_KINDS, f"{where} has the unknown value kind {kind!r}")
    if kind == "stringValue":
        _expect(isinstance(content, str), f"{where}.stringValue must be a string, got {content!r}")
        return content
    if kind == "boolValue":
        _expect(isinstance(content, bool), f"{where}.boolValue must be a boolean, got {content!r}")
        return content
    if kind == "intValue":
        _expect(
            isinstance(content, str) and _INT64.fullmatch(content) is not None and -(2**63) <= int(content) < 2**63,
            f"{where}.intValue must be a 64-bit integer as a string, got {content!r}",
        )
        return int(content)
    if kind == "doubleValue":
        _expect(
            _is_number(content) and math.isfinite(content),
            f"{where}.doubleValue must be a finite number, got {content!r}",
        )
        return float(content)
    # Protobuf's JSON mapping leaves out an empty repeated field.
    _expect(isinstance(content, dict), f"{where}.{kind} must be an object, got {content!r}")
    if kind == "arrayValue":
        items = content.get("values", [])
        _expect(isinstance(items, list), f"{where}.arrayValue.values must be an array, got {items!r}")
        return [decode_any_value(item, f"{where}[{i}]") for i, item in enumerate(items)]
    return decode_attributes(content.get("values", []), where)


def decode_attributes(entries: Any, where: str) -> Dict[str, Any]:
    """Decode an OTLP key/value list. Keys must be non-empty and unique."""
    _expect(isinstance(entries, list), f"{where} must be an array of key/value pairs, got {entries!r}")
    decoded: Dict[str, Any] = {}
    for i, entry in enumerate(entries):
        _expect(isinstance(entry, dict), f"{where}[{i}] must be an object, got {entry!r}")
        key = entry.get("key")
        _expect(isinstance(key, str) and key != "", f"{where}[{i}] must have a non-empty key, got {key!r}")
        _expect(key not in decoded, f"{where} has the key {key!r} twice")
        decoded[key] = decode_any_value(entry.get("value"), f"{where}.{key}")
    return decoded


def _decode_record(raw: Any, where: str) -> LogRecord:
    _expect(isinstance(raw, dict), f"{where} must be an object, got {raw!r}")
    time = raw.get("timeUnixNano")
    _expect(
        isinstance(time, str) and _NANOS.fullmatch(time) is not None,
        f"{where}.timeUnixNano must be current nanoseconds as a string, got {time!r}",
    )
    observed = raw.get("observedTimeUnixNano")
    _expect(observed == time, f"{where}.observedTimeUnixNano must equal timeUnixNano {time!r}, got {observed!r}")
    number = raw.get("severityNumber")
    _expect(
        isinstance(number, int) and not isinstance(number, bool) and number > 0,
        f"{where}.severityNumber must be a positive integer, got {number!r}",
    )
    text = raw.get("severityText")
    _expect(isinstance(text, str) and text != "", f"{where}.severityText must be a non-empty string, got {text!r}")
    return LogRecord(
        body=decode_any_value(raw.get("body"), f"{where}.body"),
        severity_number=number,
        severity_text=text,
        time_unix_nano=int(time),
        attributes=decode_attributes(raw.get("attributes", []), f"{where}.attributes"),
        raw=raw,
    )


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not a JSON number")


def decode_batch(request: RecordedRequest) -> LogBatch:
    """Decode a logs request, which holds one resource, one scope and at least one record."""
    try:
        payload = json.loads(request.body_decompressed or "", parse_constant=_reject_constant)
    except ValueError as exc:
        raise AssertionError(f"Logs request body is not JSON: {exc}") from exc
    _expect(isinstance(payload, dict), f"Logs request body must be an object, got {payload!r}")
    resource_logs = payload.get("resourceLogs")
    _expect(
        isinstance(resource_logs, list) and len(resource_logs) == 1 and isinstance(resource_logs[0], dict),
        "Logs request must have exactly one resourceLogs entry",
    )
    scope_logs = resource_logs[0].get("scopeLogs")
    _expect(
        isinstance(scope_logs, list) and len(scope_logs) == 1 and isinstance(scope_logs[0], dict),
        "Logs request must have exactly one scopeLogs entry",
    )
    resource, scope = resource_logs[0].get("resource"), scope_logs[0].get("scope")
    _expect(isinstance(resource, dict), f"resource must be an object, got {resource!r}")
    _expect(isinstance(scope, dict), f"scope must be an object, got {scope!r}")
    for field in ("name", "version"):
        _expect(
            isinstance(scope.get(field), str) and scope[field] != "",
            f"scope.{field} must be a non-empty string, got {scope.get(field)!r}",
        )
    records = scope_logs[0].get("logRecords")
    _expect(isinstance(records, list) and len(records) > 0, "Logs request must have at least one log record")
    return LogBatch(
        resource=decode_attributes(resource.get("attributes", []), "resource.attributes"),
        scope_name=scope["name"],
        scope_version=scope["version"],
        records=[_decode_record(record, f"logRecords[{i}]") for i, record in enumerate(records)],
    )


def same_value(actual: Any, expected: Any) -> bool:
    """Compare decoded values with their types: ``True`` is not ``1``, and ``1`` is not ``1.0``."""
    if isinstance(expected, dict):
        return (
            isinstance(actual, dict)
            and actual.keys() == expected.keys()
            and all(same_value(actual[key], value) for key, value in expected.items())
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(same_value(a, e) for a, e in zip(actual, expected))
        )
    return type(actual) is type(expected) and actual == expected
