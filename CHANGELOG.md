# posthog-sdk-test-harness

## 1.48.0 — 2026-12-31

### Minor changes

- [09ba41b](https://github.com/posthog/posthog-sdk-test-harness/commit/09ba41b19bf9317d1ca9a535eec48e6935126f6a) Accept a keep list for minimal `$feature_flag_called` events in the feature flag rules v2 contract (contract package 13.2.0). A project with minimal events on can send the event property keys that its test-account filters read, so that SDKs keep them on a minimal event.
  
  - `schemas/definitions_v2.schema.json` accepts an optional top-level `minimal_flag_called_events_keep`, a non-empty array of non-empty strings. The top level stays closed.
  - `schemas/flags_response_v4.schema.json` describes the optional `minimalFlagCalledEventsKeep` with the same type. The top level stays open, but a malformed list is now invalid.
  - `fixtures/wire/responses.json` has cases for the response field.
  - The README states when the server sends the list and which boolean goes with it.
  - No conformance suite serves the list. — Thanks @haacked for your first contribution 🎉!

## 1.47.0 — 2026-12-30

### Minor changes

- [c222897](https://github.com/posthog/posthog-sdk-test-harness/commit/c222897c4af576e19f437637fff77153b10508cb) Add the opt-in `logs` suite for adapters that declare `logs_v1`. It covers the sdk-specs `logs` capability on `POST /i/v1/logs`: the OTLP/HTTP JSON envelope, severities, attribute encoding, person, session and trace context, blank bodies, the rate cap, batching, and the handling of 400, 401, 408, 413, 429, 5xx and `Retry-After`. Adapters implement `POST /capture_log` and the optional `logs` object of `/init`. Tests that not every SDK can run need `logs_before_send`, `logs_before_send_throws`, `logs_call_context`, `logs_client_identity`, `logs_flush_interval`, `logs_queue_limit`, `logs_kept_after_retries` or `logs_monotonic_timestamps`. The mock server answers `/i/v1/logs`, and `configure_mock_responses` accepts `retry_after_date_ms` for a `Retry-After` HTTP date and `repeat` to queue a response several times. — Thanks @marandaneto!

## 1.46.1 — 2026-12-29

### Patch changes

- [61f6ef9](https://github.com/posthog/posthog-sdk-test-harness/commit/61f6ef9a5d9c796caa650637688b63d299bccc9c) A v2 snapshot payload read may now return `null` for a flag that a `/flags?v=4` answer gave without a payload, when the SDK declares `flag_snapshot_missing_undefined`. The evaluate-flags spec has JavaScript payload getters use `null` for such a flag and `undefined` for an unavailable one. An unavailable flag, or one that `flag_keys`, `only` or `only_accessed` leaves out, must still read as `undefined`. Without this, posthog-node fails `Server snapshot payload reads are silent and retain JSON semantics`, because the mock now answers version 4 requests with records. — Thanks @andehen!

## 1.46.0 — 2026-12-29

### Minor changes

- [60117f2](https://github.com/posthog/posthog-sdk-test-harness/commit/60117f268ef4a628f5fb810f43627b28bb6aabe5) The v2 mock now answers a `/flags?v=4` request for an identity's flag fixtures with a v4 envelope: one record a flag, with the typed `value`, config version 1 and the payload as a JSON string in `metadata.payload`. Other versions keep the `featureFlags` and `featureFlagPayloads` maps. Before, every version got the maps, so an SDK that reads only v4 found no flags in the `evaluate-flags` snapshot cases. This applies to `remote snapshot fixtures are:` and to the other steps that give an identity its remote flags. An identity without fixtures gets an empty v4 envelope. — Thanks @marandaneto!

## 1.45.0 — 2026-12-23

### Minor changes

- [4f3e806](https://github.com/posthog/posthog-sdk-test-harness/commit/4f3e806d9668f4e4dda0ccf1215b9f3fbf761266) Add the v2 Gherkin steps `the enqueued event should not include property "<name>"`, `the enqueued "<event>" event should not include property "<name>"` and `the captured event should not include property "<name>"`. Each passes only when the event's properties have no such key; a key present with a null value fails. The sdk-specs scenarios that check events omit the properties PostHog does not store use them, and so do the unregister, personless identify and exception steps scenarios. — Thanks @marandaneto!

## 1.44.0 — 2026-12-18

### Minor changes

- [9f0ab76](https://github.com/posthog/posthog-sdk-test-harness/commit/9f0ab76d99bce054d5494d2b543dc1628b9a6073) Add the opt-in `feature_flags_definition_polling` suite for adapters that declare both `feature_flags_local_evaluation_v1` and `feature_flags_definition_polling_v1`. It covers the sdk-specs rules for the local evaluation definitions poll: 30 seconds by default, an interval below 5 seconds raised to 5 seconds, and `0` to disable polling while the initial load and manual reloads keep working, and a manual reload does not start the poller. The negative interval case also needs `feature_flags_definition_polling_negative_interval_v1`, for SDKs whose polling interval option can hold a negative value. `/init` gains the optional `feature_flags_polling_interval_ms` and `feature_flags_polling_default` fields, which only this suite sends, the new `assert_definition_polling` action times the real poll schedule from the initial load, and `assert_no_definition_polling` checks that disabled polling sends no request after the initial load and any reloads it allows. — Thanks @marandaneto!

## 1.43.2 — 2026-12-18

### Patch changes

- [676ce41](https://github.com/posthog/posthog-sdk-test-harness/commit/676ce4146721951398392c1ca984ae684a08be36) Pad the over-ceiling AI event in the `event_size` tests to 12500000 bytes instead of 9 MiB. SDKs that learn the AI event cap from capture start at 12000000 bytes and send a 9 MiB event, so the tests failed them. 12500000 bytes is over that starting cap, with room for 64 KiB of envelope headroom, and over the 8 MiB ceiling of older SDKs, so both pass. It is under 12 MiB, so an SDK that starts at 12 MiB instead of 12000000 bytes fails. — Thanks @carlos-marchal-ph!

## 1.43.1 — 2026-12-10

### Patch changes

- [c8c6485](https://github.com/posthog/posthog-sdk-test-harness/commit/c8c6485ec70229d8ac68b6485a87b88b9f2534d6) Upgrade aiohttp to 3.14.5, Flask to 3.1.3, Werkzeug to 3.1.9, idna to 3.21 and multidict to 7.2.1 to fix known vulnerabilities in the published harness images. — Thanks @marandaneto!

## 1.43.0 — 2026-12-08

### Minor changes

- [de0a90f](https://github.com/posthog/posthog-sdk-test-harness/commit/de0a90fdca7cdebe232a289433e095ddbba8aac9) Serve the project's timezone in the `feature_flags_local_evaluation_v2` suite.
  
  - Each corpus case's definitions documents carry its `context.timezone` as the feed's `timezone`, and leave it out when the case has none. Cases in another timezone, such as the `Europe/Oslo` date cases, now run against the SDK. A relative date in a known timezone is still left out, because it is read against the current time.
  - New `project_timezone` tests serve every corpus case without a timezone in one document without `timezone`. A flag that compares a date without an offset or a relative date falls back on its own in auto mode, and has no value in local-only mode, with the reason `missing_context` for adapters with `feature_flags_unresolved_reasons_v1`. The flags in the same document with offset dates, epoch seconds or a rule that matches first stay local. The same holds when the feed's `timezone` is a name no runtime resolves or a number, and the flag also falls back on its own when it is null or an empty string.
  - An SDK that declares `feature_flags_local_evaluation_v2` must now read the feed's `timezone`; the adapter guide says so.
  - Reload tests change only the feed's timezone over the same flag: from UTC to the case's own timezone, where the date must then decide as there, and from it to none, where the date must then fall back. A conditional reload answered with 304 keeps the timezone. — Thanks @andehen!
- [de0a90f](https://github.com/posthog/posthog-sdk-test-harness/commit/de0a90fdca7cdebe232a289433e095ddbba8aac9) Carry the project's timezone in the feature flag rules v2 definitions feed (contract package 13.1.0).
  
  - The flags service reads a date without a UTC offset, such as `2024-03-31`, and a relative date, such as `-1d`, in the project's timezone. The definitions feed did not name that timezone, so a local evaluator could only assume UTC and returned a wrong value for a date rule in any other timezone.
  - `schemas/definitions_v2.schema.json` accepts an optional top-level `timezone`: the project's IANA timezone name, the one the flags service evaluates with. It is optional because older servers and cached responses leave it out. The top level stays closed.
  - `fixtures/wire/definitions_feed.json` carries `timezone`, equal to its context's.
  - The README states what a local evaluator does when the timezone is unknown: absent, null, not a string, empty, or a name its runtime cannot resolve. A predicate that compares a date without an offset or a relative date ends the evaluation with `missing_context`, so the flag falls back. Dates with an offset and epoch seconds still decide, a property that is not a date is a no-match as in every timezone, and an unknown name is not an error for the load.
  - `corpus/v2_local_evaluation.json` has seven new `context` cases with an unknown timezone, `context.timezone: null`, which its schema now accepts:
    - a filter date without an offset, a property date without an offset and a relative filter date are each `missing_context`;
    - dates with offsets, an epoch property, a rule that matches before a date rule and a property that is not a date are conclusive.
  - Added fields and cases are a minor contract version. Consumers that replay the local corpus need to evaluate a case whose `context.timezone` is null without a timezone. — Thanks @andehen!

## 1.42.0 — 2026-12-04

### Minor changes

- [df83255](https://github.com/posthog/posthog-sdk-test-harness/commit/df83255ea9780e7c19102529de4f9a77057603c2) Reject a feature flag rules v2 document whose person predicate uses the operator or group type index of another predicate type, whose boolean flag has a null default, or whose `gt`, `gte`, `lt` or `lte` string is not a finite decimal number (contract package 13.0.0).
  
  - A person predicate does not use `in` or `not_in`, which cohort predicates use, or `flag_evaluates_to`, which flag predicates use, and has no `group_type_index`. A null `group_type_index` still means none. The flags service's version 2 parser already rejects these documents. Four invalid config fixtures pin the rule: `person_in_operator`, `person_not_in_operator`, `person_flag_evaluates_to_operator` and `person_group_type_index`. So does the parser case `v2_boolean.parser.person_in_operator`.
  - A boolean flag's `default_value` is `true` or `false`. A string, number or object flag may still have a null default, which delegates to the caller default. `config.invalid.boolean_null_default` and the parser case `v2_boolean.parser.boolean_null_default` pin the rule, and the boolean corpus schema accepts only `true` or `false` as a success value.
  - The string value of `gt`, `gte`, `lt` and `lte` matches `^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?$`, the syntax that the flags service, posthog-python and posthog-node read as a number, and it reads as a finite number (the semantic constraint `numeric_string_finite`). `"+5"`, `".5"`, `"5."` and `"07"` stay valid; `"abc"`, `"Infinity"` and `"1e999"` are invalid. `config.invalid.numeric_operator_text_value` and `config.invalid.numeric_operator_infinity_value` pin the rule, and so do the parser cases `v2_boolean.parser.numeric_operator_infinity`, `v2_boolean.parser.numeric_operator_overflow` and `v2_boolean.parser.numeric_operator_trailing_newline`.
  - Cases with a null boolean default:
    - `v2_boolean.empty.null` and `v2_experiment.values.null_default_holdout` tested the null default and are removed.
    - `v2_boolean.miss.continue` and `v2_boolean.miss.return_default` are removed: with a false default they are `v2_boolean.miss.continue_false_default` and `v2_boolean.miss.return_default_false_default`.
    - `v2_boolean.miss.exhausted` and `v2_boolean.context.unneeded` are replaced by `v2_boolean.miss.exhausted_false_default` and `v2_boolean.context.unneeded_false_default`, which expect `false`.
    - `config.valid.boolean_targeted_and_percentage_rollout` has a false default and stays valid.
  - Rollout order: PostHog's validator rejects a null boolean default and such a string, and stored version 2 flags with either are fixed (a null boolean default becomes `false`), before the flags service or an SDK adopts 13.0.0. A reader that rejects them first stops evaluating those flags.
  - The set of accepted configs shrinks, so this is a major contract version. Readers that vendor the fixtures and corpora copy this release and reject these documents when they read them. — Thanks @andehen!

## 1.41.0 — 2026-12-02

### Minor changes

- [3a239f8](https://github.com/posthog/posthog-sdk-test-harness/commit/3a239f8a96b6f3409db5fa5c12f50919857b8467) Add the opt-in `feature_flags_device_bucketing` suite for adapters that declare both `feature_flags_local_evaluation_v1` and `feature_flags_device_bucketing_v1`. It covers the sdk-specs rules for flags with `bucketing_identifier: device_id`: the device id decides the rollout and the variant, and a group flag keeps hashing the group key. Without a device id, or with an empty one, the flag is inconclusive locally and the default getter falls back to `/flags`, instead of hashing the distinct id or `""`. Cases where a group condition still matches without a device id also need `feature_flags_device_bucketing_mixed_conditions_v1`, and two cases that check the `missing_context` unresolved reason need `feature_flags_unresolved_reasons_v1`. `/get_feature_flag` gains an optional `device_id` param, sent only by this suite. — Thanks @marandaneto!

## 1.40.0 — 2026-12-02

### Minor changes

- [601edd8](https://github.com/posthog/posthog-sdk-test-harness/commit/601edd8629a8bbdc9701e7a9a7d237a0b52518fb) Add the opt-in `feature_flags_local_evaluation_v2` suite for adapters that declare both `feature_flags_local_evaluation_v1` and `feature_flags_local_evaluation_v2`: the SDK requests the definitions feed with `v=2` and evaluates config version 2 flags locally. The suite reads the feature flag rules v2 contract. It serves the mixed definitions feed, checks that every definitions request carries exactly one `v=2`, also on a reload that sends the feed's ETag and gets 304, after which the SDK must keep its definitions instead of downloading them again, and checks the local value, payload and events of every supported entry, a per-flag `/flags` fallback in auto mode and no value in local-only mode for each unsupported entry, with siblings unchanged. It also runs every case of the boolean, value, experiment and local corpora that a black-box SDK can run, through `rules/local_outcomes.json`: a conclusive case returns its value locally and sends `$feature_flag_called` (and `$experiment_exposure` for a split) with `locally_evaluated` true and neither event for any other flag, and an inconclusive case falls back or has no value. The definitions mock now serves a separate document to a request with exactly one `v=2`, records every query value, and supports an ETag and 304 per document. The Gherkin runner binds the sdk-specs #244 steps `the definitions service serves this typed document for v=2 requests:`, `the SDK is initialized for native local evaluation with remote fallback and JSON arguments:`, `every flag definitions request query parameter "v" should equal "2"` and `no received event named "<name>" should have property "<property>"`, plus a reload answered with 304, an `If-None-Match` check that takes a quoted ETag such as `W/"…"`, and a check that every definitions request after the first got 304. — Thanks @andehen!

## 1.39.0 — 2026-11-30

### Minor changes

- [9c432cd](https://github.com/posthog/posthog-sdk-test-harness/commit/9c432cd553b78bbb2ea286a813b1ee7111e04d44) Require each feature flag rules v2 predicate value to have the shape its operator reads (contract package 12.0.0).
  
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
  - The set of accepted configs shrinks, so this is a major contract version. Writers store values in these shapes. Readers that vendor the corpora need to copy this release and treat any other shape as a malformed document. — Thanks @andehen!

## 1.38.0 — 2026-11-30

### Minor changes

- [a0a99a5](https://github.com/posthog/posthog-sdk-test-harness/commit/a0a99a579f6bae3a8747de4d6c8ae8531acb52d1) Accept a `$feature_flag_called` whose `$feature_flag_response` is absent or `null` when the read has no value, following the sdk-specs `feature-flag-called-tracker` requirements "A missing flag reports no value" and "Failed direct getter evaluations report evaluation_failed" (contract package 11.0.0).
  
  - `schemas/feature_flag_called_context.schema.json` no longer requires `$feature_flag_response` on every call. A call without config version 2 may omit it or send `null`, because a missing flag carries no config version.
  - A config version 2 call may omit it or send `null` only when `$feature_flag_error` lists `evaluation_failed`: a failed record with no successful fallback. A successful config version 2 call must still carry its value. Config version 2 attribution rules do not change.
  - The closed projection now declares `$feature_flag_error` as a string, so the schema can check for `evaluation_failed`. Consumers that build the projection from a fixed list of property names need to add it.
  - A response value is still a boolean or a non-empty string. `schemas/experiment_exposure_properties.schema.json` does not change and never accepts `null`.
  - The meta-tests accept a missing flag and a failed config version 2 read with an absent or a null response. For config version 2 calls that do not report `evaluation_failed`, they reject both: every presence-matrix row, every call without attribution, and a failed record that reports another error.
  - The set of accepted calls grows, so this is a major contract version. Consumers that vendor the called-context schema need to copy this release, and can then drop any local relaxation of `$feature_flag_response`. — Thanks @andehen!

## 1.37.0 — 2026-11-27

### Minor changes

- [8c79874](https://github.com/posthog/posthog-sdk-test-harness/commit/8c79874823f3467b99d4ce8c844feecad8dbcb68) Pin two more local reader outcomes in the feature flag rules v2 definitions feed fixture (contract package 10.2.0). `fixtures/wire/definitions_feed.json` gains two entries. One is an inactive version 2 flag whose document has an unknown rule type: a reader disables it without reading the document, with no value and the reason `flag_disabled`, in auto and local-only mode. The other is an active version 2 flag with an entry field outside `filters` that the reader does not know, which the reader ignores. Both entries fail the producer schema, because the flags service never sends them. No existing entry, case, expectation or schema changes. — Thanks @andehen!

## 1.36.0 — 2026-11-26

### Minor changes

- [70ea635](https://github.com/posthog/posthog-sdk-test-harness/commit/70ea635056b06b9166c491018cbd7c78edbe1231) State what a local evaluator does with every feature flag rules v2 evaluation case (contract package 10.1.0). A local evaluator is an SDK that holds only the definitions feed and the context its caller supplied.
  
  - `rules/local_outcomes.json` gives the local outcome of every case in the boolean, value, experiment and local corpora, from the case's expected status and error kind. A `success` case is `conclusive`: the evaluator returns the expected result itself. An `error` or `parse_error` case is `inconclusive`: the evaluator returns no value, the SDK asks the server in auto mode, and the flag is unresolved in local-only mode. The unresolved reason is `missing_context` for `missing_context` and `invalid_property`, and `unsupported_definition` for `invalid_regex` and both parse errors. An `omitted` case is `not_applicable`. Cases gain no field.
  - `corpus/v2_local_evaluation.json` adds 8 cases that only a local evaluator runs, with a partial property map. The `flag_disabled` family (6 cases) pins an inactive flag for each return type: no value, the reason `flag_disabled`, and no rule or variant, whatever the rules and the default say. The `context` family (2 cases) pins that a rule which needs a property the caller did not supply stops the evaluation, also after an earlier targeting miss, and that an earlier matching rule is still terminal.
  - `fixtures/wire/definitions_feed.json` is one whole definitions feed: version 1 and version 2 flags, active and inactive, a cohort map, a group type mapping, and entries with an unknown config version, an unknown rule type and an unknown rule field. Each entry states the evaluator that reads it and the reader outcome in auto and local-only mode, and each supported version 2 entry states its result for the fixture context. An unsupported entry falls back alone; the entries beside it keep their results.
  - New schemas: `schemas/local_outcomes.schema.json`, `schemas/v2_local_evaluation.schema.json` and `schemas/definitions_feed_fixture.schema.json`.
  - No existing case, expectation or schema changes, and the generated `/flags?v=4` features do not change. Files and cases are added, so this is a minor contract version. — Thanks @andehen!
- [8ef8d9a](https://github.com/posthog/posthog-sdk-test-harness/commit/8ef8d9a20e1a35a89c8deb5a12b2351484a8e9e4) Add opt-in `unusable_group_key` cases to the `feature_flags_known_absent` suite. Adapters opt in with `feature_flags_unusable_group_key_v1`. The cases check that a group flag evaluated with the group omitted or with an empty string group key is `false` locally with no `/flags` request, in local-only mode and through the default getter. They also check that a person condition still decides a flag whose group condition has an empty string key, and that a dependency on a group flag with an empty string key is `false`. Adapters that also declare `feature_flags_json_group_keys_v1` run the group flag case with JSON `null`, `true`, `[]` and `{}` group keys. The `/get_feature_flag` request shape doesn't change. — Thanks @marandaneto!
- [589f6cf](https://github.com/posthog/posthog-sdk-test-harness/commit/589f6cf98c49176ee432205a7f37517b7157d319) Add the opt-in `feature_flags_unsupported_filter_types` suite for adapters that declare both `feature_flags_local_evaluation_v1` and `feature_flags_unsupported_filter_types_v1`. It covers the sdk-specs rule that a property filter type other than `person`, `group`, `cohort` or `flag`, such as a cohort's `person_metadata` filter on `created_at`, is inconclusive locally. A `person_metadata` cohort leaf has no local value whatever `created_at` the caller passes, and the default getter (`allow_remote_fallback`, which this capability also requires) falls back to `/flags`. Leaf negation and an outer `not_in` don't turn it into a match. A `person` filter on `created_at` with the type set, omitted, `null` or `""` still matches locally. Another cohort leaf, a definitively false person filter or a later catch-all condition still decides locally, and an unknown type in one flag doesn't stop another flag from resolving. A case that also lists `created_at` as known absent runs only with `feature_flags_known_absent_v1`. Adapters that also declare `feature_flags_unresolved_reasons_v1` return the SDK's `unresolved_reason` for a local-only request with no value, and three more cases check that it is `unsupported_definition`. `get_feature_flag` gains the harness-only `expect_inconclusive` and `expected_unresolved_reason` step params, which are never sent to the adapter. — Thanks @marandaneto!

## 1.35.0 — 2026-11-25

### Minor changes

- [1f81b5b](https://github.com/posthog/posthog-sdk-test-harness/commit/1f81b5bac420bbb222d9b4850142ef0dad133336) Allow the team setting `null_counts_as_not_set` in the feature flag rules v2 definitions feed (contract package 10.1.0).
  
  - PostHog/posthog#141619 added the boolean `null_counts_as_not_set` to the legacy definitions response. The `?v=2` feed is that response plus the config version 2 flags, so it carries the field too.
  - `schemas/definitions_v2.schema.json` accepts an optional boolean `null_counts_as_not_set`. The top level stays closed, so any other field is still rejected.
  - An added optional field is a minor contract version. Consumers that vendor the feed schema need to copy this release before they validate a feed from a PostHog build with #141619. — Thanks @andehen!

## 1.34.1 — 2026-11-24

### Patch changes

- [10bcfa4](https://github.com/posthog/posthog-sdk-test-harness/commit/10bcfa4af0d7cc30cfd8618168677698cb09864d) In parallel mode, send a scoped `/reset?test_id=...` after each test finishes, including failed tests, so adapters can release per-test SDK clients instead of holding them until the container exits. The cleanup is best-effort, gives up after 10 seconds, and never changes the test result. — Thanks @marandaneto!

## 1.34.0 — 2026-11-20

### Minor changes

- [6951f8c](https://github.com/posthog/posthog-sdk-test-harness/commit/6951f8c66d50ed9c9c9d11c35066712cda27a002) Add the opt-in `feature_flags_known_absent` suite for adapters that declare both `feature_flags_local_evaluation_v1` and `feature_flags_known_absent_v1`. `/get_feature_flag` gains optional `person_property_keys_known_absent`, `group_property_keys_known_absent` and `allow_remote_fallback` params, sent only when a test sets them. `allow_remote_fallback: true` selects the SDK's default local-then-`/flags` getter. The suite checks local results for listed keys (`is_not_set`, `is_set`, a listed key overriding a supplied value, and an operator table) with no `/flags` request, and resolves a listed person key and a listed group key locally through the default getter. It also checks that the SDK falls back to `/flags` for a group key listed under another group type, for an unlisted omitted key, and for a listed key used by an operator the SDK doesn't implement locally (`not_between` in a dynamic-cohort leaf). The `/flags` fallback body must carry the listed keys, and a field must be omitted or null when nothing is listed for it, including when the caller passes an empty list or map. Adds the `assert_flags_request_field_absent` assertion. — Thanks @marandaneto!

## 1.33.0 — 2026-11-18

### Minor changes

- [cc6c7e1](https://github.com/posthog/posthog-sdk-test-harness/commit/cc6c7e15040dc6141bd7e6c8b809ebf54247eb2e) Add capture v1 cases for both lanes: a same-origin 307 is followed with the same events, a cross-origin 307 and a same-origin 302 are terminal with no retry, and at most 5 redirects are followed for one request. Each event carries `$lib` and `$lib_version`. On the analytics lane, three 2 MiB events go out in at least two requests under 5 MiB each. `/capture` now documents `pad_properties_to_bytes` and `marker` under `generated_payloads`, as `/capture_ai` does. — Thanks @eli-r-ph!

## 1.32.0 — 2026-11-17

### Minor changes

- [683c40e](https://github.com/posthog/posthog-sdk-test-harness/commit/683c40ebbd10941b00b0215b0f951710b411c5b7) Keep legacy bounded-retry and queued-batching coverage by default while adding positive unbounded-retry recovery and synchronous-delivery profiles. Supply compatible legacy and rich-v2 feature flag fixtures, also readable by v4 old-server compatibility readers.
  
  Require complete event identity across every recovery attempt and successful final delivery, and reject contradictory bounded/unbounded retry capabilities before acceptance. Poll for recovery with a bounded monotonic deadline and check synchronous delivery after every capture call. Existing first-two-request assertions remain compatible. — Thanks @marandaneto!

### Patch changes

- [683c40e](https://github.com/posthog/posthog-sdk-test-harness/commit/683c40ebbd10941b00b0215b0f951710b411c5b7) Respect declared native GeoIP defaults and failed-evaluation no-result mappings in Gherkin remote flag checks. — Thanks @marandaneto!

## 1.31.1 — 2026-11-12

### Patch changes

- [a169ec9](https://github.com/posthog/posthog-sdk-test-harness/commit/a169ec9ad6c80f708b1d71bf579f39e067dba300) Accept null or omitted legacy flag results for explicitly failed records while keeping healthy values and malformed-record checks strict. — Thanks @marandaneto!

## 1.31.0 — 2026-11-10

### Minor changes

- [461d176](https://github.com/posthog/posthog-sdk-test-harness/commit/461d176c6d303a9924d0d3bef958910205ab054c) Expand v2 exception acceptance assertions for normalized inputs, preserved stacks and nested exception metadata. — Thanks @dustinbyrne!

## 1.30.0 — 2026-11-10

### Minor changes

- [d85e5a1](https://github.com/posthog/posthog-sdk-test-harness/commit/d85e5a119ae33aedc92c8cb4e1dd8eeb7db821ae) Rename `$feature_flag_variant` to `$feature_flag_variant_key` in the feature flag rules v2 event schemas, following PostHog/sdk-specs#203 (contract package 10.0.0).
  
  - `schemas/experiment_exposure_properties.schema.json` requires exactly `$feature_flag`, `$feature_flag_response`, `$feature_flag_variant_key`, `$feature_flag_rule_id` and `locally_evaluated`. `schemas/feature_flag_called_context.schema.json` uses `$feature_flag_variant_key` in every config version 2 branch. Both closed schemas reject the old name.
  - For config version 2 the variant key and the value are separate: a split can assign the variant `control` with the value `false`. `$feature_flag_variant` read like the value, which `$feature_flag_response` carries. The new name matches the source field `metadata.variant_key` and `$feature_flag_rule_id`. The value, the presence rules and `$feature_flag_response` do not change.
  - `bin/update-feature-flag-rules-v2-presence-schemas.py` now names every event property after its metadata field, with no exception for the variant key.
  - The meta-tests check that both schemas reject `$feature_flag_variant`.
  - A renamed field is a major contract version. Consumers that vendor either event schema need to copy this release. No released SDK sends the old name. — Thanks @andehen!

## 1.29.0 — 2026-11-09

### Minor changes

- [168f46a](https://github.com/posthog/posthog-sdk-test-harness/commit/168f46a8318d94945260fd7a65845406673f01ca) The v2 Gherkin runner can run the `/flags?v=4` read cases of the YAML `feature_flags_v4` suite. The specs features `remote-flags-v4-legacy-getter.feature` (requires `flags_response_v4`) and `remote-flags-v4-legacy-payload.feature` (also requires `feature_flag_payloads`) show each mock response and expected result inline.
  
  - New steps: `the mock serves this /flags response body:` (sent byte for byte, with no default fields merged in), `get feature flag payload is called with JSON arguments:` (route `/get_feature_flag_payload`), strict `the public flag getter should return exactly JSON <value>`, payload comparisons as parsed JSON values, and "no value"/"no payload" checks that accept native undefined or JSON `null`. Every result check also requires that at least one `/flags` request received the served body, all of them with `v=4`, so a read that never reached the mock cannot pass. The body serves up to 10 requests.
  - `bin/update-flags-v4-features.py --specs <checkout>` generates the two features from the feature flag rules v2 contract with `posthog_test_harness.flags_v4`; `--check` fails on drift. The release workflow runs the check on the pinned specs.
  - Adds 150 read scenarios; the migrated scope now contains 308 cases and the acceptance scope 339. SDKs without `flags_response_v4` select none of the new cases. — Thanks @andehen!

### Patch changes

- [168f46a](https://github.com/posthog/posthog-sdk-test-harness/commit/168f46a8318d94945260fd7a65845406673f01ca) The `feature_flags_v4` suite and the Gherkin `/flags?v=4` payload feature read a reader case's `legacy_payload` expectation from contract 9.0.0. `readers.v1_failed`, a failed record that still carries a `metadata.payload`, now runs in `legacy_payload_reads_reader_fixture` and in `remote-flags-v4-legacy-payload.feature`, and expects no payload. The payload feature has 75 scenarios. — Thanks @andehen!

## 1.28.0 — 2026-11-05

### Minor changes

- [a1a5658](https://github.com/posthog/posthog-sdk-test-harness/commit/a1a5658a795efdb5d98079d3839451a7ab87b5e0) Add the `feature_flags_v4` suite, which runs the feature flag rules v2 reader fixtures and value corpus through an SDK by serving mock `/flags?v=4` responses built from the contract package.
  
  - Requires `flags_response_v4`. Every case in `fixtures/wire/readers.json` and every successful case of `corpus/v2_value_evaluation.json` runs as its own test, named `<test>[<case id>]`: `get_feature_flag` returns the legacy rendering of the record value, `false` for a failed or unreadable record, no value for a missing flag, and `variant ?? enabled` for an older server's record. Each test also requires a successful adapter result and a `/flags?v=4` request that read the case's response.
  - With `feature_flag_payloads`, the payload accessor returns a config version 2 number or object value as the payload, keeps a config version 1 record's `metadata.payload`, and returns no payload otherwise. A failed record that still carries a payload is not checked, because the contract leaves it open. Payloads compare as parsed JSON values, so key order and number spelling may differ.
  - New optional adapter route `POST /get_feature_flag_payload`; see ADAPTER_GUIDE.md.
  - Contract tests can set `cases: readers`, `cases: values` or `cases: reader_payloads` to run once per fixture case with `{case}` substituted.
  - Mock responses can set `raw_body` to send a body as is, without the endpoint's default fields, so a v4 envelope carries no `featureFlags`.
  
  Adapters without `flags_response_v4` run no new tests, and no existing test changes. — Thanks @andehen!
- [e481a63](https://github.com/posthog/posthog-sdk-test-harness/commit/e481a63e399cd11937eb227f0fb8a2b6490c89ca) The v2 Gherkin runner reads `@excludes:<capability>` tags. It does not select a case when the adapter profile declares any capability that the case excludes. An excluded case that is selected explicitly is `not_applicable` with rule `sdk-capability-excluded-v1`. This lets `flags_response_v4` replace the `?v=2` query check on `/flags` with a `?v=4` check in the Gherkin suite, as `excludes` already does in the YAML suite. — Thanks @andehen!
- [425e9cd](https://github.com/posthog/posthog-sdk-test-harness/commit/425e9cd695896e24afd96adddd786c641ec4c55d) Accept a config version 2 `$feature_flag_called` that drops a broken rule pair, following PostHog/sdk-specs#162 (contract package 9.0.0).
  
  - `$feature_flag_rule_id` and `$feature_flag_rule_type` are sent together or not at all, and only with a rule type the reason code allows. An SDK that reads a record with a missing rule ID, a missing rule type or a disallowed rule type sends neither field, and keeps the config version and reason code.
  - `schemas/feature_flag_called_context.schema.json` now accepts a config version 2 call with no rule, variant or experiment attribution for `targeting_match`, `rollout_miss`, `experiment_paused` and `holdout`, as it already did for a malformed `experiment_split`. A half pair and a disallowed rule type, such as `targeting_match` with `experiment`, are still rejected, and complete pairs are unchanged.
  - A config version 2 call whose `$feature_flag_reason_code` is missing or is not a registered reason code is now accepted with no rule, variant or experiment attribution. It keeps config version 2 and the raw code, if any. Registered codes still go through their own branches, so their behaviour is unchanged.
  - `bin/update-feature-flag-rules-v2-presence-schemas.py` generates these branches: one per reason that names a rule in `rules/response_presence.json`, and one for a missing or unregistered reason code. Every other branch now requires its reason code, so the branches do not overlap. The malformed-split branch is now generated the same way, with the same shape.
  - The meta-tests check a call without attribution for each of those reasons, for the local `flag_disabled`, and for a missing or unregistered reason code, the complete call for every matrix row, each half pair and disallowed rule type, and each attribution field added to a call without attribution.
  - A failed record reads as disabled, so the legacy payload accessor yields no payload for it, even when the record carries `metadata.payload`. Reader cases gain an optional `legacy_payload` expectation, the decoded JSON value the accessor returns or `null` for none. `readers.v1_at_v4` declares its decoded payload, and `readers.v1_failed`, a failed config version 1 record that still carries a payload, pins it as `null`. A meta-test checks every declared `legacy_payload` and requires one on any failed reader case that carries a payload.
  - The set of accepted calls grows, so this is a major contract version. Consumers that vendor the called-context schema need to copy this release. — Thanks @andehen!

## 1.27.0 — 2026-10-30

### Minor changes

- [0e31ca6](https://github.com/posthog/posthog-sdk-test-harness/commit/0e31ca6aed2dcedceefa63e2d8e5916649791c5c) Trim the feature flag rules v2 SDK experiment exposure contract and drop the reason description from config version 2 flag calls, following PostHog/sdk-specs#162 (contract package 8.0.0).
  
  - `schemas/experiment_exposure_properties.schema.json` requires exactly `$feature_flag`, `$feature_flag_response`, `$feature_flag_variant`, `$feature_flag_rule_id` and `locally_evaluated`. `$feature_flag_config_version`, `$feature_flag_rule_type`, `$feature_flag_reason_code` and `$experiment_exposure_source` are removed, so the closed schema rejects an exposure that carries them. An SDK sends the exposure only for a config version 2 experiment split, so their values were constants; the rule ID identifies the experiment rule and marks the exposure as SDK-sent. `$feature_flag_forced_variant` stays rejected.
  - `schemas/feature_flag_called_context.schema.json` declares `$feature_flag_reason` and rejects it on a config version 2 call, which carries `$feature_flag_reason_code` instead. Config version 1 calls keep `$feature_flag_reason` with any value.
  - The meta-tests check both schemas against projections they build: an exposure without each required property, an exposure with each forbidden property, and a config version 2 call with `$feature_flag_reason` for every presence-matrix row. No fixture set is added.
  - Consumers that vendor the exposure schema need to copy this release. — Thanks @andehen!

## 1.26.0 — 2026-10-29

### Minor changes

- [48f69e1](https://github.com/posthog/posthog-sdk-test-harness/commit/48f69e1204c883b1d5b1560dadae494dc42370f5) `event_size.batches_close_before_byte_target_and_keep_order` is now `event_size.batches_close_before_byte_target` and no longer checks arrival order across requests: an SDK may send batches in parallel. `assert_events_property_values` takes `any_order: true` for this.
  
  The capture AI v1 suite now runs the `reported_drops`, `property_layers` and `fail_open` tests the analytics suite already had, on the AI lane: an AI event capture drops (or a dropped duplicate copy) is reported, a capture_ai property beats a registered one and `before_send` runs last, and an empty or personal API key sends no AI request. — Thanks @eli-r-ph!

## 1.25.0 — 2026-10-28

### Minor changes

- [7c94bda](https://github.com/posthog/posthog-sdk-test-harness/commit/7c94bda62fe97acb28d35e5cbde67bced8a93efa) Add capability-gated capture v1 tests that need new adapter features.
  
  - `reported_drops`: `/state` lists the drops the SDK reported. Tests: a `drop` result and a dropped duplicate copy are reported with capture's details. Local drops (such as an over-ceiling AI event) are not asserted, because each SDK keeps its own surface for them.
  - `generated_payloads`: `/capture_ai` pads properties to an exact byte size. Tests: an AI event under the 8 MiB ceiling is sent and one at 9 MiB is not; three 3 MiB AI events go out in at least two requests under 5 MiB each, in order.
  - `log_capture`: `/state` lists the SDK's log lines. Test: an over-ceiling AI event is reported as dropped or named in a log line, and no log line includes its content.
  - `property_layers`: `/init` takes `super_properties` and a declarative `before_send`. Tests: caller properties beat registered ones, and `before_send` runs last.
  - `fail_open`: `/init` accepts an empty or personal (`phx_`) API key. Tests: such a client sends nothing. — Thanks @eli-r-ph!
- [7190eab](https://github.com/posthog/posthog-sdk-test-harness/commit/7190eab3e4d33983ba6652bda90fee88055b5936) Bind the capture AI v1 Gherkin steps that need no adapter protocol change.
  
  - `the first received event property "<key>" should be absent`.
  - `capture_ai is called with distinct id "<id>" and event "<name>"`, and the same for `capture`.
  - `the mock delays every request to "<path>" until released` and `the delayed AI request is released and succeeds`: the v2 mock holds every request to one path until the case releases it, while other paths keep flowing.
  - `the analytics batch endpoint should have received "<name>"` and the AI form.
  - `the mock serves these ordered AI responses:`. Both ordered response tables now accept the two-column `status | body` form, and a body that keys results by `*` gives every event in the request that result. — Thanks @eli-r-ph!

## 1.24.0 — 2026-10-28

### Minor changes

- [b7eb7a9](https://github.com/posthog/posthog-sdk-test-harness/commit/b7eb7a9b5f39dfca9b59d62ee5f9d2a4d8e75a8e) Bring the `capture_v1` and `capture_ai_v1` suites in line with capture v1 as it ships today.
  
  - New retry tests: SDKs retry 404, 429 and 502 like 408 and the other 5xx statuses.
  - `implements_backoff` measures the SDK's own waits (100, 200 and 400 ms, jitter down to 0.75x) on a 502 that carries no `Retry-After`.
  - The mock answers a repeated uuid the way capture does: it keeps the first copy's result and adds `duplicates_dropped`. A new test checks that only the first copy is resent when capture asks for a retry.
  - Partial-batch tests use capture's `warning` result instead of `limited`, which capture never sends. The mock still accepts `limited` for older feature files.
  - New tests: a caller uuid is sent in lowercase, `capture_ai` keeps a non-`$ai_` event on the AI endpoint, and a failing AI lane does not delay analytics events.
  - Mock responses can target one path, and request-count, batch-count and final-success assertions can filter by path.
  - New adapter capabilities gate tests some SDKs cannot run: `event_uuid_override` (caller uuids, now also forwarded on `/capture`), `bounded_retries` (`max_retries_respected`), `disable_geoip` and `historical_migration`. Adapters that support these must declare them to keep running those tests. — Thanks @eli-r-ph!

## 1.23.0 — 2026-10-28

### Minor changes

- [1a9528a](https://github.com/posthog/posthog-sdk-test-harness/commit/1a9528a20ec35d860ac4fc9aac4a6d8cf4afba96) Add the `flags_response_v4` adapter capability. An SDK that declares it must send `?v=4` on remote `/flags` requests, which asks the server for the v4 flag record. An SDK that does not declare it is still held to `?v=2`. Contract tests can now list `excludes` to skip a test when the adapter declares any of the named capabilities. — Thanks @andehen!

## 1.22.0 — 2026-10-26

### Minor changes

- [0bc2c7c](https://github.com/posthog/posthog-sdk-test-harness/commit/0bc2c7cf16f582910c8f6a7eb86c642465cbb85d) Slim the feature flag rules v2 experiment rule evaluation corpus (contract package 7.0.0). The corpus drops about 38% of its bytes and loses no expectation: every removed field follows from the fields that remain.
  
  - `corpus/v2_experiment_evaluation.json` gains `defaults` with the flag and context every case shares. A case no longer carries `flag`, and its `context` holds only the fields that differ from the default context.
  - Cases no longer carry `legacy`; consumers derive it from `expected.value` with the typed value corpus table.
  - `hash_evidence` entries keep `use`, `prefix`, `identifier`, `salt` and `hash01_binary64_hex`. The SHA-1 intermediates move out to `corpus/hash_sha1_60_v1.json`, which already pins them, and the threshold or boundaries follow from the rule.
  - Removed cases: `v2_experiment.assignment.fifty_fifty_test`, an exact copy of `v2_experiment.ordering.split`, and seven parser rows that repeat a config fixture: `parser.experiment_id`, `parser.holdout_id`, `parser.missing_paused`, `parser.one_variant`, `parser.twenty_one_variants`, `parser.variant_key_characters` and `parser.variant_value_type`. The corpus has 73 cases. — Thanks @andehen!

## 1.21.0 — 2026-10-26

### Minor changes

- [2c3a2ae](https://github.com/posthog/posthog-sdk-test-harness/commit/2c3a2aea6e033b66b223f9971391c2aa02f2c8a9) Rename the feature flag rules v2 `/flags` response record from v3 to v4 (contract package 7.0.0). Clients already send `v=3` and arbitrary `v` values to `/flags`, so the service selects the typed record only for an exact `v=4`, and the contract now names the record after that request version. The record's shape and every expectation are unchanged.
  
  - Schemas: `schemas/flags_response_v3.schema.json` is renamed to `schemas/flags_response_v4.schema.json`, with `$id` `https://posthog.com/contracts/feature_flag_rules_v2/flags_response_v4.schema.json` and title `POST /flags?v=4 response (producer contract)`. `schemas/flags_response_v3_presence.schema.json` is renamed to `schemas/flags_response_v4_presence.schema.json`, with the matching `$id`, title and `$ref`. These `$id` changes are a deliberate exception to the stable-`$id` rule, made in this major version.
  - Fixtures: `fixtures/wire/responses.json` and `fixtures/wire/readers.json` point at the renamed producer schema. The reader cases `readers.v3_value_takes_precedence` and `readers.v1_at_v3` are renamed to `readers.v4_value_takes_precedence` and `readers.v1_at_v4`, with the same expectations.
  - Manifest and README follow the renames. — Thanks @andehen!

## 1.20.0 — 2026-10-21

### Minor changes

- [34fd648](https://github.com/posthog/posthog-sdk-test-harness/commit/34fd648a2be1caed203104079e6ad2110c8d4b0f) Add the feature flag rules v2 experiment rule evaluation corpus and drop the experiment and holdout references from v2 experiment rules (contract package 6.0.0). An experiment links to its rule from the Experiment row, so the rule carries no experiment reference, and every variant assignment by an experiment rule reports `experiment_split`, whether or not an experiment links to the rule. A holdout belongs to its rule: it holds only a seed and an exclusion percentage, and a holdout result is identified by its rule ID and the `holdout` reason.
  
  - Config schema: `experiment_id` is no longer a rule field and `id` is no longer a holdout field, so a rule or holdout that carries one is rejected. `config.invalid.null_experiment_id` is removed; `config.valid.experiment_rule_local_holdout`, `config.invalid.experiment_rule_with_experiment_id` and `config.invalid.holdout_with_id` are added; the other experiment rule fixtures drop `experiment_id` and `holdout.id` and keep their expectations.
  - Corpus: `corpus/v2_experiment_evaluation.json` (81 cases in the `ordering`, `assignment`, `values`, `white_box` and `parser` families) and its companion schema.
  - Wire: no config version 2 record carries `experiment_id`, and no record or event carries a holdout ID. The producer schema forbids `experiment_id` on v2 records, no longer requires it on a split, and has no `holdout_id`; the presence rows for experiment rules forbid `experiment_id`; the event schemas have no `$feature_flag_holdout_id`, and `$experiment_exposure` has no `$feature_flag_experiment_id`. Version 1 records keep `experiment_id`. The wire templates drop both fields from v2 records and `id` from the definitions holdout. Removed cases: `responses.split_wrong_type_experiment_id`, `responses.experiment_split_contradicted_has_experiment`, `responses.rollout_miss_percentage_rollout_wrong_rule_type`, `responses.rollout_miss_experiment_wrong_rule_type`, `responses.holdout_missing_holdout_id`, `responses.v1_forbidden_holdout_id` and `readers.partial_split_missing_experiment_id`. Added cases: `responses.experiment_split_flag_without_experiment`, `responses.holdout_missing_rule_id` (the committed presence-layer `required` failure) and `readers.split_extra_experiment_id`. `responses.json` now has 26 valid and 44 invalid cases.
  - Registry: `experiment_id` leaves `fields`, and `experiment_id` and `holdout_id` leave `openfeature_mapping.flag_metadata_keys`. — Thanks @andehen!

## 1.19.0 — 2026-10-20

### Minor changes

- [65b0eb7](https://github.com/posthog/posthog-sdk-test-harness/commit/65b0eb7ad8f2cc7a2c3a00f7e9b1fe42c7c39728) Include migrated YAML-parity cases in the SDK acceptance suite while preserving their capability-based selection. — Thanks @dustinbyrne!

## 1.18.0 — 2026-10-20

### Minor changes

- [a6e61f6](https://github.com/posthog/posthog-sdk-test-harness/commit/a6e61f6eb71905b5920da3dbf1a2d686fddae165) Generate the per-field feature flag rules v2 response negatives from the presence matrix instead of committing them. For every row of `rules/response_presence.json`, the meta-tests build a missing-field case for `has_experiment` and each required field, a forbidden-field case for each forbidden field, and a wrong condition index case from the row's template, and check each against the same validation layer, keyword and instance path the committed cases declared. A mutation that another matrix row accepts is not a negative. 76 of the 77 committed cases that the generator reproduces exactly (`responses.<row>_missing_<field>`, `responses.<row>_forbidden_<field>` and `responses.<row>_wrong_condition_index`) are removed from `fixtures/wire/responses.json`; `responses.holdout_missing_holdout_id` stays so that the committed set keeps a presence-layer `required` failure. The hand-made invalid cases, all valid cases and all templates stay. `responses.json` now has 25 valid and 49 invalid cases, so consumers that pin its case counts must update them when they re-vendor. The removal ships in contract package 5.0.0. — Thanks @andehen!

## 1.17.0 — 2026-10-19

### Minor changes

- [a599572](https://github.com/posthog/posthog-sdk-test-harness/commit/a599572f06330e11a8aaed99246eff99841c54a6) Remove the feature flag rules v2 wire fixture sets that no consumer runs: `fixtures/wire/calls.json`, `call_transport.json`, `exposures.json`, `exposure_transport.json`, `definitions_feed.json`, `errors.json` and `warnings.json`, together with their `manifest.json` entries and the meta-tests that only checked them. The `definitions.json`, `responses.json` and `readers.json` fixture sets are unchanged. All schemas stay byte-identical and published as specifications, including the `$feature_flag_called` context, experiment exposure, management warning, management error and definitions feed schemas; the meta-tests still check each one as a valid JSON Schema 2020-12 document. Fixture sets are added together with the first consumer that runs them. The removal ships in contract package 4.0.0. — Thanks @andehen!

## 1.16.0 — 2026-10-19

### Minor changes

- [429c266](https://github.com/posthog/posthog-sdk-test-harness/commit/429c266a7e8ab403af6efdd751da7b3059cf77f4) Use one version for the feature flag rules v2 contract (contract package 3.0.0). `manifest.json` now holds only `contract` (`name`, `version`, `config_version`) and `artifacts` entries with `path` and `kind`, plus `fixture_id`, `expected` and `expected_failure` on config fixtures. `SHA256SUMS` and its checksum script are removed, as are the per-component versions: `case_ids`, per-artifact `version`, `schema` and `component` in the manifest, `fixture_version` in the wire fixture files, `registry_version` in the literal registry and `version` in the presence matrix. Consumers re-vendoring the contract must stop reading these, take case IDs from the corpus and fixture files, and pin the harness release or commit instead of the checksum index. Schema bytes, schema `$id`s and all fixture and corpus expectations are unchanged. — Thanks @andehen!

## 1.15.0 — 2026-10-11

### Minor changes

- [80bf272](https://github.com/posthog/posthog-sdk-test-harness/commit/80bf272dda324e342b5eff586261ae783ae3e8bf) Add public group-identify delivery bindings and acceptance coverage. — Thanks @dustinbyrne!
- [683d871](https://github.com/posthog/posthog-sdk-test-harness/commit/683d871684c4c5a1ceec016fc8311ed53dd4fc3c) Add public capture-exception delivery bindings and structured exception assertions. — Thanks @dustinbyrne!
- [2c5d2c9](https://github.com/posthog/posthog-sdk-test-harness/commit/2c5d2c9cfd0d5c2946590fc2d91239f69ec2442d) Add request-local feature-flag snapshot reads, public result and filter assertions, and flushed exposure/context coverage. — Thanks @dustinbyrne!

## 1.14.0 — 2026-10-08

### Minor changes

- [41ee102](https://github.com/posthog/posthog-sdk-test-harness/commit/41ee10248e056294867fffc0d138fb9491ad09e8) Add a generated Gherkin step reference and the `posthog-test-harness-v2 steps` command to inspect registered phrases, argument kinds, routes, and fixture requirements. — Thanks @dustinbyrne!

## 1.13.1 — 2026-10-01

### Patch changes

- [f572782](https://github.com/posthog/posthog-sdk-test-harness/commit/f5727821bc7ee95485e21d816a72b728f603706b) Correct the feature flag rules v2 wire schemas (contract package 2.3.1): `metadata.variant_key` in the v3 response and `$feature_flag_variant` in the event contexts accept any string, because the PostHog API never restricted version 1 variant keys. — Thanks @andehen!

## 1.13.0 — 2026-09-30

### Minor changes

- [3c49913](https://github.com/posthog/posthog-sdk-test-harness/commit/3c49913d8992a211f742f8be0502ad165fc3703b) Add a string, number and object evaluation corpus for feature flag rules v2 with the legacy response rendering of each result. Preserve every published contract component. — Thanks @andehen!

## 1.12.0 — 2026-09-29

### Minor changes

- [53cbbfd](https://github.com/posthog/posthog-sdk-test-harness/commit/53cbbfd707da782a8c7877b18a995da3b2f61b12) Bring the `capture_ai_v1` suite to parity with `capture_v1`: it now runs the same header, body, event, batching, retry, partial-batch, response, compression, options and geoip tests on `POST /i/v1/ai/events`. Adds a `capture_ai_multiple` test action, and a test in both v1 suites that the SDK sends lenient boolean option values unchanged. `assert_event_option` no longer treats a boolean as equal to a number. — Thanks @eli-r-ph!

## 1.11.0 — 2026-09-27

### Minor changes

- [a520a91](https://github.com/posthog/posthog-sdk-test-harness/commit/a520a916a04f2273ebf89b835079895b08e6431e) Add an opt-in `capture_ai_v1` suite for `POST /i/v1/ai/events`, and opt-in `event_options` tests for the caller options contract on both V1 capture suites. — Thanks @eli-r-ph!

## 1.10.0 — 2026-09-25

### Minor changes

- [495fcf7](https://github.com/posthog/posthog-sdk-test-harness/commit/495fcf738c32c06a6c3278632b5ebf4f32faa304) Bundle the merged SDK specs with opted-in server identify and alias acceptance cases and named YAML-parity scenarios in the v2 image. — Thanks @dustinbyrne!

## 1.9.0 — 2026-09-25

### Minor changes

- [9f56c54](https://github.com/posthog/posthog-sdk-test-harness/commit/9f56c54d34fe4ac988379482fe13996118a9fb69) Add opt-in v2 server identify and alias delivery assertions and distinguish JSON booleans from numbers in event-property comparisons. — Thanks @dustinbyrne!

## 1.8.0 — 2026-09-22

### Minor changes

- [1e1a41e](https://github.com/posthog/posthog-sdk-test-harness/commit/1e1a41ed676a44026df6a888ac3d89c98cbb1f27) Add a language-neutral person boolean evaluation corpus with ordered rules, explicit context, hash evidence, and typed terminal expectations. Preserve the frozen v1 corpus and all published contract component bytes. — Thanks @andehen!

## 1.7.1 — 2026-09-22

### Patch changes

- [1d1d5e7](https://github.com/posthog/posthog-sdk-test-harness/commit/1d1d5e798036ac7c2bc059d6b289279aaa74afad) Include failing step text and structured expected/actual evidence for feature-flag getter and request-field assertions in v2 diagnostics, so compliance reports can identify the failing call or field without changing assertion outcomes. — Thanks @dustinbyrne!

## 1.7.0 — 2026-09-22

### Minor changes

- [ba3f732](https://github.com/posthog/posthog-sdk-test-harness/commit/ba3f732bde601e7152e1c94474684ee71dffc633) Publish the opt-in `ghcr.io/posthog/sdk-test-harness-v2` image alongside the existing harness image under the approved release gate, with bundled pinned SDK specifications, multi-platform builds, and digest/provenance handoff artifacts. — Thanks @dustinbyrne!

## 1.6.0 — 2026-09-17

### Minor changes

- [b6f033a](https://github.com/posthog/posthog-sdk-test-harness/commit/b6f033ae40460b8ac1d7d1ba451ce0549fe0d22f) Add Feature Flag Rules v2 config fixtures for the targeted-release and percentage-rollout family as contract package 2.1.0: one canonical boolean configuration and ten schema-rejected shapes (rollout fields on a targeted release, a percentage below the minimum, unknown miss policy, assignment algorithm, assignment target, property field, property operator and property type, a null rule value, and a default value of the wrong type). Published schema, registry, corpus and fixture bytes are unchanged. — Thanks @andehen!

## 1.5.0 — 2026-09-15

### Minor changes

- [d14f173](https://github.com/posthog/posthog-sdk-test-harness/commit/d14f1736849e3a63e610d16b0d3f02056554da37) Add versioned Feature Flag Rules v2 definitions, evaluation response, management diagnostic, and event contracts with producer and tolerant-reader fixtures. Include source-distribution integrity verification. Contract package 2.0.0 narrows the registry warning codes to the five actionable management warnings (registry 2.0.0), removing EXPERIMENT_VALUE_COLLISION, SDK_REMOTE_FALLBACK_REQUIRED, SDK_EXPERIMENT_CONTEXT_MISSING, and LEGACY_PROJECTION_LIMITED from published contract 1.2.0. — Thanks @andehen!

## 1.4.0 — 2026-09-10

### Minor changes

- [3de40b7](https://github.com/posthog/posthog-sdk-test-harness/commit/3de40b77efbe978057ea1d16a519b72cf6ec8e16) Publish Feature Flag Rules v2 contract 1.2.0 and corpus 1.1.0 with fixtures pinning the Rust version 1 reference's empty-identifier rollout, variant, and holdout behavior. Correct the hash/parity documentation and record the Python local-evaluation divergence. — Thanks @andehen!

## 1.3.0 — 2026-09-10

### Minor changes

- [89f5b4e](https://github.com/posthog/posthog-sdk-test-harness/commit/89f5b4e42e0d23104a5c65557ea8d3083f00856d) Add the Feature Flag Rules v2 corpus with version 1 evaluation fixtures, sha1_60_v1 hash vectors, legacy projection fixtures, and companion schemas. — Thanks @andehen!

## 1.2.0 — 2026-09-10

### Minor changes

- [bcaa923](https://github.com/posthog/posthog-sdk-test-harness/commit/bcaa9236c0743eb18cbd96b5b6a0c9d970330613) Add the versioned Feature Flag Rules v2 configuration contract, validation fixtures, and OpenFeature reason mapping. — Thanks @andehen!

## 1.1.1 — 2026-09-09

### Patch changes

- [4274d8a](https://github.com/posthog/posthog-sdk-test-harness/commit/4274d8a5deb59800f31d2dd36397836713c6f5f3) Fix the AI capture routing test to accept either normal capture endpoint, including for adapters advertising both capture protocols, while still rejecting AI and unrelated endpoints. — Thanks @marandaneto!

## 1.1.0 — 2026-09-07

### Minor changes

- [3030099](https://github.com/posthog/posthog-sdk-test-harness/commit/303009996449089ec1d1ed99482263bc99d47538) Add opt-in `feature_flags_local_evaluation_v1` adapter controls and capability-gated tests for legacy and version-2 boolean matching, including version-only reloads, groups, and recursive cohorts. Serve isolated authenticated definitions GET mocks without affecting capture/remote accounting. Existing adapters and remote fixtures remain unchanged unless explicitly opted in. — Thanks @marandaneto!

## 1.0.0 — 2026-08-14

### Major changes

- [4a7e606](https://github.com/posthog/posthog-sdk-test-harness/commit/4a7e60683c675e49679a954422721df6b663da81) Require SDK adapters to normalize event timestamps to canonical UTC before capture. — Thanks @marandaneto!

## 0.11.0 — 2026-08-13

### Minor changes

- [c8c78d3](https://github.com/posthog/posthog-sdk-test-harness/commit/c8c78d376bdf60cac105cffc883f25db0db4535d) Add capture_ai test suite for the dedicated AI capture endpoint — Thanks @carlos-marchal-ph for your first contribution 🎉!

## 0.10.0 — 2026-07-02

### Minor changes

- [1b7b345](https://github.com/posthog/posthog-sdk-test-harness/commit/1b7b345630bec6da0cc0f9bab17ce795419f818d) Add /flags retry contract tests for transient 502 and 504 responses — Thanks @marandaneto!

## 0.9.1 — 2026-07-02

### Patch changes

- [2216d8c](https://github.com/posthog/posthog-sdk-test-harness/commit/2216d8c8b26d60bf2a21e911821e2f05dbb9e896) Relax the /flags distinct_id contract. — Thanks @marandaneto!

## 0.9.0 — 2026-06-30

### Minor changes

- [829b49b](https://github.com/posthog/posthog-sdk-test-harness/commit/829b49be3744cf898a353bd6b54d04e8f85b648b) Add SDK compliance workflow options for suite selection, SDK type, and blocking failures — Thanks @marandaneto!

## 0.8.0 — 2026-06-04

### Minor changes

- [baad3c3](https://github.com/posthog/posthog-sdk-test-harness/commit/baad3c396c1b7946aabd20b78f8825a0a720d22a) Switch the release flow to Sampo with a gated `Release` GitHub environment. Docker image publishes now require explicit human approval via Slack before they go out, addressing the supply-chain concern that any merge to `main` could push a new image consumed by every PostHog SDK. Contributors now write `sampo add` changesets instead of editing `pyproject.toml` and `CHANGELOG.md` by hand. — Thanks @ioannisj!

## 0.7.0 - 2026-05-29

### Changed

- Removed `error_response_has_structured_body` and `error_response_has_correct_tag` tests from `response_format_validation` -- these tested mock fidelity, not SDK behavior
- Clarified in `test_actions.yaml` that `assert_v1_error_response_format`, `assert_v1_error_tag`, and `assert_v1_per_event_result` are infrastructure for integration tests, not used in the base SDK compliance suite
- `assert_events_in_batch_count` now accepts a `request_index` param (default `-1`, the most recent request) so partial-batch retry tests can inspect the retried batch instead of the original. Fixes `retries_only_retry_events_from_partial`, which previously asserted against the original 3-event batch rather than the 1-event retry

### Added

- `unknown_result_treated_as_terminal` test: SDK does not retry events with unrecognized per-event result strings (forward compatibility)
- `respects_retry_after_on_retryable_error` test: SDK honors `Retry-After` header on 503 error responses
- `capture` action now accepts an `options` object so the V1 suite can exercise EventOptions overrides (`cookieless_mode`, `disable_skew_correction`, `process_person_profile`, `product_tour_id`), threaded through `CaptureRequest` and the adapter `/capture` payload
- `init` action now accepts `disable_geoip` and `historical_migration` (V1), threaded through `InitRequest` and the adapter `/init` payload
- New assertion actions: `assert_event_option` (inspect a per-event V1 `options` value/absence) and `assert_body_field` (assert a root-level request body field's presence/value)
- New V1 `event_options` category: per-option override tests (single + multi-event batch) plus an `unset_options_omitted` test verifying unset options are dropped from the wire payload
- New V1 `geoip_and_historical_migration` category: `$geoip_disable` property injection via `disable_geoip`, and `historical_migration` request-body flag (set when enabled, absent by default)
- Multi-event batch variants for every `event_format` test, plus a `batch_envelope_smoke` test verifying request-level invariants (auth header, body format) hold under batching

## 0.6.0 - 2026-05-26

### Changed

- **Breaking**: V1 capture endpoint path updated from `/i/v1/e` to `/i/v1/analytics/events` throughout mock server and test suite
- **Breaking**: V1 response format changed from array-based `{"results": [...]}` to UUID-keyed map `{"results": {"<uuid>": {"result": "...", "details": "..."}}}` matching the Rust capture service
- `v1_event_results` in `MockResponse` now accepts dicts with explicit `result`/`details` in addition to string shorthands
- Renamed `assert_attempt_timestamp_changes_on_retry` to `assert_request_timestamp_changes_on_retry` (header was renamed from `PostHog-Attempt-Timestamp` to `PostHog-Request-Timestamp`)
- Replaced `assert_authorization_and_token_match` (which referenced phantom `PostHog-Api-Token` header) with `assert_authorization_bearer_token` matching V1 auth spec

### Added

- Mock server now auto-generates structured V1 error bodies `{"error", "error_description", "error_uri"}` for non-200 responses on the V1 capture path
- Mock server now echoes `PostHog-Request-Id` and adds `Date` header on V1 capture responses
- Mock server adds `Retry-After: 1` on retryable status codes (408, 500, 503, 504) and on 200 responses with `result: retry` events
- 11 new assertion actions for V1 response validation: `assert_v1_error_response_format`, `assert_v1_error_tag`, `assert_v1_per_event_result`, `assert_v1_all_events_result`, `assert_v1_retry_after_present`, `assert_v1_retry_after_absent`, `assert_v1_response_echoes_request_id`, `assert_sdk_did_not_retry`, `assert_v1_response_has_results_map`, `assert_v1_response_results_count`, `assert_v1_response_status`
- V1 test suite covering the full `/i/v1/analytics/events` contract:
  - Response format validation: UUID-keyed results, Retry-After semantics, request-id echo
  - Retryable vs non-retryable status codes: 408/500/503/504 trigger retry; 400/401/402/413/415 do not
  - Partial batch handling with per-event `ok`/`drop`/`limited`/`retry` result pruning

### Fixed

- `assert_partial_batch_retry_pruning` now supports UUID-keyed results (V1) in addition to legacy array results
- Removed tests asserting phantom `PostHog-Api-Token` header that does not exist in V1 spec
- Fixed header name `PostHog-Attempt-Timestamp` to `PostHog-Request-Timestamp` in tests and assertions
- Removed 502/429 retry tests that do not correspond to V1 capture service error types

## 0.5.2 - 2026-05-22

### Fixed

- `/flags` request field assertions now accept `api_key` as an alias for `token`, matching the endpoint's accepted authentication fields.

## 0.5.1 - 2026-05-04

### Changed

- `ContractExecutor` now records `ctx.last_action_result` only for adapter actions that opt in via `Action.records_result = True` (currently just `get_feature_flag`). Previously every non-`assert_*` action overwrote the value, which let incidental actions (`init`, `flush`, `configure_mock_responses`, ...) silently clobber the value the next `assert_action_result` was about to read.

### Refactored

- Extracted `_capture_events(ctx)` helper used by `assert_event_count_with_name` and `assert_event_property_in_named_event` so the "skip /flags requests" filter lives in one place.

## 0.5.0 - 2026-05-04

### Added

- Feature flag contract suite expanded with 16 tests across 3 categories (`request_payload`, `request_lifecycle`, `side_effect_events`) locking down externally observable `/flags` request payload, request lifecycle, and the documented `$feature_flag_called` capture side-effect for server SDKs
- 4 new assertion actions: `assert_flags_request_query_param`, `assert_event_count_with_name`, `assert_event_property_in_named_event`, `assert_action_result`
- `ContractExecutor` now records the return value of every non-assertion action on `ctx.last_action_result` so `assert_action_result` can verify what the adapter returned

### Changed

- Existing `/flags` request payload contract test now also asserts top-level `distinct_id` on the request body (both server SDKs send it)
- `minimal_adapter` and `parallel_adapter` examples now send `?v=2` on `/flags` requests and capture the `$feature_flag_called` side-effect event so they pass the expanded feature-flag suite

## 0.4.1 - 2026-04-30

### Fixed

- Mock `/flags` endpoint now overlays a queue-configured `MockResponse` body on top of its default success body, so tests setting only `featureFlags` / `featureFlagPayloads` no longer have to repeat constants like `errorsWhileComputingFlags: False`. Implemented as a generic `EndpointHandler.default_success_body` hook so other endpoints can opt in.
- `/flags` request payload contract test asserts `token` (the field PostHog SDKs send) instead of `api_key`
- `parallel_adapter` example exposes `/get_feature_flag` so the feature flag suite can run against it

## 0.4.0 - 2026-04-13

### Added

- Feature flag contract test suite for verifying `/flags` request payload structure
  - Validates `token`, `person_properties` (with `$device_id` and auto-injected `distinct_id`), `groups`, `group_properties`, `geoip_disable`, and scoped `flag_keys_to_evaluate`
- `/get_feature_flag` adapter endpoint in CONTRACT.yaml with `force_remote` support
- Mock server `/flags` endpoint for intercepting and asserting feature flag requests
- `assert_flags_request_count` and `assert_flags_request_field` assertion actions

## 0.3.0 - 2026-03-24

### Added

- Capture Analytics V1 contract test suite (69 tests across 11 categories)
  - Endpoint and method validation (2 tests)
  - Required V1 headers: Authorization, PostHog-Api-Token, PostHog-Sdk-Info, PostHog-Attempt, PostHog-Request-Id, PostHog-Client-Timestamp (9 tests)
  - V1 body format: `{created_at, batch}` with no `api_key` or `sent_at` (4 tests)
  - V1 event format: root-level `uuid`, `distinct_id`, `timestamp`, `$set`/`$set_once`/`$groups` support (10 tests)
  - Batch behavior and `created_at` freshness (4 tests)
  - Deduplication and UUID preservation across retries (6 tests)
  - V1 header semantics on retry: attempt increment, request-id preservation, client-timestamp update (5 tests)
  - Retry behavior for V1 status codes (429, 500, 502, 503, 504) with backoff and Retry-After (12 tests)
  - Partial batch handling: 200 response with per-event statuses, pruning persisted/malformed events (10 tests)
  - Compression: per-encoding capability filtering (gzip, deflate, br, zstd) (6 tests)
  - Error handling for non-retryable 4xx (1 test)
- Capability-based test filtering via adapter `/health` `capabilities` field
  - Suite-level: `requires: capture_v1`, `requires: capture_v0`
  - Test-level: `requires: encoding_gzip`, `requires: encoding_zstd`, etc.
- V1 mock server endpoint (`POST /i/v1/e`) returning 204 on success
- Partial batch response templates via `v1_event_statuses` on `MockResponse`
- 23 new assertion action classes (51 total)

### Fixed

- Mock server handler dispatch now uses route-specific handler functions instead of always calling the default handler
- Response routing correctly handles 204 No Content and distinguishes configured responses from handler defaults

## 0.2.0 - 2026-03-23

### Added

- Parallel test execution support with `--concurrency N` flag (default 10)
  - Tests run concurrently when adapter declares `supports_parallel: true` in `/health`
  - Each test gets a unique `test_id` for state isolation via `X-Test-Id` header
  - Mock server partitions recorded requests by `test_id`
  - `ScopedMockServerState` and `ScopedSDKAdapterClient` wrappers for transparent scoping
- `examples/parallel_adapter/` demonstrating per-test-id instance management
- CI job testing the parallel adapter with concurrency=4
- `CONCURRENCY` environment variable support for CLI and docker-compose
- 32 unit tests for partitioned state, scoped wrappers, and parallel runner
- Feature flag `/flags` request payload contract tests (new `feature_flags` test suite)
  - `request_with_person_properties_device_id` - Verifies /flags request includes correct token, distinct_id, person_properties (with auto-added distinct_id), groups, group_properties, geoip_disable, and flag_keys_to_evaluate
- `/flags` endpoint handler in mock server
- `FeatureFlagRequest` type for feature flag evaluation
- `get_feature_flag` adapter interface method and client implementation
- New actions: `get_feature_flag`, `assert_flags_request_count`, `assert_flags_request_field` (with dot-notation for nested fields)
- `force_remote` option for `get_feature_flag` so feature-flag request assertions no longer depend on SDK local-evaluation defaults
- Clarified that `distinct_id` remains a top-level `get_feature_flag` adapter parameter; relaxed `/flags` payload contract test to avoid requiring a top-level `distinct_id`

### Changed

- `bin/test` uses `docker compose up` instead of `docker compose run` (fixes inter-container DNS resolution)
- `docker-compose.yml` supports `ADAPTER_DIR` and `CONCURRENCY` env vars for adapter selection and parallel execution
- `bin/test` and `bin/test-adapter` support `--adapter` and `--concurrency` flags

## 0.1.5 - 2026-01-27

### Added

- 3 new deduplication contract tests (total: 32 tests across 6 categories)
  - `preserves_uuid_and_timestamp_on_retry` - UUID and timestamp unchanged across single-event retries
  - `preserves_uuid_and_timestamp_on_batch_retry` - UUID and timestamp unchanged across batch retries
  - `no_duplicate_events_in_batch` - No duplicate events within a single batch request
- New actions: `assert_timestamp_preserved_on_retry`, `assert_no_duplicate_events_in_batch`

## 0.1.4 - 2026-01-26

### Added

- 9 new capture compliance tests (total: 29 tests across 6 categories)
  - Format validation: `custom_properties_preserved`, `event_has_timestamp`
  - Retry behavior: `retries_on_500`, `retries_on_502`, `retries_on_504`, `max_retries_respected`
  - Batch format: `flush_with_no_events_sends_nothing`, `multiple_events_batched_together`
  - Error handling: `does_not_retry_on_403`

### Fixed

- Removed duplicate `compression` category definition in capture_tests.yaml

## 0.1.3 - 2025-01-21

### Fixed
- Report header now includes SDK name (e.g., `# posthog-js Compliance Report`) to match the extraction pattern in the GitHub Action, fixing SDK-specific PR comment markers

## 0.1.2 - 2025-12-30

### Fixed
- Mock server now normalizes HTTP headers to lowercase for case-insensitive matching
- Fixed gzip decompression for SDKs that send `Content-Encoding: gzip` (capital letters)
- Mock server array parsing for client SDKs (posthog-js, mobile SDKs)
- Test filtering to skip server-only tests when running client SDKs
- PR comments now support multiple SDK adapters without conflicts

### Added
- `--debug` flag for verbose logging
- Proper logging using Python's logging module instead of print statements
- SDK type classification system for client vs server SDKs
  - `--sdk-type` CLI parameter (client/server)
  - Tests can be tagged with `sdk_types: [client]`, `[server]`, or `[client, server]`
  - Test runner automatically filters tests based on SDK type
- Client-specific test assertions
  - `assert_token_present_client` - Checks token in event properties
- Client-specific format validation tests
  - `event_has_required_fields_client` - Checks properties.distinct_id
  - `distinct_id_is_string_client` - Validates distinct_id in properties
  - `token_is_present_client` - Validates token in properties
- Debug logging in mock server state.py showing parsed event structure
- SDK-specific PR comment markers in GitHub Action
  - Each SDK gets its own comment thread (e.g., `<!-- posthog-sdk-compliance-report-posthog-js -->`)
  - Multiple SDKs can post results on same PR without overwriting each other

### Changed
- Mock server now parses array format FIRST (matches Rust capture service)
  - Handles `[{event1}, {event2}]` (client SDKs)
  - Handles `{batch: [...]}` (server SDKs)
  - Handles `{data: [...]}` (fallback gformat)
- `assert_event_property` action now includes debug output showing available properties

## 0.1.1 - 2025-12-30

### Added
- Modular contract structure (split into adapter_actions, test_actions, and test suites)
- 4 new tests: compression, batch format, error handling (413, 408)
- New actions: assert_request_has_header, assert_batch_format
- Total: 17 tests across 6 categories

### Changed
- Split CONTRACT.yaml into modular files in contracts/ directory
- Separated adapter_actions from test_actions for clarity
- Updated documentation to reflect modular structure

## 0.1.0 - 2025-12-30

### Added
- Contract-based SDK test harness
- Mock PostHog server with pluggable endpoints
- SDK adapter interface specification (see CONTRACT.yaml)
- 13 compliance tests for event capture:
  - Format validation (5 tests)
  - Retry behavior (5 tests)
  - Deduplication (3 tests)
- Pluggable action system for test extension
- Docker images published to ghcr.io/posthog/sdk-test-harness
- GitHub Action for CI/CD integration
- Markdown and JSON report generation
- Example minimal adapter implementation
- Documentation (README, ADAPTER_GUIDE, EXTENDING, CONTRACT.yaml)
