---
pypi/posthog-sdk-test-harness: minor
---

Serve the project's timezone in the `feature_flags_local_evaluation_v2` suite.

- Each corpus case's definitions documents carry its `context.timezone` as the feed's `timezone`, and leave it out when the case has none. Cases in another timezone, such as the `Europe/Oslo` date cases, now run against the SDK. A relative date in a known timezone is still left out, because it is read against the current time.
- New `project_timezone` tests serve every corpus case without a timezone in one document without `timezone`. A flag that compares a date without an offset or a relative date falls back on its own in auto mode, and has no value in local-only mode, with the reason `missing_context` for adapters with `feature_flags_unresolved_reasons_v1`. The flags in the same document with offset dates, epoch seconds or a rule that matches first stay local. The same holds when the feed's `timezone` is a name no runtime resolves or a number, and the flag also falls back on its own when it is null or an empty string.
- An SDK that declares `feature_flags_local_evaluation_v2` must now read the feed's `timezone`; the adapter guide says so.
- Reload tests change only the feed's timezone over the same flag: from UTC to the case's own timezone, where the date must then decide as there, and from it to none, where the date must then fall back. A conditional reload answered with 304 keeps the timezone.
