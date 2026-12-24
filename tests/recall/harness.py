"""Plants a case (cases.py) in each place its kind can go, runs hass-lint over the folder, and
reports which codes came back. Used by test_recall.py and by `python tests/recall/report.py`."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import tempfile
import textwrap
from pathlib import Path

import yaml

from hass_lint.cli import main

TOML = """paths = ["."]
inventory = "entities.txt"
options = "options.txt"
actions = "actions.txt"
select = ["ALL"]

[routes."notify.mobile_app_*"]
via = "script.notify_everyone"
"""

INVENTORY = """light.recall_a
light.recall_b
sensor.recall_power
input_boolean.recall_flag
alarm_control_panel.recall_alarm
binary_sensor.recall_door
camera.recall_cam
sensor.recall_mode
select.recall_cycle
"""

OPTIONS = """sensor.recall_mode Idle
sensor.recall_mode Finished
sensor.recall_mode End of load
select.recall_cycle eco
select.recall_cycle quick
"""

ACTIONS = """light.turn_on
notify.mobile_app_recall
notify.persistent_notification
script.turn_on
"""

ACTION_OK = "- action: light.turn_on\n  target:\n    entity_id: light.recall_a\n"
TRIGGER_OK = "- trigger: state\n  entity_id: light.recall_a\n"
COND_OK = '- condition: state\n  entity_id: light.recall_a\n  state: "on"\n'


def ind(text: str, n: int) -> str:
    return textwrap.indent(text, " " * n)


def automation(triggers=TRIGGER_OK, conditions="", actions=ACTION_OK) -> str:
    out = "triggers:\n" + ind(triggers, 2)
    if conditions:
        out += "conditions:\n" + ind(conditions, 2)
    return out + "actions:\n" + ind(actions, 2)


def script(steps: str) -> str:
    return "sequence:\n" + ind(steps, 2)


# Each placement turns one item into (container kind, text): an automation body, a script body
# or a template-block item.
def _condition(place: str, c: str):
    return {
        "conditions": ("automation", automation(conditions=c)),
        "and": ("automation", automation(conditions="- condition: and\n  conditions:\n" + ind(c, 4))),
        "not": ("automation", automation(conditions="- condition: not\n  conditions:\n" + ind(c, 4))),
        "choose": ("automation", automation(actions="- choose:\n    - conditions:\n" + ind(c, 8)
                                            + "      sequence:\n" + ind(ACTION_OK, 8))),
        "if": ("automation", automation(actions="- if:\n" + ind(c, 4) + "  then:\n" + ind(ACTION_OK, 4))),
        "condition_step": ("automation", automation(actions=c + ACTION_OK)),
        "repeat_sequence": ("automation", automation(actions="- repeat:\n    count: 2\n    sequence:\n"
                                                     + ind(c, 6) + ind(ACTION_OK, 6))),
        "script": ("script", script(c + ACTION_OK)),
        "repeat_while": ("automation", automation(actions="- repeat:\n    while:\n" + ind(c, 6)
                                                  + "    sequence:\n" + ind(ACTION_OK, 6))),
        "repeat_until": ("automation", automation(actions="- repeat:\n    until:\n" + ind(c, 6)
                                                  + "    sequence:\n" + ind(ACTION_OK, 6))),
    }[place]


def _action(place: str, a: str):
    return {
        "actions": ("automation", automation(actions=a)),
        "choose": ("automation", automation(actions="- choose:\n    - conditions:\n" + ind(COND_OK, 8)
                                            + "      sequence:\n" + ind(a, 8))),
        "if": ("automation", automation(actions="- if:\n" + ind(COND_OK, 4) + "  then:\n" + ind(a, 4))),
        "repeat_sequence": ("automation", automation(actions="- repeat:\n    count: 2\n    sequence:\n" + ind(a, 6))),
        "parallel": ("automation", automation(actions="- parallel:\n" + ind(a, 4))),
        "script": ("script", script(a)),
    }[place]


def _trigger(place: str, t: str):
    return {
        "triggers": ("automation", automation(triggers=t)),
        "wait_for_trigger": ("automation", automation(actions="- wait_for_trigger:\n" + ind(t, 4))),
        "template_block": ("template", "- triggers:\n" + ind(t, 4)
                           + '  sensor:\n    - name: Recall trigger\n      state: "{{ 1 }}"\n'),
    }[place]


# A macro file (kind "macro") is the whole .jinja text; a card (kind "card") is one dashboard card,
# written as a YAML list item. Each placement returns the files to add next to configuration.yaml.
def _macro(place: str, text: str):
    return {
        "custom_templates": {"custom_templates/recall.jinja": text},
        "subfolder": {"custom_templates/sub/recall.jinja": text},
        "templates_key": {"macros/recall.jinja": text,
                          "hass-lint.toml": 'templates = ["macros"]\n' + TOML},
    }[place]


def _card(place: str, card: str):
    cards = yaml.safe_load(card)

    def storage(view):
        return json.dumps({"version": 1, "minor_version": 1, "key": "lovelace.recall",
                           "data": {"config": {"views": [view]}}}, indent=2)

    yaml_board = "views:\n  - title: Recall\n    cards:\n" + ind(card, 6)
    return {
        "storage": {".storage/lovelace.recall": storage({"cards": cards})},
        "storage_default": {".storage/lovelace": storage({"cards": cards})},
        "storage_sections": {".storage/lovelace.recall": storage({"type": "sections",
                                                                  "sections": [{"cards": cards}]})},
        "yaml_dashboard": {"boards/recall.yaml": yaml_board, "configuration.yaml": LOVELACE},
        "stack": {"boards/recall.yaml": "views:\n  - cards:\n      - type: vertical-stack\n        cards:\n"
                  + ind(card, 10), "configuration.yaml": LOVELACE},
        "ui_lovelace": {"ui-lovelace.yaml": yaml_board},
        "dashboards_key": {"panels/recall.yaml": yaml_board,
                           "hass-lint.toml": 'dashboards = ["panels"]\n' + TOML},
    }[place]


def _integration(place: str, overlay: str):
    """A clean custom integration (BASE_INTEGRATION) with the case's files laid over it. The
    overlay is `### <file>` blocks; a block whose body is `!delete` removes that file."""
    files = dict(BASE_INTEGRATION)
    name = None
    for line in overlay.splitlines(keepends=True):
        if line.startswith("### "):
            name = line[4:].strip()
            files[name] = ""
        elif name is not None:
            files[name] += line
    files = {k: v for k, v in files.items() if v.strip() != "!delete"}
    folder = {"custom_components": "custom_components/recall_int", "integrations_key": "integ/recall_int",
              "hacs_repo": "custom_components/recall_int"}[place]
    out = {f"{folder}/{k}": v for k, v in files.items()}
    if place == "custom_components":  # a config folder's custom_components/ is checked only when named
        out["hass-lint.toml"] = 'integrations = ["custom_components/recall_int"]\n' + TOML
    elif place == "integrations_key":
        out["hass-lint.toml"] = 'integrations = ["integ"]\n' + TOML
    else:  # a standalone integration repo (hacs.json at the root): checked by default
        out["hacs.json"] = '{"name": "Recall"}\n'
    return out


def _manifest(**extra) -> str:
    return json.dumps({"domain": "recall_int", "name": "Recall", "config_flow": True, "iot_class": "local_polling",
                       "version": "1.0.0", "codeowners": [], "documentation": "https://example.invalid", **extra})


# Clean on every Q rule: typed runtime_data, first refresh, unload, a coordinator in coordinator.py,
# a base entity in entity.py, PARALLEL_UPDATES on the platform, a unique-id check in the flow.
BASE_INTEGRATION = {
    "manifest.json": _manifest(),
    "const.py": 'DOMAIN = "recall_int"\n',
    "__init__.py": (
        "from homeassistant.config_entries import ConfigEntry\n"
        "from homeassistant.core import HomeAssistant\n"
        "from .coordinator import RecallCoordinator\n\n"
        "PLATFORMS = [\"sensor\"]\n"
        "type RecallConfigEntry = ConfigEntry[RecallCoordinator]\n\n\n"
        "async def async_setup_entry(hass: HomeAssistant, entry: RecallConfigEntry) -> bool:\n"
        "    coordinator = RecallCoordinator(hass, entry)\n"
        "    await coordinator.async_config_entry_first_refresh()\n"
        "    entry.runtime_data = coordinator\n"
        "    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)\n"
        "    return True\n\n\n"
        "async def async_unload_entry(hass: HomeAssistant, entry: RecallConfigEntry) -> bool:\n"
        "    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)\n"),
    "coordinator.py": (
        "from homeassistant.helpers.update_coordinator import DataUpdateCoordinator\n\n\n"
        "class RecallCoordinator(DataUpdateCoordinator[dict]):\n"
        "    async def _async_update_data(self):\n"
        "        return {}\n"),
    "entity.py": (
        "from homeassistant.helpers.update_coordinator import CoordinatorEntity\n"
        "from .coordinator import RecallCoordinator\n\n\n"
        "class RecallEntity(CoordinatorEntity[RecallCoordinator]):\n"
        "    _attr_has_entity_name = True\n"),
    "sensor.py": (
        "from homeassistant.components.sensor import SensorEntity\n"
        "from .entity import RecallEntity\n\n"
        "PARALLEL_UPDATES = 0\n\n\n"
        "async def async_setup_entry(hass, entry, async_add_entities):\n"
        "    async_add_entities([RecallSensor(entry.runtime_data)])\n\n\n"
        "class RecallSensor(RecallEntity, SensorEntity):\n"
        "    pass\n"),
    "config_flow.py": (
        "from homeassistant.config_entries import ConfigFlow\n"
        "from .const import DOMAIN\n\n\n"
        "class RecallFlow(ConfigFlow, domain=DOMAIN):\n"
        "    async def async_step_user(self, user_input=None):\n"
        "        await self.async_set_unique_id(user_input[\"serial\"])\n"
        "        self._abort_if_unique_id_configured()\n"
        "        return self.async_create_entry(title=\"Recall\", data=user_input)\n"),
}


# Macro imports (kind "import", T105/T106): the item is one template string, written as a YAML scalar. It is
# planted as action data, a template condition, a state-based and a trigger-based template entity's state, a
# script step's variables, in a package, as a template trigger of an automation and of a template block, and
# (as plain Jinja) in a macro file that imports. MACRO_LIBRARY is written on every run. Lines
# after `### <file>` add or replace files; a body of `!big` is a file over HA's 5 MiB cap.
MACRO_LIBRARY = {
    "custom_templates/recall.jinja": (
        "{% macro by_trigger() %}{{ trigger.id }}{% endmacro %}\n"
        "{% macro by_this() %}{{ this.state }}{% endmacro %}\n"
        "{% macro by_set() %}{{ level }}{% endmacro %}\n"
        "{% macro via_call() %}{{ by_trigger() }}{% endmacro %}\n"
        "{% macro by_arg(trigger) %}{{ trigger.id }}{% endmacro %}\n"
        "{% set mode = 2 %}{% macro by_top() %}{{ mode }}{% endmacro %}\n"
        "{% macro pure(x) %}{{ states(x) }}{{ now() }}{{ x | float(0) }}{% endmacro %}\n"
        "{% macro by_value() %}{{ distance }}{% endmacro %}\n"
        "{% macro guard_beside() %}{{ trigger.id }}{% if trigger is defined %}x{% endif %}{% endmacro %}\n"
        "{% macro guard_inside() %}{% if trigger is defined %}{{ trigger.id }}{% endif %}{% endmacro %}\n"
        "{% macro guard_else() %}{% if trigger is defined %}x{% else %}{{ trigger.id }}{% endif %}{% endmacro %}\n"
        "{% macro guard_not_else() %}{% if trigger is not defined %}x{% else %}{{ trigger.id }}{% endif %}{% endmacro %}\n"),
    "custom_templates/sub/deep.jinja": "{% macro deep() %}x{% endmacro %}\n",
}


def _import(place: str, item: str) -> dict[str, str]:
    value, *extra = item.split("\n### ")
    files = dict(MACRO_LIBRARY)
    for chunk in extra:
        name, body = chunk.split("\n", 1)
        files[name.strip()] = body.strip() if body.strip() == "!big" else body
    action = f"- action: light.turn_on\n  target:\n    entity_id: light.recall_a\n  data:\n    brightness: {value}\n"
    body = {
        "action_data": "automation:\n" + ind("- id: recall\n" + ind(automation(actions=action), 2), 2),
        "condition": "automation:\n" + ind("- id: recall\n" + ind(automation(
            conditions=f"- condition: template\n  value_template: {value}\n"), 2), 2),
        "template_entity": "template:\n" + ind(f"- sensor:\n    - name: Recall level\n      state: {value}\n", 2),
        "trigger_template": "template:\n" + ind("- triggers:\n" + ind(TRIGGER_OK, 4)
                                                 + f"  sensor:\n    - name: Recall level\n      state: {value}\n", 2),
        "script": "script:\n" + ind("recall:\n" + ind(script(f"- variables:\n    out: {value}\n" + ACTION_OK), 2), 2),
        "automation_trigger": "automation:\n" + ind("- id: recall\n" + ind(automation(
            triggers=f"- trigger: template\n  value_template: {value}\n"), 2), 2),
        "block_trigger": "template:\n" + ind("- triggers:\n" + ind(f"- trigger: template\n  value_template: {value}\n", 4)
                                              + '  sensor:\n    - name: Recall level\n      state: "{{ 1 }}"\n', 2),
    }
    if place == "macro_file":
        files["custom_templates/importer.jinja"] = yaml.safe_load(value)
        files["configuration.yaml"] = "default_config:\n"
    elif place == "package":
        files["configuration.yaml"] = "homeassistant:\n  packages: !include_dir_named packages\n"
        files["packages/recall.yaml"] = body["action_data"]
    else:
        files["configuration.yaml"] = body[place]
    return files


def _reload(place: str, text: str) -> dict[str, str]:
    """A whole document with a `template:` and an `automation:` key, planted inline, in one package, as two included
    files, and as two packages (the entity in one, its trigger in the other)."""
    parts = re.split(r"(?m)^(?=[a-z_]+:)", text)
    sections = {p.split(":", 1)[0]: p for p in parts if p.strip()}
    package = "homeassistant:\n  packages: !include_dir_named packages\n"
    return {
        "inline": {"configuration.yaml": text},
        "package": {"configuration.yaml": package, "packages/recall.yaml": text},
        "split": {"configuration.yaml": "template: !include templates.yaml\nautomation: !include automations.yaml\n",
                  "templates.yaml": textwrap.dedent(sections["template"].split("\n", 1)[1]),
                  "automations.yaml": textwrap.dedent(sections["automation"].split("\n", 1)[1])},
        "two_packages": {"configuration.yaml": package, "packages/entities.yaml": sections["template"],
                         "packages/automations.yaml": sections["automation"]},
    }[place]


LOVELACE = ("default_config:\nlovelace:\n  dashboards:\n    recall-board:\n      mode: yaml\n"
            "      filename: boards/recall.yaml\n      title: Recall\n")

PLACEMENTS = {
    "condition": (_condition, ["conditions", "and", "not", "choose", "if", "condition_step", "repeat_sequence", "script"],
                  ["repeat_while", "repeat_until"]),
    "action": (_action, ["actions", "choose", "if", "repeat_sequence", "parallel", "script"], []),
    "trigger": (_trigger, ["triggers", "wait_for_trigger", "template_block"], []),
    "automation": (lambda _p, body: ("automation", body), ["automation"], []),
    "template": (lambda _p, item: ("template", item), ["template"], []),
    "macro": (_macro, ["custom_templates", "subfolder", "templates_key"], []),
    "integration": (_integration, ["custom_components", "integrations_key", "hacs_repo"], []),
    "import": (_import, ["action_data", "condition", "template_entity", "trigger_template", "script", "package",
                         "macro_file", "automation_trigger", "block_trigger"], []),
    "reload": (_reload, ["inline", "package", "split", "two_packages"], []),
    "card": (_card, ["storage", "storage_default", "storage_sections", "yaml_dashboard", "stack", "ui_lovelace",
                     "dashboards_key"], []),
}
FILE_KINDS = {"macro", "card", "integration", "import", "reload"}  # planted as files of their own, not inside a container
STEP_PLACES = {"condition_step", "repeat_sequence", "script"}
CONTAINERS = ["include", "inline", "package", "blueprint", "blueprint_file"]


def places(case) -> list[tuple[str, str]]:
    """(placement, container) for a case. Every placement is planted through an !include; the
    first is also planted inline in configuration.yaml, in a package and in a blueprint. The
    places where the rule is silent by design (repeat while/until) come last."""
    _, main_places, extra = PLACEMENTS[case.kind]
    if not case.step:
        main_places = [p for p in main_places if p not in STEP_PLACES]
    if case.kind in FILE_KINDS:
        return [(p, "file") for p in main_places]
    out = [(p, "include") for p in main_places]
    for container in CONTAINERS[1:]:
        if container.startswith("blueprint") and case.kind == "template":
            continue  # template blueprints are not checked (a note, not a finding)
        out.append((main_places[0], container))
    out += [(p, "include") for p in extra]
    return out


def is_quiet(case, place: str, container: str) -> bool:
    # a lone blueprint file is linted as one in blueprints/ is, so it is quiet for the same cases
    return place in case.quiet or container in case.quiet or (container == "blueprint_file" and "blueprint" in case.quiet)


def files_for(case, item: str, place: str, container: str) -> dict[str, str]:
    if case.kind == "integration" and place == "hacs_repo":
        return PLACEMENTS[case.kind][0](place, item)  # no configuration.yaml: the repo root is the integration repo
    if case.kind == "import":
        return _import(place, item)
    if case.kind in FILE_KINDS:
        return {"configuration.yaml": "default_config:\n", **PLACEMENTS[case.kind][0](place, item)}
    kind, text = PLACEMENTS[case.kind][0](place, item)
    if container.startswith("blueprint"):
        domain = "script" if kind == "script" else "automation"
        blueprint = f"blueprint:\n  name: Recall\n  domain: {domain}\n" + text
        if container == "blueprint_file":  # a repo that holds one blueprint and no configuration.yaml
            return {"somewhere/recall.yaml": blueprint}
        return {"configuration.yaml": "default_config:\n", f"blueprints/{domain}/recall/recall.yaml": blueprint}
    block = {
        "automation": "automation:\n" + ind("- id: recall\n" + ind(text, 2), 2),
        "script": "script:\n" + ind("recall:\n" + ind(text, 2), 2),
        "template": "template:\n" + ind(text, 2),
    }[kind]
    if container == "inline":
        return {"configuration.yaml": block}
    if container == "package":
        return {"configuration.yaml": "homeassistant:\n  packages: !include_dir_named packages\n",
                "packages/recall.yaml": block}
    key, body = block.split("\n", 1)
    name = {"automation": "automations.yaml", "script": "scripts.yaml", "template": "templates.yaml"}[kind]
    return {"configuration.yaml": f"{key} !include {name}\n", name: textwrap.dedent(body)}


def codes(files: dict[str, str]) -> list[str]:
    """Run hass-lint on a folder holding `files`; return the codes it reported."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "hass-lint.toml").write_text(TOML)
        (root / "entities.txt").write_text(INVENTORY)
        (root / "options.txt").write_text(OPTIONS)
        (root / "actions.txt").write_text(ACTIONS)
        for name, body in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if body == "!big":  # a sparse file just over HA's 5 MiB cap: only its size is read
                with path.open("wb") as f:
                    f.truncate(5 * 1024 * 1024 + 1)
                continue
            path.write_text(body)
        here = os.getcwd()
        out, err = io.StringIO(), io.StringIO()
        try:
            os.chdir(root)
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                exit_code = main(["check"])
        finally:
            os.chdir(here)
    if exit_code == 2:
        raise RuntimeError(f"hass-lint could not read the planted config: {err.getvalue().strip()}")
    return [line.split()[1] for line in out.getvalue().splitlines()]


def checks(cases):
    """Every (case, place, container, item, which, expect) the suite runs. `which` is "bad" or
    "twin"; expect is True when the case's rule must be reported."""
    for case in cases:
        for place, container in places(case):
            quiet = is_quiet(case, place, container)
            yield case, place, container, case.bad, "bad", not quiet
            if case.twin:
                yield case, place, container, case.twin, "twin", False
