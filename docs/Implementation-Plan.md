# Plan

Install the verified Spiresmith Companion behind the everyday macOS launcher and supervise it for the lifetime of the game.

## Scope

- In: Durable selection of the signed 3.13.1 copy and offline previews, native game-lifetime launch, remembered login and an explicit Spiresmith setting, scoped network verification, safe app replacement and rollback, and the final live verification notes.
- Out: Run-history uploads, future-card or shop requests, changing the bounded test command, changing account entitlements, and launching the stock game directly from Steam.

## Action items

- [x] Implement durable signed Companion staging and bind the signed native launcher to its manifest.
- [x] Connect the desktop worker to the verified selection under its existing lock and game-lifetime supervision.
- [x] Enable Spiresmith by default in the selected desktop launcher and preserve the user's vendor setting on later sessions.
- [x] Cover selection, duration, stop behavior, settings, and upload denial with focused and native checks.
- [x] After normal game and Steam exit, install and verify the new launcher at its usual path with the previous build retained for rollback.
- [x] Record validation and operating instructions, then save the branch.
- [x] Record the observed post-cutoff scores and final gateway totals in `docs/Verification.md`.
- [x] Check the notes against the retained session summary and run the repository documentation checks. This follow-up only records observations, so the existing runtime tests cover the behavior.
- [ ] Give the signed Spiresmith copy a documented staging command that holds the existing desktop session lock. Test that the command stages the expected copy and releases the lock on failure.
- [ ] Refresh due quota when a verified card reward opens after a timer fired between rewards. Keep request eligibility, backoff, and in-flight deduplication. Test the stale-quota transition with synthetic state.
- [ ] Re-run current-head checks and review feedback before marking the pull request ready.

## Open questions

- None.
