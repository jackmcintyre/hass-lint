# Changelog

## 0.6.0

- Custom integrations: seven [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/) rules, checked the way core checks its own integrations. Bronze: Q101 runtime-data, Q102 action-setup, Q103 unique-config-entry (a warning), Q104 test-before-setup, Q105 common-modules. Silver: Q201 config-entry-unloading, Q202 parallel-updates. The scale is a guide for custom integrations, and every message says so.
- **Opt-in in a config folder.** The Q rules check only the integrations named in the new `integrations` key (or given as a path). A config folder's `custom_components/` is not checked unless named, so upgrading never fails a run on third-party (HACS) code; a note names each integration left out and how to check it. A standalone integration repo (`hacs.json` at the root, its integrations under `custom_components/`; with a development `configuration.yaml` too when it also has `pyproject.toml`, `setup.cfg` or `setup.py`) is checked by default.
- Opt-outs: `exempt` with a `comment:` in the integration's `quality_scale.yaml`, or `# hass-lint: ignore[Qxxx] <reason>` in Python.
- Warnings: a warning (Q103) is printed, as `::warning` with `--format github`, and does not fail the run on its own.
