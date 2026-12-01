# Plan

Port the existing macOS STS2 harness to the verified Untapped Companion 3.13.1 and validate a separately opted-in Spiresmith card-reward session with the run-history upload paths blocked.

## Scope

- In: Version-specific preparation and signing validation, existing game/session guards and overlay, restricted reward scoring and quota checks, synthetic and native validation, and a bounded live pilot if authorized and practical.
- Out: Future-card and shop scoring, full history or save uploads, telemetry, a game update, and automatic replacement of the everyday launcher.

## Action items

- [x] Verify official 3.13.1 bundle and production reward/quota requests using static inspection and an offline vendor-code fixture.
- [ ] Checkpoint the implementation plan and pin both supported companion releases without changing the legacy launch selection.
- [ ] Port the patched STS2 reader, target and account guards, network adapter, remembered login, fullscreen overlay, and compatible offline assets to the new signed candidate.
- [ ] Guard the reward-only path with genuine feature access, explicit per-session consent, the verified Steam/profile binding, and strict request schemas. Preserve the gateway’s block on current and historical run uploads and redact vendor request logging.
- [ ] Verify the actual prepared ASAR and reward flow using synthetic data, denial cases, existing repository checks, and native macOS verification. Obtain consent before sending live run context and record any limits on the pilot.
- [ ] Update architecture, controlled-access and launcher documentation and save the branch.

## Open questions

- None.
