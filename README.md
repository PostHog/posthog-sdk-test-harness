# PostHog SDK Test Harness

Language-agnostic test harness for validating PostHog SDK compliance.

## What is This?

This test harness validates that PostHog SDKs correctly implement the PostHog API by:
1. Running a mock PostHog server
2. Exercising your SDK through a simple HTTP adapter
3. Verifying behavior matches the contract defined in [CONTRACT.yaml](CONTRACT.yaml)

## Quick Start

### Using Docker (Recommended)

```bash
# Run tests against your SDK adapter
docker run --rm \
  --network host \
  ghcr.io/posthog/sdk-test-harness:latest \
  run --adapter-url http://localhost:8080
```

### Using in CI/CD

Add to your SDK's `.github/workflows/`:

```yaml
jobs:
  sdk-compliance:
    uses: PostHog/posthog-sdk-test-harness/.github/workflows/test-sdk-action.yml@v1
    with:
      adapter-dockerfile: "tests/adapter/Dockerfile"
      adapter-context: "."
      sdk-type: "server"        # or "client"
      suite: "capture"          # optional; comma/space/newline separated values are supported
      continue-on-error: true    # set false when compliance should block CI
```

The action will run tests, generate reports, and comment on PRs with results.

### Choosing `sdk-type`

`sdk-type` describes the SDK's capture wire format, not where the SDK runs. Do **not** choose it based on frontend/backend, mobile/server, or browser/native labels alone.

- Use `client` for SDKs that send client-style capture payloads to `/e/`, with event data such as `token` and `distinct_id` carried in the event/properties payload.
- Use `server` for SDKs that send server-style capture payloads to `/batch`, with a body shaped like `{ "api_key": "...", "batch": [...] }`.

For example, a mobile SDK that posts `{ "api_key": "...", "batch": [...] }` to `/batch` should use `sdk-type: "server"` for harness filtering.

## Gherkin acceptance tests

For the opt-in v2 runner, see the [Gherkin harness guide](docs/harness-v2.md).
The generated [step catalogue](docs/gherkin-steps.md) documents its registered
phrases, argument kinds, routes, and fixture requirements for test authors and agents.

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         Test Harness                            │
│  Reads CONTRACT.yaml and executes tests                         │
└─────────────────────────────────────────────────────────────────┘
              │                              │
              │ HTTP                         │ HTTP
              ▼                              ▼
┌─────────────────────────┐    ┌─────────────────────────────────┐
│   Mock PostHog Server   │    │       SDK Adapter               │
│  Simulates API          │◄───│  Wraps your SDK                 │
│  Records requests       │    │  Exposes REST API               │
└─────────────────────────┘    └─────────────────────────────────┘
```

## Creating an SDK Adapter

Your adapter is a simple HTTP service that wraps your SDK. It needs these endpoints:

### Required Endpoints

```
GET  /health    - Return SDK name/version and capabilities
POST /init      - Initialize SDK with config
POST /capture   - Capture an event
POST /get_feature_flag - Evaluate a feature flag
POST /flush     - Flush pending events
GET  /state     - Return internal state
POST /reset     - Reset SDK state
```

If your SDK can evaluate flags locally, make `/get_feature_flag` honor `force_remote=true` so the harness can verify remote `/flags` payloads without depending on adapter defaults. `distinct_id` is always a top-level adapter parameter.

### Example (Python)

```python
from flask import Flask, request, jsonify
import posthog

app = Flask(__name__)
client = None

@app.route("/init", methods=["POST"])
def init():
    global client
    data = request.json
    client = posthog.Client(
        api_key=data["api_key"],
        host=data["host"]
    )
    return jsonify({"success": True})

@app.route("/capture", methods=["POST"])
def capture():
    data = request.json
    uuid = client.capture(
        distinct_id=data["distinct_id"],
        event=data["event"]
    )
    return jsonify({"success": True, "uuid": uuid})

