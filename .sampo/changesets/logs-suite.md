---
pypi/posthog-sdk-test-harness: minor
---

Add the opt-in `logs` suite for adapters that declare `logs_v1`. It covers the sdk-specs `logs` capability on `POST /i/v1/logs`: the OTLP/HTTP JSON envelope, severities, attribute encoding, person, session and trace context, blank bodies, the rate cap, batching, and the handling of 400, 401, 408, 413, 429, 5xx and `Retry-After`. Adapters implement `POST /capture_log` and the optional `logs` object of `/init`. Tests that not every SDK can run need `logs_before_send`, `logs_before_send_throws`, `logs_call_context`, `logs_client_identity`, `logs_flush_interval`, `logs_queue_limit`, `logs_kept_after_retries` or `logs_monotonic_timestamps`. The mock server answers `/i/v1/logs`, and `configure_mock_responses` accepts `retry_after_date_ms` for a `Retry-After` HTTP date and `repeat` to queue a response several times.
