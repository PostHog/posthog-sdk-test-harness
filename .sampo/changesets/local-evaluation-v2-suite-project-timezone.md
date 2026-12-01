---
pypi/posthog-sdk-test-harness: minor
---

Serve the project's timezone in the `feature_flags_local_evaluation_v2` suite.

- Each corpus case's definitions documents carry its `context.timezone` as the feed's `timezone`, and leave it out when the case has none. Cases in another timezone, such as the `Europe/Oslo` date cases, now run against the SDK. A relative date in a known timezone is still left out, because it is read against the current time.
- New `project_timezone` tests serve every corpus case without a timezone in one document without `timezone`. A flag that compares a date without an offset or a relative date falls back on its own in auto mode, and has no value in local-only mode, with the reason `missing_context` for adapters with `feature_flags_unresolved_reasons_v1`. The flags in the same document with offset dates, epoch seconds or a rule that matches first stay local.
