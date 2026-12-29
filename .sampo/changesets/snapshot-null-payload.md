---
pypi/posthog-sdk-test-harness: patch
---

A v2 snapshot payload read may now return `null` for a flag that a `/flags?v=4` answer gave without a payload, when the SDK declares `flag_snapshot_missing_undefined`. The evaluate-flags spec has JavaScript payload getters use `null` for such a flag and `undefined` for an unavailable one. An unavailable flag, or one that `flag_keys`, `only` or `only_accessed` leaves out, must still read as `undefined`. Without this, posthog-node fails `Server snapshot payload reads are silent and retain JSON semantics`, because the mock now answers version 4 requests with records.
