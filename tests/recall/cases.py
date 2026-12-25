"""Planted mistakes for the recall suite (#2): one known violation per case, each with a
near-miss twin that must not be flagged.

A case is (rule, kind, shape, bad, twin). `bad` and `twin` are YAML for one item of the given
kind, written as a list item ("- ...") with no indent. The harness (harness.py) plants each one
in every place real configs put that kind of item, so one case is many checks.

Kinds and where they are planted:
- condition: a conditions list item. Planted in automation conditions, an `and`, choose, if, a
  condition step, a repeat's sequence and a script, in an automation that is included, inline,
  in a package, in a blueprint or in a lone blueprint file. A bare template string is a condition but not a step, so a
  case marked `step=False` skips the places that need a step.
- action: an action step, planted in automation actions, choose, if/then, a repeat's sequence,
  parallel and a script, and the same containers.
- trigger: an automation trigger, a wait_for_trigger and a trigger-based template block.
- automation: the keys of one automation (no leading "- "), planted as an automation and as a
  blueprint's body.
- template: one item of a `template:` list.
- import: one template string that imports from custom_templates/ (harness.MACRO_LIBRARY), planted as
  action data, a template condition, a template entity's state, a script's variables, in a package and
  in a macro file that imports. Lines after `### <file>` add files.

- reload: a whole YAML document with a `template:` and an `automation:` key (S101, S102, S105), planted inline in
  configuration.yaml, in one package, split into two included files and split across two packages.

`quiet` names places where the rule must stay silent by design, even on `bad`: T101 skips a
repeat's while/until, and R301 skips blueprints (their ids come from `!input`).

GAPS are shapes a rule is meant to cover but does not yet (none since #3). They are planted and expected NOT to
be flagged, so the recall figure counts them as misses instead of hiding them; fixing one means
moving it into CASES.

Entity names are generic on purpose: this repo is public.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Case:
    rule: str
    kind: str
    shape: str
    bad: str
    twin: str
    step: bool = True  # also valid as an action step
    quiet: tuple[str, ...] = field(default_factory=tuple)


def cond(body: str) -> str:
    return f"- condition: template\n  value_template: {body}\n"


T101_QUIET = ("repeat_while", "repeat_until")

CASES = [
    # --- T101 native-first-condition ----------------------------------------------------
    Case("T101", "condition", "is_state", cond("\"{{ is_state('light.recall_a', 'on') }}\""),
         cond("\"{{ is_state('light.recall_a', 'on') and is_state('light.recall_b', 'on') }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "not is_state", cond("\"{{ not is_state('input_boolean.recall_flag', 'on') }}\""),
         cond("\"{{ not is_state('input_boolean.recall_flag', 'on') or is_state('light.recall_b', 'on') }}\""),
         quiet=T101_QUIET),
    Case("T101", "condition", "states() ==", cond("\"{{ states('light.recall_a') == 'on' }}\""),
         cond("\"{{ states('light.recall_a') == 'unknown' }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "states() !=", cond("\"{{ states('light.recall_a') != 'on' }}\""),
         cond("\"{{ states('light.recall_a') != 'unknown' }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "states() in [...]",
         cond("\"{{ states('alarm_control_panel.recall_alarm') in ['armed_home', 'armed_away'] }}\""),
         cond("\"{{ states('alarm_control_panel.recall_alarm') in ['armed_home', 'unknown'] }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "states() not in [...]",
         cond("\"{{ states('alarm_control_panel.recall_alarm') not in ['armed_home', 'armed_away'] }}\""),
         cond("\"{{ states('alarm_control_panel.recall_alarm') not in [some_list] }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "float <", cond("\"{{ states('sensor.recall_power') | float < 100 }}\""),
         cond("\"{{ states('sensor.recall_power') | float <= 100 }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "float(0) >", cond("\"{{ states('sensor.recall_power') | float(0) > 100 }}\""),
         cond("\"{{ states('sensor.recall_power') | int > 100 }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "multi-line >-",
         "- condition: template\n  value_template: >-\n    {{ not is_state('input_boolean.recall_flag',\n                    'on') }}\n",
         "- condition: template\n  value_template: >-\n    {{ not is_state('input_boolean.recall_flag', 'on')\n       or is_state('light.recall_b', 'on') }}\n",
         quiet=T101_QUIET),
    Case("T101", "condition", "multi-line |",
         "- condition: template\n  value_template: |\n    {{ states('light.recall_a') != 'on' }}\n",
         "- condition: template\n  value_template: |\n    {{ states.light.recall_a.last_changed < states.light.recall_b.last_changed }}\n",
         quiet=T101_QUIET),
    Case("T101", "condition", "whitespace control {{- -}}", cond("\"{{- is_state('light.recall_a', 'on') -}}\""),
         cond("\"{{- is_state_attr('light.recall_a', 'brightness', level) -}}\""), quiet=T101_QUIET),
    Case("T101", "condition", "shorthand condition: \"{{ }}\"",
         "- condition: \"{{ is_state('light.recall_a', 'on') }}\"\n",
         "- condition: \"{{ is_state('light.recall_a', 'on') or is_state('light.recall_b', 'on') }}\"\n",
         quiet=T101_QUIET),
    Case("T101", "condition", "shorthand bare string", "- \"{{ states('light.recall_a') == 'on' }}\"\n",
         "- \"{{ states('light.recall_a') == states('light.recall_b') }}\"\n", step=False, quiet=T101_QUIET),
    # --- R301 unknown-entity ------------------------------------------------------------
    Case("R301", "condition", "state condition",
         "- condition: state\n  entity_id: light.recall_missing\n  state: \"on\"\n",
         "- condition: state\n  entity_id: light.recall_a\n  state: \"on\"\n", quiet=("blueprint",)),
    Case("R301", "action", "action target",
         "- action: light.turn_on\n  target:\n    entity_id: light.recall_missing\n",
         "- action: light.turn_on\n  target:\n    entity_id: light.recall_a\n", quiet=("blueprint",)),
    Case("R301", "action", "entity_id in data",
         "- action: light.turn_on\n  data:\n    entity_id: light.recall_missing\n",
         "- action: light.turn_on\n  data:\n    entity_id: \"{{ 'light.recall_' ~ 'missing' }}\"\n", quiet=("blueprint",)),
    Case("R301", "trigger", "state trigger",
         "- trigger: state\n  entity_id: light.recall_missing\n",
         "- trigger: state\n  entity_id: light.recall_b\n", quiet=("blueprint",)),
    # --- K201 mixed-keys ----------------------------------------------------------------
    Case("K201", "action", "service with action",
         "- action: light.turn_on\n  service: light.turn_off\n  target:\n    entity_id: light.recall_a\n",
         "- action: light.turn_off\n  target:\n    entity_id: light.recall_a\n"),
    Case("K201", "trigger", "platform with trigger",
         "- trigger: state\n  platform: state\n  entity_id: light.recall_b\n",
         "- trigger: state\n  entity_id: light.recall_b\n"),
    Case("K201", "automation", "trigger with triggers",
         "trigger:\n  - trigger: state\n    entity_id: light.recall_a\ntriggers:\n  - trigger: state\n    entity_id: light.recall_b\nactions:\n  - action: light.turn_on\n    target:\n      entity_id: light.recall_a\n",
         "triggers:\n  - trigger: state\n    entity_id: light.recall_a\n  - trigger: state\n    entity_id: light.recall_b\nactions:\n  - action: light.turn_on\n    target:\n      entity_id: light.recall_a\n"),
    # --- K202 legacy-keys ---------------------------------------------------------------
    Case("K202", "action", "service:", "- service: light.turn_on\n  target:\n    entity_id: light.recall_a\n",
         "- action: light.turn_on\n  target:\n    entity_id: light.recall_a\n"),
    Case("K202", "trigger", "platform:", "- platform: state\n  entity_id: light.recall_b\n",
         "- trigger: state\n  entity_id: light.recall_b\n"),
    Case("K202", "automation", "singular top-level keys",
         "trigger:\n  - trigger: state\n    entity_id: light.recall_a\naction:\n  - action: light.turn_on\n    target:\n      entity_id: light.recall_a\n",
         "triggers:\n  - trigger: state\n    entity_id: light.recall_a\nactions:\n  - action: light.turn_on\n    target:\n      entity_id: light.recall_a\n"),
    Case("K202", "template", "trigger: in a template block",
         "- trigger:\n    - trigger: time_pattern\n      minutes: /5\n  sensor:\n    - name: Recall K202\n      state: \"{{ 1 }}\"\n",
         "- triggers:\n    - trigger: time_pattern\n      minutes: /5\n  sensor:\n    - name: Recall K202\n      state: \"{{ 1 }}\"\n"),
    # --- D101 deprecated-trigger-behavior -------------------------------------------------
    Case("D101", "trigger", "behavior: any",
         "- trigger: light.turned_on\n  target:\n    entity_id: light.recall_a\n  options:\n    behavior: any\n",
         "- trigger: light.turned_on\n  target:\n    entity_id: light.recall_a\n  options:\n    behavior: each\n"),
    Case("D101", "trigger", "behavior: last",
         "- trigger: light.turned_on\n  target:\n    entity_id: light.recall_a\n  options:\n    behavior: last\n",
         "- trigger: light.turned_on\n  target:\n    entity_id: light.recall_a\n  options:\n    behavior: all\n"),
    # --- D102 deprecated-template-option ----------------------------------------------------
    Case("D102", "template", "attribute that is now an option",
         "- sensor:\n    - name: Recall power\n      state: \"{{ 1 }}\"\n      attributes:\n        device_class: power\n",
         "- sensor:\n    - name: Recall power\n      state: \"{{ 1 }}\"\n      device_class: power\n      attributes:\n        note: kept\n"),
    Case("D102", "template", "weather *_template option",
         "- weather:\n    - name: Recall weather\n      condition_template: \"{{ 'sunny' }}\"\n      temperature: \"{{ 20 }}\"\n",
         "- weather:\n    - name: Recall weather\n      condition: \"{{ 'sunny' }}\"\n      temperature: \"{{ 20 }}\"\n"),
    Case("D102", "template", "light temperature in mireds",
         "- light:\n    - name: Recall lamp\n      temperature: \"{{ 300 }}\"\n",
         "- light:\n    - name: Recall lamp\n      level: \"{{ 128 }}\"\n"),
    # --- D104 incomplete-template-options ---------------------------------------------------
    Case("D104", "template", "light option without its action",
         "- light:\n    - name: Recall D104\n      level: \"{{ 1 }}\"\n      turn_on: []\n      turn_off: []\n",
         "- light:\n    - name: Recall D104\n      level: \"{{ 1 }}\"\n      set_level: []\n      turn_on: []\n      turn_off: []\n"),
    Case("D104", "template", "cover tilt without its action",
         "- cover:\n    - name: Recall D104\n      open_cover: []\n      close_cover: []\n      tilt: \"{{ 1 }}\"\n",
         "- cover:\n    - name: Recall D104\n      open_cover: []\n      close_cover: []\n      set_cover_tilt_position: []\n"),
    Case("D104", "template", "fan preset mode with an empty list",
         "- fan:\n    - name: Recall D104\n      preset_mode: \"{{ 'a' }}\"\n      preset_modes: []\n      set_preset_mode: []\n      turn_on: []\n      turn_off: []\n",
         "- fan:\n    - name: Recall D104\n      preset_mode: \"{{ 'a' }}\"\n      preset_modes: [a]\n      set_preset_mode: []\n      turn_on: []\n      turn_off: []\n"),
    Case("D104", "template", "vacuum fan speeds without the action",
         "- triggers:\n    - trigger: time_pattern\n      minutes: /5\n  vacuum:\n    - name: Recall D104\n      fan_speeds: [a]\n      start: []\n",
         "- triggers:\n    - trigger: time_pattern\n      minutes: /5\n  vacuum:\n    - name: Recall D104\n      fan_speeds: []\n      start: []\n"),
    # --- D105 reload-config-entry-by-target ------------------------------------------------
    Case("D105", "action", "a target:",
         "- action: homeassistant.reload_config_entry\n  target:\n    entity_id: light.recall_a\n",
         "- action: homeassistant.reload_config_entry\n  data:\n    entry_id: abc\n"),
    Case("D105", "action", "a target id under data:",
         "- action: homeassistant.reload_config_entry\n  data:\n    device_id: d1\n",
         "- action: homeassistant.reload_config_entry\n  data:\n    entry_id: abc\n    device_id: none\n"),
    Case("D105", "action", "entity_id beside service:",
         "- service: homeassistant.reload_config_entry\n  entity_id: light.recall_a\n",
         "- service: homeassistant.reload_all\n  entity_id: light.recall_a\n"),
    Case("D105", "action", "entry_id beside a target, against an empty one",
         "- action: homeassistant.reload_config_entry\n  data:\n    entry_id: abc\n  target:\n    area_id: kitchen\n",
         "- action: homeassistant.reload_config_entry\n  data:\n    entry_id: abc\n  target:\n    area_id: []\n"),
    Case("D105", "action", "a templated target with no entry_id",
         "- action: homeassistant.reload_config_entry\n  target:\n    entity_id: \"{{ 'light.recall_a' }}\"\n",
         "- action: homeassistant.reload_config_entry\n  data:\n    entry_id: abc\n  target:\n    entity_id: \"{{ x }}\"\n"),
    Case("D105", "action", "a step a template enables, against a disabled one",
         "- enabled: \"{{ true }}\"\n  action: homeassistant.reload_config_entry\n  entity_id: light.recall_a\n",
         "- enabled: false\n  action: homeassistant.reload_config_entry\n  entity_id: light.recall_a\n"),
    Case("D105", "card", "a tap action with a target",
         "- type: button\n  tap_action:\n    action: perform-action\n    perform_action: homeassistant.reload_config_entry\n    target:\n      entity_id: light.recall_a\n",
         "- type: button\n  tap_action:\n    action: perform-action\n    perform_action: homeassistant.reload_config_entry\n    data:\n      entry_id: abc\n"),
    Case("D105", "card", "call-service with service_data:",
         "- type: button\n  hold_action:\n    action: call-service\n    service: homeassistant.reload_config_entry\n    service_data:\n      entity_id: light.recall_a\n",
         "- type: button\n  hold_action:\n    action: call-service\n    service: homeassistant.reload_config_entry\n    service_data:\n      entry_id: abc\n"),
    # --- D103 template-actions-need-trigger -------------------------------------------------
    Case("D103", "template", "actions with no triggers",
         "- actions:\n    - action: light.turn_on\n      target:\n        entity_id: light.recall_a\n  sensor:\n    - name: Recall D103\n      state: \"{{ 1 }}\"\n",
         "- triggers:\n    - trigger: time_pattern\n      minutes: /5\n  actions:\n    - action: light.turn_on\n      target:\n        entity_id: light.recall_a\n  sensor:\n    - name: Recall D103\n      state: \"{{ 1 }}\"\n"),
    # --- A201 route-via-script (house; routes in the harness's hass-lint.toml) -------------
    Case("A201", "action", "routed service called directly",
         "- action: notify.mobile_app_recall\n  data:\n    message: hi\n",
         "- action: script.notify_everyone\n  data:\n    message: hi\n"),
    Case("A201", "action", "routed service under service:",
         "- service: notify.mobile_app_recall\n  data:\n    message: hi\n",
         "- service: notify.persistent_notification\n  data:\n    message: hi\n"),
    # --- R303 unknown-action (the list in the harness's actions.txt) -------------------------
    Case("R303", "action", "a misspelt action", "- action: light.turn_onn\n", "- action: Light.Turn_On\n"),
    Case("R303", "action", "a gone notify action under service:",
         "- service: notify.mobile_app_old\n  data:\n    message: hi\n",
         "- service: notify.mobile_app_recall\n  data:\n    message: hi\n"),
    Case("R303", "action", "gone, with continue_on_error",
         "- action: notify.gone\n  continue_on_error: true\n",
         "- action: \"{{ 'notify.gone' }}\"\n  continue_on_error: true\n"),
    Case("R303", "action", "a script neither the list nor the config has",
         "- action: script.recall_missing\n", "- action: script.turn_on\n  target:\n    entity_id: script.recall_s\n"),
    Case("R303", "action", "a step a template enables, against a disabled one",
         "- enabled: \"{{ is_state('light.recall_a', 'on') }}\"\n  action: notify.gone\n", "- enabled: false\n  action: notify.gone\n"),
    Case("R303", "action", "inside a parallel block, against one in a disabled block",
         "- parallel:\n    - action: notify.gone\n", "- enabled: false\n  parallel:\n    - action: notify.gone\n"),
    Case("R303", "card", "a tap action that performs a gone action",
         "- type: button\n  tap_action:\n    action: perform-action\n    perform_action: script.recall_missing\n",
         "- type: button\n  tap_action:\n    action: navigate\n    navigation_path: /x\n    perform_action: script.recall_missing\n"),
    Case("R303", "card", "call-service with service:",
         "- type: button\n  hold_action:\n    action: call-service\n    service: light.turn_onn\n",
         "- type: button\n  hold_action:\n    action: call-service\n    service: light.turn_on\n"),
    # --- H001 / H002 opt-out housekeeping ---------------------------------------------------
    Case("H001", "condition", "ignore without a reason",
         "# hass-lint: ignore[T101]\n" + cond("\"{{ is_state('light.recall_a', 'on') }}\""),
         "# hass-lint: ignore[T101] must fail open\n" + cond("\"{{ is_state('light.recall_a', 'on') }}\"")),
    Case("H002", "condition", "ignore naming an unknown rule",
         "# hass-lint: ignore[T999] a reason\n" + cond("\"{{ is_state('light.recall_a', 'on') }}\""),
         "# hass-lint: ignore[T101] a reason\n" + cond("\"{{ is_state('light.recall_a', 'on') }}\"")),
    # The same check in HA's other spellings (closed in #3; they were documented gaps).
    Case("T101", "condition", "states.<entity>.state ==", cond("\"{{ states.light.recall_a.state == 'on' }}\""),
         cond("\"{{ states.light.recall_a.attributes.brightness == 255 }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "states.<entity>.state !=", cond("\"{{ states.light.recall_a.state != 'on' }}\""),
         cond("\"{{ states.light.recall_a.state != states.light.recall_b.state }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "is_state with a list",
         cond("\"{{ is_state('alarm_control_panel.recall_alarm', ['armed_home', 'armed_away']) }}\""),
         cond("\"{{ is_state('alarm_control_panel.recall_alarm', allowed_states) }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "not is_state with a list",
         cond("\"{{ not is_state('alarm_control_panel.recall_alarm', ['armed_home', 'armed_away']) }}\""),
         cond("\"{{ not is_state('alarm_control_panel.recall_alarm', ['armed_home', some_state]) }}\""),
         quiet=T101_QUIET),
    Case("T101", "condition", "reversed 'on' == states()", cond("\"{{ 'on' == states('light.recall_a') }}\""),
         cond("\"{{ 'unknown' == states('light.recall_a') }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "reversed 'on' != states.<entity>.state",
         cond("\"{{ 'on' != states.light.recall_a.state }}\""),
         cond("\"{{ 'on' != states.light.recall_a.state | lower }}\""), quiet=T101_QUIET),
    # Round 3 (#3 review): more spellings of the same check.
    Case("T101", "condition", "is_state_attr", cond("\"{{ is_state_attr('light.recall_a', 'color_mode', 'xy') }}\""),
         cond("\"{{ is_state_attr('light.recall_a', 'color_mode', mode) }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "trailing {# comment #}", cond("\"{{ is_state('light.recall_a', 'on') }}{# the lamp #}\""),
         cond("\"{{ is_state('light.recall_a', 'on') }}{# lamp #}{{ is_state('light.recall_b', 'on') }}\""),
         quiet=T101_QUIET),
    Case("T101", "condition", "not states() == 's'", cond("\"{{ not states('light.recall_a') == 'on' }}\""),
         cond("\"{{ not states('light.recall_a') == 'unknown' }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "{% if %}true{% else %}false{% endif %}",
         "- condition: template\n  value_template: >-\n    {%- if is_state('light.recall_a', 'on') -%}\n      true\n    {%- else -%}\n      false\n    {%- endif -%}\n",
         "- condition: template\n  value_template: >-\n    {%- if is_state('light.recall_a', 'on') -%}\n      true\n    {%- else -%}\n      {{ is_state('light.recall_b', 'on') }}\n    {%- endif -%}\n",
         quiet=T101_QUIET),
    # Round 4: attribute values are compared as written (no conversion), so numbers and booleans.
    Case("T101", "condition", "is_state_attr with a number",
         cond("\"{{ is_state_attr('light.recall_a', 'brightness', 255) }}\""),
         cond("\"{{ is_state_attr('light.recall_a', 'brightness', 255 * scale) }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "is_state_attr with a boolean",
         cond("\"{{ is_state_attr('binary_sensor.recall_door', 'occupied', true) }}\""),
         cond("\"{{ is_state_attr('binary_sensor.recall_door', 'occupied', true) or is_state('light.recall_b', 'on') }}\""),
         quiet=T101_QUIET),
    Case("T101", "condition", "{% if %}true{% endif %} with no else",
         "- condition: template\n  value_template: \"{% if is_state('light.recall_a', 'on') %}true{% endif %}\"\n",
         "- condition: template\n  value_template: \"{% if is_state('light.recall_a', 'on') %}false{% endif %}\"\n",
         quiet=T101_QUIET),
    # A state shaped like an input helper id: the native state condition reads it as that helper's state,
    # so the native form would not be the same check (core cv.INPUT_ENTITY_ID). Twins only.
    Case("T101", "condition", "state literal vs helper-id literal", cond("\"{{ states('light.recall_a') == 'on' }}\""),
         cond("\"{{ states('light.recall_a') == 'input_select.recall_mode' }}\""), quiet=T101_QUIET),
    Case("T101", "condition", "is_state literal vs helper-id literal", cond("\"{{ is_state('light.recall_a', 'on') }}\""),
         cond("\"{{ is_state('light.recall_a', 'input_boolean.recall_flag') }}\""), quiet=T101_QUIET),
]

# Macro files (custom_templates/*.jinja) and dashboards (0.5.0). A macro case is a whole .jinja
# file; a card case is one dashboard card. Unknown ids are `*_typo`; the inventory has the rest.
def macro(body: str) -> str:
    return "{% macro recall(x) %}\n" + body + "\n{% endmacro %}\n"


CASES += [
    Case("R301", "macro", "states('<id>') in a macro", macro("{{ states('light.recall_typo') }}"),
         macro("{{ states('light.recall_a') }}")),
    Case("R301", "macro", "is_state('<id>', ..) in a macro", macro("{{ is_state('light.recall_typo', 'on') }}"),
         macro("{{ is_state(x, 'on') }}")),
    Case("R301", "macro", "state_attr('<id>', ..) in a macro", macro("{{ state_attr('light.recall_typo', 'brightness') }}"),
         macro("{{ state_attr('light.recall_b', 'brightness') }}")),
    Case("R301", "macro", "states.<id> in a macro", macro("{{ states.light.recall_typo.state }}"),
         macro("{{ states.light.recall_a.state }}")),
    Case("R301", "macro", "id in a string, not a state call", macro("{{ states('light.recall_typo') }}"),
         macro("{{ 'states(\"light.recall_typo\")' }}{# states('light.recall_typo') #}")),
    # T102 flags a conversion of a value read from state, directly or through {% set %}.
    Case("T102", "macro", "| float of states()", macro("{{ states('sensor.recall_power') | float > 3 }}"),
         macro("{{ states('sensor.recall_power') | float(0) > 3 }}")),
    Case("T102", "macro", "| int of state_attr()", macro("{{ state_attr('light.recall_a', 'brightness')|int + 1 }}"),
         macro("{{ state_attr('light.recall_a', 'brightness')|int(default=0) + 1 }}")),
    Case("T102", "macro", "| float() with empty parens", macro("{{ states('sensor.recall_power') | float() }}"),
         macro("{{ states('sensor.recall_power') | float(none) }}")),
    Case("T102", "macro", "| int(base=16): a keyword, not a default", macro("{{ states('sensor.recall_power') | int(base=16) }}"),
         macro("{{ states('sensor.recall_power') | int(0, 16) }}")),
    Case("T102", "macro", "float(states()) function form", macro("{% set n = float(states('sensor.recall_power')) %}{{ n }}"),
         macro("{% set n = float(states('sensor.recall_power'), 0) %}{{ n }}")),
    Case("T102", "macro", "states.x.y.state", macro("{{ states.sensor.recall_power.state | float }}"),
         macro("{{ states.sensor.recall_power.state | float(0) }}")),
    Case("T102", "macro", "| int after a non-numeric filter", macro("{{ states('sensor.recall_power') | trim | int }}"),
         macro("{{ states('sensor.recall_power') | float(0) | round | int }}")),
    Case("T102", "macro", "set chain from state vs set chain from a number",
         macro("{% set raw = states('sensor.recall_power') %}{% set t = raw %}{{ t | float }}"),
         macro("{% set raw = states('sensor.recall_power') | float(0) %}{% set t = raw %}{{ t | int }}")),
    Case("T102", "macro", "set from state vs arithmetic result",
         macro("{% set t = state_attr('light.recall_a', 'brightness') %}{{ t | int }}"),
         macro("{% set t = (x - 1) * 60 %}{{ t | int }}")),
    Case("T102", "macro", "state vs literal", macro("{{ states('sensor.recall_power') | int }}"), macro("{{ '42' | int }}{{ 3 | float }}")),
    Case("T102", "macro", "state vs defaulted timestamp",
         macro("{% set end = states('sensor.recall_power') %}{{ end | int }}"),
         macro("{% set end = as_timestamp(states('sensor.recall_power'), 0) %}{{ end | int }}")),
    Case("T102", "macro", "conversion in a comment or a string", macro("{{ states('sensor.recall_power') | int }}"),
         macro("{# states('sensor.recall_power') | int #}{{ 'states('sensor.recall_power') | int' }}")),
    # Review round 2: branch order, guards, booleans, raw blocks, a namespace attribute named `state`.
    Case("T102", "macro", "set from state in the if branch", macro("{% if x %}{% set v = states('sensor.recall_power') %}{% else %}{% set v = 5 %}{% endif %}{{ v | float }}"),
         macro("{% if x %}{% set v = 4 %}{% else %}{% set v = 5 %}{% endif %}{{ v | float }}")),
    Case("T102", "macro", "set from state in the else branch", macro("{% if x %}{% set v = 5 %}{% else %}{% set v = states('sensor.recall_power') %}{% endif %}{{ v | float }}"),
         macro("{% set v = states('sensor.recall_power') %}{% if x %}{% set v = 5 %}{% endif %}{% set v = 6 %}{{ v | float }}")),
    Case("T102", "macro", "unguarded vs guarded by has_value", macro("{% if x %}{{ states('sensor.recall_power') | float }}{% endif %}"),
         macro("{% if has_value('sensor.recall_power') %}{{ states('sensor.recall_power') | float }}{% endif %}")),
    Case("T102", "macro", "unguarded vs guarded by is_number", macro("{{ state_attr('light.recall_a', 'brightness') | int }}"),
         macro("{% if is_number(state_attr('light.recall_a', 'brightness')) %}{{ state_attr('light.recall_a', 'brightness') | int }}{% endif %}")),
    Case("T102", "macro", "unguarded vs inline-if guard", macro("{{ states('sensor.recall_power') | float if x else 0 }}"),
         macro("{{ states('sensor.recall_power') | float if has_value('sensor.recall_power') else 0 }}")),
    Case("T102", "macro", "unguarded vs not-in-missing-states guard", macro("{% set t = states('sensor.recall_power') %}{% if t %}{{ t | float }}{% endif %}"),
         macro("{% set t = states('sensor.recall_power') %}{% if t not in [none, 'unknown', 'unavailable'] %}{{ t | float }}{% endif %}")),
    Case("T102", "macro", "state string vs boolean comparison", macro("{{ (states('sensor.recall_power')) | int }}"),
         macro("{{ (states('sensor.recall_power') == 'on') | int }}")),
    Case("T102", "macro", "code vs raw block", macro("{{ states('sensor.recall_power') | float }}"),
         macro("{% raw %}{{ states('sensor.recall_power') | float }}{% endraw %}")),
    Case("T102", "macro", "trigger state vs namespace attribute named state", macro("{{ states.sensor.recall_power.state | float }}"),
         macro("{% set ns = namespace(state='1') %}{{ ns.state | float }}")),
    # Review round 3: a guard joined with `and` (Jinja short-circuits), matched to its entity or variable.
    # Here `bad` is the unsafe shape (must flag) and `twin` the guarded one (must stay quiet).
    Case("T102", "macro", "and: guard on another entity vs the same entity",
         macro("{% if has_value('light.recall_a') and states('sensor.recall_power') | float > 20 %}x{% endif %}"),
         macro("{% if has_value('sensor.recall_power') and states('sensor.recall_power') | float > 20 %}x{% endif %}")),
    Case("T102", "macro", "and: is_number on another variable vs the same variable",
         macro("{% set t = states('sensor.recall_power') %}{% set u = 1 %}{{ is_number(u) and t | float > 3 }}"),
         macro("{% set t = states('sensor.recall_power') %}{{ is_number(t) and t | float > 3 }}")),
    Case("T102", "macro", "or does not guard vs and does",
         macro("{{ has_value('sensor.recall_power') or states('sensor.recall_power') | float > 3 }}"),
         macro("{{ has_value('sensor.recall_power') and states('sensor.recall_power') | float > 3 }}")),
    Case("T102", "macro", "negated guard vs guard",
         macro("{% if not has_value('sensor.recall_power') %}{{ states('sensor.recall_power') | float }}{% endif %}"),
         macro("{% if has_value('sensor.recall_power') %}{{ states('sensor.recall_power') | float }}{% endif %}")),
    Case("T102", "macro", "guard after the conversion vs before it",
         macro("{{ states('sensor.recall_power') | float > 3 and has_value('sensor.recall_power') }}"),
         macro("{{ has_value('sensor.recall_power') and (states('sensor.recall_power') | float > 3) }}")),
    Case("T102", "macro", "or inside a guarded group: guard on the left of the or vs outside the group",
         macro("{{ x and (has_value('sensor.recall_power') or states('sensor.recall_power') | float > 3) }}"),
         macro("{{ has_value('sensor.recall_power') and (x or states('sensor.recall_power') | float > 3) }}")),
    # Review round 4: an entity id held in a variable (a macro parameter), aliases, `or` and `not (...)` in an if test.
    Case("T102", "macro", "variable id: if-guard on another variable vs the same one",
         macro("{% macro m(x, y) %}{% if has_value(y) %}{{ states(x) | float }}{% endif %}{% endmacro %}"),
         macro("{% macro m(x, y) %}{% if has_value(x) %}{{ states(x) | float }}{% endif %}{% endmacro %}")),
    Case("T102", "macro", "variable id: inline-if on another variable vs the same one",
         macro("{% macro m(x, y) %}{{ states(x) | float if has_value(y) else 0 }}{% endmacro %}"),
         macro("{% macro m(x, y) %}{{ states(x) | float if has_value(x) else 0 }}{% endmacro %}")),
    Case("T102", "macro", "variable id: and-chain on another variable vs the same one",
         macro("{% macro m(x, y) %}{{ has_value(y) and states(x) | int > 2 }}{% endmacro %}"),
         macro("{% macro m(x, y) %}{{ has_value(x) and states(x) | int > 2 }}{% endmacro %}")),
    Case("T102", "macro", "variable id: is_number of another reading vs the same one",
         macro("{% macro m(x, y) %}{% if is_number(states(y)) %}{{ state_attr(x, 't') | float }}{% endif %}{% endmacro %}"),
         macro("{% macro m(x, y) %}{% if is_number(state_attr(x, 't')) %}{{ state_attr(x, 't') | float }}{% endif %}{% endmacro %}")),
    Case("T102", "macro", "alias: guard on an alias of another entity vs the same entity",
         macro("{% set v = states('light.recall_a') %}{% if is_number(v) %}{{ states('sensor.recall_power') | float }}{% endif %}"),
         macro("{% set v = states('sensor.recall_power') %}{% if is_number(v) %}{{ states('sensor.recall_power') | float }}{% endif %}")),
    Case("T102", "macro", "if test: guard or something vs guard and something",
         macro("{% if x or has_value('sensor.recall_power') %}{{ states('sensor.recall_power') | float }}{% endif %}"),
         macro("{% if x and has_value('sensor.recall_power') %}{{ states('sensor.recall_power') | float }}{% endif %}")),
    Case("T102", "macro", "if test: not (guard) vs (guard)",
         macro("{% if not (has_value('sensor.recall_power')) %}{{ states('sensor.recall_power') | float }}{% endif %}"),
         macro("{% if (has_value('sensor.recall_power')) %}{{ states('sensor.recall_power') | float }}{% endif %}")),
    # Review round 5: `not G or use` guards like `G and use`.
    Case("T102", "macro", "not-guard or: another entity vs the same entity",
         macro("{{ not has_value('light.recall_a') or states('sensor.recall_power') | float < 0 }}"),
         macro("{{ not has_value('sensor.recall_power') or states('sensor.recall_power') | float < 0 }}")),
    Case("T102", "macro", "not-guard or in an if test, variable id: another variable vs the same one",
         macro("{% macro m(x, y) %}{% if not has_value(y) or states(x) | float < 0 %}z{% endif %}{% endmacro %}"),
         macro("{% macro m(x, y) %}{% if not has_value(x) or states(x) | float < 0 %}z{% endif %}{% endmacro %}")),
    Case("T102", "macro", "not-guard joined with and before the or vs alone",
         macro("{{ not has_value('sensor.recall_power') and x or states('sensor.recall_power') | float < 0 }}"),
         macro("{{ not is_number(states('sensor.recall_power')) or states('sensor.recall_power') | float < 0 }}")),
    Case("T102", "macro", "set inside a for loop does not leak out",
         macro("{% set v = states('sensor.recall_power') %}{% for i in x %}{% set v = 5 %}{% endfor %}{{ v | float }}"),
         macro("{% set v = 5 %}{% for i in x %}{% set v = states('sensor.recall_power') %}{% endfor %}{{ v | float }}")),
    Case("T102", "macro", "set in another macro does not carry over",
         macro("{% set t = states('sensor.recall_power') %}{{ t | float }}"),
         "{% macro other() %}{% set t = states('sensor.recall_power') %}{% endmacro %}\n" + macro("{{ t | float }}")),
    Case("R301", "macro", "whole literal vs built id", macro("{{ states('sensor.recall_typo', rounded=true) }}"),
         macro("{{ states('sensor.recall_' ~ x) }}")),
    Case("R301", "card", "entity: (tile)", "- type: tile\n  entity: light.recall_typo\n",
         "- type: tile\n  entity: light.recall_a\n"),
    Case("R301", "card", "entities: [<id>] (entities card)", "- type: entities\n  entities:\n    - light.recall_typo\n",
         "- type: entities\n  entities:\n    - light.recall_a\n"),
    Case("R301", "card", "entities: [{entity: <id>}]", "- type: entities\n  entities:\n    - entity: light.recall_typo\n      name: X\n",
         "- type: entities\n  entities:\n    - entity: light.recall_b\n      name: X\n"),
    Case("R301", "card", "camera_image: (picture-glance)",
         "- type: picture-glance\n  camera_image: camera.recall_typo\n  entities: []\n",
         "- type: picture-glance\n  camera_image: camera.recall_cam\n  entities: []\n"),
    Case("R301", "card", "image_entity: (picture-entity)",
         "- type: picture-entity\n  entity: light.recall_a\n  image_entity: camera.recall_typo\n",
         "- type: picture-entity\n  entity: light.recall_a\n  image_entity: camera.recall_cam\n"),
    Case("R301", "card", "exclude_entities: (area)",
         "- type: area\n  area: hall\n  exclude_entities:\n    - light.recall_typo\n",
         "- type: area\n  area: hall\n  exclude_entities:\n    - light.recall_b\n"),
    Case("R301", "card", "tap_action target entity_id",
         "- type: button\n  tap_action:\n    action: perform-action\n    perform_action: light.toggle\n    target:\n      entity_id: light.recall_typo\n",
         "- type: button\n  tap_action:\n    action: perform-action\n    perform_action: light.toggle\n    target:\n      entity_id: light.recall_a\n"),
    Case("R301", "card", "conditional card's condition entity",
         "- type: conditional\n  conditions:\n    - condition: state\n      entity: light.recall_typo\n      state: \"on\"\n  card:\n    type: markdown\n    content: x\n",
         "- type: conditional\n  conditions:\n    - condition: state\n      entity: light.recall_a\n      state: \"on\"\n  card:\n    type: markdown\n    content: x\n"),
    Case("R301", "card", "template variable defaults left alone", "- type: tile\n  entity: light.recall_typo\n",
         "- type: custom:decluttering-card\n  template: recall\n  variables:\n    - entity: light.recall_typo\n"),
    # Custom cards' own keys are not read (README, Known limits); nor are template or variable values.
    Case("R301", "card", "custom card key / template value left alone", "- type: tile\n  entity: light.recall_typo\n",
         "- type: custom:recall-card\n  my_light: light.recall_typo\n  entity: \"[[entity]]\"\n  entities:\n    - \"{{ x }}\"\n"),
    # --- K203 duplicate-key ---------------------------------------------------------------
    # A storage-mode dashboard is JSON, which HA does not read through the YAML loader: nothing to repeat there.
    Case("K203", "action", "merged anchor, then the key again",
         "- action: light.turn_on\n  target: &t\n    entity_id: light.recall_a\n  data:\n    <<: *t\n    entity_id: light.recall_b\n",
         "- action: light.turn_on\n  target: &t\n    entity_id: light.recall_a\n  data:\n    <<: *t\n    brightness: 20\n"),
    Case("K203", "action", "key written twice",
         "- action: light.turn_on\n  target:\n    entity_id: light.recall_a\n  data:\n    brightness: 10\n    brightness: 20\n",
         "- action: light.turn_on\n  target:\n    entity_id: light.recall_a\n  data:\n    brightness: 10\n    transition: 20\n"),
    Case("K203", "action", "merge list with a shared key",
         "- action: light.turn_on\n  target:\n    entity_id: light.recall_a\n  data:\n    <<: [{brightness: 10}, {brightness: 20}]\n",
         "- action: light.turn_on\n  target:\n    entity_id: light.recall_a\n  data:\n    <<: [{brightness: 10}, {transition: 20}]\n"),
    Case("K203", "card", "anchor on a list item, then the key again",
         "- &base\n  type: tile\n  entity: light.recall_a\n- <<: *base\n  type: button\n",
         "- &base\n  type: tile\n  entity: light.recall_a\n- <<: *base\n  name: Lamp\n",
         quiet=("storage", "storage_default", "storage_sections")),
    # --- K204 script-turn-on-data -----------------------------------------------------------
    Case("K204", "action", "action: script.turn_on with a script field",
         "- action: script.turn_on\n  target:\n    entity_id: script.recall_s\n  data:\n    tile: 1\n",
         "- action: script.turn_on\n  target:\n    entity_id: script.recall_s\n  data:\n    variables:\n      tile: 1\n"),
    Case("K204", "action", "service: script.toggle with a script field",
         "- service: script.toggle\n  target:\n    entity_id: script.recall_s\n  data:\n    tile: 1\n",
         "- service: script.recall_s\n  data:\n    tile: 1\n"),
    Case("K204", "action", "data merged from an inline mapping",
         "- action: script.turn_on\n  target: &t\n    entity_id: script.recall_s\n  data:\n    <<: {tile: 1}\n    entity_id: script.recall_s\n",
         "- action: script.turn_on\n  target:\n    entity_id: script.recall_s\n  data:\n    entity_id: script.recall_s\n"),
    Case("K204", "card", "perform_action: script.turn_on with a script field",
         "- type: button\n  tap_action:\n    action: perform-action\n    perform_action: script.turn_on\n    target:\n      entity_id: script.recall_s\n    data:\n      tile: 1\n",
         "- type: button\n  tap_action:\n    action: perform-action\n    perform_action: script.recall_s\n    data:\n      tile: 1\n"),
    Case("K204", "card", "service: script.turn_on (call-service) with a script field",
         "- type: button\n  hold_action:\n    action: call-service\n    service: script.turn_on\n    data:\n      tile: 1\n      variables: {}\n",
         "- type: button\n  hold_action:\n    action: call-service\n    service: script.turn_on\n    data:\n      variables:\n        tile: 1\n"),
    # --- T108 condition-ends-in-value -------------------------------------------------------
    Case("T108", "condition", "and ending in state_attr()",
         cond("\"{{ is_state('light.recall_a', 'on') and state_attr('light.recall_a', 'effect') }}\""),
         cond("\"{{ is_state('light.recall_a', 'on') and state_attr('light.recall_a', 'effect') is not none }}\"")),
    Case("T108", "condition", "or ending in states()",
         cond("\"{{ is_state('light.recall_a', 'on') or states('sensor.recall_mode') }}\""),
         cond("\"{{ is_state('light.recall_a', 'on') or states('sensor.recall_mode') == 'Idle' }}\"")),
    Case("T108", "condition", "bare template, block scalar after a set",
         "- >-\n  {% set mode = 1 %}\n  {{ mode == 1\n     and states('light.recall_a') }}\n",
         "- >-\n  {% set mode = 1 %}\n  {{ mode == 1\n     and states('light.recall_a') | bool(false) }}\n", step=False),
    # --- K205 boolean-in-mode-list ----------------------------------------------------------
    Case("K205", "card", "hvac_modes with an unquoted off",
         "- type: tile\n  entity: light.recall_a\n  features:\n    - type: climate-hvac-modes\n      hvac_modes: [off, heat]\n",
         "- type: tile\n  entity: light.recall_a\n  features:\n    - type: climate-hvac-modes\n      hvac_modes: ['off', heat]\n"),
    Case("K205", "card", "fan_modes, block style",
         "- type: tile\n  entity: light.recall_a\n  features:\n    - type: climate-fan-modes\n      fan_modes:\n        - on\n        - low\n",
         "- type: tile\n  entity: light.recall_a\n  features:\n    - type: climate-fan-modes\n      fan_modes:\n        - \"on\"\n        - low\n"),
    Case("K205", "card", "swing_modes in a stack",
         "- type: vertical-stack\n  cards:\n    - type: tile\n      entity: light.recall_a\n      features:\n        - type: climate-swing-modes\n          swing_modes: [off, vertical]\n",
         "- type: vertical-stack\n  cards:\n    - type: tile\n      entity: light.recall_a\n      features:\n        - type: climate-swing-modes\n          swing_modes: [vertical]\n"),
    Case("K205", "template", "a template fan's preset_modes",
         "- fan:\n    - name: Recall K205\n      state: \"{{ 1 }}\"\n      preset_mode: \"{{ 'low' }}\"\n      preset_modes: [off, low]\n      set_preset_mode: []\n      turn_on: []\n      turn_off: []\n",
         "- fan:\n    - name: Recall K205\n      state: \"{{ 1 }}\"\n      preset_mode: \"{{ 'low' }}\"\n      preset_modes: ['off', low]\n      set_preset_mode: []\n      turn_on: []\n      turn_off: []\n"),
    # --- L101 unknown-playback-control ------------------------------------------------------
    Case("L101", "card", "short control names",
         "- type: tile\n  entity: light.recall_a\n  features:\n    - type: media-player-playback\n      controls: [previous, media_play_pause]\n",
         "- type: tile\n  entity: light.recall_a\n  features:\n    - type: media-player-playback\n      controls: [media_previous_track, media_play_pause]\n"),
    Case("L101", "card", "block-style controls list",
         "- type: tile\n  entity: light.recall_a\n  features:\n    - type: media-player-playback\n      controls:\n        - power\n        - play_pause\n",
         "- type: tile\n  entity: light.recall_a\n  features:\n    - type: media-player-volume-slider\n      controls:\n        - power\n        - play_pause\n"),
    Case("L101", "card", "inside a stack",
         "- type: vertical-stack\n  cards:\n    - type: tile\n      entity: light.recall_a\n      features:\n        - type: media-player-playback\n          controls: [next]\n",
         "- type: vertical-stack\n  cards:\n    - type: tile\n      entity: light.recall_a\n      features:\n        - type: media-player-playback\n          controls: [media_next_track]\n"),
    # --- L102 unknown-icon -------------------------------------------------------------------
    Case("L102", "card", "a card's icon",
         "- type: tile\n  entity: light.recall_a\n  icon: mdi:bell-question-outline\n",
         "- type: tile\n  entity: light.recall_a\n  icon: mdi:bell-check-outline\n"),
    Case("L102", "card", "beside a name only the frontend itself draws",
         "- type: vertical-stack\n  cards:\n    - type: button\n      icon: mdi:music-assistent\n",
         "- type: vertical-stack\n  cards:\n    - type: button\n      icon: mdi:music-assistant\n"),
    Case("L102", "template", "a template entity's icon",
         "- sensor:\n    - name: Recall L102\n      icon: mdi:mdi:home\n      state: \"{{ 1 }}\"\n",
         "- sensor:\n    - name: Recall L102\n      icon: \"mdi:{{ 'home' }}\"\n      state: \"{{ 1 }}\"\n"),
]

# Shapes T101 does not cover, each with the reason. Planted and expected NOT to be flagged, and counted
# as misses in the recall report. Fixing one means moving it into CASES with a twin.
GAPS = [
    # has_value is true unless unavailable/unknown, but also false for a missing entity, where the native
    # `not` + state [unavailable, unknown] raises; the fix is a different condition, not a respelling.
    Case("T101", "condition", "has_value()  (not + state [unavailable, unknown])",
         cond("\"{{ has_value('light.recall_a') }}\""), ""),
    # iif() returns its argument's truthiness only with one argument; two- and three-argument forms return
    # arbitrary values, so matching it safely means parsing its arguments. Rare in conditions.
    Case("T101", "condition", "iif(is_state())  (state)", cond("\"{{ iif(is_state('light.recall_a', 'on')) }}\""), ""),
    # Two entities: the native form is `entity_id: [a, b]` with `match: any`, which needs both states equal;
    # a different-state `or` needs `condition: or`. A different rule shape, not a one-entity check.
    Case("T101", "condition", "two-entity or  (entity_id list, match: any)",
         cond("\"{{ is_state('light.recall_a', 'on') or is_state('light.recall_b', 'on') }}\""), ""),
    # Equivalent (a missing entity makes both false), but it reads as an existence test, and the plain
    # `!= 'unknown'` exclusion keeps the 'unknown' rule simple: every states() comparison with 'unknown' is left.
    Case("T101", "condition", "states() != 'unknown'  (not + state unknown)",
         cond("\"{{ states('light.recall_a') != 'unknown' }}\""), ""),
    # T102 skips a value whose origin it cannot see (precision first): it may be a number or a state.
    # A macro parameter: the caller decides what is passed.
    Case("T102", "macro", "macro parameter (origin unknown)", macro("{{ x | float }}"), ""),
    # A loop variable: what the loop runs over is not traced, except `expand(...)` and `states.<domain>` (0.8.7).
    Case("T102", "macro", "loop variable (origin unknown)",
         macro("{% for e in x %}{{ e | float }}{% endfor %}"), ""),
    # Another macro's output: the called macro's body is not traced, even when it reads state.
    Case("T102", "macro", "another macro's output (origin unknown)",
         "{% macro reading() %}{{ states('sensor.recall_power') }}{% endmacro %}\n" + macro("{{ reading() | float }}"), ""),
    # A namespace value: `ns.v` is assigned with `{% set ns.v = ... %}`, which is not traced.
    Case("T102", "macro", "namespace value (origin unknown)",
         macro("{% set ns = namespace(v=0) %}{% set ns.v = x %}{{ ns.v | float }}"), ""),
]


# Custom integrations (0.6.0): the Integration Quality Scale rules. An integration case is a set of
# files laid over a clean integration (harness.BASE_INTEGRATION): `### <file>` blocks, `!delete` to
# drop one. Planted under the config folder's custom_components/ and through `integrations` in the toml.
def py(name: str, body: str) -> str:
    return f"### {name}\n{body}"


INIT_HEAD = ("from homeassistant.core import HomeAssistant\n"
             "from .const import DOMAIN\n"
             "from .coordinator import RecallCoordinator\n\n"
             "PLATFORMS = [\"sensor\"]\n\n\n")
UNLOAD = ("async def async_unload_entry(hass, entry):\n"
          "    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)\n")


def init(setup_body: str, extra: str = "", unload: str = UNLOAD) -> str:
    return py("__init__.py", INIT_HEAD + "async def async_setup_entry(hass: HomeAssistant, entry) -> bool:\n"
              + setup_body + "    return True\n\n\n" + unload + extra)


SETUP = ("    coordinator = RecallCoordinator(hass, entry)\n"
         "    await coordinator.async_config_entry_first_refresh()\n")
MANIFEST_YAML_ONLY = ('{"domain": "recall_int", "name": "Recall", "version": "1.0.0", "codeowners": [], '
                      '"documentation": "https://example.invalid", "iot_class": "local_polling"}\n')


def manifest(**extra) -> str:
    import json
    base = {"domain": "recall_int", "name": "Recall", "config_flow": True, "iot_class": "local_polling",
            "version": "1.0.0", "codeowners": [], "documentation": "https://example.invalid"}
    return py("manifest.json", json.dumps({**base, **extra}) + "\n")


def flow(step_body: str) -> str:
    return py("config_flow.py", "from homeassistant.config_entries import ConfigFlow\nfrom .const import DOMAIN\n\n\n"
              "class RecallFlow(ConfigFlow, domain=DOMAIN):\n    async def async_step_user(self, user_input=None):\n"
              + step_body + "        return self.async_create_entry(title=\"Recall\", data=user_input)\n")


def module(name: str, body: str) -> str:
    return py(name, "from homeassistant.core import HomeAssistant\nfrom .const import DOMAIN\n\n\n" + body)


def platform(body: str, pu: str = "PARALLEL_UPDATES = 0\n", name: str = "sensor.py") -> str:
    return py(name, "from homeassistant.components.sensor import SensorEntity\nfrom .entity import RecallEntity\n\n"
              + pu + "\n\nasync def async_setup_entry(hass, entry, async_add_entities):\n" + body
              + "    async_add_entities([])\n")


RUNTIME_OK = SETUP + "    entry.runtime_data = coordinator\n"
REGISTER = "    hass.services.async_register(DOMAIN, \"refresh\", lambda call: None)\n"

CASES += [
    # --- Q101 runtime-data ----------------------------------------------------------------
    Case("Q101", "integration", "hass.data.setdefault(DOMAIN, {}) in async_setup_entry",
         init(SETUP + "    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator\n"),
         init(SETUP + "    entry.runtime_data = coordinator\n    hass.data.setdefault(CALENDAR_DATA, {})\n")),
    Case("Q101", "integration", "async_setup_entry never sets runtime_data",
         init(SETUP + "    coordinator.entry = entry\n"),
         init(SETUP + "    config_entry = entry\n    entry.runtime_data = coordinator\n")),
    Case("Q101", "integration", "hass.data[DOMAIN] read in a platform",
         init(RUNTIME_OK) + platform("    coordinator = hass.data[DOMAIN][entry.entry_id]\n"),
         init(RUNTIME_OK) + platform("    coordinator = hass.data[CALENDAR_DATA]\n")),
    Case("Q101", "integration", "hass.data.get(DOMAIN) in a helper module",
         init(RUNTIME_OK) + module("helpers.py", "def lookup(hass):\n    return hass.data.get(DOMAIN)\n"),
         init(RUNTIME_OK) + module("diagnostics.py", "async def async_get_config_entry_diagnostics(hass, entry):\n"
                                   "    return hass.data.get(DOMAIN)\n")),
    Case("Q101", "integration", "self.hass.data[DOMAIN] in a method",
         init(RUNTIME_OK) + module("helpers.py", "class Thing:\n    def get(self):\n        return self.hass.data[DOMAIN]\n"),
         init(RUNTIME_OK) + module("helpers.py", "class Thing:\n    def drop(self):\n"
                                   "        self.hass.data[DOMAIN].pop('x')\n        del self.hass.data[DOMAIN]\n")),
    Case("Q101", "integration", "hass.data[DOMAIN] with a config flow (a YAML-only twin)",
         init(RUNTIME_OK) + module("helpers.py", "def lookup(hass):\n    return hass.data[DOMAIN]\n"),
         py("manifest.json", MANIFEST_YAML_ONLY) + init(SETUP)
         + module("helpers.py", "def lookup(hass):\n    return hass.data[DOMAIN]\n")),
    Case("Q101", "integration", "hass.data[DOMAIN] in a lambda outside the unload/remove functions",
         init(RUNTIME_OK, extra="\n\ndef cleanup(hass):\n    return lambda: hass.data[DOMAIN]\n"),
         init(RUNTIME_OK, extra="\n\nasync def async_remove_entry(hass, entry):\n"
              "    cb = lambda: hass.data[DOMAIN]\n    cb()\n")),
    Case("Q101", "integration", "hass.data[DOMAIN] outside async_unload_entry",
         init(RUNTIME_OK, extra="\n\ndef cleanup(hass, entry):\n    hass.data[DOMAIN][entry.entry_id] = None\n"),
         init(RUNTIME_OK, unload="async def async_unload_entry(hass, entry):\n"
              "    hass.data[DOMAIN][entry.entry_id] = None\n    return True\n")),
    # --- Q102 action-setup ------------------------------------------------------------------
    Case("Q102", "integration", "hass.services.async_register in async_setup_entry",
         init(RUNTIME_OK + REGISTER),
         init(RUNTIME_OK, extra="\n\nasync def async_setup(hass, config):\n" + REGISTER + "    return True\n")),
    Case("Q102", "integration", "registration in a local helper called from async_setup_entry",
         init(RUNTIME_OK + "    _register(hass)\n", extra="\n\ndef _register(hass):\n" + REGISTER),
         init(RUNTIME_OK + "    _other(hass)\n", extra="\n\ndef _other(hass):\n    pass\n\n\ndef _register(hass):\n" + REGISTER)),
    Case("Q102", "integration", "async_setup_services in async_setup_entry",
         init(RUNTIME_OK + "    async_setup_services(hass)\n"),
         init(RUNTIME_OK, extra="\n\nasync def async_setup(hass, config):\n    async_setup_services(hass)\n    return True\n")),
    Case("Q102", "integration", "admin service in a platform's async_setup_entry",
         init(RUNTIME_OK) + platform("    async_register_admin_service(hass, DOMAIN, \"x\", None)\n"),
         init(RUNTIME_OK) + platform("    platform = async_get_current_platform()\n"
                                     "    platform.async_register_entity_service(\"x\", {}, \"m\")\n")),
    # --- Q103 unique-config-entry (a warning) ---------------------------------------------------
    Case("Q103", "integration", "no duplicate check in the flow",
         flow(""), flow("        self._async_abort_entries_match({\"host\": user_input[\"host\"]})\n")),
    Case("Q103", "integration", "unique id set but never checked",
         flow("        await self.async_set_unique_id(user_input[\"serial\"])\n"),
         flow("") + manifest(single_config_entry=True)),
    # --- Q104 test-before-setup --------------------------------------------------------------------
    Case("Q104", "integration", "no first refresh and nothing raised",
         init("    coordinator = RecallCoordinator(hass, entry)\n    entry.runtime_data = coordinator\n"),
         init("    coordinator = RecallCoordinator(hass, entry)\n    entry.runtime_data = coordinator\n")
         + module("api.py", "from homeassistant.exceptions import ConfigEntryNotReady\n\n\ndef connect():\n"
                  "    raise ConfigEntryNotReady(\"offline\")\n")),
    Case("Q104", "integration", "first refresh not awaited",
         init("    coordinator = RecallCoordinator(hass, entry)\n    coordinator.async_config_entry_first_refresh()\n"
              "    entry.runtime_data = coordinator\n"),
         init("    session = Session(hass, entry)\n    await session.async_ensure_token_valid()\n"
              "    entry.runtime_data = session\n")),
    Case("Q104", "integration", "no check (a calculated twin)",
         init("    entry.runtime_data = RecallCoordinator(hass, entry)\n"),
         init("    entry.runtime_data = RecallCoordinator(hass, entry)\n") + manifest(iot_class="calculated")),
    # --- Q105 common-modules -------------------------------------------------------------------------
    Case("Q105", "integration", "DataUpdateCoordinator subclass outside coordinator.py",
         module("helpers.py", "class Poller(DataUpdateCoordinator[dict]):\n    pass\n"),
         py("coordinator/__init__.py", "class Poller(DataUpdateCoordinator[dict]):\n    pass\n")),
    Case("Q105", "integration", "a coordinator through a local base",
         module("helpers.py", "from .coordinator import RecallCoordinator\n\n\nclass Special(RecallCoordinator):\n    pass\n"),
         module("helpers.py", "class Special(Coordinator):\n    pass\n")),
    Case("Q105", "integration", "base entity outside entity.py",
         platform("", name="sensor.py") + "\n\nclass Base(CoordinatorEntity[RecallCoordinator]):\n    pass\n",
         platform("", name="sensor.py") + "\n\nclass Leaf(CoordinatorEntity[RecallCoordinator], SensorEntity):\n    pass\n"),
    Case("Q105", "integration", "base entity from Entity (twin: a platform class imported under an alias)",
         module("helpers.py", "from homeassistant.helpers.entity import Entity\n\n\nclass Base(Entity):\n    pass\n"),
         module("helpers.py", "from homeassistant.components.switch import SwitchEntity as SwitchDevice\n\n\n"
                "class Leaf(CoordinatorEntity, SwitchDevice):\n    pass\n")),
    # --- Q201 config-entry-unloading -----------------------------------------------------------------
    Case("Q201", "integration", "no async_unload_entry",
         init(RUNTIME_OK, unload=""),
         init(RUNTIME_OK, unload="").replace("async def async_setup_entry", "async def async_setup")),
    Case("Q201", "integration", "async_unload_entry nested, not top level",
         init(RUNTIME_OK, unload="class Holder:\n    async def async_unload_entry(self, hass, entry):\n        return True\n"),
         init(RUNTIME_OK)),
    # --- Q202 parallel-updates -----------------------------------------------------------------------
    Case("Q202", "integration", "platform module with no PARALLEL_UPDATES",
         platform("", pu=""), platform("", pu="PARALLEL_UPDATES: int = 1\n")),
    Case("Q202", "integration", "platform package (sensor/__init__.py)",
         py("sensor.py", "!delete\n") + platform("", pu="", name="sensor/__init__.py"),
         platform("", pu="", name="sensor_helpers.py")),
    Case("Q202", "integration", "platform with async_setup_platform (twin: a platform-named helper)",
         py("update.py", "PLATFORM_SCHEMA = None\n\n\nasync def async_setup_platform(hass, config, add, info=None):\n"
            "    add([])\n"),
         py("update.py", "def newest(versions):\n    return max(versions)\n")),
]

# Templates inside the YAML (0.7.0): the same Jinja scan as macro files, over every template string in
# the checked YAML. Each shape is planted where a real config puts it: an action's data, a step's
# variables, a template condition, a trigger's variables, an automation's own variables and a template
# entity, written on one line and as a multi-line block (`>-`, `|`). Values from `trigger`, `this` and
# the automation's variables are known only at run time, so they are twins, not findings.
P = "states('sensor.recall_power')"


def data(value: str) -> str:
    return f"- action: light.turn_on\n  target:\n    entity_id: light.recall_a\n  data:\n    brightness: {value}\n"


def variables(value: str) -> str:
    return f"- variables:\n    level: {value}\n"


def block(style: str, *lines: str) -> str:
    return f"{style}\n" + "".join(f"        {line}\n" for line in lines)  # deeper than any key it follows


def trigger_vars(value: str) -> str:
    return f"- trigger: state\n  entity_id: light.recall_a\n  variables:\n    level: {value}\n"


def auto_vars(value: str) -> str:
    return ("variables:\n  level: " + value + "\ntriggers:\n  - trigger: state\n    entity_id: light.recall_a\n"
            "actions:\n  - action: light.turn_on\n    target:\n      entity_id: light.recall_a\n")


def entity(value: str) -> str:
    return f"- sensor:\n    - name: Recall level\n      state: {value}\n"


def multi(value_lines: list[str], key: str = "      state: ") -> str:
    return "- sensor:\n    - name: Recall level\n" + key + ">-\n" + "".join(f"        {x}\n" for x in value_lines)


CASES += [
    # --- T102 in YAML templates -----------------------------------------------------------
    Case("T102", "action", "| int of states() in action data", data(f'"{{{{ {P} | int }}}}"'),
         data(f'"{{{{ {P} | int(0) }}}}"')),
    Case("T102", "action", "| float of a set in a >- block, guarded twin",
         data(block(">-", f"{{% set p = {P} %}}", "{{ p | float * 2 }}")),
         data(block(">-", f"{{% set p = {P} %}}", "{% if is_number(p) %}{{ p | float * 2 }}{% endif %}"))),
    Case("T102", "action", "| float in step variables, | literal block", variables(block("|", f"{{{{ {P} | float }}}}")),
         variables(block("|", f"{{{{ {P} | float if has_value('sensor.recall_power') else 0 }}}}"))),
    Case("T102", "action", "float() of trigger state vs states()", variables(f'"{{{{ float({P}) }}}}"'),
         variables('"{{ float(trigger.to_state.state) }}"')),
    Case("T102", "condition", "template condition | float", cond(f'"{{{{ {P} | float > 3 and {P} | float < 9 }}}}"'),
         cond(f'"{{{{ {P} | float(0) > 3 and {P} | float(0) < 9 }}}}"')),
    Case("T102", "trigger", "trigger variables | float vs trigger.to_state", trigger_vars(f'"{{{{ {P} | float }}}}"'),
         trigger_vars('"{{ trigger.to_state.state | float }}"')),
    Case("T102", "trigger", "template trigger | int",
         f"- trigger: template\n  value_template: \"{{{{ {P} | int > 4 }}}}\"\n",
         f"- trigger: template\n  value_template: \"{{{{ {P} | int(0) > 4 }}}}\"\n"),
    Case("T102", "automation", "automation variables | float", auto_vars(f'"{{{{ {P} | float }}}}"'),
         auto_vars('"{{ this.state | float }}"')),
    Case("T102", "template", "template entity state | float", entity(f'"{{{{ {P} | float * 2 }}}}"'),
         entity(f'"{{{{ {P} | float(0) * 2 }}}}"')),
    Case("T102", "template", "template entity >- block, this.state twin",
         multi([f"{{% set p = {P} %}}", "{{ p | float", "   + 1 }}"]),
         multi(["{% set p = this.state %}", "{{ p | float", "   + 1 }}"])),
    Case("T102", "template", "single-quoted with '' escapes", entity("'{{ states(''sensor.recall_power'') | int }}'"),
         entity("'{{ states(''sensor.recall_power'') | int(0) }}'")),
    # --- T103 states-dot-state --------------------------------------------------------------
    Case("T103", "action", "states.x.y.state in action data", data('"{{ states.sensor.recall_power.state }}"'),
         data(f'"{{{{ {P} }}}}"')),
    Case("T103", "template", "states.x.y.state in a template entity >- block",
         multi(["{{ states.sensor.recall_power.state", "   | float(0) }}"]),
         multi(["{{ states.sensor.recall_power.attributes.unit_of_measurement }}"])),
    Case("T103", "condition", "states.x.y.state in a template condition",
         cond("\"{{ states.light.recall_a.state == 'on' }}\""), cond("\"{{ 'states.light.recall_a.state' == 'on' }}\"")),
    Case("T103", "macro", "states.x.y.state in a macro", macro("{{ states.sensor.recall_power.state }}"),
         macro(f"{{{{ {P} }}}}{{# states.sensor.recall_power.state #}}")),
    # --- T104 template-mutation -------------------------------------------------------------
    Case("T104", "action", ".append in step variables", variables(block(">-", "{% set l = [] %}", "{{ l.append(1) }}")),
         variables(block(">-", "{% set l = [] + [1] %}", "{{ l }}"))),
    Case("T104", "template", ".update on a dict in a template entity",
         entity("\"{% set d = {} %}{{ d.update({'a': 1}) }}\""), entity("\"{% set d = dict(a=1) %}{{ d.a }}\"")),
    Case("T104", "macro", ".pop in a macro", macro("{% set l = [1, 2] %}{{ l.pop() }}"),
         macro("{% set l = [1, 2] %}{{ l | last }}{{ 'l.pop()' }}")),
    # --- R301 inside YAML templates ---------------------------------------------------------
    Case("R301", "action", "states() id in action data", data("\"{{ states('sensor.recall_typo') | int(0) }}\""),
         data(f'"{{{{ {P} | int(0) }}}}"'), quiet=("blueprint",)),
    Case("R301", "condition", "is_state() id in a template condition",
         cond("\"{{ is_state('light.recall_typo', 'on') }}\""), cond("\"{{ is_state('light.recall_a', 'on') }}\""),
         quiet=("blueprint",)),
    Case("R301", "template", "state_attr() id in a template entity >- block",
         multi(["{{ state_attr('light.recall_typo',", "              'brightness') | int(0) }}"]),
         multi(["{{ state_attr('light.recall_b',", "              'brightness') | int(0) }}"])),
]

# Templates inside the YAML that the scan leaves alone (origin unknown): a script field or a
# repeat's item. The same precision-first rule as a macro parameter.
GAPS += [
    Case("T102", "action", "script field or loop item (origin unknown)", variables('"{{ repeat.item | float }}"'), ""),
]

# Guard shapes added in 0.7.0 (house review): each guards in Jinja, so the bad side is the same shape
# without the guard and the twin is the guarded form.
R = "{% set r = states('sensor.recall_power') %}"
CASES += [
    Case("T102", "macro", "negated if-guard: the else branch is guarded",
         macro(R + "{% if is_number(r) %}0{% else %}{{ r | float }}{% endif %}"),
         macro(R + "{% if not is_number(r) %}0{% else %}{{ r | float }}{% endif %}")),
    Case("T102", "macro", "negated elif-guard in an or: later branches are guarded",
         macro(R + "{% if x %}1{% elif x > 2 or is_number(r) %}0{% elif x %}{{ r | int }}{% endif %}"),
         macro(R + "{% if x %}1{% elif x > 2 or not is_number(r) %}0{% elif x %}{{ r | int }}{% endif %}")),
    Case("T102", "macro", "inline if with no else", macro(R + "{{ r | float | round(1) if x }}"),
         macro(R + "{{ r | float | round(1) if is_number(r) }}")),
    Case("T102", "macro", "inline if whose value holds a call's brackets",
         macro(R + "{{ (r | float / 2) | round(2) if x else none }}"),
         macro(R + "{{ (r | float / 2) | round(2) if is_number(r) and x else none }}")),
    Case("T102", "macro", "inline if as a call's keyword argument",
         macro(R + "{{ dict(a=1, b=(r | float | round(0)) if x else none) }}"),
         macro(R + "{{ dict(a=1, b=(r | float | round(0)) if is_number(r) else none) }}")),
    Case("T102", "macro", "filter-form | is_number in an and chain",
         macro(R + "{{ not r | is_number and r | float > 1 }}"), macro(R + "{{ r | is_number and r | float > 1 }}")),
    Case("T102", "macro", "as_timestamp of a state vs of last_changed",
         macro("{{ as_timestamp(states('sensor.recall_power')) | int }}"),
         macro("{{ as_timestamp(states.sensor.recall_power.last_changed) | int }}")),
    Case("T102", "action", "as_timestamp of a state in YAML vs with a default",
         variables("\"{{ as_timestamp(states('sensor.recall_power')) | int }}\""),
         variables("\"{{ as_timestamp(states('sensor.recall_power'), 0) | int }}\"")),
    Case("T102", "template", "filter-form | is_number in a YAML >- block",
         multi([R, "{{ r | float > 1 and r | is_number }}"]), multi([R, "{{ r | is_number and r | float > 1 }}"])),
]

# A guard carried through another variable: `{% set ok = is_number(r) %}...{% if ok %}{{ r | float }}`.
# Following it needs value tracking; until then it is flagged, and an opt-out with its reason keeps it.


# Slice 4 review round: each case is a shape the review found; the twin is the safe spelling.
def avail_entity(avail: str, state: str, key: str = "state") -> str:
    return (f"- sensor:\n    - name: Recall level\n      availability: \"{avail}\"\n"
            + (f"      {key}: \"{state}\"\n" if key == "state" else f"      state: on\n      attributes:\n        x: \"{state}\"\n"))


OTHER = "states('sensor.recall_other')"
TRIGGERED = "- triggers:\n    - trigger: state\n      entity_id: sensor.recall_power\n "
CASES += [
    # H1: `A if G1 else B if G2 else C` is `A if G1 else (B if G2 else C)`; G2 guards B only.
    Case("T102", "macro", "chained inline if: a later test does not guard the first value",
         macro(R + "{{ r | float if is_number(" + OTHER + ") else 0 if is_number(r) else 1 }}"),
         macro(R + "{{ r | float if is_number(r) else 0 if is_number(" + OTHER + ") else 1 }}")),
    Case("T102", "macro", "chained inline if with no final else, in a set",
         macro(R + "{% set v = r | float if false else 0 if is_number(r) %}{{ v }}"),
         macro(R + "{% set v = 0 if false else r | float if is_number(r) %}{{ v }}")),
    Case("T102", "template", "banding idiom: the conversion sits in the first test",
         entity("\"{{ 'High' if " + P + " | float > 30 else 'Low' if is_number(" + P + ") else '?' }}\""),
         entity("\"{{ 'High' if is_number(" + P + ") and " + P + " | float > 30 else 'Low' }}\"")),
    # M1: a guard compared with false is a negation.
    Case("T102", "macro", "function guard compared == false",
         macro(R + "{% if is_number(r) == false %}{{ r | float }}{% endif %}"),
         macro(R + "{% if is_number(r) == true %}{{ r | float }}{% endif %}")),
    Case("T102", "macro", "function guard tested is false",
         macro(R + "{% if is_number(r) is false %}{{ r | float }}{% endif %}"),
         macro(R + "{% if is_number(r) is true %}{{ r | float }}{% endif %}")),
    Case("T102", "macro", "filter guard tested is false",
         macro(R + "{% if r | is_number is false %}{{ r | float }}{% endif %}"),
         macro(R + "{% if r | is_number is true %}{{ r | float }}{% endif %}")),
    Case("T102", "template", "filter guard compared != true, inline",
         entity("\"{{ " + P + " | float if (" + P + " | is_number) != true else 0 }}\""),
         entity("\"{{ " + P + " | float if (" + P + " | is_number) == true else 0 }}\"")),
    # M2: a template entity's availability renders first and blocks the rest unless True.
    Case("T102", "template", "availability guards another entity, not this one",
         avail_entity("{{ is_number(" + OTHER + ") }}", "{{ " + P + " | float }}"),
         avail_entity("{{ is_number(" + P + ") }}", "{{ " + P + " | float }}")),
    Case("T102", "template", "availability true is not a guard; has_value of this entity is",
         avail_entity("{{ true }}", "{{ " + P + " | float }}", key="attributes"),
         avail_entity("{{ has_value('sensor.recall_power') }}", "{{ " + P + " | float }}", key="attributes")),
    Case("T102", "template", "trigger-based entity: availability of another entity",
         TRIGGERED + avail_entity("{{ has_value('sensor.recall_other') }}", "{{ " + P + " | int }}")[1:],
         TRIGGERED + avail_entity("{{ " + P + " | is_number }}", "{{ " + P + " | int }}")[1:]),
    # L1: a local `*_state` set is a state object, not a run-time value.
    Case("T102", "template", "a local cur_state set is read from state",
         entity("\"{% set cur_state = states.sensor.recall_power %}{{ cur_state.state | float }}\""),
         entity("\"{% set cur_state = states.sensor.recall_power %}{{ cur_state.state | float(0) }}\"")),
    Case("T102", "automation", "an event trigger's new_state is a run-time value, a local set is not",
         auto_vars("\"{% set cur_state = states.sensor.recall_power %}{{ cur_state.state | int }}\""),
         auto_vars("\"{{ trigger.event.data.new_state.state | int }}\"")),
    # L2: as_timestamp raises on a non-date state whatever follows it.
    Case("T102", "template", "as_timestamp of a state then | int(0)",
         entity("\"{{ as_timestamp(" + P + ") | int(0) }}\""),
         entity("\"{{ as_timestamp(" + P + ", 0) | int(0) }}\"")),
    Case("T102", "template", "as_timestamp of a state inside arithmetic",
         entity("\"{{ (as_timestamp(" + P + ") + 5) | int }}\""),
         entity("\"{{ (as_timestamp(" + P + ", default=0) + 5) | int }}\"")),
    Case("T102", "macro", "filter-form as_timestamp of a state",
         macro(R + "{{ r | as_timestamp | int }}"), macro(R + "{{ r | as_timestamp(0) | int }}")),
    # L3: under an action's data, `description` is rendered.
    Case("T102", "action", "description field in action data",
         "- action: todo.add_item\n  target:\n    entity_id: todo.recall\n  data:\n    item: x\n"
         "    description: \"{{ " + P + " | int }}\"\n",
         "- action: todo.add_item\n  target:\n    entity_id: todo.recall\n  data:\n    item: x\n"
         "    description: \"{{ " + P + " | int(0) }}\"\n"),
    # L4: has_value's usual filter spelling takes the entity id.
    Case("T102", "macro", "quoted id | has_value guard",
         macro("{% if 'sensor.recall_other' | has_value %}{{ " + P + " | float }}{% endif %}"),
         macro("{% if 'sensor.recall_power' | has_value %}{{ " + P + " | float }}{% endif %}")),
    # round raises on a non-number with no default (core helpers/template/extensions/math.py:384-386).
    Case("T102", "macro", "| round of a state with no default",
         macro(R + "{{ r | round(1) }}"), macro(R + "{{ r | round(1, default=0) }}")),
    Case("T102", "template", "| round of a state, positional default",
         entity("\"{{ " + P + " | round }}\""), entity("\"{{ " + P + " | round(0, 'common', 0) }}\"")),
    Case("T102", "macro", "else of a test for the missing states is guarded",
         macro(R + "{% if r == 'on' or r == 'off' %}0{% else %}{{ as_timestamp(r) }}{% endif %}"),
         macro(R + "{% if r == 'unknown' or r == 'unavailable' %}0{% else %}{{ as_timestamp(r) }}{% endif %}")),
    Case("T102", "macro", "else of an in-test for the missing states is guarded",
         macro(R + "{% if r in ['x'] %}0{% else %}{{ r | float }}{% endif %}"),
         macro(R + "{% if r in ['unknown', 'unavailable'] %}0{% else %}{{ r | float }}{% endif %}")),
    # Round 2 review.
    Case("T102", "macro", "else of a not-in test for the missing states is where they are",
         macro(R + "{% if r not in ['unavailable', 'unknown'] %}0{% else %}{{ r | float }}{% endif %}"),
         macro(R + "{% if r not in ['unavailable', 'unknown'] %}{{ r | float }}{% else %}0{% endif %}")),
    Case("T102", "macro", "an elif's own test does not guard its own and chain",
         macro(R + "{% if x %}{% elif r | float > 0 and is_number(r) %}1{% endif %}"),
         macro(R + "{% if x %}{% elif is_number(r) and r | float > 0 %}1{% endif %}")),
    Case("T102", "template", "availability on the state does not guard an attribute",
         avail_entity("{{ has_value('sensor.recall_power') }}", "{{ state_attr('sensor.recall_power', 'x') | float }}"),
         avail_entity("{{ is_number(state_attr('sensor.recall_power', 'x')) }}",
                      "{{ state_attr('sensor.recall_power', 'x') | float }}")),
    Case("T102", "template", "availability on one attribute does not guard another",
         avail_entity("{{ is_number(state_attr('sensor.recall_power', 'y')) }}",
                      "{{ state_attr('sensor.recall_power', 'x') | float }}", key="attributes"),
         avail_entity("{{ is_number(state_attr('sensor.recall_power', 'x')) }}",
                      "{{ state_attr('sensor.recall_power', 'x') | float }}", key="attributes")),
    Case("T102", "macro", "a number after an aggregate and | default",
         macro("{{ state_attr('weather.recall', 'forecast') | default(0) | round(1) }}"),
         macro("{{ state_attr('weather.recall', 'forecast') | sum(attribute='p') | default(0) | round(1) }}")),
    Case("T102", "action", "a variables action with keys named availability and state is not an entity",
         "- variables:\n    availability: \"{{ is_number(" + P + ") }}\"\n    state: \"{{ " + P + " | float }}\"\n",
         "- variables:\n    availability: \"{{ is_number(" + P + ") }}\"\n    state: \"{{ " + P + " | float(0) }}\"\n"),
    Case("T102", "macro", "as_timestamp of strptime is reported at strptime",
         macro(R + "{{ as_timestamp(strptime(r, '%H:%M')) }}"),
         macro(R + "{{ as_timestamp(strptime(r, '%H:%M', none), 0) }}")),
]


# 0.8.1: `is not none` / `!= none` on an attribute is a guard, where the availability test is one `{{ ... }}`.
# Each bad case is the nearest shape that is not a guard; the twin is the guard.
AX = "state_attr('sensor.recall_power', 'x')"
AY = "state_attr('sensor.recall_power', 'y')"
CASES += [
    Case("T102", "template", "availability is not none on another attribute",
         avail_entity("{{ " + AY + " is not none }}", "{{ " + AX + " | float }}", key="attributes"),
         avail_entity("{{ " + AX + " is not none }}", "{{ " + AX + " | float }}", key="attributes")),
    Case("T102", "template", "availability is not none on another entity",
         avail_entity("{{ state_attr('sensor.recall_other', 'x') is not none }}", "{{ " + AX + " | float }}"),
         avail_entity("{{ " + AX + " != none }}", "{{ " + AX + " | float }}")),
    Case("T102", "template", "availability is none is not a guard, != none is",
         avail_entity("{{ " + AX + " is none }}", "{{ as_timestamp(" + AX + ") | int }}"),
         avail_entity("{{ " + AX + " != none }}", "{{ as_timestamp(" + AX + ") | int }}")),
    Case("T102", "template", "availability not (is not none) is not a guard",
         avail_entity("{{ not (" + AX + " is not none) }}", "{{ " + AX + " | float }}"),
         avail_entity("{{ (" + AX + " is not none) }}", "{{ " + AX + " | float }}")),
    Case("T102", "template", "availability is not none joined by or with another attribute",
         avail_entity("{{ " + AY + " is not none or " + AX + " is not none }}", "{{ " + AX + " | float }}"),
         avail_entity("{{ " + AY + " is not none and " + AX + " is not none }}", "{{ " + AX + " | float }}")),
    Case("T102", "template", "availability is not none on the attribute does not guard the state",
         avail_entity("{{ " + AX + " is not none }}", "{{ " + P + " | float }}"),
         avail_entity("{{ " + AX + " is not none and has_value('sensor.recall_power') }}", "{{ " + P + " | float }}")),
    Case("T102", "macro", "is not None (capital) is not a Jinja test, so not a guard",
         macro("{% if " + AX + " is not None %}{{ " + AX + " | float }}{% endif %}"),
         macro("{% if " + AX + " is not none %}{{ " + AX + " | float }}{% endif %}")),
    Case("T102", "macro", "!= NONE is an undefined name, so not a guard; != None is",
         macro("{{ " + AX + " | float if " + AX + " != NONE else 0 }}"),
         macro("{{ " + AX + " | float if " + AX + " != None else 0 }}")),
    Case("T102", "macro", "if is none: the body is not guarded, the else is",
         macro("{% if " + AX + " is none %}{{ " + AX + " | float }}{% endif %}"),
         macro("{% if " + AX + " is none %}0{% else %}{{ " + AX + " | float }}{% endif %}")),
    Case("T102", "macro", "inline if is not none on another attribute",
         macro("{{ " + AX + " | float if " + AY + " is not none else 0 }}"),
         macro("{{ " + AX + " | float if " + AX + " is not none else 0 }}")),
    Case("T102", "macro", "states() is not none is always true, not a guard",
         macro("{% if " + P + " is not none %}{{ " + P + " | float }}{% endif %}"),
         macro("{% if has_value('sensor.recall_power') %}{{ " + P + " | float }}{% endif %}")),
]


# --- T102: a guard counts only where it is the test, and covers only the expression it tests (0.8.2) ---
AD = "state_attr('sensor.recall_power', 'd')"
CASES += [
    Case("T102", "macro", "a guard inside iif() gates nothing",
         macro(R + "{{ r | float if iif(is_number(r), false, true) else 0 }}"),
         macro(R + "{{ r | float if is_number(r) else 0 }}")),
    Case("T102", "macro", "a guard inside a list is not the test",
         macro(R + "{% if [is_number(r)] %}{{ r | float }}{% endif %}"),
         macro(R + "{% if is_number(r) %}{{ r | float }}{% endif %}")),
    Case("T102", "macro", "a guard inside a string is not a guard",
         macro(R + "{% if 'is_number(r)' %}{{ r | float }}{% endif %}"),
         macro(R + "{% if is_number(r) %}{{ r | float }}{% endif %}")),
    Case("T102", "macro", "a guard compared to anything but true is not a guard",
         macro(R + "{% if has_value('sensor.recall_power') == (1 == 2) %}{{ r | float }}{% endif %}"),
         macro(R + "{% if has_value('sensor.recall_power') == true %}{{ r | float }}{% endif %}")),
    Case("T102", "macro", "is sameas false is not a guard",
         macro(R + "{% if r | is_number is sameas false %}{{ r | float }}{% endif %}"),
         macro(R + "{% if r | is_number %}{{ r | float }}{% endif %}")),
    Case("T102", "macro", "is number inside iif() gates nothing",
         macro(R + "{{ r | float if iif(r is number, false, true) else 0 }}"),
         macro(R + "{{ r | float if r is number else 0 }}")),
    Case("T102", "macro", "not in unavailable inside iif() gates nothing",
         macro(R + "{% if iif(r not in ['unavailable', 'unknown'], false, true) %}{{ r | float }}{% endif %}"),
         macro(R + "{% if r not in ['unavailable', 'unknown'] %}{{ r | float }}{% endif %}")),
    Case("T102", "macro", "is not none inside iif() gates nothing",
         macro("{{ " + AX + " | float if iif(" + AX + " is not none, false, true) else 0 }}"),
         macro("{{ " + AX + " | float if " + AX + " is not none else 0 }}")),
    Case("T102", "macro", "a guard inside iif() on the left of an and gates nothing",
         macro(R + "{% if iif(is_number(r), false, true) and true %}{{ r | float }}{% endif %}"),
         macro(R + "{% if true and is_number(r) %}{{ r | float }}{% endif %}")),
    Case("T102", "template", "availability is not none inside iif() gates nothing",
         avail_entity("{{ iif(" + AX + " is not none, false, true) }}", "{{ " + AX + " | float }}"),
         avail_entity("{{ " + AX + " is not none and true }}", "{{ " + AX + " | float }}")),
    Case("T102", "template", "availability is_number inside iif() gates nothing",
         avail_entity("{{ iif(is_number(" + AX + "), false, true) }}", "{{ " + AX + " | float }}"),
         avail_entity("{{ is_number(" + AX + ") and true }}", "{{ " + AX + " | float }}")),
    Case("T102", "macro", "an attribute guard does not cover its sub-item (subscript)",
         macro("{% if " + AD + " is not none %}{{ " + AD + "['t'] | float }}{% endif %}"),
         macro("{% if " + AD + "['t'] is number %}{{ " + AD + "['t'] | float }}{% endif %}")),
    Case("T102", "macro", "an attribute guard does not cover its sub-item (dot)",
         macro("{{ " + AD + ".t | float if " + AD + " != none else 0 }}"),
         macro("{{ " + AD + ".t | float if " + AD + ".t is number else 0 }}")),
    Case("T102", "macro", "is_number on an attribute does not cover its sub-item",
         macro("{% if is_number(" + AD + ") %}{{ " + AD + "['t'] | float }}{% endif %}"),
         macro("{% if " + AD + "['t'] is number %}{{ " + AD + "['t'] | float }}{% endif %}")),
    Case("T102", "macro", "a guard on one sub-item does not cover another",
         macro("{% if is_number(" + AD + "['u']) %}{{ " + AD + "['t'] | float }}{% endif %}"),
         macro("{% if " + AD + "['t'] is number %}{{ " + AD + "['t'] | float }}{% endif %}")),
    Case("T102", "template", "availability on an attribute does not cover its sub-item",
         avail_entity("{{ " + AD + " is not none }}", "{{ " + AD + "['t'] | float }}"),
         avail_entity("{{ " + AD + "['t'] is number }}", "{{ " + AD + "['t'] | float }}")),
    Case("T102", "macro", "whitespace control does not turn a non-guard into a guard",
         macro(R + "{{- iif(is_number(r), false, true) and r | float > 3 -}}"),
         macro(R + "{{- is_number(r) and r | float > 3 -}}")),
    Case("T102", "macro", "an inline if with no else and a trailing -}} keeps its guard",
         macro(R + "{{- r | float if iif(is_number(r), false, true) -}}"),
         macro(R + "{{- r | float if is_number(r) -}}")),
    Case("T102", "macro", "a guard in a set's and chain counts only when it is a guard",
         macro(R + "{% set v = iif(is_number(r), false, true) and r | float > 3 %}"),
         macro(R + "{% set v = is_number(r) and r | float > 3 %}")),
    # d['t'] is not none is true when the key is missing (Undefined is not None), so it does not guard d['t'] | float.
    Case("T102", "macro", "is not none on a sub-item is not a guard",
         macro("{% if " + AD + " is not none and " + AD + "['t'] is not none %}{{ " + AD + "['t'] | float }}{% endif %}"),
         macro("{% if " + AD + "['t'] is number %}{{ " + AD + "['t'] | float }}{% endif %}")),
    Case("T102", "macro", "a sub-item guard written with a dot covers the subscript read",
         macro("{% if is_number(" + AD + "['u']) %}{{ " + AD + "['t'] | float }}{% endif %}"),
         macro("{% if " + AD + ".t is number %}{{ " + AD + "['t'] | float }}{% endif %}")),
    Case("T102", "macro", "is sameas false is not a guard, is sameas true is",
         macro(R + "{% if is_number(r) is sameas false %}{{ r | float }}{% endif %}"),
         macro(R + "{% if is_number(r) is sameas true %}{{ r | float }}{% endif %}")),
]

# --- T102: a guard held in a variable, and a guard that covers only what it tests (0.8.3) -------------
# `f` holds an attribute, so a guard on `f` is a guard on the attribute, not on a key of it (`f['t']` is Undefined
# when the key is missing, and `float` of it raises). The twins use Jinja's `is number`, which is false for
# Undefined; each case was rendered with HA's float in tests/test_t102_render.py. `x` is the macro's argument,
# the entity id held in a variable.
FD = "{% set f = " + AD + " %}"
CASES += [
    Case("T102", "macro", "a guard on a variable holding an attribute does not cover its sub-item (is not none)",
         macro(FD + "{% if f is not none %}{{ f['t'] | float }}{% endif %}"),
         macro(FD + "{% if f['t'] is number %}{{ f['t'] | float }}{% endif %}")),
    Case("T102", "macro", "is_number on a variable holding an attribute does not cover its sub-item",
         macro(FD + "{% if is_number(f) %}{{ f['t'] | float }}{% endif %}"),
         macro(FD + "{% if f is not none and f['t'] is number %}{{ f['t'] | float }}{% endif %}")),
    Case("T102", "macro", "a variable's sub-item written with a dot",
         macro(FD + "{{ f.t | float if f is not none else 0 }}"),
         macro(FD + "{{ f.t | float if f.t is number else 0 }}")),
    Case("T102", "macro", "a guard on one sub-item of a variable does not cover another",
         macro(FD + "{% if f['u'] is number %}{{ f['t'] | float }}{% endif %}"),
         macro(FD + "{% if f['t'] is number %}{{ f['t'] | float }}{% endif %}")),
    Case("T102", "macro", "the else of a guard on the variable is not guarded for its sub-item",
         macro(FD + "{% if not is_number(f) %}0{% else %}{{ f['t'] | float }}{% endif %}"),
         macro(FD + "{% if not (f['t'] is number) %}0{% else %}{{ f['t'] | float }}{% endif %}")),
    Case("T102", "macro", "an and chain with a guard on the variable only",
         macro(FD + "{{ is_number(f) and f['t'] | float > 3 }}"),
         macro(FD + "{{ f['t'] is number and f['t'] | float > 3 }}")),
    Case("T102", "macro", "a value set from the sub-item of a variable",
         macro(FD + "{% set g = f['t'] %}{% if is_number(f) %}{{ g | float }}{% endif %}"),
         macro(FD + "{% set g = f['t'] %}{% if g is number %}{{ g | float }}{% endif %}")),
    Case("T102", "macro", "a guard on an entity id in a variable does not cover its attribute's sub-item",
         macro("{% if has_value(x) %}{{ state_attr(x, 'd')['t'] | float }}{% endif %}"),
         macro("{% if state_attr(x, 'd')['t'] is number %}{{ state_attr(x, 'd')['t'] | float }}{% endif %}")),
    Case("T102", "macro", "a guard on an attribute of an id in a variable does not cover the sub-item",
         macro("{% if is_number(state_attr(x, 'd')) %}{{ state_attr(x, 'd')['t'] | float }}{% endif %}"),
         macro("{% if state_attr(x, 'd')['t'] is number %}{{ state_attr(x, 'd')['t'] | float }}{% endif %}")),
    Case("T102", "macro", "has_value on an id in a variable does not cover its attribute",
         macro("{% if has_value(x) %}{{ state_attr(x, 'a') | float }}{% endif %}"),
         macro("{% if is_number(state_attr(x, 'a')) %}{{ state_attr(x, 'a') | float }}{% endif %}")),
    Case("T102", "macro", "a guard on one attribute does not cover another",
         macro("{% if is_number(" + AX + ") %}{{ " + AY + " | float }}{% endif %}"),
         macro("{% if is_number(" + AX + ") %}{{ " + AX + " | float }}{% endif %}")),
    Case("T102", "macro", "a guard on an attribute does not cover the state",
         macro("{% if is_number(" + AX + ") %}{{ " + P + " | float }}{% endif %}"),
         macro("{% if is_number(" + P + ") %}{{ " + P + " | float }}{% endif %}")),
    Case("T102", "macro", "has_value on the entity does not cover its attribute",
         macro("{% if has_value('sensor.recall_power') %}{{ " + AX + " | float }}{% endif %}"),
         macro("{% if is_number(" + AX + ") %}{{ " + AX + " | float }}{% endif %}")),
    Case("T102", "macro", "a state guard on the entity does not cover an attribute held in a variable",
         macro("{% set a = " + AX + " %}{% if is_number(" + P + ") %}{{ a | float }}{% endif %}"),
         macro("{% set a = " + AX + " %}{% if is_number(a) %}{{ a | float }}{% endif %}")),
    Case("T102", "macro", "a guard through get() covers the sub-item written with a subscript",
         macro("{% if is_number(" + AD + ".get('u')) %}{{ " + AD + "['t'] | float }}{% endif %}"),
         macro("{% if is_number(" + AD + ".get('t')) %}{{ " + AD + "['t'] | float }}{% endif %}")),
]


# --- T102: guards that raise or pass for a missing value (0.8.4) --------------------------------------
# HA's is_number is float(value) and float(Undefined) raises, so is_number() of a sub-item (`d['t']`, `d.t`) raises for
# a missing key where `d['t'] is number` does not. A missing attribute is none and a missing key is Undefined, and
# neither is in ['unknown', 'unavailable'], so `not in` and `!=` guard a state and not an attribute. Each was rendered
# in tests/test_t102_render.py. `is_number(d.get('t'))` is none-safe for a missing key and stays a guard.
NI = " not in ['unknown', 'unavailable']"
DOT = "states.sensor.recall_power.attributes.d.t"
CASES += [
    Case("T102", "macro", "is_number of a sub-item raises for a missing key",
         macro("{% if is_number(" + AD + "['t']) %}{{ " + AD + "['t'] | float }}{% endif %}"),
         macro("{% if " + AD + "['t'] is number %}{{ " + AD + "['t'] | float }}{% endif %}")),
    Case("T102", "macro", "is_number of a dotted sub-item raises for a missing key",
         macro("{{ " + AD + ".t | float if is_number(" + AD + ".t) else 0 }}"),
         macro("{{ " + AD + ".t | float if " + AD + ".t is number else 0 }}")),
    Case("T102", "macro", "the is_number filter on a sub-item raises for a missing key",
         macro("{% if " + AD + "['t'] | is_number %}{{ " + AD + "['t'] | float }}{% endif %}"),
         macro("{% if is_number(" + AD + ".get('t')) %}{{ " + AD + "['t'] | float }}{% endif %}")),
    Case("T102", "macro", "is_number of a variable's sub-item raises for a missing key",
         macro(FD + "{% if is_number(f.t) %}{{ f.t | float }}{% endif %}"),
         macro(FD + "{% if f.t is number %}{{ f.t | float }}{% endif %}")),
    Case("T102", "macro", "is_number of a variable set from a sub-item raises; one set from get() does not",
         macro(FD + "{% set g = f['t'] %}{% if is_number(g) %}{{ g | float }}{% endif %}"),
         macro(FD + "{% set g = f.get('t') %}{% if is_number(g) %}{{ g | float }}{% endif %}")),
    Case("T102", "macro", "is_number of a dotted attribute path raises for a missing key",
         macro("{% if is_number(" + DOT + ") %}{{ " + DOT + " | float }}{% endif %}"),
         macro("{% if " + DOT + " is number %}{{ " + DOT + " | float }}{% endif %}")),
    Case("T102", "template", "availability is_number of a sub-item raises for a missing key",
         avail_entity("{{ is_number(" + AD + "['t']) }}", "{{ " + AD + "['t'] | float }}"),
         avail_entity("{{ " + AD + "['t'] is number }}", "{{ " + AD + "['t'] | float }}")),
    Case("T102", "macro", "not in unavailable on an attribute is not a guard, on a state it is",
         macro("{% if " + AX + NI + " %}{{ " + AX + " | float }}{% endif %}"),
         macro("{% if " + P + NI + " %}{{ " + P + " | float }}{% endif %}")),
    Case("T102", "macro", "!= unavailable on an attribute is not a guard, on a state it is",
         macro("{{ " + AX + " | float if " + AX + " != 'unavailable' else 0 }}"),
         macro("{{ " + P + " | float if " + P + " != 'unavailable' else 0 }}")),
    Case("T102", "macro", "not in unavailable on a dotted attribute path is not a guard",
         macro("{% if " + DOT + NI + " %}{{ " + DOT + " | float }}{% endif %}"),
         macro("{% if " + DOT + " is number %}{{ " + DOT + " | float }}{% endif %}")),
    Case("T102", "macro", "not in unavailable on an attribute of an id in a variable is not a guard",
         macro("{% if state_attr(x, 'a')" + NI + " %}{{ state_attr(x, 'a') | float }}{% endif %}"),
         macro("{% if state_attr(x, 'a') is not none %}{{ state_attr(x, 'a') | float }}{% endif %}")),
    Case("T102", "macro", "the else of in unavailable on an attribute is not guarded, on a state it is",
         macro("{% if " + AX + " in ['unknown', 'unavailable'] %}0{% else %}{{ " + AX + " | float }}{% endif %}"),
         macro("{% if " + P + " in ['unknown', 'unavailable'] %}0{% else %}{{ " + P + " | float }}{% endif %}")),
    Case("T102", "macro", "not in unavailable on a variable holding an attribute is not a guard",
         macro("{% set a = " + AX + " %}{% if a" + NI + " %}{{ a | float }}{% endif %}"),
         macro("{% set a = " + P + " %}{% if a" + NI + " %}{{ a | float }}{% endif %}")),
    Case("T102", "template", "availability not in unavailable on an attribute is not a guard",
         avail_entity("{{ " + AX + NI + " }}", "{{ " + AX + " | float }}"),
         avail_entity("{{ " + P + NI + " }}", "{{ " + P + " | float }}")),
    Case("T102", "macro", "is not none on a variable holding a state is always true, not a guard",
         macro("{% set s = " + P + " %}{% if s is not none %}{{ s | float }}{% endif %}"),
         macro("{% set a = " + AX + " %}{% if a is not none %}{{ a | float }}{% endif %}")),
    Case("T102", "macro", "!= none on a variable holding an attribute guards it, not another attribute",
         macro("{% set a = " + AY + " %}{% if a != none %}{{ " + AX + " | float }}{% endif %}"),
         macro("{% set a = " + AX + " %}{{ a | float if a != none else 0 }}")),
    Case("T102", "macro", "the else of is none on a variable holding an attribute is guarded, the body is not",
         macro("{% set a = " + AX + " %}{% if a is none %}{{ a | float }}{% endif %}"),
         macro("{% set a = " + AX + " %}{% if a is none %}0{% else %}{{ a | float }}{% endif %}")),
    Case("T102", "macro", "is not none on a variable does not guard a sub-item of it",
         macro("{% set a = " + AX + " %}{% if a is not none %}{{ a['t'] | float }}{% endif %}"),
         macro("{% set a = " + AX + " %}{% if a is not none and a['t'] is number %}{{ a['t'] | float }}{% endif %}")),
    Case("T102", "macro", "not in on the state of trigger.to_state guards it, not another object's",
         macro("{% if trigger.from_state.state" + NI + " %}{{ trigger.to_state.state | float }}{% endif %}"),
         macro("{% if trigger.to_state.state" + NI + " %}{{ trigger.to_state.state | float }}{% endif %}")),
    Case("T102", "macro", "not in on the state of trigger.to_state is not a guard for its attributes",
         macro("{% if trigger.to_state.state" + NI + " %}{{ trigger.to_state.attributes.t | float }}{% endif %}"),
         macro("{% if trigger.to_state.attributes.t is number %}{{ trigger.to_state.attributes.t | float }}{% endif %}")),
    Case("T102", "macro", "an id held as ('id') is the literal id, another id is not",
         macro("{% set i = ('sensor.recall_other') %}{% if " + AX + " is not none %}{{ state_attr(i, 'x') | float }}{% endif %}"),
         macro("{% set i = ('sensor.recall_power') %}{% if " + AX + " is not none %}{{ state_attr(i, 'x') | float }}{% endif %}")),
    Case("T102", "macro", "an id held as 'id' | lower is the literal id, another id is not",
         macro("{% set i = 'sensor.recall_other' | lower %}{% if state_attr(i, 'x') is not none %}{{ " + AX + " | float }}{% endif %}"),
         macro("{% set i = 'sensor.recall_power' | lower %}{% if state_attr(i, 'x') is not none %}{{ " + AX + " | float }}{% endif %}")),
    Case("T102", "macro", "a guard on the literal id covers a read through an id held in a variable",
         macro("{% set i = 'sensor.recall_other' %}{% if has_value('sensor.recall_power') %}{{ states(i) | float }}{% endif %}"),
         macro("{% set i = 'sensor.recall_power' %}{% if has_value('sensor.recall_power') %}{{ states(i) | float }}{% endif %}")),
]


# --- T102: fix round on 0.8.4 -----------------------------------------------------------------------
SDP = "states.sensor.recall_power.attributes.z"
CASES += [
    Case("T102", "macro", "a key named state of a variable is a key, not a state object's state",
         macro(FD + "{% if f.state != 'unavailable' %}{{ f.state | float }}{% endif %}"),
         macro(FD + "{% if f.state is number %}{{ f.state | float }}{% endif %}")),
    Case("T102", "macro", "a key named state after attributes is a key, not the state",
         macro("{% if this.attributes.state" + NI + " %}{{ this.attributes.state | float }}{% endif %}"),
         macro("{% if this.state" + NI + " %}{{ this.state | float }}{% endif %}")),
    Case("T102", "macro", "is_number of a key named state raises for a missing key",
         macro(FD + "{% if is_number(f['state']) %}{{ f['state'] | float }}{% endif %}"),
         macro("{% if is_number(trigger.to_state.state) %}{{ trigger.to_state.state | float }}{% endif %}")),
    Case("T102", "macro", "a string 'none' in the not-in list is not none",
         macro("{% if " + AX + " not in ['unknown', 'unavailable', 'none'] %}{{ " + AX + " | float }}{% endif %}"),
         macro("{% if " + AX + " not in ['unknown', 'unavailable', none] %}{{ " + AX + " | float }}{% endif %}")),
    Case("T102", "macro", "none in the not-in list does not guard a sub-item key",
         macro(FD + "{% if f['t'] not in ['unknown', 'unavailable', none] %}{{ f['t'] | float }}{% endif %}"),
         macro(FD + "{% if f['t'] is number %}{{ f['t'] | float }}{% endif %}")),
    Case("T102", "macro", "none in the not-in list does not guard a states. attribute path",
         macro("{% if " + SDP + " not in ['unknown', 'unavailable', none] %}{{ " + SDP + " | float }}{% endif %}"),
         macro("{% if state_attr('sensor.recall_power', 'z') not in ['unknown', 'unavailable', none] %}"
               "{{ state_attr('sensor.recall_power', 'z') | float }}{% endif %}")),
    Case("T102", "template", "availability none in the not-in list guards state_attr, not a states. path",
         avail_entity("{{ " + SDP + " not in ['unknown', 'unavailable', none] }}", "{{ " + SDP + " | float }}"),
         avail_entity("{{ " + AX + " not in ['unknown', 'unavailable', none] }}", "{{ " + AX + " | float }}")),
    Case("T102", "macro", "is not none on a variable set from a states. attribute path is not a guard",
         macro("{% set f = " + SDP + " %}{% if f is not none %}{{ f | float }}{% endif %}"),
         macro("{% set f = " + AX + " %}{% if f is not none %}{{ f | float }}{% endif %}")),
    Case("T102", "macro", "is not none on a states. attribute path is not a guard",
         macro("{% if " + SDP + " is not none %}{{ " + SDP + " | float }}{% endif %}"),
         macro("{% if " + SDP + " is number %}{{ " + SDP + " | float }}{% endif %}")),
    Case("T102", "template", "availability is not none on a states. attribute path is not a guard",
         avail_entity("{{ " + SDP + " is not none }}", "{{ " + SDP + " | float }}"),
         avail_entity("{{ " + AX + " is not none }}", "{{ " + AX + " | float }}")),
    Case("T102", "macro", "get() after a sub-item raises for a missing key",
         macro("{% if is_number(" + AD + "['t'].get('u')) %}{{ " + AD + "['t'].get('u') | float }}{% endif %}"),
         macro("{% if " + AD + "['t'].get('u') is number %}{{ " + AD + "['t'].get('u') | float }}{% endif %}")),
]


# --- T102: fix round 2 on 0.8.4 ----------------------------------------------------------------------
SDS = "states.sensor.recall_power.state"
CASES += [
    Case("T102", "macro", "is not none on a variable set from a filtered attribute is not a guard",
         macro("{% set a = " + AX + " | replace(',', '.') %}{% if a is not none %}{{ a | float }}{% endif %}"),
         macro("{% set a = " + AX + " %}{% if a is not none %}{{ a | float }}{% endif %}")),
    Case("T102", "macro", "!= none on a variable set from an attribute joined with ~ is not a guard",
         macro("{% set a = " + AX + " ~ '' %}{{ a | float if a != none else 0 }}"),
         macro("{% set a = " + AX + " %}{{ a | float if a != none else 0 }}")),
    Case("T102", "macro", "a variable named *_state is not a state object",
         macro("{% set battery_state = " + AD + " %}{% if battery_state.state" + NI + " %}{{ battery_state.state | float }}{% endif %}"),
         macro("{% if trigger.to_state.state" + NI + " %}{{ trigger.to_state.state | float }}{% endif %}")),
    Case("T102", "macro", "is_number of states.x.y.state stays a guard (the entity is assumed to exist)",
         macro("{% if is_number(states.sensor.recall_other.state) %}{{ " + SDS + " | float }}{% endif %}"),
         macro("{% if is_number(" + SDS + ") %}{{ " + SDS + " | float }}{% endif %}")),
    Case("T102", "macro", "the is_number filter on states.x.y.state stays a guard",
         macro("{% if states.sensor.recall_other.state | is_number %}{{ " + SDS + " | float }}{% endif %}"),
         macro("{% if " + SDS + " | is_number %}{{ " + SDS + " | float }}{% endif %}")),
    Case("T102", "macro", "is_number of a variable set from states.x.y.state stays a guard",
         macro("{% set s = " + SDS + " %}{% if is_number(" + AX + ") %}{{ s | float }}{% endif %}"),
         macro("{% set s = " + SDS + " %}{% if is_number(s) %}{{ s | float }}{% endif %}")),
]


# --- T102: fix round 3 on 0.8.4 ----------------------------------------------------------------------
CASES += [
    Case("T102", "macro", "is_number of a variable named *_state holding an attribute raises for a missing key",
         macro("{% set new_state = " + AD + " %}{% if is_number(new_state.state) %}{{ new_state.state | float }}{% endif %}"),
         macro("{% if is_number(new_state.state) %}{{ new_state.state | float }}{% endif %}")),
    Case("T102", "macro", "!= unavailable on a variable named *_state holding an attribute is not a guard",
         macro("{% set new_state = " + AD + " %}{% if new_state.state != 'unavailable' %}{{ new_state.state | float }}{% endif %}"),
         macro("{% set new_state = states.sensor.recall_power %}{% if new_state.state != 'unavailable' %}{{ new_state.state | float }}{% endif %}")),
    Case("T102", "macro", "not in on a variable named *_state set from trigger.to_state is a guard, from an attribute not",
         macro("{% set new_state = " + AD + " %}{% if new_state.state" + NI + " %}{{ new_state.state | float }}{% endif %}"),
         macro("{% set new_state = trigger.to_state %}{% if new_state.state" + NI + " %}{{ new_state.state | float }}{% endif %}")),
]


# --- T102: fix round 4 on 0.8.4 ----------------------------------------------------------------------
CASES += [
    Case("T102", "macro", "not in on a *_state variable set from an attributes mapping is a key, not a guard",
         macro("{% set g_state = states.sensor.recall_power.attributes %}{% if g_state.state" + NI + " %}{{ g_state.state | float }}{% endif %}"),
         macro("{% set g_state = states.sensor.recall_power %}{% if g_state.state" + NI + " %}{{ g_state.state | float }}{% endif %}")),
    Case("T102", "macro", "!= unavailable on a *_state variable set from a defaulted attribute is not a guard",
         macro("{% set g_state = " + AD + " | default({}) %}{% if g_state.state != 'unavailable' %}{{ g_state.state | float }}{% endif %}"),
         macro("{% set g_state = this %}{% if g_state.state != 'unavailable' %}{{ g_state.state | float }}{% endif %}")),
    Case("T102", "macro", "is_number on a *_state variable set from this.attributes is not a guard",
         macro("{% set g_state = this.attributes %}{% if is_number(g_state.state) %}{{ g_state.state | float }}{% endif %}"),
         macro("{% set g_state = trigger.to_state %}{% if is_number(g_state.state) %}{{ g_state.state | float }}{% endif %}")),
]


# --- T102: fix round 5 on 0.8.4 ----------------------------------------------------------------------
CASES += [
    Case("T102", "macro", "is_number on a *_state variable set from one element of expand() is a guard, a mapping from it is not",
         macro("{% set n_state = expand('sensor.recall_power') | map(attribute='attributes') | first %}"
               "{% if is_number(n_state.state) %}{{ n_state.state | float }}{% endif %}"),
         macro("{% set n_state = expand('sensor.recall_power') | first %}"
               "{% if is_number(n_state.state) %}{{ n_state.state | float }}{% endif %}")),
    Case("T102", "macro", "is_number on a *_state variable set from an inline if: both branches must be state objects",
         macro("{% set n_state = states.sensor.recall_power if x else " + AD + " %}"
               "{% if is_number(n_state.state) %}{{ n_state.state | float }}{% endif %}"),
         macro("{% set n_state = states.sensor.recall_power if x else this %}"
               "{% if is_number(n_state.state) %}{{ n_state.state | float }}{% endif %}")),
]


# --- T102: a variable set again between the guard and the read (0.8.5, #18) -------------------------
CASES += [
    Case("T102", "macro", "an id variable set to another id after has_value(x) vs set to the same id",
         macro("{% set i = 'sensor.recall_power' %}{% if has_value(i) %}{% set i = 'sensor.recall_other' %}{{ states(i) | float }}{% endif %}"),
         macro("{% set i = 'sensor.recall_power' %}{% if has_value(i) %}{% set i = 'sensor.recall_power' %}{{ states(i) | float }}{% endif %}")),
    Case("T102", "macro", "an id variable set again inside a nested branch (whitespace control) vs set after the read",
         macro("{% set i = 'sensor.recall_power' %}{% if has_value(i) %}{% if x %}{%- set i = 'sensor.recall_other' -%}{% endif %}{{ states(i) | float }}{% endif %}"),
         macro("{% set i = 'sensor.recall_power' %}{% if has_value(i) %}{{ states(i) | float }}{% if x %}{%- set i = 'sensor.recall_other' -%}{% endif %}{% endif %}")),
    Case("T102", "macro", "a value variable set again inside the guarded branch vs another variable set",
         macro("{% set v = states('sensor.recall_power') %}{% if is_number(v) %}{% set v = states('sensor.recall_other') %}{{ v | float }}{% endif %}"),
         macro("{% set v = states('sensor.recall_power') %}{% if is_number(v) %}{% set w = states('sensor.recall_other') %}{{ v | float }}{% endif %}")),
    Case("T102", "macro", "a set in the branch the read is in vs a set in an earlier branch that never runs with it",
         macro("{% set i = 'sensor.recall_power' %}{% if has_value(i) %}{% if x %}{% else %}{% set i = 'sensor.recall_other' %}{{ states(i) | float }}{% endif %}{% endif %}"),
         macro("{% set v = states('sensor.recall_power') %}{% if not is_number(v) %}{% set v = 0 %}{% else %}{{ v | float }}{% endif %}")),
    Case("T102", "macro", "a set inside a for loop and read inside it vs read after endfor (a loop's set does not leak)",
         macro("{% set i = 'sensor.recall_power' %}{% if has_value(i) %}{% for n in x %}{% set i = 'sensor.recall_other' %}{{ states(i) | float }}{% endfor %}{% endif %}"),
         macro("{% set i = 'sensor.recall_power' %}{% if has_value(i) %}{% for n in x %}{% set i = 'sensor.recall_other' %}{% endfor %}{{ states(i) | float }}{% endif %}")),
    Case("T102", "macro", "an attribute variable set again after is not none vs not set again",
         macro("{% set a = " + AX + " %}{% if a is not none %}{% set a = state_attr('sensor.recall_other', 'x') %}{{ a | float }}{% endif %}"),
         macro("{% set a = " + AX + " %}{% if a is not none %}{{ a | float }}{% endif %}")),
]


# --- T102: .state of a state-object variable (#22), a guard outside a macro (#23) (0.8.6) -------------
CASES += [
    Case("T102", "macro", ".state of a variable set from states.x.y vs the same read behind is_number",
         macro("{% set s = states.sensor.recall_power %}{{ s.state | float }}"),
         macro("{% set s = states.sensor.recall_power %}{% if is_number(s.state) %}{{ s.state | float }}{% endif %}")),
    Case("T102", "macro", ".state of a variable after is_number, then the variable is set to another entity vs not set again",
         macro("{% set s = states.sensor.recall_power %}{% if is_number(s.state) %}{% set s = states.sensor.recall_other %}"
               "{{ s.state | float }}{% endif %}"),
         macro("{% set s = states.sensor.recall_power %}{% if has_value('sensor.recall_power') %}{{ s.state | float }}{% endif %}")),
    Case("T102", "macro", "a guard outside a macro definition vs the guard inside its body",
         "{% if has_value('sensor.recall_power') %}{% macro recall() %}{{ states('sensor.recall_power') | float }}{% endmacro %}{% endif %}\n",
         "{% macro recall() %}{% if has_value('sensor.recall_power') %}{{ states('sensor.recall_power') | float }}{% endif %}{% endmacro %}\n"),
    Case("T102", "macro", "a guard outside the outer macro, the read after an inner macro vs a guard in the outer body",
         "{% if has_value('sensor.recall_power') %}{% macro recall() %}{% macro inner() %}x{% endmacro %}{{ states('sensor.recall_power') | float }}{% endmacro %}{% endif %}\n",
         "{% macro recall() %}{% if has_value('sensor.recall_power') %}{% macro inner() %}x{% endmacro %}{{ states('sensor.recall_power') | float }}{% endif %}{% endmacro %}\n"),
    Case("T102", "macro", ".state of a variable set from one element of expand() vs behind is_number",
         macro("{% set s = expand('sensor.recall_power') | first %}{{ s.state | float }}"),
         macro("{% set s = expand('sensor.recall_power') | first %}{% if is_number(s.state) %}{{ s.state | float }}{% endif %}")),
]


# --- T102: more ways to hold a state object in a variable (#25) (0.8.7) ------------------------------
CASES += [
    Case("T102", "macro", "an alias of an alias of a state object vs the same behind is_number",
         macro("{% set s = states.sensor.recall_power %}{% set t = s %}{{ t.state | float }}"),
         macro("{% set s = states.sensor.recall_power %}{% set t = s %}{% if is_number(t.state) %}{{ t.state | float }}{% endif %}")),
    Case("T102", "macro", "a state object from states['<id>'] vs the same behind has_value",
         macro("{% set s = states['sensor.recall_power'] %}{{ s.state | float }}"),
         macro("{% set s = states['sensor.recall_power'] %}{% if has_value('sensor.recall_power') %}{{ s.state | float }}{% endif %}")),
    Case("T102", "macro", "a {% with %} binding of a state object vs the same behind is_number",
         macro("{% with s = states.sensor.recall_power %}{{ s.state | float }}{% endwith %}"),
         macro("{% with s = states.sensor.recall_power %}{% if is_number(s.state) %}{{ s.state | float }}{% endif %}{% endwith %}")),
    Case("T102", "macro", "a loop over expand() vs the same behind is_number on the loop variable",
         macro("{% for s in expand('group.recall_all') %}{{ s.state | float }}{% endfor %}"),
         macro("{% for s in expand('group.recall_all') %}{% if is_number(s.state) %}{{ s.state | float }}{% endif %}{% endfor %}")),
    Case("T102", "macro", "a loop over a domain's states vs the loop keeping only numeric states",
         macro("{% for s in states.sensor | selectattr('attributes.device_class', 'eq', 'power') %}{{ s.state | float }}{% endfor %}"),
         macro("{% for s in states.sensor | selectattr('state', 'is_number') %}{{ s.state | float }}{% endfor %}")),
    Case("T102", "macro", "a loop over expand() vs a loop over something that is not state objects",
         macro("{% for s in expand('group.recall_all') | list %}{{ s.state | float }}{% endfor %}"),
         macro("{% for s in x | list %}{{ s.state | float }}{% endfor %}")),
    Case("T102", "macro", "s['state'] of a state object vs the same behind is_number",
         macro("{% set s = states.sensor.recall_power %}{{ s['state'] | float }}"),
         macro("{% set s = states.sensor.recall_power %}{% if is_number(s['state']) %}{{ s['state'] | float }}{% endif %}")),
]


# --- T102: a guard on one entity and an inline-if object of two (#26) (0.8.7) ------------------------
CASES += [
    Case("T102", "macro", "an inline if of two state objects behind a guard on one vs a guard on both",
         macro("{% set s = states.sensor.recall_power if x else states.sensor.recall_other %}"
               "{% if has_value('sensor.recall_power') %}{{ s.state | float }}{% endif %}"),
         macro("{% set s = states.sensor.recall_power if x else states.sensor.recall_other %}"
               "{% if has_value('sensor.recall_power') and has_value('sensor.recall_other') %}{{ s.state | float }}{% endif %}")),
    Case("T102", "macro", "an inline if of two state objects behind is_number of one entity vs is_number of the variable's state",
         macro("{% set s = states.sensor.recall_power if x else states.sensor.recall_other %}"
               "{% if is_number(states('sensor.recall_other')) %}{{ s.state | float }}{% endif %}"),
         macro("{% set s = states.sensor.recall_power if x else states.sensor.recall_other %}"
               "{% if is_number(s.state) %}{{ s.state | float }}{% endif %}")),
]


# --- T102: guards that covered more than they test (#28) (0.10.0) ------------------------------------
CASES += [
    Case("T102", "macro", "not in on a whole state object vs on its state",
         macro("{% set s = states.sensor.recall_power %}{% if s not in ['unknown', 'unavailable'] %}{{ s.state | float }}{% endif %}"),
         macro("{% set s = states.sensor.recall_power %}{% if s.state not in ['unknown', 'unavailable'] %}"
               "{{ s.state | float }}{% endif %}")),
    Case("T102", "macro", "has_value of a group before reading a member vs has_value of the member",
         macro("{% set m = expand('group.recall_all') | first %}{% if has_value('group.recall_all') %}{{ m.state | float }}{% endif %}"),
         macro("{% set m = expand('group.recall_all') | first %}{% if has_value(m.entity_id) %}{{ m.state | float }}{% endif %}")),
]
GAPS += [
    # An inline `if` over two reads is judged as one value: a guard on either entity is taken to cover both.
    Case("T102", "macro", "inline if of two state strings behind a guard on one",
         macro("{% set v = states('sensor.recall_power') if x else states('sensor.recall_other') %}"
               "{% if has_value('sensor.recall_power') %}{{ v | float }}{% endif %}"), ""),
    # A comparison in the condition makes the whole expression read as a boolean.
    Case("T102", "macro", "inline if with a comparison in its condition",
         macro("{% set v = states('sensor.recall_power') if x == 1 else 0 %}{{ v | float }}"), ""),
]


# --- T102: a regex test on a state (0.8.7) -----------------------------------------------------------
CASES += [
    Case("T102", "macro", "a regex_match whose pattern matches 'unavailable' vs one that does not",
         macro("{% set s = states('sensor.recall_power') %}{% if s | regex_match('^[a-z0-9.]+$') %}{{ s | float }}{% endif %}"),
         macro("{% set s = states('sensor.recall_power') %}{% if s | regex_match('^[0-9.]+$') %}{{ s | float }}{% endif %}")),
    Case("T102", "macro", "a negated regex test vs the positive one, on the state of a loop variable",
         macro("{% for e in states.sensor %}{% if e.state is not match('^[0-9.]+$') %}{{ e.state | float }}{% endif %}{% endfor %}"),
         macro("{% for e in states.sensor %}{% if e.state | string | regex_match('^[0-9.]+$') %}{{ e.state | float }}{% endif %}{% endfor %}")),
    Case("T102", "macro", "a regex_search with a pattern held in a variable vs a literal pattern",
         macro("{% if states('sensor.recall_power') | regex_search(x) %}{{ states('sensor.recall_power') | float }}{% endif %}"),
         macro("{% if states('sensor.recall_power') | regex_search('^[0-9]') %}{{ states('sensor.recall_power') | float }}{% endif %}")),
]


# --- T102: review fixes for 0.8.7 --------------------------------------------------------------------
CASES += [
    Case("T102", "macro", "a regex test on a whole state object vs on its state string",
         macro("{% if states.sensor.recall_power | regex_search('^\\\\d') %}{{ states.sensor.recall_power.state | float }}{% endif %}"),
         macro("{% if states.sensor.recall_power.state | regex_search('^\\\\d') %}{{ states.sensor.recall_power.state | float }}{% endif %}")),
    Case("T102", "macro", "a regex test on a slice of the state vs on the state",
         macro("{% if states('sensor.recall_power')[3:] | regex_match('^[0-9]') %}{{ states('sensor.recall_power') | float }}{% endif %}"),
         macro("{% if states('sensor.recall_power') | regex_match('^[0-9]') %}{{ states('sensor.recall_power') | float }}{% endif %}")),
    Case("T102", "macro", "a loop over expand() filtered on an attribute vs filtered by has_value on the entity",
         macro("{% for s in expand('group.recall_all') | selectattr('entity_id', 'search', 'power') %}{{ s.state | float }}{% endfor %}"),
         macro("{% for s in expand('group.recall_all') | selectattr('entity_id', 'has_value') %}{{ s.state | float }}{% endfor %}")),
    Case("T102", "macro", "a loop with a skip that is not the whole body vs an early continue on the state",
         macro("{% for s in expand('group.recall_all') %}{% if not is_number(s.state) %}x{% continue %}{% endif %}{{ s.state | float }}{% endfor %}"),
         macro("{% for s in expand('group.recall_all') %}{% if not is_number(s.state) %}{% continue %}{% endif %}{{ s.state | float }}{% endfor %}")),
]


# --- T102: review fixes, round two (0.8.7) ----------------------------------------------------------
CASES += [
    Case("T102", "macro", "a loop kept by rejectattr has_value (the missing ones) vs selectattr has_value",
         macro("{% for s in expand('group.recall_all') | rejectattr('entity_id', 'has_value') %}{{ s.state | float }}{% endfor %}"),
         macro("{% for s in expand('group.recall_all') | selectattr('entity_id', 'has_value') %}{{ s.state | float }}{% endfor %}")),
    Case("T102", "macro", "a loop filtered by is_state 'unavailable' vs by is_state 'on'",
         macro("{% for s in expand('group.recall_all') | selectattr('entity_id', 'is_state', 'unavailable') %}{{ s.state | float }}{% endfor %}"),
         macro("{% for s in expand('group.recall_all') | selectattr('entity_id', 'is_state', 'on') %}{{ s.state | float }}{% endfor %}")),
    Case("T102", "macro", "a regex test on a variable set from .upper() vs set from the state",
         macro("{% set v = states('sensor.recall_power').upper() %}{% if v | regex_match('^[A-Z0-9]+$') %}{{ v | float }}{% endif %}"),
         macro("{% set v = states('sensor.recall_power') %}{% if v | regex_match('^[0-9]+$') %}{{ v | float }}{% endif %}")),
    Case("T102", "macro", "a skip before the read, read in the loop's else vs read in the body",
         macro("{% for x in y %}{% if not has_value('sensor.recall_power') %}{% continue %}{% endif %}x{% else %}{{ states('sensor.recall_power') | float }}{% endfor %}"),
         macro("{% for x in y %}{% if not has_value('sensor.recall_power') %}{% continue %}{% endif %}{{ states('sensor.recall_power') | float }}{% else %}x{% endfor %}")),
    Case("T102", "macro", "a regex test whose pattern does not start with a digit vs one that does",
         macro("{% if states('sensor.recall_power') | regex_match('^(?:.*.*){20}[0-9]$') %}{{ states('sensor.recall_power') | float }}{% endif %}"),
         macro("{% if states('sensor.recall_power') | regex_match('^[0-9][0-9.]*$') %}{{ states('sensor.recall_power') | float }}{% endif %}")),
    Case("T102", "macro", "a loop kept by rejectattr is_state of one missing value vs of unknown and unavailable",
         macro("{% for s in expand('group.recall_all') | rejectattr('entity_id', 'is_state', 'unavailable') %}{{ s.state | float }}{% endfor %}"),
         macro("{% for s in expand('group.recall_all') | rejectattr('entity_id', 'is_state', ['unknown', 'unavailable']) %}{{ s.state | float }}{% endfor %}")),
]


# --- T105 macro-import-not-found, T106 macro-needs-context (0.8.0) ----------------------------
# The importing template is a YAML scalar; harness.MACRO_LIBRARY holds recall.jinja and sub/deep.jinja.
# T106 reads the importing template's variables, which a macro file that imports does not have. Per the HA
# docs, `trigger` exists only where a trigger runs (an automation, a trigger-based template entity), and
# `this` in automations, template entities and (HA core) scripts; `with context` cannot help elsewhere. A
# template trigger renders before any trigger has run: in an automation it has `this` and the trigger_variables
# (core components/automation/entity.py:831-844), in a template block the trigger_variables only
# (components/template/coordinator.py:140-156).
NO_MACRO_FILE = ("macro_file",)
NO_TRIGGER = ("macro_file", "template_entity", "script", "automation_trigger", "block_trigger")
NO_THIS = ("macro_file", "block_trigger")
TOP_READ = "\n### custom_templates/top.jinja\n{% set t = trigger.id %}{% macro m() %}x{% endmacro %}"


def imp(body: str) -> str:
    return '"' + body.replace('"', '\\"') + '"'


CASES += [
    Case("T105", "import", "name without .jinja", imp("{% from 'recall' import pure %}{{ pure('x.y') }}"),
         imp("{% from 'recall.jinja' import pure %}{{ pure('x.y') }}")),
    Case("T105", "import", "subfolder left out", imp("{% from 'deep.jinja' import deep %}{{ deep() }}"),
         imp("{% from 'sub/deep.jinja' import deep %}{{ deep() }}")),
    Case("T105", "import", "no such file", imp("{% import 'recal.jinja' as r %}{{ r.pure('x.y') }}"),
         imp("{% import 'recall.jinja' as r %}{{ r.pure('x.y') }}")),
    Case("T105", "import", "custom_templates/ prefix vs a name built at run time",
         imp("{% from 'custom_templates/recall.jinja' import pure %}{{ pure('x.y') }}"),
         imp("{% from 'sub/' ~ 'deep' ~ '.jinja' import deep %}{{ deep() }}")),
    Case("T105", "import", "include of a missing file vs ignore missing", imp("{% include 'nothing.jinja' %}"),
         imp("{% include 'nothing.jinja' ignore missing %}")),
    Case("T105", "import", "file over 5 MiB",
         imp("{% from 'big.jinja' import m %}{{ m() }}") + "\n### custom_templates/big.jinja\n!big",
         imp("{% from 'big.jinja' import m %}{{ m() }}") + "\n### custom_templates/big.jinja\n{% macro m() %}{% endmacro %}"),
    Case("T106", "import", "macro reads trigger", imp("{% from 'recall.jinja' import by_trigger %}{{ by_trigger() }}"),
         imp("{% from 'recall.jinja' import by_trigger with context %}{{ by_trigger() }}"), quiet=NO_TRIGGER),
    Case("T106", "import", "macro reads this; one that takes it as an argument",
         imp("{% from 'recall.jinja' import by_this %}{{ by_this() }}"),
         imp("{% from 'arg.jinja' import by_this_arg %}{{ by_this_arg(this) }}")
         + "\n### custom_templates/arg.jinja\n{% macro by_this_arg(this) %}{{ this.state }}{% endmacro %}",
         quiet=NO_THIS),
    Case("T106", "import", "macro reads a {% set %} of the importer; the file sets it itself",
         imp("{% set level = 1 %}{% from 'recall.jinja' import by_set %}{{ by_set() }}"),
         imp("{% set mode = 1 %}{% from 'recall.jinja' import by_top %}{{ by_top() }}"), quiet=NO_MACRO_FILE),
    Case("T106", "import", "macro reads a {% for %} name of the importer",
         imp("{% for level in [1] %}{% from 'recall.jinja' import by_set %}{{ by_set() }}{% endfor %}"),
         imp("{% for level in [1] %}{% from 'recall.jinja' import by_set with context %}{{ by_set() }}{% endfor %}"),
         quiet=NO_MACRO_FILE),
    Case("T106", "import", "through a macro it calls, via import as",
         imp("{% import 'recall.jinja' as r %}{{ r.via_call() }}"),
         imp("{% import 'recall.jinja' as r with context %}{{ r.via_call() }}"), quiet=NO_TRIGGER),
    Case("T106", "import", "an aliased from-import",
         imp("{% set level = 1 %}{% from 'recall.jinja' import by_set as bs %}{{ bs() }}"),
         imp("{% set level = 1 %}{% from 'recall.jinja' import by_set as bs with context %}{{ bs() }}"),
         quiet=NO_MACRO_FILE),
    Case("T106", "import", "a from-import misses the importer's set; an include sees it",
         imp("{% set level = 1 %}{% import 'recall.jinja' as r %}{{ r.by_set() }}"),
         imp("{% set level = 1 %}{% include 'show_level.jinja' %}") + "\n### custom_templates/show_level.jinja\n{{ level }}",
         quiet=NO_MACRO_FILE),
    # The macro only calls `now()`, HA's function: an importer variable named `now` is not what it reads, and
    # `with context` would hand it that variable instead (TypeError in HA's environment, probed 15 Dec 2026).
    Case("T106", "import", "a value the macro reads vs a function it only calls, both named like importer variables",
         imp("{% set distance = 1 %}{% from 'recall.jinja' import by_value %}{{ by_value() }}"),
         imp("{% set now = 1 %}{% from 'recall.jinja' import pure %}{{ pure('x.y') }}"), quiet=NO_MACRO_FILE),
    # `with context` passes what is set when the import runs: a later set or an enclosing-loop-less import is
    # still unseen, so the fix applied is still reported.
    Case("T106", "import", "with context before a later set vs after it",
         imp("{% from 'recall.jinja' import by_set with context %}{% set level = 1 %}{{ by_set() }}"),
         imp("{% set level = 1 %}{% from 'recall.jinja' import by_set with context %}{{ by_set() }}"),
         quiet=NO_MACRO_FILE),
    Case("T106", "import", "with context outside the loop vs inside it",
         imp("{% from 'recall.jinja' import by_set with context %}{% for level in [1] %}{{ by_set() }}{% endfor %}"),
         imp("{% for level in [1] %}{% from 'recall.jinja' import by_set with context %}{{ by_set() }}{% endfor %}"),
         quiet=NO_MACRO_FILE),
    Case("T106", "import", "the file's top level reads trigger",
         imp("{% from 'top.jinja' import m %}{{ m() }}") + TOP_READ,
         imp("{% from 'top.jinja' import m with context %}{{ m() }}") + TOP_READ, quiet=NO_TRIGGER),
    # An `is defined` guard covers only the reads it guards (jinja2 3.1.6, probed 15 Dec 2026: without context
    # the read beside the guard, or in the `else` of `is defined`, raises UndefinedError; the read inside the
    # guard, or in the `else` of `is not defined`, never runs).
    Case("T106", "import", "a read beside an is-defined guard vs one inside it",
         imp("{% from 'recall.jinja' import guard_beside %}{{ guard_beside() }}"),
         imp("{% from 'recall.jinja' import guard_inside %}{{ guard_inside() }}"), quiet=NO_TRIGGER),
    Case("T106", "import", "a read in the else of is defined vs the else of is not defined",
         imp("{% from 'recall.jinja' import guard_else %}{{ guard_else() }}"),
         imp("{% from 'recall.jinja' import guard_not_else %}{{ guard_not_else() }}"), quiet=NO_TRIGGER),
    # An alias passed on whole counts every macro; the same name bound by a loop is another variable, and then
    # only the macros used through the alias count (jinja2 3.1.6, probed 15 Dec 2026).
    Case("T106", "import", "an import-as alias passed on whole vs the name reused as a loop variable",
         imp("{% import 'recall.jinja' as m %}{% for x in [m] %}{{ x.by_this() }}{% endfor %}"),
         imp("{% import 'recall.jinja' as m %}{% for m in [1] %}{{ m }}{% endfor %}{{ m.pure('x.y') }}"),
         quiet=NO_THIS),
]

# --- S1xx state across a template reload ----------------------------------------------------------------------
# S101, S102 and S105 need a template entity and an automation that reads it, so they are planted as whole documents
# (kind "reload"); S103 and S104 read one template entity (kind "template"). Entity names are generic.
TPL_ID = 'template:\n  - binary_sensor:\n      - name: Recall flag\n        unique_id: recall_flag\n        state: "{{ true }}"\n'
TPL_NO_ID = 'template:\n  - binary_sensor:\n      - name: Recall flag\n        state: "{{ true }}"\n'
TPL_TRIG = ('template:\n  - triggers:\n      - trigger: time_pattern\n        minutes: /5\n    binary_sensor:\n'
            '      - name: Recall flag\n        unique_id: recall_flag\n        state: "{{ true }}"\n')


def reload_doc(trigger, template=TPL_ID):
    return template + "automation:\n  - id: recall\n    triggers:\n" + ind(trigger, 6) + "    actions: []\n"


def reload_cond(condition, template=TPL_ID):
    return (template + "automation:\n  - id: recall\n    triggers: []\n    conditions:\n" + ind(condition, 6)
            + "    actions: []\n")


def ind(text, n):
    return "".join(" " * n + line if line.strip() else line for line in text.splitlines(True))


CASES += [
    # --- S101 reload-cancels-for ----------------------------------------------------------------
    Case("S101", "reload", "to with a for",
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  to: "on"\n  for: "00:10:00"\n'),
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  to: "on"\n')),
    Case("S101", "reload", "not_from, to and a for, the wait is lost",
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  not_from: [unavailable, unknown]\n  to: "on"\n'
                    '  for:\n    minutes: 5\n'),
         reload_doc('- trigger: state\n  entity_id: input_boolean.recall_helper\n  not_from: [unavailable, unknown]\n  to: "on"\n'
                    '  for:\n    minutes: 5\n')),
    Case("S101", "reload", "a for on a trigger-based template entity, as a list entity_id",
         reload_doc('- trigger: state\n  entity_id: [input_boolean.recall_helper, binary_sensor.recall_flag]\n  from: "on"\n'
                    '  to: "off"\n  for: "00:10:00"\n', TPL_TRIG),
         reload_doc('- trigger: state\n  entity_id: [input_boolean.recall_helper, binary_sensor.recall_flag]\n  from: "on"\n'
                    '  to: unavailable\n  for: "00:00:05"\n', TPL_TRIG)),
    Case("S101", "reload", "a for that is a template",
         reload_doc("- trigger: state\n  entity_id: binary_sensor.recall_flag\n  to: \"on\"\n  for: \"{{ 10 }}:00\"\n"),
         reload_doc("- trigger: state\n  entity_id: binary_sensor.recall_flag\n  to: \"on\"\n")),
    Case("S101", "reload", "a from with a for and no to: lost without a unique_id, kept with one",
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  from: "on"\n  for: "00:10:00"\n', TPL_NO_ID),
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  from: "on"\n  for: "00:10:00"\n')),
    Case("S101", "reload", "a for of zero is no wait",
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  to: "on"\n  for: "00:00:10"\n'),
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  to: "on"\n  for: "00:00:00"\n')),
    # --- S102 reload-refires-trigger ------------------------------------------------------------
    Case("S102", "reload", "a condition that drops the blip is the opt-out",
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  to: "on"\n'),
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  to: "on"\n').replace(
             "    actions: []", "    conditions:\n      - \"{{ trigger.from_state.state not in ['unavailable', 'unknown'] }}\"\n    actions: []")),
    Case("S102", "reload", "to with no from",
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  to: "on"\n'),
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  not_from: [unavailable, unknown]\n  to: "on"\n')),
    Case("S102", "reload", "no filters at all",
         reload_doc("- trigger: state\n  entity_id: binary_sensor.recall_flag\n"),
         reload_doc("- trigger: state\n  entity_id: binary_sensor.recall_flag\n  not_from: [unavailable, unknown]\n"
                    "  not_to: [unavailable, unknown]\n")),
    Case("S102", "reload", "not_from on an entity with no unique_id",
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  not_from: [unavailable, unknown]\n  to: "on"\n',
                    TPL_NO_ID),
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  from: "off"\n  to: "on"\n', TPL_NO_ID)),
    Case("S102", "reload", "not_to on an entity with no unique_id",
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  from: "on"\n  not_to: [unavailable, unknown]\n',
                    TPL_NO_ID),
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  from: "on"\n  to: ["off", "heat"]\n', TPL_NO_ID)),
    Case("S102", "reload", "a list of entities, on a trigger-based template entity",
         reload_doc('- trigger: state\n  entity_id:\n    - input_boolean.recall_helper\n    - binary_sensor.recall_flag\n  to: "on"\n',
                    TPL_TRIG),
         reload_doc('- trigger: state\n  entity_id:\n    - input_boolean.recall_helper\n    - binary_sensor.recall_flag\n'
                    '  not_from: [unavailable, unknown]\n  to: "on"\n', TPL_TRIG)),
    Case("S102", "reload", "to unavailable with no for",
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  from: "on"\n  to: unavailable\n'),
         reload_doc('- trigger: state\n  entity_id: binary_sensor.recall_flag\n  from: "on"\n  to: unavailable\n  for: "00:00:05"\n')),
    # --- S103 reload-restarts-delay -------------------------------------------------------------
    Case("S103", "template", "delay_off on a state-based binary sensor",
         '- binary_sensor:\n    - name: Recall flag\n      unique_id: recall_flag\n      delay_off: "00:05:00"\n      state: "{{ true }}"\n',
         '- binary_sensor:\n    - name: Recall flag\n      unique_id: recall_flag\n      state: "{{ true }}"\n'),
    Case("S103", "template", "delay_on as a mapping, no unique_id",
         '- binary_sensor:\n    - name: Recall flag\n      delay_on:\n        seconds: 30\n      state: "{{ true }}"\n',
         '- triggers:\n    - trigger: time_pattern\n      minutes: /5\n  binary_sensor:\n    - name: Recall flag\n'
         '      delay_on:\n        seconds: 30\n      state: "{{ true }}"\n'),
    # --- S105 reload-resets-for ----------------------------------------------------------------
    Case("S105", "reload", "a for on a state condition",
         reload_cond('- condition: state\n  entity_id: binary_sensor.recall_flag\n  state: "off"\n  for: "00:05:00"\n'),
         reload_cond('- condition: state\n  entity_id: binary_sensor.recall_flag\n  state: "off"\n')),
    Case("S105", "reload", "a for on a condition of a trigger-based entity, under not",
         reload_cond('- condition: not\n  conditions:\n    - condition: state\n      entity_id: binary_sensor.recall_flag\n'
                     '      state: "off"\n      for:\n        minutes: 5\n', TPL_TRIG),
         reload_cond('- condition: not\n  conditions:\n    - condition: state\n      entity_id: input_boolean.recall_helper\n'
                     '      state: "off"\n      for:\n        minutes: 5\n', TPL_TRIG)),
    Case("S105", "reload", "match any, every entity a template one",
         reload_cond('- condition: state\n  entity_id: [binary_sensor.recall_flag]\n  match: any\n  state: "on"\n  for: 60\n',
                     TPL_NO_ID),
         reload_cond('- condition: state\n  entity_id: [binary_sensor.recall_flag, input_boolean.recall_helper]\n  match: any\n'
                     '  state: "on"\n  for: 60\n', TPL_NO_ID)),
    # --- S104 reload-resets-this ----------------------------------------------------------------
    Case("S104", "template", "this.state in the state",
         '- binary_sensor:\n    - name: Recall flag\n      unique_id: recall_flag\n      state: "{{ this.state == \'on\' }}"\n',
         '- binary_sensor:\n    - name: Recall flag\n      unique_id: recall_flag\n      state: "{{ this.entity_id == \'x\' }}"\n'),
    Case("S104", "template", "state_attr(this.entity_id, ...) in a block scalar",
         '- binary_sensor:\n    - name: Recall flag\n      unique_id: recall_flag\n      state: >-\n'
         "        {% set seen = state_attr(this.entity_id, 'seen') %}\n        {{ seen is none }}\n",
         '- binary_sensor:\n    - name: Recall flag\n      unique_id: recall_flag\n      state: >-\n'
         "        {% set seen = state_attr('sensor.recall_power', 'seen') %}\n        {{ seen is none }}\n"),
    Case("S104", "template", "this.attributes in an attribute; the state in an icon is only drawn again",
         '- binary_sensor:\n    - name: Recall flag\n      state: "{{ true }}"\n      attributes:\n'
         "        since: \"{{ this.attributes.since or now() }}\"\n",
         '- binary_sensor:\n    - name: Recall flag\n      state: "{{ true }}"\n'
         "      icon: \"{{ 'mdi:a' if this.state == 'on' else 'mdi:b' }}\"\n"),
    Case("S104", "template", "the entity's own literal id",
         '- binary_sensor:\n    - name: Recall flag\n      unique_id: recall_flag\n      state: "{{ is_state(\'binary_sensor.recall_power\', \'on\') and is_state(\'binary_sensor.recall_flag\', \'on\') }}"\n',
         '- binary_sensor:\n    - name: Recall flag\n      unique_id: recall_flag\n      state: "{{ is_state(\'binary_sensor.recall_power\', \'on\') }}"\n'),
    Case("S104", "template", "this.state in a trigger-based entity is kept",
         '- binary_sensor:\n    - name: Recall flag\n      unique_id: recall_flag\n      state: "{{ this.state }}"\n',
         '- triggers:\n    - trigger: time_pattern\n      minutes: /5\n  binary_sensor:\n    - name: Recall flag\n'
         '      unique_id: recall_flag\n      state: "{{ this.state }}"\n'),
]


# --- R302 impossible-state (hass-lint#35) (0.11.0) --------------------------------------------------


def mode(state: str, entity: str = "sensor.recall_mode") -> str:
    return f"- condition: state\n  entity_id: {entity}\n  state: {state}\n"


def mode_trigger(keys: str) -> str:
    return "- trigger: state\n  entity_id: sensor.recall_mode\n" + "".join(f"  {k}\n" for k in keys.split("; "))


BOTH = "[sensor.recall_mode, select.recall_cycle]"


CASES += [
    Case("R302", "condition", "state condition", mode("Running"), mode("Finished")),
    Case("R302", "condition", "one wrong state in a list, spaces in an option",
         mode("[Idle, End of cycle]"), mode("[Idle, End of load]")),
    Case("R302", "condition", "several entities, none has the state", mode("Running", BOTH), mode("eco", BOTH)),
    Case("R302", "condition", "several entities, one with no options listed",
         mode("Running", BOTH), mode("Running", "[sensor.recall_mode, sensor.recall_power]")),
    Case("R302", "condition", "is_state()", cond("\"{{ is_state('sensor.recall_mode', 'Running') }}\""),
         cond("\"{{ is_state('sensor.recall_mode', 'Finished') }}\"")),
    Case("R302", "condition", "states() != a string",
         cond("\"{{ states('sensor.recall_mode') != 'Running' }}\""),
         cond("\"{{ states('sensor.recall_mode') | lower != 'running' }}\"")),
    Case("R302", "condition", "states() in a list",
         cond("\"{{ states('sensor.recall_mode') in ['Finished', 'Running'] }}\""),
         cond("\"{{ states('sensor.recall_mode') in ['Finished', 'unknown', 'none'] }}\"")),
    Case("R302", "trigger", "to", mode_trigger("to: Running"), mode_trigger("to: Finished")),
    Case("R302", "trigger", "from, against a test of an attribute",
         mode_trigger("from: Running"), mode_trigger("attribute: phase; from: Running")),
    Case("R302", "trigger", "not_to", mode_trigger("not_to: [unknown, Running]"),
         mode_trigger("not_to: [unknown, unavailable, none]")),
    Case("R302", "trigger", "not_from", mode_trigger("not_from: Running"), mode_trigger("not_from: unavailable")),
    Case("R302", "macro", "is_state() in a macro", macro("{{ is_state('sensor.recall_mode', 'Running') }}"),
         macro("{{ is_state('sensor.recall_mode', 'Idle') }}")),
]


# --- T107 raw-state-as-number ------------------------------------------------------------
def _t107(shape: str, bad: str, twin: str) -> Case:
    return Case("T107", "action", shape, f"- variables:\n    recall: \"{bad}\"\n", f"- variables:\n    recall: \"{twin}\"\n")


_P = "states('sensor.recall_power')"
CASES += [
    _t107("ordering with a number", f"{{{{ {_P} > 20 }}}}", f"{{{{ {_P} | float(0) > 20 }}}}"),
    _t107("arithmetic with a number", f"{{{{ {_P} + 5 }}}}", f"{{{{ {_P} + states('sensor.recall_other') }}}}"),
    _t107("a filter that converts the other side", f"{{{{ {_P} + 5 | float }}}}", f"{{{{ {_P} | float(0) + 5 }}}}"),
    _t107("equal to a number", f"{{{{ {_P} == 5 }}}}", f"{{{{ {_P} == '5' }}}}"),
    _t107("in a list of numbers", f"{{{{ {_P} in [1, 2] }}}}", f"{{{{ {_P} in ['1', '2'] }}}}"),
    _t107("repeated by *", f"{{{{ {_P} * 2 }}}}", f"{{{{ {_P} ~ 2 }}}}"),
    _t107("times minus one", f"{{{{ {_P} * -1 }}}}", f"{{{{ {_P} * +1 }}}}"),
    _t107("states.x.y.state", "{{ states.sensor.recall_power.state > 20 }}",
          "{{ states.sensor.recall_power.attributes.level > 20 }}"),
    _t107("this.state", "{{ this.state > 20 }}", "{{ this.attributes.level > 20 }}"),
    _t107("trigger.to_state.state", "{{ trigger.to_state.state - 1 }}", "{{ trigger.to_state.attributes.level - 1 }}"),
    Case("T107", "macro", "a state in a macro", macro("{{ states('sensor.recall_power') > 3 }}"), macro("{{ x > 3 }}")),
]
