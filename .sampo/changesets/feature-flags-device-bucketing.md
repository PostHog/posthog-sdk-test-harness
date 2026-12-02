---
pypi/posthog-sdk-test-harness: minor
---

Add the opt-in `feature_flags_device_bucketing` suite for adapters that declare both `feature_flags_local_evaluation_v1` and `feature_flags_device_bucketing_v1`. It covers the sdk-specs rules for flags with `bucketing_identifier: device_id`: the device id decides the rollout and the variant, and a group flag keeps hashing the group key. Without a device id, or with an empty one, the flag is inconclusive locally and the default getter falls back to `/flags`, instead of hashing the distinct id or `""`. Cases where a group condition still matches without a device id also need `feature_flags_device_bucketing_mixed_conditions_v1`, and two cases that check the `missing_context` unresolved reason need `feature_flags_unresolved_reasons_v1`. `/get_feature_flag` gains an optional `device_id` param, sent only by this suite.