# ... implement other endpoints
```

See [ADAPTER_GUIDE.md](ADAPTER_GUIDE.md) for complete implementation details and [examples/minimal_adapter/](examples/minimal_adapter/) for a full example.

## Tests

Tests are defined in [CONTRACT.yaml](CONTRACT.yaml) and organized into suites. Which suites run depends on the `capabilities` your adapter declares in `/health`:

| Suite | Requires | Protocol |
|-------|----------|----------|
| `capture` | `capture_v0` | `POST /batch` |
| `capture_v1` | `capture_v1` | `POST /i/v1/analytics/events` |
| `capture_ai` | `capture_ai_v0` | `POST /i/v0/ai/batch/` |
| `capture_ai_v1` | `capture_ai_v1` | `POST /i/v1/ai/events` |
| `logs` | `logs_v1` | `POST /i/v1/logs`: `captureLog` and `logger` records as OTLP/HTTP JSON, with batching, rate cap and retries. Some tests need one of the other `logs_*` capabilities |
| `feature_flags_v4` | `flags_response_v4` | Mock `POST /flags?v=4` responses from the feature flag rules v2 contract fixtures |
| `feature_flags_local_evaluation` | `feature_flags_local_evaluation_v1` | Local rules from mocked definitions, no `/flags` requests |
| `feature_flags_known_absent` | `feature_flags_local_evaluation_v1` and `feature_flags_known_absent_v1` | Known-absent property keys, locally and in the `/flags` fallback body. Its unusable group key cases also need `feature_flags_unusable_group_key_v1`, and the non-string key cases need `feature_flags_json_group_keys_v1` |
| `feature_flags_unsupported_filter_types` | `feature_flags_local_evaluation_v1` and `feature_flags_unsupported_filter_types_v1` | Unsupported property-filter types (such as `person_metadata`) are inconclusive locally and fall back to `/flags` |
| `feature_flags_device_bucketing` | `feature_flags_local_evaluation_v1` and `feature_flags_device_bucketing_v1` | Flags with `bucketing_identifier: device_id` hash the device id, and a missing or empty device id is inconclusive locally. Its mixed condition cases also need `feature_flags_device_bucketing_mixed_conditions_v1` |
| `feature_flags_definition_polling` | `feature_flags_local_evaluation_v1` and `feature_flags_definition_polling_v1` | The background definitions poll runs every 30 seconds by default, raises an interval below 5 seconds to 5 seconds, and is off when the interval is 0. Slow: it watches the real schedule. Its negative interval case also needs `feature_flags_definition_polling_negative_interval_v1` |
| `feature_flags_local_evaluation_v2` | `feature_flags_local_evaluation_v1` and `feature_flags_local_evaluation_v2` | Definitions requested with `v=2`, and config version 2 flags evaluated locally from the feature flag rules v2 contract: values, payloads, events, dates in the project's timezone and per-flag fallback |

Some individual tests have additional requirements (e.g., `encoding_gzip`, `encoding_zstd`, `event_options`, `event_uuid_override`, `bounded_retries`, `feature_flag_payloads`). See [ADAPTER_GUIDE.md](ADAPTER_GUIDE.md) for the full list.

### Capabilities

Your adapter declares capabilities in its `/health` response:

```json
{
  "sdk_name": "posthog-python",
  "sdk_version": "3.0.0",
  "adapter_version": "1.0.0",
  "capabilities": ["capture_v0", "capture_v1", "capture_ai_v0", "encoding_gzip"]
}
```

The harness skips any suite or test whose `requires` field isn't satisfied by the adapter's capabilities. If `capabilities` is omitted, only tests with no `requires` field will run. A test can also list `excludes`: the harness skips it when the adapter declares any of those capabilities. This lets a capability replace a default assertion, such as `flags_response_v4` replacing the `?v=2` check on `/flags` with a `?v=4` check.

See [CONTRACT.yaml](CONTRACT.yaml) for the complete test specification.

## CLI Usage

```bash
# Run all tests
uv run posthog-test-harness run --adapter-url http://localhost:8080

# Run specific suite
uv run posthog-test-harness run --adapter-url http://localhost:8080 --suite capture

# Generate report
uv run posthog-test-harness run --adapter-url http://localhost:8080 --report report.md

# Run tests in parallel (requires adapter support)
uv run posthog-test-harness run --adapter-url http://localhost:8080 --concurrency 4

# JSON output
uv run posthog-test-harness run --adapter-url http://localhost:8080 --output json

# Run mock server standalone
uv run posthog-test-harness mock-server --port 8081

# Check adapter health
uv run posthog-test-harness health --adapter-url http://localhost:8080
```

## Adding New Tests

Tests are defined in [CONTRACT.yaml](CONTRACT.yaml). To add a test:

```yaml
test_suites:
  capture:
    categories:
      my_new_category:
        tests:
          - name: my_new_test
            steps:
              - action: init
              - action: capture
                params:
                  distinct_id: user1
                  event: test_event
              - action: assert_event_has_field
                params:
                  field: uuid
```

No Python code needed! See [EXTENDING.md](EXTENDING.md) for details on adding custom actions.

## Local Development

```bash
# Clone and install
git clone https://github.com/PostHog/posthog-sdk-test-harness.git
cd posthog-sdk-test-harness
bin/install

# Test the example adapter
bin/test

# Format code
bin/fmt

# Run self-contained tests
uv run pytest

