---
pypi/posthog-sdk-test-harness: minor
---

Bind the capture v1 delivery steps of the Gherkin suite and move the bundled sdk-specs to `ad6208b`. The migrated scope now contains 324 cases.

An SDK whose Gherkin adapter declares `capture_v1` selects these cases when it moves to this image:

- `Events captured during a retry wait go in their own request` and `Events captured during a per-event retry wait go in their own request`, with the new step `the analytics capture requests should be, in order:`. It checks the event names, `PostHog-Attempt`, `PostHog-Request-Id` and `created_at` of every analytics capture request. A client SDK that has no retry waiting when the case captures its new event, for example because its `/flush` waits out the retry, gets `blocked_fixture`. The cases serve `Retry-After: 5`, so a server SDK whose `/flush` waits for its retries needs a `--timeout-ms` well above the default of 5000, such as 60000.
- `HTTP 404 is retried and a 200 is observed`, and the same for 429 and 502.
- `Warning events are not retried` and `Mixed ok drop and warning outcomes produce one request`, which replace the two cases for `limited` results.

An adapter that declares `capture_ai_v1` selects the 7 cases of `capture-ai-v1.feature` (two also need `capture_ai_returns_uuid`, one of those `event_uuid_override`) and `A failing AI lane does not delay analytics delivery`.

An adapter that also declares `capture_ai_v1_delivery` selects the cases for the misroute report, the per-event cap and byte batches. It needs `pad_sent_properties_to_bytes` and `marker` on `/capture_ai`, and the new routes `/reported_drops` and `/log_lines`. See "Capture v1 retries and AI delivery" in `docs/harness-v2.md`.

`--acceptance-suite` now selects a canonical case only when the adapter declares every capability in its `@requires:` tags, as it already does for migrated cases. Otherwise the case is `not_selected`, its reason names the missing capability, and the run can still pass. `--case-id` still gives `unsupported_binding`. This matters for two cases:

- `Server exception capture drops null-valued custom object properties on the wire`, which requires `null_property_omission` in this sdk-specs revision. An adapter that ran it before and does not declare the capability no longer runs it.
- `Server snapshot supported caller defaults affect only missing enablement`, which requires `flag_snapshot_enablement_default`.

The release now checks that every pinned case in the migration and acceptance suites has step bindings before it commits the version.
