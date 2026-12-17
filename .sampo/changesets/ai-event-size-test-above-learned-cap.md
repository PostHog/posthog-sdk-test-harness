---
pypi/posthog-sdk-test-harness: patch
---

Pad the over-ceiling AI event in the `event_size` tests to 13000000 bytes instead of 9 MiB. SDKs that learn the AI event cap from capture start at 12000000 bytes and send a 9 MiB event, so the tests failed them. 13000000 bytes is over both that starting cap and the 8 MiB ceiling of older SDKs, so both pass.
