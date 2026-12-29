# Gherkin compliance harness

The opt-in `posthog-test-harness-v2` entry point runs SDK-independent Gherkin over HTTP. The SDK repository owns its native adapter, package build, and compliance caller. The harness owns mock services, input selection, assertions, deadlines, and reports. Existing YAML/v1 commands remain available.

## Step reference

The generated [Gherkin step catalogue](gherkin-steps.md) lists every registered
phrase, argument kind, handler, required adapter route, and fixture capability.
Use the reference from the harness revision used for validation. To inspect the
installed runner's registry without an SDK host or specs bundle, run:

```sh
posthog-test-harness-v2 steps
```

Registry membership means the harness recognizes a phrase, not that an SDK
adapter can execute it or that the SDK conforms. Check the feature with
`discover --require-ready`, then execute it against the intended real SDK.

CI regenerates the committed catalogue snapshot, runs its tests, and fails if
`git diff` shows a change to `docs/gherkin-steps.md`. When bindings change, run
`posthog-test-harness-v2 steps > docs/gherkin-steps.md` locally and commit the
updated snapshot with the binding change.

## Run

```sh
posthog-test-harness-v2 discover --specs /path/to/sdk-specs \
  --acceptance-suite --require-ready --report discovery.json
posthog-test-harness-v2 run --specs /path/to/sdk-specs \
  --acceptance-suite --adapter-url http://127.0.0.1:8080 \
  --profile PROFILE --timeout-ms 60000 --report report.json
```

Omit `--specs` to use the verified [packaged features](harness-v2-distribution.md). `--acceptance-suite` combines the migrated YAML-parity cases and canonical cases opted in with `@sdk:client` or `@sdk:server` in one run and report. Migrated cases retain capability-based selection and SDK-type applicability; canonical cases retain explicit SDK-type opt-in and also need the capabilities they require. Unrelated cases remain visible but unselected. `discover --acceptance-suite` checks bindings for both groups without contacting an adapter. `--migration-suite` remains a compatibility filter for only the migrated cases; running it separately is not needed for SDK acceptance. `--feature` selects relative paths for explicit inspection, and `--all-features` includes unresolved cases. `--case-id` remains an explicit debugging selector outside the acceptance suite.

The official Cucumber parser expands backgrounds, rules and outlines across the suite. Ordinary scenarios use feature path and scenario name as their report identity; Scenario Outlines may use `@case:<case_id>` with a unique `case_id` Examples column to label each row. Unmigrated outlines without labels use their source-row locations. The source-content revision remains in the report separately. `@requires:<capability>` names an SDK feature that the case needs. When the profile does not declare it, a migrated case, or a canonical case in an acceptance run, is `not_selected` with the missing capability as the reason, and does not fail the run. A case selected with `--case-id` is `unsupported_binding` instead. `@excludes:<capability>` names a capability that replaces the case: the harness does not select the case when the profile declares any capability it excludes, and an explicitly selected excluded case is `not_applicable` with rule `sdk-capability-excluded-v1`, before any other missing prerequisite. It does not run. Like other `not_applicable` cases it does not fail a strict run, but a run with no passed case still fails. Capability names match exactly. A case that both requires and excludes a capability, or has an empty `@excludes:` tag, is invalid source. For example, `flags_response_v4` replaces the `?v=2` query check on `/flags` with a `?v=4` check. `@sdk:server` and `@sdk:client` restrict applicability in the migration suite and opt scenarios into tag-based acceptance selection. Both tags together opt the case in for either SDK type. Required routes come from step bindings; a missing required route does not silently exclude a selected case.

The migrated scope contains 324 cases. Canonical features are discoverable but many require operations or fixtures not yet implemented. Discovery readiness means steps are bound, not SDK conformance. Missing public operations are `unsupported_binding`; unavailable fixture controls are `blocked_fixture`; undefined steps are harness errors. Public getters such as `pending_events()` are legitimate future bindings when shared event/queued/in-flight/retry semantics are defined. Queue snapshots, evaluator hooks and fabricated counters are not substitutes. Retention and delivery may instead be proved by public flush/retry behavior and observed traffic where that preserves the scenario's assertion.

## Draft HTTP adapter contract

Protocol identity: **`sdk-compliance-v2-draft2`**. All routes below use POST with uncompressed JSON, maximum body 1 MiB, no redirects. These unauthenticated services belong on loopback or an isolated private network.

