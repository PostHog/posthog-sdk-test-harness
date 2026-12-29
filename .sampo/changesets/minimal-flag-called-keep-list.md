---
pypi/posthog-sdk-test-harness: minor
---

Accept a keep list for minimal `$feature_flag_called` events in the feature flag rules v2 contract (contract package 13.2.0). A project with minimal events on can send the event property keys that its test-account filters read, so that SDKs keep them on a minimal event.

- `schemas/definitions_v2.schema.json` accepts an optional top-level `minimal_flag_called_events_keep`, a non-empty array of strings. The top level stays closed.
- `schemas/flags_response_v4.schema.json` describes the optional `minimalFlagCalledEventsKeep` with the same type. The top level stays open, but a malformed list is now invalid.
- `fixtures/wire/definitions_feed_settings.json` is a new fixture set with whole-feed cases for these settings, and `fixtures/wire/responses.json` has cases for the response field.
- The README states when the server sends the list and which boolean goes with it.
- No conformance suite serves the list.
