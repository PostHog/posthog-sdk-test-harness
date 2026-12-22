---
pypi/posthog-sdk-test-harness: minor
---

Move the holdout of a feature flag rules v2 document from the experiment rule to the flag (contract package 14.0.0).

- `holdout` (`seed` and `exclusion_percentage`) is an optional field at the top level of the document, next to `rules`. A `holdout` on a rule and a null `holdout` are invalid: `config.invalid.rule_level_holdout` and `config.invalid.null_flag_holdout`.
- The holdout is checked after the targeting key is resolved and before any rule. A held-out subject gets the flag default with the reason `holdout` for every rule type, for a paused experiment, for a flag without rules, and when a rule needs a property that a local evaluator does not have. An empty targeting key is never held out. The hash is unchanged.
- A `holdout` result names no rule: a response record has no `rule_type` or `rule_id` and a null `condition_index`, and `$feature_flag_called` carries no rule attribution.
- The experiment corpus has a new `holdout` family of seven cases and `v2_experiment.white_box.flag_holdout_equal`; the local corpus has `v2_local.context.holdout_before_missing`. `config.valid.flag_holdout`, `config.invalid.flag_holdout_with_id`, `responses.flag_holdout_forbidden_failed` and `responses.experiment_paused_missing_rule_id` are new.
- Removed: `v2_experiment.ordering.paused_before_holdout`, `v2_experiment.ordering.holdout`, `v2_experiment.ordering.holdout_terminal_with_continue`, `v2_experiment.ordering.holdout_before_rollout_miss`, `v2_experiment.assignment.holdout_in`, `v2_experiment.assignment.legacy_holdout_seed`, `v2_experiment.white_box.holdout_equal`, `config.valid.experiment_rule_local_holdout`, `config.invalid.holdout_with_id`, `responses.holdout_missing_rule_id`, `responses.holdout_forbidden_failed` and `responses.holdout_wrong_rule_type`. The contract README says what replaces each one.
- Rollout order: the server reads the new field before any flag stores one, and no stored version 2 flag has a holdout on a rule when the server adopts 14.0.0. An SDK moves its harness image pin, its parser and its evaluator in one change. An SDK on an older contract rejects the new field, so the flag falls back to the server in auto mode and has no value in local-only mode.
- Accepted configs and expectations change, so this is a major contract version.