- `/v2/negotiate`: `{ "protocol": "sdk-compliance-v2-draft2" }` → `{ "protocol": "sdk-compliance-v2-draft2", "supported_routes": ["/setup", "..."], "profiles": [{ "id": "PROFILE", "sdk_type": "server", "sdk_capabilities": [], "fixture_capabilities": ["storage.empty.v1"] }], "max_timeout_ms": 60000 }`. SDK type is `server` or `client`. Capability and profile IDs must be unique. Declare only genuine support.
- `/v2/fixtures/allocate`: `{fixture_id, case_id, profile_id, timeout_ms}` → `{fixture_id}`. IDs are strings; timeout is a positive integer within the negotiated bound. Each allocation creates a fresh isolated receiver. `storage.empty.v1` means the receiver starts with empty per-case persistent storage; allocation establishes this, not a private reset call.
- `/v2/invoke`: `{fixture_id, call_id, route, args, timeout_ms}` → `{fixture_id, call_id, completion}`. Invocation IDs cannot be reused. `args` is a JSON object. Route support is negotiated, not inferred from an SDK name.
- `/v2/fixtures/close`: `{fixture_id, timeout_ms}` → `{fixture_id}` after bounded public cleanup. Failed shutdown is an infrastructure failure, not successful cancellation. An isolated worker may be terminated after its deadline, without mutating SDK internals.

Completion is exactly one of:

```json
{"kind":"sdk","outcome":{"kind":"void"}}
{"kind":"sdk","outcome":{"kind":"undefined"}}
{"kind":"sdk","outcome":{"kind":"value","value":null}}
{"kind":"sdk","outcome":{"kind":"thrown","error":{"name":"Error","message":"native error"}}}
{"kind":"harness","failure":{"kind":"timeout","code":"deadline","message":"Operation timed out"}}
```

`value` accepts JSON data including false, zero and null. Omitted arguments remain omitted. Native SDK throws are not transport errors; public-operation throws fail acceptance cases and remain visible in the report. Adapters must pass representable invalid inputs to the SDK, faithfully translate native argument names, and avoid injected defaults, hidden flushes or corrective retries. Malformed requests, duplicate IDs and nonexistent fixtures produce non-200 JSON errors. The client retains bounded error detail. Request transport permits one second beyond the native deadline for a failure response; negotiation defaults to five seconds. No SDK result catalog is enforced globally.

The migrated bindings use `/setup`, `/capture`, `/capture_ai`, `/flush`, `/get_feature_flag`, `/get_feature_flag_payload` and `/reload_feature_flags`, and only for `capture_ai_v1_delivery` also `/reported_drops` and `/log_lines`. Their argument objects appear directly in feature doc strings or named step bindings. Additional shared public operations can be added with concrete scenarios; object references, callback continuations and private fixture-control endpoints are not part of this draft.

## Shared public setup and delivery

`an isolated SDK instance` allocates a fresh receiver without private controls.
`the SDK is initialized with token "TOKEN" and JSON configuration:` invokes
`/setup` with that token, the mock host, and the supplied configuration unchanged.
Batching thresholds, timers and retry settings belong in the scenario's JSON.
`pending captures are flushed` invokes public `/flush`; subsequent assertions
observe traffic received from initialization through flush.

## Server identity delivery

Run `--acceptance-suite` with a server adapter profile to select the opted-in
server identify, alias and group-identify cases from the acceptance features. This includes the
identify call without an explicit id; it checks a received personless `$identify`
with a UUID-shaped root distinct id. The receiver assertion requires
`properties.$process_person_profile: false` on legacy batch delivery or
`options.process_person_profile: false` (without the legacy property) on Capture v1.
Unmigrated client and validation cases remain
unselected. The same acceptance run includes the 324 migrated cases with their
existing capability-based selection. Their source paths and migration metadata
retain YAML provenance.
The steps `identify is called with JSON arguments:` and
`alias is called with JSON arguments:` forward JSON doc strings unchanged to the
negotiated `/identify` and `/alias` routes. The step
`group identify is called with JSON arguments:` similarly invokes `/group_identify`:

