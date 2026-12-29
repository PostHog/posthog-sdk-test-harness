---
pypi/posthog-sdk-test-harness: minor
---

The v2 mock now answers a `/flags?v=4` request for an identity's flag fixtures with a v4 envelope: one record a flag, with the typed `value`, config version 1 and the payload as a JSON string in `metadata.payload`. Other versions keep the `featureFlags` and `featureFlagPayloads` maps. Before, every version got the maps, so an SDK that reads only v4 found no flags in the `evaluate-flags` snapshot cases. This applies to `remote snapshot fixtures are:` and to the other steps that give an identity its remote flags. An identity without fixtures gets an empty v4 envelope.
