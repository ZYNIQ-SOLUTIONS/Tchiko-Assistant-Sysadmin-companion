id: S10
depends_on: [S01]
# S10: Landing site canonicalization (vertical)

**Acceptance criteria:** AC-013
**Journeys:** J-07
**Layers:** landing static site · root index.html · netlify/pages publish · asset links

## Context (read only these)
- 05-frontend-and-ui.md, 07-completeness-gaps.md (Duplicate landing)
- `landing/`, `index.html` (repo root), `netlify.toml`, `.github/workflows/pages.yml`

## Tasks
- [x] Make `landing/` canonical marketing site; remove duplicate root `index.html` or replace with redirect stub to `landing/` without broken relative assets (`AC-013`)
- [x] Verify `netlify.toml` publish dir and GitHub Pages workflow still deploy `landing/`
- [x] Add lightweight check in `scripts/e2e_verify.sh` or unittest: root redirect/HTML references valid `landing/` assets
- [x] Update any README/links pointing at old root `index.html`

## Verification
- `python3 -m http.server` smoke in `landing/` (manual) or static link checker script
- `bash scripts/e2e_verify.sh` landing stage (when added in S13)

## Definition of Done
All tasks ticked, AC-013 pass, no duplicate drift, review APPROVE.