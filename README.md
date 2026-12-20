# hass-lint

**Home Assistant's documented guidance, checked before merge.**

hass-lint reads your Home Assistant YAML the way Home Assistant does and flags what HA's own docs and core say to change: a template where a native condition does the job, keys HA has renamed or will stop accepting, two names for one key, an entity that doesn't exist. Each finding is one line that names the file, the line and the fix. Official rules quote the Home Assistant doc or core repair they rest on, with the HA version; the unknown-entity rule cites the HA core version it reflects. House rules, such as script routes (A201), are your repo's own policy and say so, and H001/H002 are housekeeping about opt-out comments.

It runs where changes are reviewed: in a pre-commit hook, in CI, or in an AI agent's edit loop, before a bad change reaches a running house. It fills the gap between HA's `check_config`, which checks the schema, and [Spook](https://github.com/frenck/spook), which reports problems at runtime, after the change is live.

Status: experimental. Used in one production home; rules and output may change before 1.0. Issues welcome.

Not affiliated with Home Assistant or the Open Home Foundation.

## Quick start

```bash
pip install hass-lint
cd /path/to/your/config      # the folder with configuration.yaml
hass-lint check
```

```text
hass-lint: no inventory given, so R301 unknown-entity did not run
hass-lint: 1 finding(s)
automations.yaml:6:7 T101 native-first-condition this template only checks one entity's state; use `condition: state`, `entity_id: binary_sensor.porch_motion`, `state: "on"` instead. If binary_sensor.porch_motion is missing, the native step logs a WARNING and counts as false; the template logs nothing. If it must stay a template, add `# hass-lint: ignore[T101] <reason>` on the line above. HA 2026.12 docs: "Use it when no other condition can check what you need" (Template condition) and "If plain YAML can do the job, use that instead" (YAML style guide for HA's documentation examples)
```

The PyPI package and the command are both `hass-lint`. It needs Python 3.12 or later and reads files only: it never connects to Home Assistant.

### As a pre-commit hook

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/jackmcintyre/hass-lint
    rev: v0.4.0
    hooks:
      - id: hass-lint
```

The hook runs when a commit touches YAML, and checks the whole config rather than only the changed files. Includes, declarations and routes span files, so a file-by-file check would miss findings.

### In CI

```bash
hass-lint check --format github
```

`--format github` prints each finding as a GitHub Actions annotation on the finding's file and line.

## Rules

**Official** rules rest on Home Assistant's docs or core. Their messages quote that source with the HA version, except R301, which cites the core behaviour and its version. **House** rules are your repo's own policy and run only when you configure them. **Community** rules come from community guidance; there are none yet. A rule's ideas may also come from the community [`home-assistant-best-practices`](https://github.com/homeassistant-ai/skills) skill (MIT), credited in the source.

| Code | Name | Origin | Runs | Flags | Source |
|---|---|---|---|---|---|
| T101 | native-first-condition | official | by default | A template condition whose whole body checks one entity's state: `is_state(...)` with one state or a list, or `is_state_attr(...)`; `states('<entity>')` or `states.<entity>.state` compared with `==` or `!=` (either way round), or tested `in` or `not in` a list of states; or `states(...)\|float` compared with `<` or `>`. Any of these may be negated with `not`, followed by a `{# comment #}`, or wrapped in `{% if ... %}true{% else %}false{% endif %}` (the `else` is optional). An attribute value that is a number or a boolean stays unquoted in the fix, because the attribute check compares it as written. The message gives the native form and says where the two behave differently. A negated check becomes `condition: not` around a state condition, not a state condition on the other states, because `not` also passes on unavailable and unknown as the template does. The message says what happens if the entity is missing. A state condition on a missing entity stops the run with an error, and so does a `not` around it, so a negated template, or one inside `condition: not`, passes where the native form stops: keep those with an opt-out if the step must fail open. Inside a `not` that holds other conditions, the outcome depends on them, and the message says so. `states(...)|float` with no default raises on unavailable and unknown, where `numeric_state` is quietly false; the message says what that means for the run. Left alone: `>=` and `<=`, `\|int`, `states()` comparisons with `unknown` (what `states()` returns for a missing entity), a state written like a helper id such as `input_select.mode` (the native condition would read that helper's state), and conditions inside `repeat`, where the native form would change behaviour. | [Template condition](https://www.home-assistant.io/conditions/template/): "Use it when no other condition can check what you need"; [YAML style guide](https://contributors.home-assistant.io/writing/reference/yaml/): "If plain YAML can do the job, use that instead" (a style guide for HA's documentation examples) |
| R301 | unknown-entity | official | with an inventory | A literal entity id in a trigger, condition or action target, in a template's state function (`states('x.y')`, `is_state('x.y', ...)`, `states.x.y`) in the YAML or a macro file, or under a dashboard card's entity keys, that is neither in your entity inventory nor declared by the config. An id built at run time (`'sensor.' ~ name`) is not checked. | HA core logs a warning at runtime when an action targets an unknown entity (`homeassistant/helpers/target.py`); Spook reports the same at runtime |
| T102 | conversion-needs-default | official | by default | `float`, `int`, `as_timestamp`, `round` or `strptime` with no default (`\| float`, `\| int(base=16)`, `float(x)`, `as_timestamp(x)`, `\| round(1)`, `strptime(x, fmt)`) in any template, in the YAML or in a macro file, when the value is read from state, directly or through `{% set %}`. Numbers (literals, arithmetic, comparisons, defaulted conversions), guarded conversions and values of unknown origin are left alone. In the YAML, a value from `trigger`, `this` or the automation's or script's variables is known only at run time and is left alone too. | HA docs, [Troubleshooting template errors](https://www.home-assistant.io/docs/templating/errors/): "float got invalid input ... but no default was specified"; the fix it gives is a default, such as `\| float(0)` |
| T103 | states-dot-state | official | by default | `states.<domain>.<object>.state` in any template. | HA docs, [Troubleshooting template errors](https://www.home-assistant.io/docs/templating/errors/), "'None' has no attribute 'state'": "Use `states('sensor.temperature')` instead. The function version returns the text `'unknown'` for missing entities instead of raising an error" |
| T104 | template-mutation | official | by default | A call that changes a list, dictionary or set in place in any template: `.append()`, `.update()`, `.pop()` and the other methods Jinja's immutable sandbox refuses (`extend`, `insert`, `remove`, `popitem`, `clear`, `setdefault`, `sort`, `reverse`, `add`, `discard`, `difference_update`, `symmetric_difference_update`). HA renders templates in that sandbox (core `helpers/template/__init__.py`). | HA docs, [Troubleshooting template errors](https://www.home-assistant.io/docs/templating/errors/), "access to attribute 'append' of 'list' object is unsafe": "Calling `append`, `update`, or `pop` causes this error right away" |
| T105 | macro-import-not-found | official | with a custom_templates folder | `{% from 'x' import ... %}`, `{% import 'x' as ... %}` or `{% include 'x' %}`, in a YAML template or a macro file, naming a file HA does not load from `custom_templates/`: a name without `.jinja`, one that leaves out the subfolder or adds the `custom_templates/` folder, one with no such file, or a file over 5 MiB. The message gives a name that would load. Names come from each config folder's own `custom_templates/`; without a config folder, from the folders named in `templates`. `include ... ignore missing` and names built at run time (`'sub/' ~ x`) are left alone. | HA docs, [Custom templates and macros](https://www.home-assistant.io/docs/templating/custom-templates/): "To import a file, use its full file name, including `.jinja`"; "include the subfolder in the name"; "Home Assistant skips larger files, so importing them fails"; core's loader raises TemplateNotFound for any other name (`helpers/template/__init__.py`) |
| T106 | macro-needs-context | official | with a custom_templates folder | A macro (or the top level of its file) imported without `with context` that reads a variable the YAML template importing it has: the template's own `{% set %}` and `{% for %}` names; the item's `variables:` (a template block's or entity's too), `trigger_variables:` and a script's `fields:` (a trigger's own templates get `this` and `trigger_variables:` in an automation, only `trigger_variables:` in a template block); `trigger` in an automation or a trigger-based template entity; `this` in an automation, a script or any template entity; `repeat` inside a repeat; `wait` in an action sequence. Macros it calls in the same file are followed. Arguments, the macro's own names, the file's top-level `{% set %}`s, names the macro only calls (`now()`, HA's function, even when the importer has a variable `now`) and reads an `is defined` test guards (inside its `{% if %}`/`{% elif %}` branch, the value side of an inline `if`, later in an `and` chain, or the `else` side of `is not defined`) are left alone, as are names the importer does not have. An import that already has `with context` is still reported for a name set after it (a later `{% set %}`, or a loop it is not inside), because Jinja passes the variables when the import runs; the message then says to pass an argument. `{% include %}` sees the variables and is never reported. | HA docs, [Custom templates and macros](https://www.home-assistant.io/docs/templating/custom-templates/): "An imported macro doesn't see the variables of the template that imports it, such as `trigger`, `this`, or variables you set with `{% set %}` ... add `with context` to the import"; where each variable exists: Automation trigger data, Template (`this`), Repeat, Wait |
| K201 | mixed-keys | official | by default | An old key and its new name in the same place: `trigger:` with `triggers:`, `platform:` with `trigger:` in one trigger, `service:` with `action:` in one action. HA refuses to set these up. | HA's validation error "Cannot specify both '…' and '…'"; [Automation YAML, older YAML syntax](https://www.home-assistant.io/docs/automation/yaml/) |
| K202 | legacy-keys | official | when selected | `service:` in an action, `platform:` in a trigger, and singular top-level `trigger:`/`condition:`/`action:`. HA still accepts these and recommends the new names, so this is a style rule. On an older config it fires on nearly every automation, so it is off by default. | [Automation YAML, older YAML syntax](https://www.home-assistant.io/docs/automation/yaml/), quoted verbatim; template blocks: `homeassistant/components/template/config.py` |
| D101 | deprecated-trigger-behavior | official | by default | Trigger `behavior: any` or `last`, renamed `each` and `all`. | HA core repair "Deprecated trigger behavior option in use", removed in HA 2027.1 |
| D102 | deprecated-template-option | official | by default | Template entity options HA has replaced: `attributes:` keys that are now options of their own, weather `*_template` options, light options in mireds. | HA core repairs for each template domain, removed in HA 2027.6.0 |
| D103 | template-actions-need-trigger | official | by default | A `template:` block with `actions:` and no `triggers:`. | HA core repair "Template actions option requires a trigger" |
| Q101 | runtime-data | official | in the custom integrations it checks | With a config flow: `async_setup_entry` in `__init__.py` never sets `entry.runtime_data`, or code keeps data in `hass.data[DOMAIN]`, `hass.data.setdefault(DOMAIN, ...)` or `hass.data.get(DOMAIN)`. As in core, config_flow, const, diagnostics and application_credentials modules, the unload/remove/migrate functions, and deleting (`del`, `.pop`) are left alone, as is a key other than `DOMAIN`. | [runtime-data](https://contributors.home-assistant.io/core/quality-scale/runtime-data/), Quality Scale Bronze; core's hassfest's runtime-data validator; pylint `home-assistant-use-runtime-data` |
| Q102 | action-setup | official | in the custom integrations it checks | An action registered in a top-level `async_setup_entry`, or in a same-module function it calls: `hass.services.async_register`/`register`, `async_register_admin_service`, `async_setup_services`. Entity services are left alone. | [action-setup](https://contributors.home-assistant.io/core/quality-scale/action-setup/), Quality Scale Bronze; core's pylint `home-assistant-service-registered-in-setup-entry` |
| Q103 | unique-config-entry | official | in the custom integrations it checks | With a config flow and no `single_config_entry`: `config_flow.py` calls neither `_async_abort_entries_match` nor both `async_set_unique_id` and `_abort_if_unique_id_configured`. A hand-written duplicate check meets the rule but not this test, so it is a warning: printed, and it does not fail the run. | [unique-config-entry](https://contributors.home-assistant.io/core/quality-scale/unique-config-entry/), Quality Scale Bronze, a warning; core's hassfest's unique-config-entry validator |
| Q104 | test-before-setup | official | in the custom integrations it checks | With a config flow: `async_setup_entry` awaits neither `async_config_entry_first_refresh` nor `async_ensure_token_valid`, and nothing in the integration raises `ConfigEntryNotReady`, `ConfigEntryAuthFailed` or `ConfigEntryError`. `iot_class: calculated` is left alone (the rule's local-calculation exception). | [test-before-setup](https://contributors.home-assistant.io/core/quality-scale/test-before-setup/), Quality Scale Bronze; core's hassfest's test-before-setup validator |
| Q105 | common-modules | official | in the custom integrations it checks | A `DataUpdateCoordinator` subclass outside `coordinator.py`, or a base entity (deriving straight from `Entity`, `CoordinatorEntity`, `RestoreEntity` and the like, and from no platform class) outside `entity.py`. Ancestors are followed through the integration's own classes and import aliases. | [common-modules](https://contributors.home-assistant.io/core/quality-scale/common-modules/), Quality Scale Bronze; core's pylint `home-assistant-enforce-class-module` |
| Q201 | config-entry-unloading | official | in the custom integrations it checks | `__init__.py` has a top-level `async_setup_entry` and no top-level `async def async_unload_entry`. | [config-entry-unloading](https://contributors.home-assistant.io/core/quality-scale/config-entry-unloading/), Quality Scale Silver; core's pylint `home-assistant-missing-config-entry-unloading` |
| Q202 | parallel-updates | official | in the custom integrations it checks | A platform module (`sensor.py`, or `sensor/__init__.py`) that sets up entities and has no module-level `PARALLEL_UPDATES`. | [parallel-updates](https://contributors.home-assistant.io/core/quality-scale/parallel-updates/), Quality Scale Silver; core's pylint `home-assistant-missing-parallel-updates` |
| A201 | route-via-script | house | with `routes` | A call to a service that your repo says must go through a named script, written under `action:` or `service:`. | HA's docs advise putting steps several automations share in a script; which services need a route is your policy |

Which integrations the Q rules check: the ones named in `integrations`, or given as a path to `hass-lint check`, and in a standalone integration repo (`hacs.json` at the root and its integrations under `custom_components/`; with a development `configuration.yaml` too when it also has `pyproject.toml`, `setup.cfg` or `setup.py`) its own, by default. A config folder's `custom_components/` is not checked unless named, because it usually holds third-party (HACS) integrations whose owner cannot fix them. A note names every integration the Q rules leave out, so one added later is never skipped silently.

The Q rules are the [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/) rules for a custom integration, checked the way core checks its own integrations. Core does not run these checks on custom integrations: hassfest skips its Quality Scale plugin for them, and core's pylint plugin targets core's own layout. The scale has no tiers for a custom integration; its rules are "still a good guide" (the scale's tiers page), and every Q message says so. Rules hassfest already enforces on a custom integration (the manifest, `config_flow: true` without `config_flow.py`, translations and service file formats) are left to hassfest. To keep a Q finding, mark the rule `exempt` with a `comment:` in the integration's `quality_scale.yaml`, as core does (an `exempt` with no comment is an H001 finding and suppresses nothing), or put `# hass-lint: ignore[Q202] <reason>` on the line above in the Python file. Only `exempt` entries are read from `quality_scale.yaml`.

The D rules come from a table generated from Home Assistant core (`src/hass_lint/deprecations.py`, built by `tools/gen_deprecations.py`), currently core 2026.12.2. Each HA release regenerates it, rather than a person retyping it.

## Configuration

hass-lint reads `hass-lint.toml` from the current folder, or the file given with `--config`. Every key is optional.

```toml
paths = ["."]                 # config folders or package folders, relative to this file
inventory = "entities.txt"    # turns on R301 (--inventory overrides)
select = ["ALL"]              # ruff-style codes or prefixes; replaces the default set (every rule but K202)
ignore = ["D102"]             # codes or prefixes to switch off
templates = ["custom_templates"]  # folders of .jinja macro files (a config folder brings its own)
dashboards = ["dashboards"]   # YAML dashboards, or storage-mode .storage/lovelace* files
integrations = ["custom_components/my_domain"]  # custom integrations to check, or folders of them (Q rules)

[routes."notify.mobile_app_*"]
via = "script.notify_everyone"
allow = { "packages/notifications/notify_everyone.yaml" = ["notify.mobile_app_*"] }
```

- **select / ignore** work as in ruff: `select = ["K"]` runs K201 and K202 only, and `ignore` then removes codes from what is selected. A code that names no rule is an error, not a silent no-op.
- **inventory** is one entity id per line (`#` comments allowed). One way to make it from a running HA:

  ```bash
  curl -s -H "Authorization: Bearer $HA_TOKEN" http://homeassistant.local:8123/api/states \
    | jq -r '.[].entity_id' | sort > entities.txt
  ```

- **templates / dashboards** add files beyond the YAML config. A config folder (one with `configuration.yaml`) already brings its own: every `.jinja` file under `custom_templates/`, the storage-mode dashboards `.storage/lovelace` and `.storage/lovelace.*`, `ui-lovelace.yaml`, and each file named under `lovelace: dashboards:`. No other `.storage` file is ever read, however it is named (`dashboards`, `templates`, a `lovelace: dashboards:` filename, a symlink), and nor is a secrets file. Each file must also stay inside the folder it was found in: the config folder, or the `templates`/`dashboards` path. The check is on the real path after symlinks, so a `custom_templates` symlinked to a shared folder elsewhere is not read unless you name it: `templates = ["custom_templates"]` lints it, bounded by that folder. A refused file is a note on stderr and is skipped; the rest of the run still counts. A dashboard that does not parse, or a macro file that is not UTF-8, is a note on stderr and is skipped; the other findings still count. Without those files, nothing changes. In a macro file, an opt-out is a Jinja comment: `{# hass-lint: ignore[T102] <reason> #}`.
- **integrations** names the custom integrations the Q rules check: integration folders (each with a `manifest.json`), or folders of them such as `custom_components`. In a config folder it is opt-in: `custom_components/` is left alone unless named, so a third-party integration never fails a run by default. A path given to `hass-lint check` that is an integration or a `custom_components` folder is checked too, and so is a standalone integration repo's own integration. Only an integration's `.py` files, `manifest.json` and `quality_scale.yaml` are read, and only inside the named folder on the real path after symlinks: an integration folder or a file that resolves outside it is refused with a note on stderr, as is a file that cannot be read or parsed. The rest of the run still counts.
- **routes** map a service glob to the script that must be called instead. A route can also be a plain string: `"notify.mobile_app_*" = "script.notify_everyone"`. `allow` maps a file glob to the services that file may still call directly (usually the script itself).

### Opting out of one finding

Put a comment at the end of the line, or on its own line just above it, with a reason:

```yaml
# hass-lint: ignore[T101] must still run if the helper is missing: safety path
- condition: template
  value_template: "{{ not is_state('input_boolean.vacation_mode', 'on') }}"
```

Inside a multi-line template (`>-`, `|`), a YAML comment would be part of the template, so use a Jinja comment on its own line above: `{# hass-lint: ignore[T102] <reason> #}`. The same goes for a macro file.

The reason is required. An ignore without one is itself a finding (`H001 ignore-needs-reason`) and suppresses nothing, and an ignore naming an unknown rule is `H002 ignore-unknown-code`. Only a real YAML comment counts, not the same text inside a string.

## Output and exit codes

Each finding is one line on stdout, `file:line:col CODE name message`, or a GitHub Actions annotation with `--format github`. Notes and the finding count go to stderr.

| Exit | Meaning |
|---|---|
| 0 | No findings |
| 1 | One or more findings (warnings alone, such as Q103, exit 0) |
| 2 | A usage, configuration or read error: one line on stderr, never a traceback |

### Known limits

T101 leaves these alone on purpose:

- `has_value(x)`: the native form (`not` + state unavailable/unknown) errors on a missing entity where the template is false, so it is a different check, not a respelling.
- `iif(...)`: its two- and three-argument forms return arbitrary values, so it cannot be read as a plain condition.
- A test of two entities joined with `or`: the native form is a different shape (an entity list with `match: any`, or `condition: or`), not a one-entity check.
- `states(x) != 'unknown'`: it reads as an existence test, and every `states()` comparison with `unknown` is left alone.

In custom integrations:

- The Q rules follow names only as far as core's own checks do, so they share core's false alarms and misses: an aliased import (`ConfigEntryNotReady as NotReady`, `DOMAIN as D`, an aliased `async_register_admin_service`), `entry.runtime_data` set in a helper, `PARALLEL_UPDATES` imported or set by tuple assignment, and actions registered through another module or a class method.

In macro files and dashboards:

- Only the dashboard keys HA's card docs define for entities are read (`entity`, `entities`, `entity_id`, `camera_image`, `image_entity`, `exclude_entities`), wherever they sit, including inside a custom card. A custom card's other keys (`my_light:`, JavaScript, markdown content) are not, and neither are values under a custom card's template variables (`default:`, `variables:`), which are often deliberately non-existent placeholders.
- In a macro file, R301 reads only ids written whole in a state function or as `states.x.y`, not ids built from parts (`'sensor.' ~ name`).
- T102 flags a conversion only when its value is read from state (`states()`, `states.x.y.state`, `state_attr()`, `.state`, `.attributes`), directly or through `{% set %}` in the same macro. A literal, an arithmetic result or a value already converted with a default is a number and is skipped. A conversion guarded before it runs is skipped, when the guard names the same entity or variable (`has_value(x)` guards `states(x)` for an id held in `x`, and `is_number(v)` guards what `v` was set from): `has_value(x)`, `is_number(x)`, the filter forms `x | is_number`, `x | has_value` and `'sensor.a' | has_value`, `x is number`, `x not in [... 'unavailable' ...]` or `x != 'unavailable'`, in the test of an enclosing `{% if %}`/`{% elif %}`, an inline `... if ...` (with or without `else`), or earlier in the same `and` chain (`has_value('sensor.a') and states('sensor.a') | float > 20`: `and` short-circuits). A guard counts only when it is the test, or one side of a top-level `and` chain in the test: one inside a call (`iif(has_value(x), false, true)`), a list or a string, or compared to anything but true (`has_value(x) == (1 == 2)`, `... is sameas false`) gates nothing. After a guard only `== true`, `is true`, `is sameas true`, `!= false`, `is not false` and `is not sameas false` leave it the test; `has_value(x) == 1`, `has_value(x) | bool` and `iif(has_value(x), true, false)` are reported. A guard covers only the value it tests: `is_number(state_attr('a', 'x'))` guards `state_attr('a', 'x')` and not attribute `y`, not the state and not a value derived from it, and `has_value('a')` or `is_number(states('a'))` guards the state and not the entity's attributes (a missing attribute is none, and `float` of it raises). `state_attr('a', 'd') is not none` does not guard `state_attr('a', 'd')['t'] | float` or `.t`; a guard on the same sub-item does, written `is_number(state_attr('a', 'd')['t'])`, `state_attr('a', 'd')['t'] is number` or `... | is_number`, and `['t']`, `.t` and `.get('t')` are the same sub-item unless the name is a dict method (`items`, `get`, ...). `state_attr('a', 'd')['t'] is not none` is not a guard: a missing key is undefined, not none, so it is true and the read still raises. The same holds for a value held in a variable: after `{% set f = state_attr('a', 'd') %}`, `f is not none` and `is_number(f)` guard `f` but not `f['t'] | float`, `f.t` or `f.get('t')`, which need a guard on that sub-item (`f['t'] is number`); a value set from it (`{% set g = f['t'] %}`) is the same sub-item, and an entity id held in a variable (`state_attr(x, 'd')['t']`) is scoped the same way. A variable's sub-item is read from state only when the variable is set from one attribute (`{% set f = state_attr('a', 'd') %}`): `f` set from `state_attr(...) | default({})`, or from the state, is not followed. Not every guard is safe to run: HA's `is_number` is `float(value)` and raises on a missing key, so `is_number(f['t'])` guards the conversion but raises itself when the key is missing, where `f['t'] is number` does not; `is_number(f.get('t'))` is safe for a missing key but raises when `f` is none. `f is not none` does not guard `f | float` (it is reported, as before). A guard on another entity does not count, nor does a negated one (`not has_value(x)`, `not (has_value(x))`, `is_number(x) == false`, `x | is_number is false`, `... != true`), except that a later `{% elif %}`/`{% else %}` branch runs only when the earlier tests were false, so `{% if not is_number(x) %}...{% else %}{{ x | float }}` and `{% if x in ['unknown', 'unavailable'] %}...{% else %}` are guarded. In a chained inline `A if G1 else B if G2 else C`, G2 guards B only. In a template entity, its `availability` template renders first and the others render only when it is true (core `helpers/event.py`, `has_super_template`), so an availability template written as one `{{ ... }}` test guards its `state` and attributes for what it tests: a test on an entity's state guards reads of that state, and a test on one attribute (`is_number(state_attr('sensor.a', 'x'))`, `state_attr('sensor.a', 'x') is not none`, `state_attr('sensor.a', 'x') != none`) guards reads of that attribute only. `is not none` and `!= none` guard attributes (`state_attr(...)`, `states.x.y.attributes.z`) and are guards in an `{% if %}` or inline `if` test too; a state is never none (`states(x)` is `'unknown'`), so `states(x) is not none` guards nothing, and `is none` and `not (... is not none)` do not guard, though the `{% else %}` of `{% if x is none %}` is guarded. This holds for the `template:` integration and legacy `platform: template` sensors; MQTT's `availability_template` does not gate `value_template` and is not a guard; `availability: "{{ true }}"`, or ids held in a variable, guard nothing. `as_timestamp` and `round` raise the same error as `float` on a value that is not a date or a number (core `helpers/template/extensions/datetime.py:187-194`, `math.py:364-387`), so `as_timestamp(states('sensor.a')) | int` is reported at `as_timestamp`, and its result counts as a number; a state object's `last_changed`, `last_updated` and `last_reported` are datetimes, not state values, and are left alone. Tests joined with `or` guard only what every side guards: `{% if a or has_value(x) %}` guards nothing. A comparison (`(x == 'on') | int`) is a boolean and always converts. A value whose origin T102 cannot see is skipped too: a macro parameter, a loop variable, a namespace value, another macro's output, a `{% set %}...{% endset %}` block, or a top-level `{% set %}` used inside a macro. Two state strings joined with `+` read as arithmetic and are skipped, and `(states(x) or '0') | float` reads as a boolean. A `{% set %}` inside a `{% for %}` loop is not seen after the loop, as in Jinja.
- T105 and T106 need the whole library. Run on a packages folder alone (no config folder, no `templates` folder) they stay quiet, because the macro files are not known; single files named in `templates` are not a whole library either. With a config folder, only its own `custom_templates/` counts, as in HA: a `templates` path beside it adds files to lint, not names to import. A config folder with no `custom_templates/` has no macro files, so every import there is reported, and a note on stderr says so once (a checkout whose macro files are installed on the host by HACS can opt out of T105). A name built at run time (`{% from name import m %}`) and a list include (`{% include ['a.jinja', 'b.jinja'] %}`, which falls back to the next name) are not checked.
- T106 checks imports in YAML templates, not one macro file importing another. It counts every `variables:` and `trigger_variables:` key anywhere in the automation, script or trigger-based template block as the importer's, wherever in the item it is set (a `variables:` under an action's `data:` goes to another script and is not counted). It needs the imported file read: one over 5 MiB, outside the folder, or not UTF-8 is skipped. A name a macro reads only through `caller()` or a `{% call %}` body is not followed.
- T106 does not follow order inside a macro: a name the macro sets anywhere counts as its own, even when it is read before the `{% set %}` (Jinja then reads the importer's value). In the importer it follows only where a name is set relative to the import (before or after it, inside or outside a loop), not branches: a `{% set %}` inside an `{% if %}` counts as set.
- T106 does not split an `is defined` guard inside brackets: `{{ (x is defined and x.id) }}` counts `x` as read. A guard around a call to another macro of the file (`{% if x is defined %}{{ other() }}{% endif %}`) does not cover what that macro reads.
- An `import ... as m` alias stops counting while `{% for %}`, `{% set %}` or a macro parameter binds `m` to something else, but `{% with m = ... %}` and `{% call(m) %}` count as bare uses of the alias (every macro counts), and so does `m` after a `{% macro m() %}` of the same name. A `{% set m %}` inside an `{% if %}` counts as rebinding on every path, and one inside a `{% with %}`, `{% call %}` or `{% filter %}` body counts as lasting after the block (in Jinja it ends there).
- T106 counts only what a trigger's templates see when it is set up (`this` and `trigger_variables:` in an automation, `trigger_variables:` in a template block). A state trigger's `for:` and a trigger's own `variables:` render later with `trigger` too (core `components/homeassistant/triggers/state.py`, `helpers/trigger/__init__.py`); a macro reading `trigger` there is not reported.
- T106's macro analysis uses memory that grows with the square of a call chain's length when the importing template has a variable for every name the chain reads: a synthetic 12,000-macro chain built that way takes about 3.4 GB. Real macro libraries are small, and for a typical importer, with a few variables, memory stays small.
- A guard carried through another variable is not followed: `{% set ok = is_number(x) %}{% if ok %}{{ x | float }}{% endif %}` is reported. Opt out with the reason.
- In an `{% if %}` or inline test, a guard on an entity's state also counts for its attributes (`is_number(states('a'))` guards `state_attr('a', 'x') | float`).
- One guard call that reads both an attribute and the state, such as `is_number(state_attr('a', 'x') or states('a'))`, counts as guarding both.
- `x != none` and `x is not none` guard an attribute (`state_attr('a', 'x')`, `states.a.b.attributes.x`) from 0.8.1, and only that attribute. They rule out only a missing attribute: one that is present but not a number (`'N/A'`) still makes `float`, `int` and `round` raise, the same caveat as `x != 'unavailable'` (for `as_timestamp` it is effectively enough). Only the lowercase `is not none` is read (Jinja has no `is not None` test and `!= NONE` is always true); `!= none` and `!= None` both count. On a state they guard nothing, because a state is never none; on a variable (`{% set v = state_attr('a', 'x') %}{% if v is not none %}`) they are not followed. A `condition: template` that already converts a value does not guard a later conversion of it in a later step: the later one is reported too, though it adds no new failure (the condition is reported on its own). Following it would need flow across steps.
- A test that rules out only one of the missing states counts as a guard: `x != 'unavailable'`, and the `else` of `x == 'unavailable'` or `x in ['unavailable']`, although `'unknown'` would still raise. This matches 0.5.0.
- Not checked yet: a raw state used in arithmetic or an ordering comparison (`states('x') + 5`, `states('x') > 20`), which raises a TypeError (HA docs, Troubleshooting template errors), and the other functions that raise without a default (`log`, `sqrt`, `timestamp_custom`, `strptime`, ...).
- Templates inside the YAML are every string with `{{` or `{%` in the checked YAML, except an automation's, script's or field's `description:` and a blueprint's own `blueprint:` block, which HA does not render (a `description` in an action's `data:` is rendered and checked). A finding points at its line and column in the file, inside block scalars too. A string written with an escape hass-lint cannot map back to the file (such as `\u00e9` in a double-quoted string) is still checked, and its findings point at the string's start.

Recall is measured per rule by `tests/recall/`: run `python tests/recall/report.py`, or see the table in [docs/corpus-2026-12.md](docs/corpus-2026-12.md#recall-080).

## What it reads

A folder with a `configuration.yaml` is read the way Home Assistant reads it: from `configuration.yaml` through `!include`, `!include_dir_list`, `!include_dir_merge_list`, `!include_dir_named` and `!include_dir_merge_named`, and into `homeassistant: packages:`. Only files those reach are checked. The automation and script blueprints in `blueprints/automation/` and `blueprints/script/` are checked too, because HA loads them. Every rule but R301 runs on them, since a blueprint's entities come from `!input`. Other blueprints get a note. `!include /config/...` is read as the config folder, as on HA OS and in the HA container. Any other folder is read as a set of package files.

Secrets are never read. `!secret`, `!input` and `!env_var` stay placeholders, and any file named like `*secrets*.yaml` is skipped unread wherever it is. An include that points outside the config folder, at a file that is not YAML, or at a file missing from the checkout is not read either: it gets a note on stderr, not an error. A parse error reports the file and line but never quotes the line.

## How this was built

hass-lint was largely built by AI agents, working under human direction: a person set the scope, the rules' sources and the bar for each release, and reviewed the results. Before release, it was run on 11 public Home Assistant configs, two of them themselves agent-built. Every finding was triaged against the YAML, and the triage was then audited independently by a separate reviewer. The audit found no false alarms, but it corrected the first report in four places, and each correction is now a fix with a test. Rules added since were re-sampled by hand at 0.8.0: T101 60 of 60 real, T102 57 of 60. The method, numbers and corrections are in [docs/corpus-2026-12.md](docs/corpus-2026-12.md).

## Development

```bash
uv run --no-project --python 3.12 --with pyyaml --with pytest --with jinja2==3.1.6 pytest
```

Tests run in one process. `tests/recall/` plants a known mistake for every rule in each place real configs put it (included, inline, in a package or a blueprint; in choose, if, repeat and scripts), each with a near-miss twin that must stay quiet. `python tests/recall/report.py` prints recall per rule, counting the shapes a rule does not yet cover as misses. Releases are described in [docs/release.md](docs/release.md).

## Licence

Apache-2.0. See [LICENSE](LICENSE).