- `/identify`: `{ "distinct_id": "user-123", "set": { "active": false, "score": 0, "note": null } }`
- `/alias`: `{ "distinct_id": "anon-123", "alias": "user-123" }`
- `/group_identify`: `{ "group_type": "company", "group_key": "company-123", "distinct_id": "user-123", "properties": { "plan": "pro" } }`

Adapters translate these arguments to their public SDK methods. Unexpected operation
throws fail the scenario. After public setup, operation and explicit flush, received
events must have the exact event name (`$identify` or `$create_alias`), root
`distinct_id`, and `$set` or `alias` property. For alias, root `distinct_id` is the
previous identity and `properties.alias` is the target. JSON property assertions
preserve boolean, numeric and null types and require the property to be present.
These delivery cases require no private queue observations or identity persistence
controls and do not establish broader client-side identity behavior. Group-identify
cases check `$groupidentify`, the explicit root distinct ID, `$group_type`, `$group_key`,
and supplied scalar or nested JSON properties under `$group_set`. A call without
properties is checked for delivery and group identity.

## Server exception delivery

The opted-in server cases in `acceptance/public/capture-exception.feature` report a
native handled exception, flush publicly, and inspect received `$exception` events.
The step `capture exception is called with JSON arguments:` forwards a JSON object
unchanged to the negotiated `/capture_exception` route, for example:

```json
{"error":{"type":"TypeError","message":"boom"},"distinct_id":"exception-user","properties":{"area":"checkout","retryable":false,"attempt":0}}
```

The error descriptor selects a native test exception with its own runtime stack.
Adapters may also support a supplied stack string, recursive native `cause` and
aggregate `errors` descriptors, and `{ "value": ... }` for raw JSON thrown values.
These are input fixtures, not event envelopes. The adapter constructs the fixture
and invokes the public exception method; the SDK owns normalization and event
construction. The route does not implicitly flush.
Unsupported native fixtures are harness failures, while unexpected SDK throws fail
the scenario. Native delivery checks use `properties.$exception_list[0].type`, `.value`,
`.mechanism.handled`, and nonempty `.stacktrace.frames`, plus caller identity and
supplied scalar/nested JSON properties. Cases also inspect
normalized nonstandard inputs, preserved frame order, cause/member linkage, null
serialization, reserved-property precedence and synthetic provenance. Mechanism
assertions compare JSON types and frame/list assertions preserve order and count.
Tree identifier assertions require a zero root, unique non-negative integer IDs,
and nested parent references to earlier entries.
Known SDK deviations remain failed assertions in the report; controlled hosts do
not establish SDK conformance. These shared cases exercise manual reporting. The
Node adapter's packaged lifecycle tests separately observe real fatal subprocesses;
the RPC protocol has no expected-crash/relaunch fixture control.

## Capture v1 retries and AI delivery

`the analytics capture requests should be, in order:` compares every request to `/i/v1/analytics/events`, and only those, with the table rows. `events` is a JSON list of event names in batch order and `posthog-attempt` an integer. `posthog-request-id` and `created_at` hold labels: rows with the same label must have the same nonempty value, and rows with different labels different values. A server SDK's `/flush` may return only after its retries, so these cases need a `--timeout-ms` well above their `Retry-After` of 5 seconds, and the default is 5000. On a client SDK it has to return while the retry waits: if the case captures its new event before the first attempt or after the retry, it tested nothing and is `blocked_fixture`. The checks after the table in the same case read the requests that the table compared, so a `/flags` request at startup does not count as an attempt.

The cases with `capture_ai_v1_delivery` need three things from an adapter beyond `capture_ai_v1`. They come from the YAML adapter capabilities `generated_payloads`, `reported_drops` and `log_capture`, with the differences given here:

- `/capture_ai` accepts `pad_sent_properties_to_bytes` and `marker`, because an invoke body cannot carry a payload over 1 MiB. The adapter adds one string property `$test_padding`, which starts with `marker` when it is given. The event's `properties`, in the JSON the SDK sends, then have exactly that many bytes. That includes the properties the SDK adds itself, such as `$lib`: the SDK and capture measure all of them against the AI event cap. The YAML parameter `pad_properties_to_bytes` counts only the caller's `properties`. The harness measures the received `properties` again as compact JSON and allows 1 KiB of difference, because an SDK may write spaces or escapes. Where the step says "about", it allows 64 KiB, because a client SDK may add properties whose size its adapter does not know.
- `/reported_drops` takes no arguments and returns a list of `{"uuid": ..., "event": ..., "details": ...}`, one for each event the SDK reported as dropped through its public error surface since setup. `uuid` is the one the SDK sent the event with, and may be `null` for an event it never sent. `details` is capture's per-event tag, such as `misrouted_event`, or the SDK's own reason. An SDK that only logs the events it drops itself leaves those out.
- `/log_lines` takes no arguments and returns every line the SDK logged since setup, as strings. The adapter cuts a longer line to its first 16 KiB, because an invoke response is also at most 1 MiB. An SDK that logs a whole event then fails the case, not the transport.

