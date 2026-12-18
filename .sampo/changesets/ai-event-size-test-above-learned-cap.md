---
pypi/posthog-sdk-test-harness: patch
---

Pad the over-ceiling AI event in the `event_size` tests to 12500000 bytes instead of 9 MiB. SDKs that learn the AI event cap from capture start at 12000000 bytes and send a 9 MiB event, so the tests failed them. 12500000 bytes is over that starting cap, with room for 64 KiB of envelope headroom, and over the 8 MiB ceiling of older SDKs, so both pass. It is under 12 MiB, so an SDK that starts at 12 MiB instead of 12000000 bytes fails.
