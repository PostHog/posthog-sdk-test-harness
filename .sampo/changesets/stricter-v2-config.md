---
pypi/posthog-sdk-test-harness: minor
---

Reject a feature flag rules v2 document whose person predicate uses the operator or group type index of another predicate type, or whose boolean flag has a null default (contract package 13.0.0).

- A person predicate does not use `in` or `not_in`, which cohort predicates use, or `flag_evaluates_to`, which flag predicates use, and has no `group_type_index`. A null `group_type_index` still means none. The flags service's version 2 parser already rejects these documents. Four invalid config fixtures pin the rule: `person_in_operator`, `person_not_in_operator`, `person_flag_evaluates_to_operator` and `person_group_type_index`.
- A boolean flag's `default_value` is `true` or `false`. A string, number or object flag may still have a null default, which delegates to the caller default. `config.invalid.boolean_null_default` pins the rule, and the boolean corpus schema accepts only `true` or `false` as a success value.
- Cases with a null boolean default:
  - `v2_boolean.empty.null` and `v2_experiment.values.null_default_holdout` tested the null default and are removed.
  - `v2_boolean.miss.continue` and `v2_boolean.miss.return_default` are removed: with a false default they are `v2_boolean.miss.continue_false_default` and `v2_boolean.miss.return_default_false_default`.
  - `v2_boolean.miss.exhausted` and `v2_boolean.context.unneeded` are replaced by `v2_boolean.miss.exhausted_false_default` and `v2_boolean.context.unneeded_false_default`, which expect `false`.
  - `config.valid.boolean_targeted_and_percentage_rollout` has a false default and stays valid.
- The schema's description of the `gt`, `gte`, `lt` and `lte` value says that the schema checks only its JSON type. An evaluator reads a string as a number when it compares, and a comparison with a string that is not a number fails.
- The set of accepted configs shrinks, so this is a major contract version. Readers that vendor the fixtures and corpora need to copy this release and reject a null boolean default.