A case names an AI event with the property `case`, because two events can share an event name. `the SDK should report "<name>" as dropped or log its event name and byte size` accepts either surface: a reported drop of an event the AI endpoint did not receive, or one log line with the event name and its byte size (of `properties` or of the whole event), or with the event name and "over N bytes". N cannot be less than the size of an event that the AI endpoint received, because the SDK's cap is not lower than what it sent. In the byte batching case, each event must arrive with the size it was captured with, within those 64 KiB, and a request body may have at most the 5 MiB batch target plus 64 KiB, uncompressed. A single event over the target, such as the one at the cap, is sent alone in a larger body.

## Remote `/flags?v=4` reads

The migrated features `remote-flags-v4-legacy-getter.feature` and `remote-flags-v4-legacy-payload.feature` are the Gherkin form of the YAML `feature_flags_v4` suite. They require `flags_response_v4`, and the payload feature also requires `feature_flag_payloads`. Each scenario serves one v4 response from the feature flag rules v2 contract and makes one remote read:

- `the mock serves this /flags response body:` queues the JSON doc string for up to 10 `/flags` requests, because a legacy getter may make more than one, and sends it byte for byte. The endpoint's default fields are not merged in, so a v4 envelope has no `featureFlags` member.
- `get feature flag payload is called with JSON arguments:` invokes `/get_feature_flag_payload` with the same arguments as `/get_feature_flag`. The adapter calls the SDK's existing payload getter, which returns the payload as a decoded JSON value. A thrown getter fails the case.
- `the public flag getter should return exactly JSON <value>` compares with strict JSON types: `true` is not `1`, and `"false"` is not `false`. The older `the public flag getter should return JSON <value>` keeps the YAML suite's Python equality.
- `the public flag payload getter should return JSON <value>` and `the public flag payload getter should return this JSON:` compare parsed JSON values: object member order and number spelling may differ, JSON types may not.
- `the public flag getter should return no value` and `the public flag payload getter should return no payload` accept the native undefined outcome or JSON `null`.
- Each of these result checks first requires that the SDK read the served body: at least one `/flags` request received it, and every such request used `v=4`. Otherwise the case fails with `flag_fixture_read`. A "no value" result cannot pass for a read that never reached the mock or read it on another version. The diagnostics give `fixture_reads` and `fixture_read_versions`. A thrown getter fails before the result check.

`bin/update-flags-v4-features.py --specs <sdk-specs checkout>` writes both features from `fixtures/wire/readers.json` and the successful cases of `corpus/v2_value_evaluation.json`, with the mock bodies and expectations of `posthog_test_harness.flags_v4`. Each scenario shows its body and expected result inline. `--check` fails when a feature differs from the contract. It ignores the generated header comment, which names the contract version, so a contract version bump alone does not make the features stale. Pull request CI and the release workflow both run the check on the specs that `SDK_SPECS_COMMIT` in `.github/workflows/release.yml` pins. The release runs it before Sampo commits the release version. `tests/test_v2_flags_v4_reads.py` runs it when `SDK_V2_SPECS` is set. When a contract change alters a scenario, the pull request check fails until the specs follow: run the script against an sdk-specs checkout, merge that change in sdk-specs, then set `SDK_SPECS_COMMIT` to its merge commit in the same harness pull request. The payload feature covers every reader case: `readers.v1_failed`, a failed record that carries a payload, expects no payload from its `legacy_payload` expectation, as in the YAML suite.

## Request-local snapshot reads

`evaluate flags and read is called with JSON arguments:` invokes `/evaluate_flags/read` once. It passes evaluation `distinct_id`/`options` and ordered `reads` unchanged. The adapter evaluates once and calls public native snapshot getters, key enumeration, and `only`/`only_accessed` filters. Filters contain nested reads; subsequent siblings still address the original parent. Only JSON outcomes cross the boundary; no snapshot reference persists across requests. The route never flushes implicitly.

