---
pypi/posthog-sdk-test-harness: minor
---

Define how a feature flag rules v2 flag that is assigned by a group type is evaluated (contract package 14.1.0).

- The contract README has a new section, "Group flags". The group key is the targeting key: the holdout, rollouts and splits hash it, and every predicate reads the group's properties or `$group_key`. Without a usable key the result is null with `missing_group_key`, before the holdout and the rules. An empty string, a value that is neither text nor a safe integer, and a group type that the project does not have all count as no key.
- `corpus/v2_group_evaluation.json` and its schema are new, with 26 cases. The manifest lists the corpus with the kind `group_evaluation_corpus`.
- A group flag with a predicate on anything but its own group is `unsupported`, and so is a `group` predicate in a person flag. The config schema does not change.
- A local evaluator evaluates group flags too. `rules/local_outcomes.json` maps the new corpus, so `missing_group_key` is a local result that needs no `/flags` request. An index that the feed's `group_type_mapping` does not have gives that result. A feed without a `group_type_mapping` does not: there the key is unknown, with the reason `missing_context`.
- The `feature_flags_local_evaluation_v2` suite runs 25 of the 26 cases: the feed carries the case's `group_type_mapping`, the read passes its `groups` and `group_properties`, and `$feature_flag_called` and `$experiment_exposure` must carry the same groups as `$groups`. An SDK that declares the capability but does not evaluate group flags locally fails these tests. It can keep its harness version until it does.
