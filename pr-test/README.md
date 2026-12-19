# Test build: PowerView schedule switches (home-assistant/core #179126)

Temporary custom-component copy of the `hunterdouglas_powerview` integration for
testing [home-assistant/core#179126](https://github.com/home-assistant/core/pull/179126)
on a real Gen2 hub. The blueprint tests also load it from here (see
`blueprints/automation/zooz_zen35_powerview/tests/conftest.py`). Delete this folder
and that loader once #179126 ships in a Home Assistant release.

- Code: the PR head `7aceb637` merged into core `dev` (merge ref `dc212319`), unchanged.
- Added for custom-component loading only: `"version"` in `manifest.json` and
  `translations/en.json` (2026.12.2 strings plus the new `switch.schedule` name).
- Checked against Home Assistant 2026.12.2: the PR's 90 functional tests pass; the
  4 diagnostics snapshot tests differ only by a registry field added on `dev`.
- Upstream code is Apache-2.0, © the Home Assistant authors.

## Install (Terminal & SSH app)

```bash
cd /tmp && rm -rf pvtest && mkdir pvtest && cd pvtest \
  && curl -sL https://codeload.github.com/TheRealPiotrP/HomeAssistant/tar.gz/d3f83df8f90c5b8e2f6fd475a09b486d77cd390e | tar -xz \
  && mkdir -p /config/custom_components \
  && cp -r */pr-test/custom_components/hunterdouglas_powerview /config/custom_components/ \
  && ha core restart
```

## Remove

```bash
rm -rf /config/custom_components/hunterdouglas_powerview && ha core restart
```

Then delete the leftover schedule switch entities (they show as unavailable).