`the public snapshot outcomes should have these semantics:` compares ordered outcomes to `value`, `payload`, `missing`, `keys`, or nested `results` expectations. Key lists are unordered sets with no duplicate entries. Negotiated SDK capabilities declare exactly one `flag_snapshot_value_scalar` or `flag_snapshot_value_rich`, and `flag_snapshot_payload_decoded` or `flag_snapshot_payload_serialized`. Rich value projection uses public fields/methods to supply `{key, enabled, variant}` with a boolean enabled field and nullable string variant. Payload access must invoke the silent public payload accessor. Serialized payloads are decoded once for comparison; decoded payloads are not decoded again.

Missing results use `flag_snapshot_missing_undefined` or `flag_snapshot_missing_null`; serialized empty payload access can additionally declare `flag_snapshot_payload_missing_empty_string`. Missing exposure responses declare exactly one of `flag_snapshot_exposure_missing_absent`, `_null`, or `_false`. Enablement-default coverage requires `flag_snapshot_enablement_default`, so an acceptance run leaves that case out when it is not declared. A missing declaration of any of the others is a visible binding gap, not guessed SDK semantics.

After explicit public flush, `the flushed snapshot traffic should be:` checks evaluation count/status, caller-supplied context (allowing additional SDK enrichment), exact key scope, and delivered exposure identity, groups, canonical response, missing-key metadata and dedupe. Disabled/missing-identity snapshots deliver no exposure; failed remote evaluation with a valid identity retains canonical missing-key access tracking. `remote snapshot fixtures are:` supplies each identity's flags, with payloads including false, zero and null. The mock answers in the shape of the version a request asks for. A request with `v=4` gets a v4 envelope with one record a flag: the typed `value`, config version 1, the reason of a version 1 evaluation, and the payload as a JSON string in `metadata.payload`. Any other request gets the legacy `featureFlags` and `featureFlagPayloads` maps, with JSON-encoded payload strings. The same holds for the other steps that give an identity its remote flags, and an identity without fixtures gets an empty answer in the same shape. Failing SDK results remain failed assertions with nonzero report checks; executable integration selection does not imply conformance.

## Black-box local evaluation

A fresh receiver loads controlled definitions through the mock definitions service using public SDK configuration. Scenarios call the local-only getter directly after initialization and compare conclusive results with exact expectations, recording authenticated HTTP 200 definitions fetched during setup or initial evaluation. When definitions change, scenarios explicitly reload through the public SDK method, require fresh authenticated HTTP 200 definitions within five seconds, and evaluate again. Different properties and changed definitions detect constants, defaults and stale reloads. Definitions downloads are allowed; `/flags` and `/decide` requests are forbidden throughout setup, loading, evaluation and public cleanup. No private evaluator observation is required.

### Config version 2 flags and the v=2 definitions feed