# Also run tests backed by a companion SDK specifications checkout
SDK_V2_SPECS=/path/to/specs uv run pytest
```

### Contributing

When making changes to the test harness, add a [Sampo](https://github.com/bruits/sampo) changeset describing the release before opening your PR:

```bash
sampo add
```

This prompts for the bump type and a release note, and writes a file under `.sampo/changesets/`. Commit that file with your PR.

- **patch** — bug fixes, documentation, internal refactors
- **minor** — new tests, new actions (backwards compatible)
- **major** — breaking changes to `CONTRACT.yaml` or the adapter interface

CI will fail (`Changeset hygiene` check) if you change releasable code without including a changeset.

The actual version bump, changelog entry, tag, and Docker image publish happen in a single gated workflow after a maintainer approves the release in Slack. See [RELEASING.md](RELEASING.md) for the full flow.

## Versioning

Docker images are published with semantic versioning:
- `latest` — most recently approved release
- `1` — latest `v1.x.x` release (only published once the major is non-zero)
- `1.0` — latest `v1.0.x` release
- `1.0.0` — specific version

All tags only move when a maintainer approves a release through the gated workflow — there is no automatic publish on every push to `main`.

Pin to a specific version in your CI for stability:
```yaml
test-harness-version: "1.0"  # Recommended: pin to major.minor
```

## Harness v2 development

The opt-in `posthog-test-harness-v2` command executes Gherkin through a compact
HTTP adapter using public SDK operations and observed mock traffic. SDK repositories
own their native adapters, builds and compliance callers. Existing v1 commands remain
available. See the [v2 interface and operating guide](docs/harness-v2.md) and
[self-contained distribution instructions](docs/harness-v2-distribution.md).

## Documentation

- [ADAPTER_GUIDE.md](ADAPTER_GUIDE.md) - Complete guide to implementing adapters
- [EXTENDING.md](EXTENDING.md) - How to add new tests and actions
- [Harness v2](docs/harness-v2.md) - Feature selection, adapter contract, isolation and reporting
- [CONTRACT.yaml](CONTRACT.yaml) - Main contract (references modular contracts)
- [Feature Flag Rules v2](contracts/feature_flag_rules_v2/README.md) - Versioned config, definitions, response and event schemas, fixtures, and evaluation corpus
- [contracts/](contracts/) - Modular contract definitions:
  - `adapter_actions.yaml` - Actions that call the adapter
  - `test_actions.yaml` - Test harness actions (assertions, etc.)
  - `capture_tests.yaml` - Capture V0 test suite
  - `capture_analytics_v1_tests.yaml` - Capture V1 test suite
  - `capture_ai_tests.yaml` - Dedicated AI capture endpoint test suite
- [examples/minimal_adapter/](examples/minimal_adapter/) - Working example

## License

MIT - see [LICENSE](LICENSE)

### Opt-in local feature flag evaluation

Adapters may explicitly advertise `feature_flags_local_evaluation_v1` to enable
local-rule compliance tests for **both** property matching versions 1 and 2.
No existing adapter or default health response opts in automatically; remote
fixtures and requests remain unchanged. See [the optional adapter protocol](ADAPTER_GUIDE.md#optional-local-feature-flag-evaluation-protocol-v1)
for privileged definitions loading, bounded readiness/reload and local-only
result requirements.

Adapters that also advertise `feature_flags_known_absent_v1` run the
`feature_flags_known_absent` suite: `/get_feature_flag` passes
`person_property_keys_known_absent` and `group_property_keys_known_absent` to
the SDK and honors `allow_remote_fallback` (the SDK's default local-then-`/flags`
getter), and the harness checks local results for listed keys and the matching `/flags`
fallback body fields. SDKs test the 1000-key limit themselves. See [the known-absent protocol](ADAPTER_GUIDE.md#optional-known-absent-property-keys-protocol-v1).

Adapters that also advertise `feature_flags_unusable_group_key_v1` run the
suite's `unusable_group_key` cases: a group flag evaluated without a usable
group key resolves to `false` locally with no `/flags` request. Adding
`feature_flags_json_group_keys_v1` also sends JSON `null`, `true`, `[]` and `{}`
as group keys. See [Unusable group keys](ADAPTER_GUIDE.md#unusable-group-keys).

Adapters that also advertise `feature_flags_unsupported_filter_types_v1` run the
`feature_flags_unsupported_filter_types` suite: a property filter type other
than `person`, `group`, `cohort` or `flag`, such as a cohort's `person_metadata`
filter on `created_at`, must stay inconclusive locally and fall back to
`/flags` through `allow_remote_fallback`. Adapters that also advertise
`feature_flags_unresolved_reasons_v1` return the SDK's `unresolved_reason`, and
three more cases check that it is `unsupported_definition`. See [the unsupported filter types protocol](ADAPTER_GUIDE.md#optional-unsupported-property-filter-types-protocol-v1).

Adapters that also advertise `feature_flags_device_bucketing_v1` pass a
`device_id` on `/get_feature_flag` and run the `feature_flags_device_bucketing`
suite. See [the device-id bucketing protocol](ADAPTER_GUIDE.md#optional-device-id-bucketing-protocol-v1).

Adapters that advertise `feature_flags_local_evaluation_v2` run the
`feature_flags_local_evaluation_v2` suite: the SDK requests the definitions feed
with `v=2`, also on a conditional reload, and evaluates config version 2 flags
locally. The suite serves the rules v2 contract's mixed definitions feed and its
corpus cases, and checks local values of every return type, both events with
`locally_evaluated` true, no `/flags` request for a supported flag, and a
per-flag fallback in auto mode with no value in local-only mode. See [local evaluation of config version 2 flags](ADAPTER_GUIDE.md#optional-local-evaluation-of-config-version-2-flags).
