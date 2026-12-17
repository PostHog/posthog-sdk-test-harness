---
pypi/posthog-sdk-test-harness: minor
---

Add the opt-in `feature_flags_definition_polling` suite for adapters that declare both `feature_flags_local_evaluation_v1` and `feature_flags_definition_polling_v1`. It covers the sdk-specs rules for the local evaluation definitions poll: 30 seconds by default, an interval below 5 seconds raised to 5 seconds, and `0` to disable polling while the initial load and manual reloads keep working. `/init` gains the optional `feature_flags_polling_interval_ms` and `feature_flags_polling_default` fields, which only this suite sends, the new `assert_definition_polling` action times the real poll schedule from the initial load, and `assert_no_definition_polling` checks that disabled polling sends no request after it.
