---
pypi/posthog-sdk-test-harness: minor
---

Carry the project's timezone in the feature flag rules v2 definitions feed (contract package 13.1.0).

- The flags service reads a date without a UTC offset, such as `2024-03-31`, and a relative date, such as `-1d`, in the project's timezone. The definitions feed did not name that timezone, so a local evaluator could only assume UTC and returned a wrong value for a date rule in any other timezone.
- `schemas/definitions_v2.schema.json` accepts an optional top-level `timezone`: the project's IANA timezone name, the one the flags service evaluates with. It is optional because older servers and cached responses leave it out. The top level stays closed.
- `fixtures/wire/definitions_feed.json` carries `timezone`, equal to its context's.
- The README states what a local evaluator does when the timezone is unknown: absent, null, not a string, empty, or a name its runtime cannot resolve. A predicate that compares a date without an offset or a relative date ends the evaluation with `missing_context`, so the flag falls back. Dates with an offset and epoch seconds still decide, a property that is not a date is a no-match as in every timezone, and an unknown name is not an error for the load.
- `corpus/v2_local_evaluation.json` has seven new `context` cases with an unknown timezone, `context.timezone: null`, which its schema now accepts:
  - a filter date without an offset, a property date without an offset and a relative filter date are each `missing_context`;
  - dates with offsets, an epoch property, a rule that matches before a date rule and a property that is not a date are conclusive.
- Added fields and cases are a minor contract version. Consumers that replay the local corpus need to evaluate a case whose `context.timezone` is null without a timezone.
