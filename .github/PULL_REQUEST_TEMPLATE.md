<!-- Title: short summary, e.g. "fix: keep the alpha channel when Topaz returns a smaller image".
     The GitHub release lists merged PR titles under its notes.
     A PR that bumps the version also adds that version's section to CHANGELOG.md, which becomes the release notes.
     See "Releases" in CONTRIBUTING.md. -->

## What and why



## Checklist

- [ ] `python -m pytest tests --hypothesis-profile=ci` passes
- [ ] `ruff check --select F,E9 __init__.py topaz_api tests .github` passes
- [ ] `node --test tests/*.test.mjs` passes, and the change works in the classic canvas and Nodes 2.0 (if `web/` changed)
- [ ] No API key, job ID or signed URL in the code, tests, workflows or screenshots
- [ ] `pyproject.toml` `version` is unchanged (unless this PR is cutting a release)
