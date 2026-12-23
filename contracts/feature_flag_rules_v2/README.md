# Feature Flag Rules v2 contract

This package defines Feature Flag Rules v2 configuration, definitions, response, management diagnostic and event contracts, plus the canonical evaluation corpus.
The package version is `contract.version` in `manifest.json`; see [Versioning](#versioning).
The contract version is independent of the test harness package version.

The package does not enable config writes or runtime evaluation.

## Terminology and OpenFeature translation

These are PostHog configuration names compatible with OpenFeature's evaluation and provider interfaces.
OpenFeature does not prescribe this configuration schema; person assignment, experiments, rule types, and variant weights are PostHog vocabulary choices.

default_value is the flag default; the caller default is supplied to the SDK accessor.
On a normal no-match result, a configured flag default of false wins over a caller default of true.
A boolean flag default is true or false; see [Flag defaults](#flag-defaults).
A string, number or object flag may have a null flag default, which delegates to the caller default.
On abnormal execution, OpenFeature returns the caller default regardless of the configured flag default.

Each variants[].weight is a percentage of subjects enrolled by the rule, and the weights sum to exactly 100.
The separate rollout_percentage controls enrollment into the rule.

Person flags may explicitly set assign_by to person or omit it.
Group flags declare aggregation_group_type_index (including index 0) and must omit assign_by on every rule; the schema enforces this so assignment uses the flag aggregation key. See [Group flags](#group-flags).

An experiment rule has no experiment_id field.
An Experiment links to its rule through the Experiment row's feature_flag_rule_id, so an evaluator cannot tell whether an experiment links to a rule.
Every variant assignment by an experiment rule reports experiment_split and is the only trigger for $experiment_exposure.
A rule that no experiment links to is a plain variant split; it emits exposures that no experiment analyses.
A holdout belongs to the flag, not to a rule, and is checked before the rules; see [Flag holdout](#flag-holdout).

rollout_miss means a terminal miss under on_rollout_miss: return_default.
A continuing miss moves evaluation to the next rule and contributes neither a reason code nor metadata from the missed rule (including rule_id and condition_index) to the final result. The final result uses the terminating rule's reason and metadata, or no_rule_match if no rule terminates.
no_rule_match means no rule produced a terminal result, including when targeting matched but rollout missed with continue.
dependency_error covers unknown, cyclic, and otherwise unresolvable dependencies.

The OpenFeature mapping also depends on the provider's evaluation-context binding.
missing_group_key maps to INVALID_CONTEXT when required group membership is missing from additional context fields, even if a person targetingKey is present.
Only a provider that binds the group key to OpenFeature targetingKey uses TARGETING_KEY_MISSING when that field is missing.
Percentage rollout inclusion maps to TARGETING_MATCH by contract choice; OpenFeature also describes pseudorandom assignment with SPLIT and permits custom reasons.

## Package contents

- schemas/config.schema.json contains the JSON Schema 2020-12 config contract.
- registries/literals.json owns shared protocol literals, semantic constraints, and the OpenFeature reason mapping.
- fixtures/config/valid contains configs that the schema must accept.
- fixtures/config/invalid contains configs that the schema must reject.
- corpus/hash_sha1_60_v1.json contains exact sha1_60_v1 vectors, white-box threshold and variant boundary vectors, and v1-to-v2 seed parity inputs.
- corpus/v1_evaluation.json contains lock-down fixtures for the frozen version 1 evaluation arm.
- corpus/legacy_projection.json records how a version 1 outcome projects into each response protocol version.
- schemas/hash_sha1_60_v1.schema.json, schemas/v1_evaluation.schema.json, and schemas/legacy_projection.schema.json are the companion schemas for the corpus files.
- corpus/v2_boolean_evaluation.json contains the person boolean evaluation corpus, and schemas/v2_boolean_evaluation.schema.json is its companion schema.
- corpus/v2_value_evaluation.json contains the string, number and object evaluation corpus with each result's legacy rendering, and schemas/v2_value_evaluation.schema.json is its companion schema.
- corpus/v2_experiment_evaluation.json contains the experiment rule evaluation corpus, and schemas/v2_experiment_evaluation.schema.json is its companion schema.
- corpus/v2_group_evaluation.json contains the group flag evaluation corpus, and schemas/v2_group_evaluation.schema.json is its companion schema.
- rules/local_outcomes.json states what a local evaluator does with every case of the version 2 evaluation corpora, and schemas/local_outcomes.schema.json is its schema.
- corpus/v2_local_evaluation.json contains the cases that only a local evaluator runs, and schemas/v2_local_evaluation.schema.json is its companion schema.
- fixtures/wire/definitions_feed.json contains a whole definitions feed with a local evaluator's outcome for each entry, and schemas/definitions_feed_fixture.schema.json is the schema of the fixture file.
- manifest.json holds the contract and config versions, lists every package file with its kind, and records each config fixture's ID and expected result.

In the config and corpus schemas, objects marked with x-posthog-open-object accept arbitrary keys by design; every other object is closed.
The marker documents this choice for the contract tests; additionalProperties defines how those keys are validated.

The config schema enforces all constraints that the standard can express, including the 20-level object-value depth limit.
Depth counts object and array containers, with the returned object at level 1; scalar leaves add no level.
The registry also identifies constraints that need a semantic or parser-level validator, such as unique rule IDs and variant keys, and exact variant weight totals.

Docker releases include contracts/ directly, and MANIFEST.in includes this contract in the Python source distribution.
It is not installed as wheel package data; consumers vendor the files or use the Docker image.

## Versioning

`contract.version` in `manifest.json` is the only version of this package.

- Major: a file, case, fixture or field is removed or renamed, an expectation changes, or the set of accepted configs or payloads changes.
- Minor: files, cases, fixtures or fields are added.
- Patch: documentation changes only.

A case or fixture ID never changes its expectation: a changed expectation gets a new ID, and the old ID is removed.

Schema `$id`s are stable identifiers and do not change between versions, so load one contract version per schema registry.
The version suffix of the `urn:` `$id`s and the `corpus_version` field that the corpus schemas require are fixed labels, not release versions.

Consumers vendor a pinned harness release or commit, and may record each vendored file's SHA-256 to detect local edits.

## Corpus rules

Expected values are hand-derived from the algorithm definition and the frozen version 1 evaluator.
Hash expectations were calculated with an independent SHA-1 implementation, never generated from a production evaluator.
The meta-tests recompute every hash vector, so an expectation cannot change silently.

Hash arithmetic is defined in corpus/hash_sha1_60_v1.json.
The contract value of hash01 converts both the 60-bit integer and the scale to binary64 before one division.
Consumers must parse decimal hash01 literals with correctly rounded binary64 conversion, including 17-digit literals.
Check the accompanying hash01_binary64_hex before consuming the corpus; a best-effort JSON float parser can otherwise move a boundary case.
Thresholds are rollout_percentage / 100 computed in binary64, and variant boundaries accumulate left to right in binary64 in stored order.

## Empty identifiers in the frozen version 1 arm

The Rust `/flags` service is the server-side version 1 reference; there is no remaining Python server-side v1 evaluator.
The frozen arm pins its behavior as verified on 2026-09-10 at [PostHog/posthog f57417de1c412fe55187540f392def4e2aef48b3](https://github.com/PostHog/posthog/blob/f57417de1c412fe55187540f392def4e2aef48b3/rust/feature-flags/src/flags/flag_matching.rs#L2160).
A deliberate change to that behavior changes expectations; see [Versioning](#versioning).

Version 1 accepts an empty `distinct_id`; a missing field is invalid.
Its rollout and variant hash accessor returns 0.0 without calling SHA-1 for the empty identifier.
The inclusive rollout comparison therefore matches even at 0 percent, and a 50/50 variant split selects the first stored variant.
Holdouts do call SHA-1: the empty identifier hashes `holdout-` to 0.9268829483920294, outside a 92 percent holdout and inside a 93 percent holdout.
Version 2 never enters rollout, holdout, or variant assignment with an empty identifier.

`hash_evidence` always records SHA-1 arithmetic.
For the empty-identifier rollout and variant cases it shows the counterfactual arithmetic result; `expected` records the reference's 0.0-path outcome, and each note explains the difference.
For holdouts the recorded arithmetic is the hash the reference actually uses.

`local_evaluation` describes the local evaluator contract: `conclusive` requires the expected value, `inconclusive` requires fallback without a local value, and `remote_only` pins reference behavior that local evaluators do not yet implement; an evaluator implementing it must match.
The empty-identifier cases are `remote_only` because [posthog-python a1002c577e7c69e3f321f8f0832ee037316135a3](https://github.com/PostHog/posthog-python/blob/a1002c577e7c69e3f321f8f0832ee037316135a3/posthog/feature_flags.py#L116) hashes the prefix (plus the variant salt) locally and ignores holdouts.
Its public local-only flag API returns false at 0 and 62 percent, test for the stored control/test 50/50 split, and true for both holdout fixtures.
These are known SDK divergences, not inconclusive results or evidence of automatic fallback; the 92 percent holdout result happens to agree.

## Maintenance

After editing rules/response_presence.json, regenerate the derived terminal-reason branches of the presence and called-context schemas:

```sh
python3 <repo>/bin/update-feature-flag-rules-v2-presence-schemas.py
```

List every new file in manifest.json.
Run `python -m pytest tests/test_feature_flag_rules_v2_*.py` from the repository root to verify the manifest, fixtures, and corpus.

## Wire artifacts and validation boundaries

- `schemas/definitions_entry.schema.json` selects v1 for absent/1 `filters.version`, or references the frozen config schema for v2. The entry's row `version` is independent. Row `version` and `ensure_experience_continuity` retain their existing nullable types. Existing v1 filters are opaque in this schema; this package does not redefine legacy evaluation semantics.
- `schemas/definitions_v2.schema.json` describes the mixed-version definitions feed, including its required cohort map and the optional team settings it copies from the legacy feed (boolean `minimal_flag_called_events`, integer `property_matching_version` and boolean `null_counts_as_not_set`), and the project's non-empty string `timezone`, which older servers leave out; see [Project timezone](#project-timezone). Unsupported config versions or v2 semantic fields require per-flag remote fallback in auto mode and an unsupported result in strict local mode.
- `schemas/flags_response_v4.schema.json` is the exact producer schema. It forbids `experiment_id` on v2 records; only version 1 records carry one. `schemas/flags_response_v4_presence.schema.json` adds the terminal-reason presence matrix from `rules/response_presence.json`. The companion also requires the failure envelope flag whenever a record failed and rejects a version 1 `experiment_id` alongside `has_experiment: false`; `has_experiment: true` alone does not imply an unambiguous experiment ID. Validate against both, then check map-key equality and recursive seed absence. A schema-only success does not establish a valid producer response.
- `schemas/management_warning.schema.json` describes a diagnostic with a required warning code from the registry's five `warning_codes` and optional presentation `detail` and field `attr`. `schemas/management_error.schema.json` preserves the management validation-error envelope (`type`, `code`, `detail`, `attr`); error codes remain endpoint-owned. These artifacts do not install a warning response envelope or an acknowledgement protocol.
- `schemas/feature_flag_called_context.schema.json` and `schemas/experiment_exposure_properties.schema.json` describe **closed property projections**, not entire capture envelopes. The generic call supports v1 diagnostics and v2 terminal context. A config version 2 call carries the reason code in `$feature_flag_reason_code`, when the record has one, and never `$feature_flag_reason`, the reason description. Version 1 calls keep `$feature_flag_reason` with any value; the schema declares it only so that a version 2 call that carries it is rejected. `$feature_flag_rule_id` and `$feature_flag_rule_type` are sent together or not at all, and only with a rule type the reason allows. A tolerant reader drops the whole attribution of a record that breaks this, as it does for a malformed split: for `targeting_match`, `experiment_split`, `rollout_miss` and `experiment_paused`, a diagnostic call may retain config version 2 and the reason code while omitting every rule, variant and experiment attribution field. A partly populated tuple, such as a rule ID without its rule type, and a rule type the reason does not allow, such as `targeting_match` with `experiment`, are rejected. A config version 2 call whose reason code is missing, or is not one of the registry's `reason_codes`, keeps config version 2 and the raw code, if any, and carries no rule, variant or experiment attribution. A registered code is checked only against its own reason's branches, so a `targeting_match` call with a half pair is still rejected. A direct exposure carries exactly `$feature_flag`, `$feature_flag_response`, `$feature_flag_variant_key`, `$feature_flag_rule_id` and `locally_evaluated` in the projection. The closed schema rejects a config version, rule type, reason code, source marker or experiment ID on it, and a `not` clause rejects `$feature_flag_forced_variant`, which the schema declares with its producer shape. Scan the full event for assignment seeds before extracting the projection; normal capture identity, library, group and optional transport properties remain outside it.
- `fixtures/wire/` contains definitions entry and producer response fixtures, and separate tolerant-reader expectations. Fixture sets are added together with the first consumer that runs them; the management diagnostic and event schemas have no fixtures and are specifications. `fixtures/wire/definitions_feed.json` is a whole feed for the in-process tests of an SDK's local evaluator; see [Definitions feed fixture](#definitions-feed-fixture). The meta-tests check the event schemas against projections they build: an exposure without each required property, an exposure with each forbidden property, a version 2 call with `$feature_flag_reason` for every presence-matrix row, the complete call for every row, a call without attribution for every reason that names a rule, for the local `flag_disabled`, for an unregistered reason code and for a missing one, each half rule pair and disallowed rule type, each attribution field added to a call without attribution, and a call with an absent or null `$feature_flag_response` for a missing flag, a failed config version 2 read and a config version 2 read that does not report `evaluation_failed`. A case deep-copies a named template, removes existing members by JSON Pointer, and then sets members by JSON Pointer (the parent must exist). Invalid cases declare the validation layer, keyword and instance path; reader cases separately declare producer validity; optional message fragments disambiguate required fields. `schema`, `presence`, `semantic` and `seed` are fixture validation layers, not new wire error codes. The meta-tests generate each presence-matrix row's per-field response negatives (each missing required field, each forbidden field and a wrong condition index) from `rules/response_presence.json` and the row's template; the committed invalid response cases are the hand-made ones, plus `responses.experiment_paused_missing_rule_id`, which keeps a presence-layer `required` failure in the committed set for consumers that port the validator.

Definitions retain canonical rule and holdout seeds because local evaluation needs them. Evaluation responses and events prohibit assignment seeds recursively, including inside arrays, diagnostic conditions and opaque transport objects. The response's `flags` map keys are user-defined flag names, so names such as `seed` are allowed; every record and the rest of the envelope are still scanned. Likewise, the immediate keys of an event's `$groups`, `$set` and `$set_once` maps are customer-chosen group type and person property names; their values are still scanned.

Producer and reader contracts serve different purposes. Missing split context is invalid producer output, but a reader preserves a usable value and emits no experiment exposure. Known fields with wrong JSON types produce a per-record parse error and leave siblings usable. Unknown fields are ignored. A record without `value` uses the old-server `variant ?? enabled` interpretation, config version 1, and no carried-over v2 context. A failed record reads as disabled, so the legacy payload accessor yields no payload for it, even when the record carries `metadata.payload`. A reader case pins this with an optional `legacy_payload` expectation: `null` for no payload, otherwise the decoded JSON value the accessor returns, not the encoded string on the wire. `readers.v1_at_v4` declares `{"columns": 2}` for the wire payload `"{\"columns\":2}"`. Every reader case whose failed record carries a payload declares it, as `readers.v1_failed` does with `null`. Reader expectations never loosen producer validation. Reader fixtures are contract data; they do not run SDK execution or activate capabilities.

The first event release permits only booleans and non-empty strings in the response property. Reserved number/object response-schema cases do not enable writers or event emission. Equal-valued arms remain separate analytical identities through their variant keys. A holdout, pause, rollout miss, default, missing or failed result cannot produce a direct exposure.

`$feature_flag_called` may omit `$feature_flag_response`, or send it as `null`, when the read has no value (sdk-specs `feature-flag-called-tracker`, "A missing flag reports no value" and "Failed direct getter evaluations report evaluation_failed"). A missing flag carries no config version, so a call without config version 2 may do so. A config version 2 call may do so only for a failed record with no successful fallback, which reports `evaluation_failed` in `$feature_flag_error`, a comma-separated list of error codes. The called-context schema declares `$feature_flag_error` as a string so it can check this. Contracts before 11.0.0 required a boolean or non-empty string `$feature_flag_response` on every call.

An SDK sends `$experiment_exposure` only for a complete config version 2 experiment split, so the exposure has no config version, rule type, reason code or source marker: their values would be constants. The paired `$feature_flag_called` event keeps them. The rule ID identifies the experiment rule, and a rule ID is never reused. It also marks the exposure as SDK-sent: ingestion does not derive an exposure from a call that carries config version 2 ([PostHog/posthog#125449](https://github.com/PostHog/posthog/pull/125449)), and a derived exposure never carries a rule ID.

## Variant keys

`metadata.variant_key` in `schemas/flags_response_v4.schema.json` and `$feature_flag_variant_key` in the two event schemas accept any string: the PostHog API has never restricted version 1 variant keys, and stored flags carry dots, slashes and spaces because variant keys double as configuration values. Version 2 variant keys stay constrained by `schemas/config.schema.json` at admission.

An event property copied from the record's `metadata` is the field name prefixed with `$feature_flag_`, so the variant key travels as `$feature_flag_variant_key`, next to `$feature_flag_rule_id`. For config version 2 the variant key and the value are separate (a variant `control` can have the value `false`), and `$feature_flag_response` carries the value. Contracts before 10.0.0 named the property `$feature_flag_variant`.

## Person predicates

A person predicate reads a property of the person. It does not use `in` or `not_in`, which cohort predicates use, or `flag_evaluates_to`, which flag predicates use. It has no `group_type_index`, which names the group type of a group predicate; a null `group_type_index` means none, so a person predicate may carry it. The config schema rejects any other person predicate, so a document that has one is `malformed`. The flags service's version 2 parser rejects these documents too.

Contracts before 13.0.0 accepted them. `config.invalid.person_in_operator`, `config.invalid.person_not_in_operator`, `config.invalid.person_flag_evaluates_to_operator` and `config.invalid.person_group_type_index` pin the rule, with the parser case `v2_boolean.parser.person_in_operator` (see [Parser cases](#parser-cases)).

## Predicate values

The value of a person or group predicate has the shape its operator reads. An absent or null operator means `exact`.

| Operator | Value |
| --- | --- |
| `exact`, `is_not`, absent or null | a string, a boolean, or a non-empty list of strings and booleans |
| `icontains`, `not_icontains`, `starts_with`, `not_starts_with`, `ends_with`, `not_ends_with`, `regex`, `not_regex`, `semver_*`, `is_date_*` | a string |
| `icontains_multi`, `not_icontains_multi` | a list of strings |
| `gt`, `gte`, `lt`, `lte` | a number, or a string that holds a finite decimal number (see [Numeric strings](#numeric-strings)) |
| `is_set`, `is_not_set` | any value, or none; the operator ignores it |

Every operator in the table except `is_set` and `is_not_set` needs a value, so null or a missing `value` is invalid there. The config schema rejects any other shape, so a document that has one is `malformed`, and a local evaluator does not evaluate it (see [Local evaluation](#local-evaluation)). Cohort and flag predicates keep their values: a cohort ID and a flag result. So do the `in`, `not_in` and `flag_evaluates_to` operators, which a person predicate does not use (see [Person predicates](#person-predicates)).

Each row is a shape that the flags service's version 2 parser accepts and that every reader can compare the same way:

- The service compares the value of `exact`, `is_not`, the `icontains`, `starts_with`, `ends_with` and `regex` operators and their negations by its text, and the text of a number depends on how the document spells it: `7` matches the property `"7"`, and `7.0` does not. A JavaScript reader parses both to the same number, so it cannot know which text the service compares. A writer stores the text as a string: `"7"`, not `7`. A string carries the exact text, also for an integer above 2^53 or a number with an exponent.
- The text of an object or a nested list depends on the language that writes it, so neither is a value or a list item.
- The service reads null as no value, which matches nothing, while a reader that compares the text `null` matches it.
- `gt`, `gte`, `lt` and `lte` compare numbers, so `7` and `7.0` are the same value there.
- JSON spells a boolean one way. How `exact` compares one depends on the `explicit_exact_matching` setting (`v2_boolean.property.exact_false` and `v2_boolean.property.legacy_exact_setting`). The service reads an empty `exact` list as a test that the property is true, so the list is never empty.

The service also checks the content of a version or date string when it parses the document.

Contracts before 12.0.0 accepted any value. `v2_boolean.property.exact_scalar` held the number `7`; it now holds the string `"7"` and expects the same match. [Parser cases](#parser-cases) lists the cases that pin these shapes.

### Numeric strings

The string value of `gt`, `gte`, `lt` or `lte` holds a finite decimal number. The config schema's pattern gives its syntax:

```text
^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?$
```

That is an optional sign, then digits with an optional point and fraction digits, or a point and digits, then an optional exponent. The flags service, posthog-python and posthog-node read this syntax as a number when they compare, so `"+5"`, `".5"`, `"5."` and `"07"` are numbers, although JSON does not spell a number that way. Text, spaces, underscores and hexadecimal are not numbers.

The number is also finite. No pattern can check that, so the registry states it as the semantic constraint `numeric_string_finite`: `"1e999"` matches the pattern but reads as infinity, so it is invalid. The three readers also read `"Infinity"`, `"inf"` and `"NaN"`, in any case and with a sign, as numbers. The pattern rejects them.

The pattern is ECMA-262, where `$` matches only at the end of the string. In Python's `re`, `$` also matches before a final newline, so `re.search` and `re.match` accept `"5\n"`. A Python reader checks the string with `re.fullmatch`. The `jsonschema` package uses `re.search`, so the meta-tests also check the string with `re.fullmatch`.

Contracts before 13.0.0 checked only that the value was a string. The flags service accepted `gt "abc"` when it parsed the document, and then failed the flag with `flag_evaluation_error` for a person who has the property. posthog-python and posthog-node also accepted it, and then declined it as `invalid_property`, which they report as `missing_context`: that reason tells the caller to fix the read, but the fix belongs in the flag. `config.invalid.numeric_operator_text_value` and `config.invalid.numeric_operator_infinity_value` pin the rule, with three parser cases.

When they vendor 13.0.0, these readers reject such a string when they read the document:

- the flags service's version 2 parser (`validate_value`);
- PostHog's version 2 config validator (`_property_value_error`);
- the version 2 parsers of posthog-python and posthog-node. A local evaluator then leaves such a flag unresolved with the reason `unsupported_definition`.

PostHog's validator rejects such a string, and stored version 2 flags with one are fixed, before the flags service or an SDK adopts 13.0.0. A reader that rejects the string first stops evaluating those flags.

## Flag defaults

A boolean flag's `default_value` is `true` or `false`. A string, number or object flag may have a null default, which delegates to the caller default. The config schema rejects a null boolean default, so a document that has one is `malformed` (`config.invalid.boolean_null_default` and the parser case `v2_boolean.parser.boolean_null_default`). With a null default, a legacy getter would read a no-match as false while a typed read returned the caller default; a boolean default gives both reads the same value.

Before 13.0.0, PostHog's writer stored a null boolean default, and the flags service read it as no default. PostHog's validator rejects a null boolean default, and stored version 2 boolean flags with one get `false`, before the flags service or an SDK adopts 13.0.0. A reader that rejects it first stops evaluating those flags.

Contracts before 13.0.0 accepted a null boolean default. `config.valid.boolean_targeted_and_percentage_rollout` now has a false default and stays valid. These cases had a null boolean default:

| Case | Now |
| --- | --- |
| `v2_boolean.empty.null` | Removed. It tested the null default, which `config.invalid.boolean_null_default` now rejects. `v2_boolean.empty.false` and `v2_boolean.empty.true` remain. |
| `v2_boolean.miss.continue` | Removed. With a false default it is `v2_boolean.miss.continue_false_default`. |
| `v2_boolean.miss.return_default` | Removed. With a false default it is `v2_boolean.miss.return_default_false_default`. |
| `v2_boolean.miss.exhausted` | Replaced by `v2_boolean.miss.exhausted_false_default`, which expects `false`. |
| `v2_boolean.context.unneeded` | Replaced by `v2_boolean.context.unneeded_false_default`, which expects `false`. |
| `v2_experiment.values.null_default_holdout` | Removed. It tested the null default. `v2_experiment.values.null_default_paused` keeps a null default on a string flag, and the value corpus has null defaults for string, number and object flags. |

## Flag holdout

A flag may have a `holdout` at the top level of its document, next to `rules`.
It holds a `seed`, which the server assigns and preserves like a rule seed, and an `exclusion_percentage`, which the client chooses.
It has no ID and names no shared holdout row.
A flag without a holdout has no `holdout` field: null is invalid (`config.invalid.null_flag_holdout`), and so is a `holdout` on a rule (`config.invalid.rule_level_holdout`).

Every flag is evaluated in this order:

1. Resolve the targeting key: the person identifier, or the group key of a [group flag](#group-flags). A group flag without a usable group key returns `missing_group_key`, because there is no key to check.
2. Check the holdout. The subject is held out when its holdout hash is at most `exclusion_percentage / 100`. 100 percent holds out every non-empty subject without hashing. An empty person identifier is never held out, and is not hashed.
3. Evaluate the rules in stored order.

A held-out subject gets the flag default with the reason `holdout`.
The result names no rule: a response record has no `rule_type`, `rule_id` or `variant_key` and a null condition index, and no record or event carries a holdout ID.
Steps 1 and 2 come before any rule is read, so nothing in the rules changes a held-out result: not the rule type, a paused experiment, targeting that would not match, or a dependency that cannot be resolved.
A held-out subject of a flag without rules reports `holdout`, not `no_rule_match`.
A local evaluator returns the result although a rule needs a property that the caller did not supply (`v2_local.context.holdout_before_missing`).

The holdout hash takes `holdout.seed` as its prefix, without the dot that follows a rule seed, and an empty salt.
The `holdout` family of the [experiment corpus](#experiment-rule-evaluation-corpus) pins this for every rule type, and for a rule whose targeting or rollout the subject would miss.

Contracts before 14.0.0 had the holdout on an experiment rule, checked it after the rule's targeting and pause, and named the rule in the result.
14.0.0 moves it without a transition: no document may have both, and a reader of 14.0.0 rejects the old form as `malformed`.

- The server reads the new field before any flag stores one, and no stored version 2 flag has a holdout on a rule when the server adopts 14.0.0. Either document fails the whole flag in a reader of the other version.
- An SDK moves its harness image pin, its parser and its evaluator in one change, because the local evaluation suite runs the contract that the image bundles. An SDK on an older contract rejects the new field, so the flag falls back to the server in auto mode and has no value in local-only mode.
- An SDK sends no rule ID or rule type for a `holdout` record, even one that names a rule.

These cases and fixtures moved with it. A case that kept its ID kept its expectation.

| Before 14.0.0 | Now |
| --- | --- |
| `v2_experiment.ordering.paused_before_holdout` | Replaced by `v2_experiment.holdout.before_paused`, which expects `holdout`. |
| `v2_experiment.ordering.holdout`, `v2_experiment.assignment.holdout_in` | Replaced by `v2_experiment.holdout.before_experiment`. |
| `v2_experiment.ordering.holdout_terminal_with_continue` | Removed. A rule's `on_rollout_miss` no longer meets the holdout. |
| `v2_experiment.ordering.holdout_before_rollout_miss`, `v2_experiment.assignment.legacy_holdout_seed` | Replaced by `v2_experiment.holdout.before_rollout_miss`, which keeps the seed and subject of the second. |
| `v2_experiment.white_box.holdout_equal` | Replaced by `v2_experiment.white_box.flag_holdout_equal`. |
| `config.valid.experiment_rule_local_holdout`, `config.invalid.holdout_with_id` | Replaced by `config.valid.flag_holdout` and `config.invalid.flag_holdout_with_id`. |
| `responses.holdout_missing_rule_id`, `responses.holdout_wrong_rule_type` | Removed. A holdout record names no rule. |
| `responses.holdout_forbidden_failed` | Replaced by `responses.flag_holdout_forbidden_failed`, which fails at the presence layer. |

## Person boolean evaluation corpus

`corpus/v2_boolean_evaluation.json` and its companion schema cover person boolean evaluation.

Each case supplies a full config, explicit person identifier and property completeness, team timezone, exact-matching setting, and fixed evaluation time.
The core consumes the resolved person distinct ID without device or experience-continuity overrides.
A complete property map can establish absence; a partial map cannot establish absence for an unknown key.
An unavailable map fails only when evaluation reaches a predicate.
Predicates are ANDed in stored order and short-circuit on a conclusive miss or an error.
Negation applies once to conclusive results; an absent or null `negation` means false.
Malformed regex syntax and backtracking failures are evaluation errors, including under negation; this avoids turning an invalid pattern into a successful negative match.
This is stricter than v1's invalid-pattern non-match behavior and does not change v1 expectations.
A consumer may compile patterns when it loads a config, but an invalid pattern in a predicate that evaluation never reaches is not a parse error; the error surfaces only when evaluation reaches the predicate.
Other operators reuse the existing property language, including null presence, case handling, semver normalization, and team-timezone date comparisons.

### Regex coverage

The shared regex cases use ASCII literals, `^`/`$` anchors, and ordinary capturing groups, with case-sensitive search semantics: an unanchored pattern may match a substring.
`not_regex` complements a successful search result; predicate `negation` then complements that conclusive result once more.
The unmatched `[` is a syntax error for both operators, and neither operator nor predicate negation converts that error to a match.
These cases require no lookaround, backreferences, or engine-specific extensions.
They do not define the complete regex dialect accepted by a consumer.

Actual regex execution failures must remain errors, but this language-neutral corpus does not prescribe an execution budget or require a particular pattern to exhaust it.
Engine-specific lookaround support and backtracking-limit tests belong with the implementation, where the engine and limit are known.
A passing shared corpus alone does not establish support for those extensions.

### Date comparisons

Both the person property and filter value resolve to instants before comparison, using the same `context.now` and IANA `context.timezone`.
`is_date_exact` compares instants for equality, including the time of day; it does not compare calendar dates or truncate to midnight.
`is_date_before` and `is_date_after` use strict `<` and `>` comparisons, so equality matches neither.
The `explicit_exact_matching` setting affects the separate `exact` operator, not these date operators.

- A timestamp with `Z` or an explicit offset denotes that instant regardless of the team timezone.
- A bare `YYYY-MM-DD` denotes midnight in the team timezone. A date and time without an offset denotes that wall-clock time in the team timezone.
- Numeric person properties, including numeric strings, denote Unix epoch seconds.
- Relative strings have the form `-?N[hdwmy]`, with an integer magnitude below 10,000. Both `1d` and `-1d` mean one day ago; the optional minus does not reverse the direction.
- To resolve a relative value, first convert `context.now` to the team timezone and take its local wall clock. Subtract the magnitude there: hours, days, or seven-day weeks use wall-clock arithmetic; months and years subtract one calendar month or year at a time, clamping the day to the last valid day at each step. Preserve the time of day and fractional seconds. For example, two months before March 31, 2024 is January 29, 2024 after the intermediate February clamp.
- Interpret the resulting wall clock in the team timezone, then convert it to an instant. During a fall-back overlap, choose the earlier instant. A spring-forward gap has no instant and produces a non-match. An unparseable property value also produces a non-match. Predicate negation applies afterwards to these conclusive non-matches.

For `relative_dst`, `2024-03-31T12:00:00Z` is 14:00 in Oslo. Subtracting `-1d` gives March 30 at 14:00 local, or `2024-03-30T13:00:00Z`: 23 elapsed hours earlier.
The paired miss case rejects `2024-03-30T12:00:00Z`, even though it is on the same local date and exactly 24 elapsed hours earlier.
The fall-back cases similarly distinguish a 25-hour calendar day and the two occurrences of an overlapping wall-clock time; the gap case rejects a nonexistent time.

These rules follow the reference consumer's [relative-date resolution](https://github.com/PostHog/posthog/blob/157973cc642c31bceb8fe00c566bb8aed0a3a38f/rust/feature-flags/src/properties/relative_date.rs) and [date comparisons](https://github.com/PostHog/posthog/blob/157973cc642c31bceb8fe00c566bb8aed0a3a38f/rust/feature-flags/src/properties/property_matching.rs).
The corpus uses the explicit formats above; it does not require the reference consumer's additional best-effort absolute-date formats.

### Terminal results and consumer scope

`expected` is exhaustive: compare every field and reject unexpected fields.
A boolean flag has no null default, so every success value is true or false, and success with false remains a configured result.
`no_rule_match` carries no rule, while terminal matches and rollout misses carry the original UUID, kind, and zero-based index.
Errors carry no successful value or rule context.
The evaluation error kinds `missing_context`, `invalid_property`, and `invalid_regex` refine the registry's `error` reason code and share its OpenFeature mapping.
Parse errors reject the document before evaluation: `malformed` for a document that the config schema or a semantic constraint rejects, and `unsupported` for an unknown config version, the registry's `unknown_version_result`, or for a predicate that [Group targeting](#group-targeting) does not allow.
The corpus does not define a new response protocol.

Hash evidence records UTF-8 bytes, the real SHA1 digest, its first 60 bits, and binary64 hash/threshold bits.
The meta-tests independently recompute these values with Python hashlib and binary64 arithmetic.
Identifiers truncate to 200 Unicode scalar values without normalization; predicate values remain intact.
The truncation and normalization cases use thresholds that separate the correct digest from UTF-8 byte, UTF-16 code unit, NFC, and NFD mistakes.
Empty identifiers are rollout misses even at 100%, so `on_rollout_miss` decides whether evaluation continues or returns the default; nonempty 100% bypasses hashing.
At 0%, the inclusive zero-hash edge remains included.
`white_box` rows replay through a consumer's private test-only hook that passes `white_box.hash01_binary64_hex` straight into the rollout threshold comparison, skipping identifier hashing; each row records equal, below, or next-binary64-above threshold evidence.
They supplement real digest cases and must not become a public override API.

Consumers must report the `ordering`, `properties`, `context`, `errors`, `hashing`, `white_box`, `eligibility`, and `parser` families separately.
Eligibility cases run through the existing request boundary and require omission, without calling the core.
[Local evaluation](#local-evaluation) states what an SDK that evaluates from definitions does with each case.
Parser cases require whole-document rejection, separately from evaluation support.
The existing published variant/experiment/holdout/group/dependency vectors remain outside this component's evaluator scope.
A passing boolean corpus does not establish those families or production reachability.

### Parser cases

`v2_boolean.parser.malformed` has an unknown field, and `v2_boolean.parser.unsupported` has config version 3. Each other parser case holds a document with one defect, and a context that the document would match if a reader accepted the defect. A reader that accepts it returns `true` where it must reject the document, so a local evaluator returns a value where it must fall back.

| Case | Defect | Rule |
| --- | --- | --- |
| `v2_boolean.parser.text_filter_number` | `exact 7` | [Predicate values](#predicate-values) |
| `v2_boolean.parser.text_filter_number_item` | `exact ["blue", 7]` | [Predicate values](#predicate-values) |
| `v2_boolean.parser.text_filter_number_without_operator` | `7`, without an operator | [Predicate values](#predicate-values) |
| `v2_boolean.parser.text_filter_nested_list` | `exact ["blue", ["7"]]` | [Predicate values](#predicate-values) |
| `v2_boolean.parser.null_value` | `is_not null` | [Predicate values](#predicate-values) |
| `v2_boolean.parser.string_operator_boolean` | `icontains true` | [Predicate values](#predicate-values) |
| `v2_boolean.parser.numeric_operator_boolean` | `gt true` | [Predicate values](#predicate-values) |
| `v2_boolean.parser.numeric_operator_infinity` | `lt "Infinity"` | [Numeric strings](#numeric-strings) |
| `v2_boolean.parser.numeric_operator_overflow` | `lt "1e999"`, which reads as infinity | [Numeric strings](#numeric-strings) |
| `v2_boolean.parser.numeric_operator_trailing_newline` | `gt "5\n"` | [Numeric strings](#numeric-strings) |
| `v2_boolean.parser.person_in_operator` | `in ["blue"]` on a person predicate | [Person predicates](#person-predicates) |
| `v2_boolean.parser.boolean_null_default` | a null `default_value` on a boolean flag | [Flag defaults](#flag-defaults) |

Before 13.0.0, the flags service, posthog-python and posthog-node returned `true` for `numeric_operator_infinity`, `numeric_operator_overflow` and `boolean_null_default`.

## Typed value evaluation corpus

`corpus/v2_value_evaluation.json` and its companion schema cover string, number and object flags.
Cases use the boolean corpus case shape and context rules, and `expected` is exhaustive in the same way.
`expected.value` is the typed JSON value, or null when the result delegates to the caller default.
Compare values by JSON type as well as value: the number `1` and the boolean `true` differ.

Ordering rows repeat nine scenarios for each type: a targeted match, a 100 percent rollout hit, a 0 percent rollout miss under `return_default` with a typed and with a null default, a miss under `continue`, no rule match with a typed and with a null default, and first-match ordering with and without a targeting miss.
Rules in one config return different values, so a consumer that reports the wrong rule's value fails.
Value rows cover the value domain: non-ASCII and boolean-looking strings; zero, negative, decimal, exponent and ±(2^53 − 1) numbers; and empty, nested and 20-level objects.
Every number in a value row round-trips through binary64.
Parser rows require whole-document rejection: an empty string, a value or default of the wrong JSON type, a top-level array for an object flag, a number outside ±(2^53 − 1) at any depth, and an object deeper than 20 levels.

### Legacy rendering

Each success row carries `legacy`, the rendering of its value in the response shapes before v4:

| Value | `enabled` | `variant` | Flag map value | Payload |
| --- | --- | --- | --- | --- |
| null | false | null | false | none |
| string | true | the string | the string | none |
| number or object | true | null | true | the value |

`enabled` also decides whether the flag appears in the enabled-only `/decide` map and key list.
Zero and the empty object are values, so they render as enabled.
The payload travels as a JSON-encoded string in `metadata.payload` and `featureFlagPayloads`, like a version 1 payload, so existing payload accessors decode it.
The corpus records the decoded value because key order and number spelling in the encoded string are not canonical; decode before comparing.
A v4 record carries `expected.value` in `value`, and its `metadata.payload` stays null for config version 2, as the wire schema requires.

## Experiment rule evaluation corpus

`corpus/v2_experiment_evaluation.json` and its companion schema cover experiment rules and the [flag holdout](#flag-holdout).
Cases use the boolean corpus context rules, and `expected` is exhaustive in the same way.
Every case evaluates the flag in `defaults.flag`, with `defaults.context` as its context; a case's own `context` fields replace the default fields of the same name.

### Evaluation

The [flag holdout](#flag-holdout) is checked once, before the rules.
For an experiment rule whose targeting matches, in this order:

1. `paused: true` returns the flag default with `experiment_paused`. The rule hashes nothing.
2. The rollout check works as for a percentage rollout: 100 percent includes every non-empty subject without hashing. A miss returns the flag default with `rollout_miss` under `return_default` and moves to the next rule under `continue`.
3. The variant hash selects the first variant whose cumulative boundary is above the hash; past the final boundary, the last variant is selected even when its weight is 0. The result is `experiment_split` with that variant's value.

An empty identifier is never enrolled, so it reaches step 2 as a miss. A targeting miss always continues, whether or not the rule is paused.
Evaluation does not depend on whether an experiment links to the rule.

| Use | Prefix | Salt | Comparison |
| --- | --- | --- | --- |
| Holdout | `holdout.seed` | empty | `hash <= exclusion_percentage / 100` |
| Rollout | `seed + "."` | empty | `hash <= rollout_percentage / 100` |
| Variant | `seed + "."` | `variant` | first boundary with `hash < boundary`, boundaries added left to right in binary64 |

These are the version 1 hashes: a rule seed equal to the flag key reproduces the version 1 rollout and variant hashes, and a holdout seed of `holdout-` reproduces the version 1 holdout hash.

### Results

`expected.variant` is the assigned variant key, so consumers can tell equal-valued variants apart; a response record carries it as `metadata.variant_key`.
Every experiment rule result names the rule, which a response record carries as `rule_type: "experiment"`, `rule_id` and the condition index, with no experiment ID.
A `holdout` result comes from the flag and has no `rule`.
The meta-tests project every success result into a v4 record and validate it against the producer and presence schemas.
A targeted release or percentage rollout never reports `experiment_split`, and an experiment rule never reports `targeting_match`.

### Legacy rendering

The legacy rendering depends on the value only, so rows do not record it: consumers derive it from `expected.value` with the typed value corpus [table](#legacy-rendering). A boolean `true` is enabled with no variant; `false` and null are disabled and leave the enabled-only maps and lists; a string is the variant; a number or an object is enabled with the value as the JSON-encoded payload. The variant key never appears in a legacy shape.

### Corpus families

Consumers report `holdout`, `ordering`, `assignment`, `values`, `white_box` and `parser` separately.
`hash_evidence` lists every hash an evaluation draws, in draw order, with its use, prefix, identifier after truncation, salt and binary64 hash; the meta-tests recompute it with hashlib.
The threshold or boundaries each hash is compared with follow from the holdout or the rule, and `corpus/hash_sha1_60_v1.json` pins the SHA-1 arithmetic.
`white_box` rows replay through a private test seam that returns `white_box.hash01_binary64_hex` for every hash the evaluation draws; `boundary_binary64_hex` and `relation` name the comparison that decides the row.
`parser` rows require whole-document rejection with `malformed` for the holdout and experiment rule rejections that no config fixture covers, including the semantic constraints the schema cannot express: duplicate variant keys, weights that do not total 100, and percentages with more than two decimal places.

## Group flags

`corpus/v2_group_evaluation.json` and its companion schema cover flags with `aggregation_group_type_index`, which are assigned by one group type.
Everyone in a group gets the same result.
A group flag is evaluated like a person flag, except for its targeting key and the properties it reads, so the corpus covers only what differs.

Cases have the shape of the experiment corpus cases. The context also holds what the project and the request supply for groups:

- `group_type_mapping`: the project's group types by index, as in the definitions feed.
- `groups`: the request's group keys by group type name.
- `group_properties`: the property map of each group by group type name, or null when no map is available. A group type without an entry has no map available either. A group that is known to have no properties has an empty map.
- `group_properties_complete`: whether a key that a map lacks is absent or unknown.

### Group key

The targeting key comes from the JSON value that a `/flags` request carries in `groups` for the group type at `aggregation_group_type_index`.
The evaluator resolves it once, before the holdout.

| JSON value | Targeting key |
| --- | --- |
| A string that is not empty | The string as it is, without trimming or normalization |
| A number equal to an integer within ±(2^53 − 1) | The integer's decimal text: `42` and `42.0` are both `"42"` |
| Anything else: absent, null, an empty string, a boolean, a fraction, a larger integer, a list or an object | None |

A flag whose index has no group type in the project has no targeting key either.

Without a targeting key the result is `missing_group_key`, before the holdout and before any rule.
Its value is null, not the flag default, and it names no rule. A response record for it is not `failed`.
A response before v4 has the [legacy rendering](#legacy-rendering) of null, with the reason code `no_group_type` that a version 1 group flag without its group has.

When the service cannot load the project's group types, and so cannot tell whether the request has the key, the result is an `error`.
A local evaluator reads the group types from the definitions feed; see [Group types](#group-types).

### Group targeting

Every predicate of a group flag is a `group` predicate whose `group_type_index` is the flag's `aggregation_group_type_index`, and whose operator is not `in`, `not_in` or `flag_evaluates_to`.
Another predicate, such as one on a person, a cohort, another flag or another group type, could give two people in one group different results.
A reader rejects a document that has one as `unsupported`, and so does the server when it validates a flag before storing it.
The document is not `malformed`, because the config schema accepts it: `config.valid.group_all_rule_types` is one, and JSON Schema cannot compare the two indexes.
A `group` predicate in a person flag is `unsupported` too.
Version 1 allows person, cohort, flag and other-group filters in a group flag, and infers the index of a `group` filter that has none.

A `group` predicate reads the properties of the flag's group, with the operators, value shapes and completeness rules of a person predicate.
`$group_key` reads the targeting key, in full and as text. It is known even when no property map is available, and a supplied property named `$group_key` does not replace it.

### Group assignment

The holdout, rollout and variant hashes take the group key as their identifier, with the prefixes, salts and truncation of a person flag.

A version 1 flag with the same seed can give a group another result:

- Version 1 does not truncate a group key.
- Version 1 takes any number as a key. The service hashes `42.0` as `"42.0"`, and a fraction or an integer beyond ±(2^53 − 1) is a key there and no key here, so the group gets null.

### Group corpus families

Consumers report `key`, `holdout`, `properties`, `assignment` and `parser` separately.
In every case with `hash_evidence`, a reader that takes even one of the hashes from the other subject gets another result.
The other subject is the person of a group flag. In `v2_group.assignment.person_flag`, a person flag that is read with groups, it is the group.
Each `parser` case has one defect, and a context that the document would match if a reader accepted the defect.

## Local evaluation

A local evaluator is an SDK that holds only the definitions feed and the context its caller supplied.
It returns a result only when the config and that context decide it.
When they do not, it returns no value: it never substitutes false, the flag default, or the value of a later rule.

### Local outcome of each case

`rules/local_outcomes.json` gives the local outcome of every case in the boolean, value, experiment, group and local corpora.
The outcome follows from the case's `expected.status` and its error or parse-error kind, so cases carry no local field of their own.
`not_applicable_cases` lists the one exception, a case that only the flags service runs; see [Group types](#group-types).

| `expected` | `local_evaluation` | `unresolved_reason` |
| --- | --- | --- |
| `success` | `conclusive` | |
| `error`, `missing_context` | `inconclusive` | `missing_context` |
| `error`, `invalid_property` | `inconclusive` | `missing_context` |
| `error`, `invalid_regex` | `inconclusive` | `unsupported_definition` |
| `parse_error`, `unsupported` | `inconclusive` | `unsupported_definition` |
| `parse_error`, `malformed` | `inconclusive` | `unsupported_definition` |
| `omitted` | `not_applicable` | |

- `conclusive`: the evaluator returns the expected value, reason, rule and variant itself, as a config version 2 result. The SDK sends no `/flags` request for the flag.
- `inconclusive`: the evaluator returns no value. In auto mode the SDK asks the server for that flag. In local-only mode the flag is unresolved, with the reason.
- `not_applicable`: the case describes the flags service: its request boundary, or the group types that it knows. A local evaluator does not run it.

`conclusive` and `inconclusive` mean what they mean in the version 1 corpus.
The unresolved reasons are the ones SDKs already report for a flag that local evaluation left without a value ([PostHog/sdk-specs](https://github.com/PostHog/sdk-specs/blob/57407963789cfc8ae411cf1895c09b1f7f8b575c/openspec/specs/evaluate-flags/spec.md#L810-L825)): the caller can fix `missing_context`, except an unknown project timezone (see [Project timezone](#project-timezone)), and `unsupported_definition` is fixed in the flag, by a feed that names its group type (see [Group types](#group-types)) or by a newer SDK.
The server stays the authority for errors: a local evaluator never builds an `error` result itself.

Why each row has its outcome:

- `missing_context`: an ordered evaluation ends at the first rule that matches. A rule that needs a property the caller did not supply therefore ends the evaluation. The evaluator must not skip that rule and try a later one, as version 1 local evaluators do with conditions, because the skipped rule could be the one that matches.
- `invalid_property`: the supplied value is one that the operator cannot read, such as null for `gt`. The caller can fix that, and `missing_context` already covers a property supplied in a form the evaluator cannot use. The meta-tests check that every `invalid_property` case has a readable rule value and an unreadable supplied value.
- `invalid_regex`: the pattern belongs to the definition. Regex engines differ between languages, so an SDK cannot tell a pattern that is invalid everywhere from one that only its own engine rejects.
- `parse_error`: a local evaluator reads a config with a closed parser. An unknown config version, rule type, predicate type, operator or field makes the whole flag unsupported, and no part of the document is evaluated. So does a predicate value of a shape its operator does not read (see [Predicate values](#predicate-values)), a predicate that [Group targeting](#group-targeting) does not allow, and a group type that the feed does not name (see [Group types](#group-types)). A closed parser cannot tell a malformed document from one written for a newer reader, so `malformed` and `unsupported` have the same outcome.
- `omitted`: a response leaves the flag out. A deleted flag is never in a definitions feed, and a flag that the caller did not ask for is not evaluated. An inactive flag is in the feed; see [Inactive flags](#inactive-flags).

### Property maps

A caller-supplied property map is partial, for a person and for a group: a missing key is unknown, never absent ([PostHog/sdk-specs](https://github.com/PostHog/sdk-specs/blob/57407963789cfc8ae411cf1895c09b1f7f8b575c/openspec/specs/local-feature-flag-evaluator/spec.md#L154)).
An SDK therefore always evaluates with `properties_complete: false` and `group_properties_complete: false` outside its tests.
The boolean `context` family, the group `properties` family and the local corpus hold the partial-map cases.

Cases with `properties_complete: true` or `group_properties_complete: true` state the evaluator's result for a map that is known to be complete.
A local evaluator replays them in-process with a complete map, as it replays the `white_box` rows through its private hash seam.
The public API of an SDK cannot reach a case that reads a missing key from a complete map.

### Group types

The definitions feed names the project's group types in `group_type_mapping`, and the caller passes its group keys by name.
The [group key](#group-key) of a flag is the key that the caller passed for the name at the flag's index.

Without a usable key the result is `conclusive`, because the service would return the same `missing_group_key`.

If the feed has no name for the index, the flag is `unsupported`, whatever groups the caller passed.
This covers a mapping that lacks the index or has an empty name for it, and a mapping that is absent, null or empty.
The flags service reads the group types separately, so it can know one that the feed does not name yet.
`v2_local.context.unknown_group_type` is this case.
`v2_group.key.unknown_group_type` has the service's answer for a group type that the project does not have, so `not_applicable_cases` lists it.

A caller can pass a key that is not a JSON value, such as a Python `UUID` or a JavaScript `Date`.
A `/flags` request carries it as text, so it is not a missing key.
The evaluator converts it as the request does, or ends with `missing_context` and leaves the flag to the service.

### Project timezone

The flags service reads a date without a UTC offset and a relative date in the project's timezone; see [Date comparisons](#date-comparisons).
The definitions feed names that timezone in its top-level `timezone`, an IANA name such as `Europe/Oslo`, and a local evaluator reads dates in it.
A feed from an older server has no `timezone`.

The timezone is unknown when `timezone` is absent, null, not a string, empty, or a name that the SDK's runtime cannot resolve.
An unknown timezone is not an error: the SDK loads the feed as usual.
With an unknown timezone, a date without an offset and a relative date have no instant, so a predicate that compares one cannot be decided.
The evaluation ends there with `missing_context`, as it does at a key that the caller did not supply.
Here the caller cannot supply the missing context: a flags service that sends the timezone, or a runtime that resolves its name, gives the flag a local value.
A date with a UTC offset and Unix epoch seconds still decide, and a rule that ends the evaluation before such a predicate still decides the flag.
The evaluator reads the supplied property before the timezone, as the flags service does: a property that is not a date is a no-match in every timezone, so the predicate decides.
A local corpus case gives the evaluator an unknown timezone with `context.timezone: null`.

### Local evaluation corpus

`corpus/v2_local_evaluation.json` and its companion schema hold the cases that a local evaluator runs in addition to the boolean, value, experiment and group corpora.
Every case takes `defaults.context` as its context; a case's own `context` fields replace the default fields of the same name.
`flag` holds the definitions entry fields that the evaluator reads besides the config: the key and `active`.
`expected` has the shape of the other corpora and is exhaustive in the same way.

The `context` family has one config with three rules and two contexts.
With `plan: pro` the first rule matches and is terminal, so the result is conclusive although the second rule needs a property the caller did not supply.
With `plan: free` the first rule misses conclusively, the second rule needs the missing property, and the evaluation stops there: the third rule, which targets everyone, is not reached.
`holdout_before_missing` adds a flag holdout to the same config and supplies no property at all: a held-out subject has a result, because the holdout is checked before any rule, including the first.

Seven more `context` cases have an unknown timezone and supply every key that their rules read.
A filter date without an offset, a property date without an offset and a relative filter date each end the evaluation with `missing_context`.
For each of the three, the result in `UTC` differs from the result in `Europe/Oslo`, so a reader that assumed UTC would return a wrong value.
Dates with offsets and an epoch property decide, and a rule that matches before a rule with a date filter without an offset returns its value.
A property that is not a date, under a negated predicate with a filter date without an offset, matches in every timezone, so `unknown_timezone_bad_subject` matches without one.

`unknown_group_type` is a group flag of a group type that the feed does not name; see [Group types](#group-types).

### Inactive flags

A definitions feed includes an inactive config version 2 flag, with `active: false`.
The local evaluator returns no value for it, with the reason `flag_disabled`, config version 2, and no rule or variant.
It does so before it reads any rule, so the rule values, the flag default and missing context do not change the result.

`expected.value` is null for every return type.
The legacy rendering of null is false with no payload, which is what a local evaluator returns for an inactive version 1 flag.
A typed read gets the caller default, as it does when a remote response leaves the flag out.
The called-context schema accepts the `$feature_flag_called` projection of a legacy read: config version 2, the reason code, `false` as the response, and no rule or variant.

The `flag_disabled` family has a case for each return type, for an experiment rule that would assign a variant, and for a rule whose targeting needs a property the caller did not supply.
The remote corpora expect `omitted` for an inactive flag (`v2_boolean.eligibility.inactive`), because a response leaves it out.

### Definitions feed fixture

`fixtures/wire/definitions_feed.json` is one whole feed: version 1 and version 2 flags, active and inactive, a cohort map, a group type mapping, and three entries that a reader of this contract does not support.
Those three have an unknown config version, an unknown rule type and an unknown rule field.
The feed's `timezone` is the fixture context's `timezone`.
`expectations` has one item for each feed entry, in feed order:

- `producer_expected` says whether the entry matches `schemas/definitions_entry.schema.json`, and `producer_failure` gives the failure, with a JSON Pointer from the entry. Without its three unsupported entries and the last two entries, the feed matches `schemas/definitions_v2.schema.json`.
- `evaluator` is the arm that `filters.version` selects for an entry the reader supports: `v1` when the version is absent or 1, `v2` when it is 2.
- `reader` is what the reader does with the entry in each SDK mode, before any context: `local_evaluation` in both modes for an entry it supports, otherwise `remote_fallback` in auto mode and `unsupported` in local-only mode, the words that `fixtures/wire/definitions.json` uses. An `unsupported` flag is unresolved with the reason `unsupported_definition`.
- `expected` is the result of a version 2 entry for the fixture's `context`, in the shape of the local corpus. A version 1 result belongs to the version 1 evaluator and is not stated.

An unsupported entry does not affect the other entries: each one sits between supported entries, and every supported entry keeps its evaluator and its result.
Each unsupported document is one that a lenient reader would get wrong.
Its first rule alone matches the context, and for the unknown rule type and the unknown field the unsupported part is in a second rule that the evaluation would not reach.
A reader that evaluates before it has read the whole document returns a value where it must fall back.

Open objects stay open: `layout-preview` carries a rule `description`, rule `metadata` and a predicate `label`, and the reader supports it.
The last two entries pin what the reader does outside the document. The flags service never sends either of them, so the producer schema rejects both:

- `retired-future-rule-type` is inactive, and its document has an unknown rule type. The reader does not read the document of an inactive entry: the flag is disabled in both modes, with no value and the reason `flag_disabled`, and its document does not make it unsupported.
- `future-entry-field` has an entry field outside `filters` that the reader does not know, `tags`. The reader ignores the field and evaluates the entry.
