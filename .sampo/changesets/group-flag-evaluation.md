---
pypi/posthog-sdk-test-harness: minor
---

Define how a feature flag rules v2 flag that is assigned by a group type is evaluated (contract package 14.1.0).

- The contract README has a new section, "Group flags". The group key is the targeting key: the holdout, rollouts and splits hash it, and every predicate reads the group's properties or `$group_key`. Without a usable key the result is null with `missing_group_key`, before the holdout and the rules. An empty string, a value that is neither text nor a safe integer, and a group type that the project does not have all count as no key.
- `corpus/v2_group_evaluation.json` and its schema are new, with 26 cases. The manifest lists the corpus with the kind `group_evaluation_corpus`.
- A group flag with a predicate on anything but its own group is `unsupported`, and so is a `group` predicate in a person flag. The config schema does not change.
- A local evaluator does not support group flags. `rules/local_outcomes.json` lists the new corpus under a new optional member, `unsupported_corpora`, and the definitions feed fixture has a version 2 group flag, `workspace-audit-log`. An SDK that declares `feature_flags_local_evaluation_v2` must fall back to `/flags` for that flag in auto mode and have no value for it in local-only mode.
