# Contributing

Bug reports, fixes, and improvements are welcome. If you plan a larger change, open an issue first so we can agree on the approach.

## Local setup

Unit tests run without a ComfyUI install (`tests/conftest.py` stubs the ComfyUI modules) and without a Topaz API key. The redirect and image tests use local servers. Nothing calls Topaz.

```bash
python -m venv .venv
# Windows
.venv/Scripts/python -m pip install -r requirements-dev.txt
# Linux / macOS
.venv/bin/python -m pip install -r requirements-dev.txt
```

## Checks

CI runs these checks on every pull request:

```bash
# Unit and property tests (--hypothesis-profile=ci matches CI)
python -m pytest tests --hypothesis-profile=ci

# Python syntax and undefined-name lint
ruff check --select F,E9 __init__.py topaz_api tests .github/scripts

# Frontend ES module syntax
for f in web/*.js; do cp "$f" "/tmp/$(basename "$f" .js).mjs" && node --check "/tmp/$(basename "$f" .js).mjs"; done

# Frontend behavior (Node 22.12+)
node --test tests/*.test.mjs
```

## Node ids

Every node id starts with `TopazAPI`. `web/reports.js` shows the report box only on nodes whose id starts with it, and saved workflows refer to nodes by id, so don't rename an id once it has shipped.

## Pull requests

- Keep PRs focused on one change.
- Don't bump `version` in `pyproject.toml` in feature or fix PRs. Releases are cut separately, because merging a version bump publishes to the Comfy Registry and creates a GitHub release.
- By contributing, you agree that your changes are licensed under GPL-3.0-or-later (see [LICENSE](LICENSE)).

## Releases

A release is its own pull request, titled `chore: release X.Y.Z`. It bumps `version` in `pyproject.toml` and adds a section for that version at the top of [CHANGELOG.md](CHANGELOG.md). A test fails while the version in `pyproject.toml` has no section, so the two always land together; `python .github/scripts/release_notes.py check` runs the same check on its own. Merging publishes to the Comfy Registry and creates the GitHub release ([`.github/workflows/release.yml`](.github/workflows/release.yml)). Its notes are the section, with GitHub's list of merged pull requests folded under it. To correct the notes later, edit the section in a pull request. Once it merges, the release page follows, for the current version only.

Start the section with one plain-text paragraph of at most 500 characters. Lead with the main change and mention anything people have to do. The Comfy Registry shows it as the version's changelog, with only the first two lines in its version list, so leave out Markdown. Publishing sends this paragraph and a link to the GitHub release, and the check fails without it. Later edits update the GitHub release only. To correct a published Registry entry, update its changelog through the Registry API.

Write the section for people updating the pack: what they'll notice and what they have to do. Work from the bodies of the pull requests merged since the last release and `git diff --stat vPREVIOUS..HEAD`. Check the code when a pull request body and the code disagree. Don't copy pull request titles; GitHub's list already has them.

```markdown
## X.Y.Z: A few words on the main change

One short summary paragraph without Markdown.

### Before you update

- What someone updating has to do: replace a node, change a setting, or expect a changed default.
- When there's nothing to do, say so: "Nothing to do. Saved workflows load and run as before."

### New

- **Node Name** does something new. Name the input or model in code font, and say how to use it.

### Fixed

- **Node Name** no longer does the wrong thing.
```

- `### Before you update` is required, and the check fails without it. Leave out New or Fixed when there's nothing to put in it.
- Start each bullet with the node's name in bold. Say what users see, not how the code changed.
- One bullet per node or feature, however many pull requests touched it.
- Leave out fixes for bugs no release had, and changes users don't see, such as tests, CI and refactors.
- The words after the version go into the release title (`vX.Y.Z: ...`), which shows in the release list and in GitHub's notification email.
- Inside a section, use `###` and `####` headings. The next `##` heading ends the section.
