---
description: Use when a GitHub release should update the existing Tchiko landing page copy, version chips, and feature claims.
---

# Sync the existing landing page to a release

Work only in the existing `landing/` tree. `landing/index.html` is the
canonical page.

1. Read `release.json`, `CHANGELOG.md`, `README.md`, and `docs/LIVE_MODE.md`
   from the workspace. Prefer those sources over memory.
2. Update stale public claims on `landing/index.html`:
   - version chip and footer version
   - `<title>`, meta description, and Open Graph tags
   - hero lead and feature cells that name models, voice, vision, RC, or
     install steps
3. Keep Community vs Pro, GitHub links, and BoopFace assets unless the
   release notes say those changed.
4. If a claim is only in Unreleased notes and this wake is for a published
   tag, use the published tag's changelog section.
5. Leave layout structure intact unless a claim cannot fit without a small
   copy or label change.