The steps for local evaluation of config version 2 flags (sdk-specs #244) build on the black-box local evaluation steps:

- `the definitions service serves this typed document for v=2 requests:` serves its `definitions` to a definitions request with exactly one `v` query parameter equal to `2`. Every other request, including one with `v=2` twice or `v=1`, gets the document of `the definitions service serves this typed document:`, and so does a `v=2` request while no v=2 document is set, as the flags service does for a project without config version 2 flags. Both steps accept optional `api_key` and `personal_api_key`, shared between the two documents, and an optional `etag` for their own document: the response carries it, and a request whose `If-None-Match` matches it gets `304` with no body.
- `the SDK is initialized for native local evaluation with remote fallback and JSON arguments:` initializes the SDK as the native local evaluation step does but allows `/flags` and `/decide` requests, during setup and in the teardown check. The scenario asserts remote traffic itself: `the local flag getter is called with JSON arguments:` and `no remote flag evaluation path should have been requested` still forbid any in the whole window, and the two reload steps forbid any made during the reload.
- `every flag definitions request query parameter "<name>" should equal "<value>"` requires at least one definitions request, and each one must carry exactly one `<name>` equal to `<value>`.
- `no received event named "<name>" should have property "<property>"` requires at least one received event with the name, and none of them may have the property, whatever its value.
- `local definitions are publicly reloaded within 5000 milliseconds and the definitions service answers 304` reloads as the fresh reload step does, but every definitions request of the reload must be authenticated and answered with `304`.
- `the definition request should include If-None-Match "<etag>"` checks the header of the latest definitions request. `<etag>` is everything between the outer quotes, so it can be a quoted entity tag: `If-None-Match "W/"definitions-v2""` expects `W/"definitions-v2"`.
- `every flag definitions request after the first should have been answered with 304` requires at least two definitions requests, and every one after the first must have got `304`, so a single load does not pass it. After a conditional reload it shows that the SDK kept the definitions it holds instead of downloading them again.

Failures report `definitions_request_missing`, `definitions_request_query` (with each request's values), `definitions_request_if_none_match`, `definitions_request_not_modified` (with each request's status), `local_reload_not_modified`, `flag_event_missing` and `flag_event_property_present` (with the events that have the property).

## Isolation, networks and results

Every case receives a distinct ephemeral mock URL. Retired listeners remain bound until run teardown and reject late requests, so traffic cannot enter a later case. Configure `--mock-bind-host` and `--mock-advertised-host` independently for separate containers. `--allow-private-network` permits an operator-selected adapter DNS/IP address; it does not prove privacy. Use separate network namespaces, an internal network, and no published host ports. Bare IPv6 addresses are accepted and bracketed in constructed URLs.

The CLI writes a report and `<report>.diagnostics.json` with actual calls, traffic, source identities, selection and failures. Each failed case in the diagnostics includes `failure` with its code, message, failing step source and step text. Local and remote flag getter comparisons also include `details` with the public operation, scenario arguments, expected value and actual value or non-value outcome. Flags request field comparisons include the request path, field path, expected value and actual value; present values use `{"kind":"value","value":...}`, while absent fields use `{"kind":"missing"}` and non-value getters retain their SDK outcome (for example `{"kind":"undefined"}`). The outer tag distinguishes JSON null and objects shaped like these markers from missing fields or non-value outcomes. These diagnostic details supplement the strict report without changing its schema or assertion decisions. Consumers can link the failing step to the specs checkout using the clean `distribution.source.commit` and the step's source path/line; `source.revision` is a file-content hash, not a Git commit. Keep CI comments bounded and show only relevant diagnostic fields rather than entire request bodies. Exit 0 requires at least one passed case and no selected failures or infrastructure errors; exit 1 means failed/empty scope; exit 2 means malformed report or CLI/input failure. SDK callers should independently run `posthog-test-harness-v2 check-report --report report.json --profile PROFILE` after execution. It applies the same strict result gate and verifies matching run, profile and case identities in the diagnostics. Missing/malformed artifacts or startup errors cannot pass; callers must also preserve the original process exit and bound their own subprocess/cleanup commands. Keep artifacts outside the repository. Controlled test adapters validate the harness, not SDK conformance. Publication, production caller enablement and v1 retirement are separate release decisions.

## Native remote flag defaults and failures

The omitted-GeoIP migrated case checks the SDK's native privacy default, without
adding configuration. Profiles declaring `flags_geoip_default_disabled` must send
`geoip_disable: true`; undeclared profiles retain the legacy `false` expectation.
Both require an actual boolean field. Existing explicit per-call `true` and
`false` checks remain authoritative in either profile. This follows the canonical
capture contract's client-level GeoIP control and remote-request inheritance;
a shipped enabled default need not change to adopt this harness.

For explicitly `failed: true` fixture records only, `the public flag getter should
return false or no value` accepts strict boolean false, JSON null or native
undefined. The handler verifies the failed marker and that the SDK received the
served body via `/flags?v=4`. It rejects numeric zero, strings, objects, void and
throws. Healthy disabled values and other reader errors retain exact expectations.
This matches canonical `get-feature-flag-result`'s documented scalar no-result
mappings, and the existing YAML runner rule released in 1.31.1. Only the four
failed-reader rows use this assertion; payload expectations do not change.

Local validation of these corrections needs a development distribution built
from the edited authoritative specs checkout with `--allow-dirty`, not the 1.31.1
image: that release bundles older specs commit `674e5977`. Record both dirty source
states and bundle hashes. Merge/review the specs and harness first, update the
immutable release specs pin to the resulting real commit, then follow the normal
approval/build/smoke/publication process before advancing SDK CI image pins. A
local development image is not a new published release.
