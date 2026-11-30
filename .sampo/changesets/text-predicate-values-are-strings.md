---
pypi/posthog-sdk-test-harness: minor
---

Require a feature flag rules v2 predicate that compares text to hold its value as a JSON string, never a JSON number (contract package 12.0.0).

- `schemas/config.schema.json` rejects a JSON number as the value, or as an item of a list value, of a person or group predicate whose operator is `exact`, `is_not`, `icontains`, `not_icontains`, `icontains_multi`, `not_icontains_multi`, `starts_with`, `not_starts_with`, `ends_with`, `not_ends_with`, `regex` or `not_regex`, or is absent or null, which means `exact`.
- The flags service compares the text of such a value, and the text of a number depends on its spelling: `7` matches the property `"7"`, and `7.0` does not. JavaScript parses both to the same number, so a JavaScript SDK could not evaluate such a filter locally. A string carries the exact text, also for an integer above 2^53 or a number with an exponent.
- Numbers stay valid everywhere else: `gt`, `gte`, `lt` and `lte`, the `semver_*`, `is_date_*`, `is_set` and `is_not_set` operators, and cohort and flag predicates. Booleans and null stay valid on every operator.
- `v2_boolean.property.exact_scalar` now holds the string `"7"`, with the same expected match. Three new parser cases hold that document with a number as the value, as a list item, and without an operator. Each expects `parse_error` `malformed`, so a local evaluator returns no value and falls back. The config fixtures `config.invalid.text_filter_number_value`, `config.invalid.text_filter_number_list_item`, `config.invalid.text_filter_number_without_operator` and `config.valid.text_filter_string_values` pin the rule.
- The set of accepted configs shrinks, so this is a major contract version. Writers store the string. Readers that vendor the corpora need to copy this release and treat a number in a text predicate as a malformed document.
