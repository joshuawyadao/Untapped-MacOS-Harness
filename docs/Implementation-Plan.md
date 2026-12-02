# Plan

Restore Spiresmith card-preview artwork in the 3.13.1 pilot by packaging public artwork with the private Companion copy.

## Scope

- In: Fix the full card preview and its energy icons, preserve the reward-only connection policy, and record the live reward and asset validation.
- Out: Packaging vendor media in Git, extending gameplay network routes, replacing the active session, and changing the installed launcher.

## Action items

- [x] Reproduce the broken portrait, card layers, and energy icons in the current signed renderer.
- [x] Derive the local asset paths from reviewed public card definitions and the pinned renderer.
- [x] Test the compiled preview's local image lookup and fallback behavior before implementing the fix.
- [x] Package the preview assets at preparation time and wire the renderer to their local URLs.
- [x] Verify the packed candidate, scoring regression, and full history denial. Document the live results and preview limits in the launcher and verification docs.
- [x] Save the artwork fix and validation on `codex/spiresmith-3131`.

## Open questions

- None.
