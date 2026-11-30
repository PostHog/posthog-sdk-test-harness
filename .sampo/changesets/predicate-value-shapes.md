---
pypi/posthog-sdk-test-harness: minor
---

Require each feature flag rules v2 predicate value to have the shape its operator reads (contract package 12.0.0).

- `schemas/config.schema.json` constrains the value of a person or group predicate by its operator:
  - `exact`, `is_not` and an absent or null operator, which means `exact`, take a string, a boolean, or a non-empty list of strings and booleans.
  - The `icontains`, `starts_with`, `ends_with` and `regex` operators and their negations, and the `semver_*` and `is_date_*` operators, take a string.
  - `icontains_multi` and `not_icontains_multi` take a list of strings.
  - `gt`, `gte`, `lt` and `lte` take a number or a string.
  - Each of these operators needs a value, so null or a missing value is invalid.
- `is_set` and `is_not_set`, cohort and flag predicates, and the `in`, `not_in` and `flag_evaluates_to` operators do not change.
- Each shape is one that the flags service's version 2 parser accepts and that every reader compares the same way. The service compares the value of `exact`, `is_not` and the text operators by its text, and the text of a number depends on its spelling: `7` matches the property `"7"`, and `7.0` does not. JavaScript parses both to the same number, so a JavaScript SDK could not evaluate such a filter locally. A string carries the exact text, also for an integer above 2^53 or a number with an exponent. The text of an object or a nested list depends on the language, and the service reads null as no value.
- `v2_boolean.property.exact_scalar` now holds the string `"7"`, with the same expected match. Seven new parser cases each hold a document whose only defect is its predicate value:
  - a number as the value, as a list item, and without an operator;
  - a nested list;
  - null on `is_not`;
  - a boolean on `icontains`;
  - a boolean on `gt`.

  Each expects `parse_error` `malformed`, so a local evaluator returns no value and falls back. Twelve invalid config fixtures and `config.valid.predicate_value_shapes` pin the rule.
- The set of accepted configs shrinks, so this is a major contract version. Writers store values in these shapes. Readers that vendor the corpora need to copy this release and treat any other shape as a malformed document.
