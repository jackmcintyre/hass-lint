# Changelog

## 0.7.0

- Templates inside the YAML: every template string in the checked YAML (value templates, template conditions and triggers, action data, variables, template entities) is now scanned like a macro file. T102 conversion-needs-default runs there, and R301 unknown-entity checks the ids written in their state functions. A value from `trigger`, `this` or the automation's or script's variables is known only at run time and is not reported. Findings point at the line and column inside the YAML, inside `>-` and `|` blocks too.
- T102 sees more guards, in macro files too: the filter forms `x | is_number` and `x | has_value`, an inline `A if G` with no `else`, an inline `if` whose value holds a call's brackets, and the later branches of an `{% if not G %}`. `as_timestamp(states(...)) | int` is reported at `as_timestamp`, whose missing default is what raises; `last_changed`, `last_updated` and `last_reported` are not state values. Each change only removes false alarms.
- T102 after review: `as_timestamp` and `round` with no default are conversions too, as the HA docs list them (`as_timestamp(states(x)) | int(0)`, `(as_timestamp(states(x)) + 5) | int`, `states(x) | as_timestamp | int` and `states(x) | round(1)` are reported). A template entity's `availability` test guards its state and attributes for the entities it names. Fixed: a later test in a chained inline `if` no longer guards an earlier value; `is_number(x) == false` and `x | is_number is false` are negations; a local `{% set cur_state = ... %}` is read from state, not skipped as a run-time value; `'sensor.a' | has_value` is a guard; a `description` in an action's `data:` is checked; the `else` of `{% if x == 'unavailable' %}` and of `{% if x in [...] %}` is guarded.
- T103 states-dot-state: `states.x.y.state` in any template; use `states('x.y')` (HA docs, Troubleshooting template errors).
- T104 template-mutation: `.append()`, `.update()`, `.pop()` and the other in-place changes HA's template sandbox refuses.
- Opt-out inside a multi-line YAML template: a Jinja comment, `{# hass-lint: ignore[T102] <reason> #}`, on its own line above.

## 0.6.0

- Custom integrations: seven [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/) rules, checked the way core checks its own integrations. Bronze: Q101 runtime-data, Q102 action-setup, Q103 unique-config-entry (a warning), Q104 test-before-setup, Q105 common-modules. Silver: Q201 config-entry-unloading, Q202 parallel-updates. The scale is a guide for custom integrations, and every message says so.
- **Opt-in in a config folder.** The Q rules check only the integrations named in the new `integrations` key (or given as a path). A config folder's `custom_components/` is not checked unless named, so upgrading never fails a run on third-party (HACS) code; a note names each integration left out and how to check it. A standalone integration repo (`hacs.json` at the root, its integrations under `custom_components/`; with a development `configuration.yaml` too when it also has `pyproject.toml`, `setup.cfg` or `setup.py`) is checked by default.
- Opt-outs: `exempt` with a `comment:` in the integration's `quality_scale.yaml`, or `# hass-lint: ignore[Qxxx] <reason>` in Python.
- Warnings: a warning (Q103) is printed, as `::warning` with `--format github`, and does not fail the run on its own.
