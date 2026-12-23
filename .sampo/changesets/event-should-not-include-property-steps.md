---
pypi/posthog-sdk-test-harness: minor
---

Add the v2 Gherkin steps `the enqueued event should not include property "<name>"`, `the enqueued "<event>" event should not include property "<name>"` and `the captured event should not include property "<name>"`. Each passes only when the event's properties have no such key; a key present with a null value fails. The sdk-specs scenarios that check events omit the properties PostHog does not store use them, and so do the unregister, personless identify and exception steps scenarios.
