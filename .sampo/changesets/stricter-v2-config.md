---
pypi/posthog-sdk-test-harness: minor
---

Reject a feature flag rules v2 document whose person predicate uses the operator or group type index of another predicate type, whose boolean flag has a null default, or whose `gt`, `gte`, `lt` or `lte` string is not a finite decimal number (contract package 13.0.0).

- A person predicate does not use `in` or `not_in`, which cohort predicates use, or `flag_evaluates_to`, which flag predicates use, and has no `group_type_index`. A null `group_type_index` still means none. The flags service's version 2 parser already rejects these documents. Four invalid config fixtures pin the rule: `person_in_operator`, `person_not_in_operator`, `person_flag_evaluates_to_operator` and `person_group_type_index`. So does the parser case `v2_boolean.parser.person_in_operator`.
- A boolean flag's `default_value` is `true` or `false`. A string, number or object flag may still have a null default, which delegates to the caller default. `config.invalid.boolean_null_default` and the parser case `v2_boolean.parser.boolean_null_default` pin the rule, and the boolean corpus schema accepts only `true` or `false` as a success value.
- The string value of `gt`, `gte`, `lt` and `lte` matches `^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?$`, the syntax that the flags service, posthog-python and posthog-node read as a number, and it reads as a finite number (the semantic constraint `numeric_string_finite`). `"+5"`, `".5"`, `"5."` and `"07"` stay valid; `"abc"`, `"Infinity"` and `"1e999"` are invalid. `config.invalid.numeric_operator_text_value` and `config.invalid.numeric_operator_infinity_value` pin the rule, and so do the parser cases `v2_boolean.parser.numeric_operator_infinity`, `v2_boolean.parser.numeric_operator_overflow` and `v2_boolean.parser.numeric_operator_trailing_newline`.
- Cases with a null boolean default:
  - `v2_boolean.empty.null` and `v2_experiment.values.null_default_holdout` tested the null default and are removed.
  - `v2_boolean.miss.continue` and `v2_boolean.miss.return_default` are removed: with a false default they are `v2_boolean.miss.continue_false_default` and `v2_boolean.miss.return_default_false_default`.
  - `v2_boolean.miss.exhausted` and `v2_boolean.context.unneeded` are replaced by `v2_boolean.miss.exhausted_false_default` and `v2_boolean.context.unneeded_false_default`, which expect `false`.
  - `config.valid.boolean_targeted_and_percentage_rollout` has a false default and stays valid.
- Rollout order: PostHog's validator rejects a null boolean default and such a string, and stored version 2 flags with either are fixed (a null boolean default becomes `false`), before the flags service or an SDK adopts 13.0.0. A reader that rejects them first stops evaluating those flags.
- The set of accepted configs shrinks, so this is a major contract version. Readers that vendor the fixtures and corpora copy this release and reject these documents when they read them.
