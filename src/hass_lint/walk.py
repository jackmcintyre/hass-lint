"""The one walk the slice-1 rules share.

It visits the parts of a package the rules read, and nothing more: the conditions,
the action calls, the literal entity ids in triggers, conditions and action targets,
and the entity ids the repo declares itself. Everything carries its file and line.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .loader import LDict, LList, Node, Placeholder

ENTITY_ID = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$", re.IGNORECASE)  # HA lowercases ids; we fold


@dataclass
class Ref:
    """A literal entity id the config points at."""

    entity_id: str
    file: str
    line: int
    col: int
    where: str  # trigger, condition or action
    raw: str = ""  # as written, before case-folding


@dataclass
class Call:
    """One action step that calls a service, under `action:` or `service:`."""

    name: str
    key: str  # "action", "service", or "notifiers" for an alert
    file: str
    line: int
    col: int
    templated: bool = False  # the name holds a template, such as notify.mobile_app_{{ who }}
    off: bool = False  # in a step with a literal `enabled: false`, so it never runs (R303, D105)
    step: object = None  # the step's mapping, for what it sends (D105)


@dataclass
class Cond:
    """One condition mapping (or a shorthand template string)."""

    node: object
    file: str
    line: int
    col: int
    ctx: str = ""  # "repeat" for a loop's while/until
    nots: int = 0  # how many `not` conditions enclose it
    shared: bool = False  # inside a `not`, it sits in a block (and/or/not) with other conditions
    off: bool = False  # it, a block around it or its step has a literal `enabled: false` (S105)


@dataclass
class Item:
    """A mapping a key-shape rule reads: an automation, script, template block,
    trigger, action step or template entity."""

    kind: str  # automation, script, template, trigger, step, entity
    node: object
    file: str
    line: int
    col: int
    domain: str = ""  # for a template entity: sensor, weather, light ...


@dataclass
class TemplateEntity:
    """An entity of a `template:` block, for the reload rules (S1xx)."""

    node: object
    file: str
    line: int
    col: int
    domain: str
    entity_id: str | None  # as hass-lint declares it; None when the name is a template
    unique_id: bool  # the entity's own `unique_id` is set (a block-level one alone does not register it)
    trigger_based: bool  # the block has `triggers:`


@dataclass
class StateTrigger:
    """A `trigger: state` of an automation (not a template block's, not a wait_for_trigger)."""

    node: object
    file: str
    line: int
    col: int
    entity_ids: list  # the literal ids, lower-cased
    conditions: list = field(default_factory=list)  # the automation's `conditions:`


@dataclass
class StateTest:
    """Literal states one trigger, condition or template compares entities with (R302)."""

    entity_ids: list  # every entity tested, lower-cased
    values: list  # (value, file, line, col)
    where: str  # trigger, condition, template or macro file


@dataclass
class Model:
    refs: list[Ref] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    # R303: calls only it reads, the integrations the config sets up, the actions HA names from the YAML, the
    # start of each notify platform's target actions, and the domains whose actions cannot be known from here
    other_calls: list[Call] = field(default_factory=list)
    domains: set[str] = field(default_factory=set)
    actions: set[str] = field(default_factory=set)
    action_prefixes: set[str] = field(default_factory=set)
    unread: set[str] = field(default_factory=set)  # "*": a package was not read, so every one in CREATES
    conds: list[Cond] = field(default_factory=list)
    declared: set[str] = field(default_factory=set)
    # declared too, but only R302 reads these, so R301 still checks them against the inventory
    declared_options: set[str] = field(default_factory=set)
    state_tests: list = field(default_factory=list)  # StateTest (R302)
    # entities whose options the config rewrites (input_select.set_options); "*" when which one is not written out
    set_options: set[str] = field(default_factory=set)
    items: list[Item] = field(default_factory=list)
    blueprint_files: set[str] = field(default_factory=set)
    conversions: list = field(default_factory=list)  # beyond.Conversion, from macro files and YAML templates (T102)
    usages: list = field(default_factory=list)  # (code, file, line, col, detail): T103 and T104, from every template
    integrations: list = field(default_factory=list)  # integrations.Integration (Q rules)
    imports: list = field(default_factory=list)  # macros.Import, from YAML templates and macro files (T105, T106)
    template_entities: list = field(default_factory=list)  # TemplateEntity, from `template:` blocks (S1xx)
    state_triggers: list = field(default_factory=list)  # StateTrigger, from automations (S101, S102)
    # {config folder ("" for every file): {HA's import name: (path, over 5 MiB?, macros.MacroFile or None
    # if not read)}}; None when no library is known
    library: dict | None = None

    def library_of(self, file: str) -> dict | None:
        """The macro files an import in `file` can load: its own config folder's."""
        if self.library is None:
            return None
        scopes = [k for k in self.library if k == "" or file == k or file.startswith(k + "/")]
        return self.library[max(scopes, key=len)] if scopes else None

    def of(self, kind):
        return [i for i in self.items if i.kind == kind]


# Top-level keys whose children are named helpers: `<domain>.<key>`.
NAMED_DOMAINS = {
    "input_boolean",
    "input_button",
    "input_datetime",
    "input_number",
    "input_select",
    "input_text",
    "counter",
    "timer",
    "schedule",
    "group",
    "alert",
    "script",
}


# R303: integrations whose action names are files hass-lint does not read, and every domain where the YAML
# creates actions.
NAMED_BY_FILES = {"python_script", "pyscript"}
CREATES = NAMED_BY_FILES | {"script", "rest_command", "shell_command", "notify", "tts"}
# The keys HA's schema takes in a step that calls an action (helpers/config_validation.py SERVICE_SCHEMA).
CALL_STEP = {"action", "service", "data", "data_template", "target", "entity_id", "metadata", "response_variable",
             "alias", "continue_on_error", "enabled"}
NESTING = {"choose", "if", "repeat", "parallel", "sequence"}


def slugify(text: str) -> str:
    """Close to HA's slugify for plain names: lower case, runs of other characters to `_`."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _sluggable(name) -> bool:
    """A literal name `slugify` turns into the id HA would: ASCII once its accents are taken off. HA also
    transliterates other letters (`ß`, Cyrillic), which `slugify` drops."""
    return _is_literal(name) and all(c.isascii() or unicodedata.combining(c) for c in unicodedata.normalize("NFKD", name))


def is_disabled(node) -> bool:
    """A literal `enabled: false` (or a spelling `cv.boolean` reads as false) on a trigger or condition."""
    return str(node.get("enabled")).strip().lower() in ("false", "no", "off", "0", "disable")


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _is_literal(value) -> bool:
    return isinstance(value, str) and "{" not in value and "%" not in value


class _Walker:
    def __init__(self, path: str, model: Model):
        self.path = path
        self.m = model

    def _pos(self, node, fallback):
        """Where a node starts. A node from an included file also moves `self.path` there,
        so everything found under it is reported in the file it is written in."""
        if isinstance(node, Node) and node.line:
            if node.file:
                self.path = node.file
            return node.line, node.col
        return fallback

    # --- references -------------------------------------------------------

    def ids(self, value, where, fallback):
        """Literal entity ids in an `entity_id`-shaped value (string, comma list, or list)."""
        for item in _as_list(value):
            if not _is_literal(item):
                continue
            line, col = self._pos(item, fallback)
            for part in str(item).split(","):
                part = part.strip()
                if part.lower() in ("all", "none", ""):
                    continue
                if ENTITY_ID.match(part):
                    self.m.refs.append(Ref(part.lower(), self.path, line, col, where, raw=part))

    def item(self, kind, node, domain=""):
        line, col = self._pos(node, (0, 0))
        self.m.items.append(Item(kind, node, self.path, line, col, domain))

    def _target(self, node, where, fallback):
        target = node.get("target")
        if isinstance(target, dict) and "entity_id" in target:
            self.ids(target["entity_id"], where, fallback)

    # --- literal states (R302) --------------------------------------------

    def state_test(self, node, keys, where, fallback):
        """The literal states under `keys` of a state trigger or state condition. Nothing is read when the test
        is of an attribute, or any entity of it is not written out (a template, `!input`, a registry id)."""
        if node.get("attribute") is not None or is_disabled(node):
            return
        ids = []
        for item in _as_list(node.get("entity_id")):
            if not _is_literal(item):
                return
            for part in str(item).split(","):
                if not ENTITY_ID.match(part.strip()):
                    return
                ids.append(part.strip().lower())
        values = []
        for key in keys:
            for value in _as_list(node.get(key)):
                if isinstance(value, str) and "{{" not in value and "{%" not in value and "{#" not in value:
                    at = (value.file or self.path, value.line, value.col) if isinstance(value, Node) and value.line \
                        else (self.path, *fallback)
                    values.append((str(value), *at))
        if ids and values:
            self.m.state_tests.append(StateTest(ids, values, where))

    def set_options(self, step):
        """Which entities an `input_select.set_options` step rewrites; "*" when that is not written out."""
        target, data = step.get("target"), step.get("data")
        named, unclear = [], "data_template" in step
        for holder in (step, data, target):
            if holder is None:
                continue
            if not isinstance(holder, dict):
                unclear = True  # a template or `!input` for the whole target or data
                continue
            unclear = unclear or any(k in holder for k in ("device_id", "area_id", "floor_id", "label_id"))
            for item in _as_list(holder.get("entity_id")):
                if not _is_literal(item):
                    unclear = True
                    continue
                parts = [part.strip().lower() for part in str(item).split(",")]
                unclear = unclear or not all(ENTITY_ID.match(p) for p in parts)  # `all`, a registry id
                named += parts
        self.m.set_options.update(named)
        if unclear or not named:
            self.m.set_options.add("*")

    # --- triggers ---------------------------------------------------------

    def triggers(self, value, automation=False):
        for trig in _as_list(value):
            if not isinstance(trig, dict):
                continue
            kind = trig.get("trigger", trig.get("platform"))
            fb = self._pos(trig, (0, 0))
            self.item("trigger", trig)
            # a trigger with `enabled: false` is never attached (helpers/trigger/__init__.py); a templated one may be
            if automation and kind == "state" and not is_disabled(trig):
                self.state_trigger(trig, fb)
            if kind == "state":
                self.state_test(trig, ("to", "from", "not_to", "not_from"), "trigger", fb)
            if "entity_id" in trig:  # state, numeric_state, zone, calendar ...
                self.ids(trig["entity_id"], "trigger", fb)
            self._target(trig, "trigger", fb)  # purpose-specific triggers (select.selection_changed ...)
            if kind == "zone" and "zone" in trig:
                self.ids(trig["zone"], "trigger", fb)

    def state_trigger(self, trig, fb):
        """The literal entity ids of an automation's state trigger (S101, S102)."""
        ids = []
        for item in _as_list(trig.get("entity_id")):
            if _is_literal(item):
                ids += [part.strip().lower() for part in str(item).split(",") if ENTITY_ID.match(part.strip())]
        self.m.state_triggers.append(StateTrigger(trig, self.path, fb[0], fb[1], ids))

    # --- conditions -------------------------------------------------------

    def conditions(self, value, ctx="", nots=0, shared=False, off=False):
        for cond in _as_list(value):
            if isinstance(cond, str):
                line, col = self._pos(cond, (0, 0))
                self.m.conds.append(Cond(cond, self.path, line, col, ctx, nots, shared, off))
                continue
            if not isinstance(cond, dict):
                continue
            line, col = self._pos(cond, (0, 0))
            cond_off = off or is_disabled(cond)
            self.m.conds.append(Cond(cond, self.path, line, col, ctx, nots, shared, cond_off))
            kind = cond.get("condition")
            if kind is not None and "entity_id" in cond:
                self.ids(cond["entity_id"], "condition", (line, col))
            if kind is not None:
                self._target(cond, "condition", (line, col))
            if kind == "zone" and "zone" in cond:
                self.ids(cond["zone"], "condition", (line, col))
            if kind == "state":
                self.state_test(cond, ("state",), "condition", (line, col))
            if kind in ("and", "or", "not"):
                self._compound(cond.get("conditions"), kind, ctx, nots, shared, cond_off)
            for short in ("and", "or", "not"):  # shorthand: `- and: [...]`
                if kind is None and short in cond:
                    self._compound(cond[short], short, ctx, nots, shared, cond_off)

    def _compound(self, children, kind, ctx, nots, shared, off):
        nots += kind == "not"
        shared = shared or (nots > 0 and len(_as_list(children)) > 1)
        self.conditions(children, ctx, nots, shared, off)

    # --- actions ----------------------------------------------------------

    def actions(self, value, off=False):
        for step in _as_list(value):
            if not isinstance(step, dict):
                continue
            fb = self._pos(step, (0, 0))
            step_off = off or is_disabled(step)  # a templated one may run
            self.item("step", step)
            for key in ("action", "service"):
                name = step.get(key)
                if isinstance(name, str):
                    line, col = self._pos(name, fb)
                    self.m.calls.append(Call(str(name), key, self.path, line, col, not _is_literal(name), step_off, step))
                    if str(name).lower() == "input_select.set_options":
                        self.set_options(step)
                    break
            if "action" in step or "service" in step:
                self._target(step, "action", fb)
                data = step.get("data")
                if isinstance(data, dict) and "entity_id" in data:
                    self.ids(data["entity_id"], "action", fb)
                if "entity_id" in step:
                    self.ids(step["entity_id"], "action", fb)
            if "scene" in step:
                self.ids(step["scene"], "action", fb)
            if "condition" in step:
                self.conditions([step], off=step_off)
            if "wait_for_trigger" in step:
                self.triggers(step["wait_for_trigger"])
            if "if" in step:
                self.conditions(step["if"], off=step_off)
                self.actions(step.get("then"), step_off)
                self.actions(step.get("else"), step_off)
            if "choose" in step:
                for option in _as_list(step["choose"]):
                    if isinstance(option, dict):
                        self.conditions(option.get("conditions"), off=step_off)
                        self.actions(option.get("sequence"), step_off)
                self.actions(step.get("default"), step_off)
            if "repeat" in step and isinstance(step["repeat"], dict):
                rep = step["repeat"]
                self.conditions(rep.get("while"), "repeat", off=step_off)
                self.conditions(rep.get("until"), "repeat", off=step_off)
                self.actions(rep.get("sequence"), step_off)
            if "parallel" in step:
                for branch in _as_list(step["parallel"]):
                    if isinstance(branch, dict) and "sequence" in branch and len(branch) == 1:
                        self.actions(branch["sequence"], step_off)
                    else:
                        self.actions([branch], step_off)
            if "sequence" in step:
                self.actions(step["sequence"], step_off)

    def other_actions(self, value):
        """Action steps only R303 reads: walked as any others, but only their calls are kept, so no other rule
        sees them."""
        inner = _Walker(self.path, Model())
        inner.actions(value)
        self.m.other_calls += inner.m.calls

    def blueprint_inputs(self, body):
        """The steps given to a blueprint's action inputs: an input's mappings that read as action steps (a
        notification's `actions:` buttons carry a `title:`, which no step takes)."""
        use = body.get("use_blueprint")
        inputs = use.get("input") if isinstance(use, dict) else None
        for value in inputs.values() if isinstance(inputs, dict) else ():
            self.other_actions([s for s in _as_list(value) if isinstance(s, dict) and (
                NESTING & set(s) or (("action" in s or "service" in s) and set(s) <= CALL_STEP))])

    # --- the blocks that hold triggers, conditions and actions -------------

    def automation(self, auto):
        if not isinstance(auto, dict):
            return
        self.item("automation", auto)
        first = len(self.m.state_triggers)
        for key in ("triggers", "trigger"):  # HA refuses both; walk both so nothing is missed
            self.triggers(auto.get(key), automation=True)
        for key in ("conditions", "condition"):
            self.conditions(auto.get(key))
        for trig in self.m.state_triggers[first:]:
            trig.conditions = [c for k in ("conditions", "condition") for c in _as_list(auto.get(k))]
        for key in ("actions", "action"):
            self.actions(auto.get(key))
        self.blueprint_inputs(auto)

    def script(self, body):
        if isinstance(body, dict):
            self.item("script", body)
            self.actions(body.get("sequence"))
            self.blueprint_inputs(body)

    def template_block(self, block):
        if not isinstance(block, dict):
            return
        self.item("template", block)
        for key in ("triggers", "trigger"):
            self.triggers(block.get(key))
        for key in ("conditions", "condition"):
            self.conditions(block.get(key))
        for key in ("actions", "action"):
            self.actions(block.get(key))
        trigger_based = "triggers" in block or "trigger" in block
        for domain, items in block.items():
            if domain in ("trigger", "triggers", "condition", "conditions", "action", "actions", "variables", "unique_id"):
                continue
            for item in _as_list(items):
                if isinstance(item, dict):
                    self.item("entity", item, domain)
                    entity = self.declare_entity(domain, item)
                    here = self.m.items[-1]
                    unique = item.get("unique_id") is not None
                    self.m.template_entities.append(
                        TemplateEntity(item, here.file, here.line, here.col, str(domain), entity, unique, trigger_based)
                    )
                    for key, value in item.items():  # turn_on, set_temperature ... are action lists
                        if isinstance(value, list) and any(isinstance(x, dict) for x in value):
                            self.actions(value)
                        elif isinstance(value, dict) and key not in ("attributes", "variables"):
                            self.other_actions(value)  # or one step, written without the dash

    # --- what the config sets up (R303) ------------------------------------

    def creates(self, domain, value):
        """The integrations one top-level key sets up, and the actions HA 2026.12.0 names from its YAML:
        rest_command and shell_command by key; a notify platform by its `name:` or `notify`, plus
        `<name or platform>_<target>` (components/notify/legacy.py); a tts platform by `service_name:` or
        `<platform>_say` (components/tts/legacy.py). `command_line:` and `aws:` notifiers are named the same
        way; ios, keba and notify_events load one from their own key. A part that was not read,
        or a name that is not written out, leaves the whole domain unknown. Scripts are declared as entities."""
        self.m.domains.add(domain)
        if domain in ("ios", "keba", "notify_events"):
            self.m.actions.add("notify.notify")
        if value is None:
            return
        if domain in ("rest_command", "shell_command", "script"):
            if not isinstance(value, dict):
                self.m.unread.add(domain)
            elif domain != "script":
                self.m.actions.update(f"{domain}.{name}".lower() for name in value)
            return
        if domain == "homeassistant":
            packages = value.get("packages") if isinstance(value, dict) else value
            if packages is not None and not (isinstance(packages, dict)
                                             and all(p is None or isinstance(p, dict) for p in packages.values())):
                self.m.unread.add("*")
            return
        if domain in ("command_line", "aws"):  # they load notify platforms of their own
            for item in _as_list(value):
                for entry in _as_list(item.get("notify") if isinstance(item, dict) else item):
                    name = entry.get("name") if isinstance(entry, dict) else None
                    if isinstance(entry, Placeholder) or name is not None and not _sluggable(name):
                        self.m.unread.add("notify")
                    elif isinstance(entry, dict):
                        self.m.actions.add(f"notify.{slugify(name or 'notify')}")
            return
        for item in _as_list(value):
            if not isinstance(item, dict):
                if domain in CREATES:
                    self.m.unread.add(domain)
                continue
            if domain in ("mqtt", "knx", "template"):
                self.m.domains.update(str(key) for key in item)
                continue
            platform = item.get("platform")
            if isinstance(platform, str):
                self.m.domains.add(platform)
            if domain == "notify":
                name = item.get("name")
                if not _is_literal(platform) or name is not None and not _sluggable(name):
                    self.m.unread.add(domain)
                    continue
                self.m.actions.add(f"notify.{slugify(name or 'notify')}")
                if platform != "group":
                    self.m.action_prefixes.add(f"notify.{slugify(name or platform)}_")
            elif domain == "tts":
                name = item.get("service_name", f"{platform}_say")
                if _is_literal(platform) and _is_literal(name):
                    self.m.actions.add(f"tts.{name}".lower())
                else:
                    self.m.unread.add(domain)
            elif platform == "universal" and isinstance(item.get("commands"), dict):
                for command in item["commands"].values():  # each is an action call
                    self.other_actions(command)

    # --- declarations -----------------------------------------------------

    def declare(self, entity_id):
        """Declare an id; returns it (lower-cased) when it is a well-formed entity id, else None."""
        if isinstance(entity_id, str) and ENTITY_ID.match(entity_id):
            self.m.declared.add(entity_id.lower())
            return entity_id.lower()
        return None

    def declare_entity(self, domain, item):
        """A template entity or a legacy platform entity: id from default_entity_id, object_id or name."""
        explicit = item.get("default_entity_id")
        if _is_literal(explicit):
            return self.declare(str(explicit))
        object_id = item.get("object_id")
        if _is_literal(object_id):
            return self.declare(f"{domain}.{object_id}")
        name = item.get("name")
        if _is_literal(name):
            return self.declare(f"{domain}.{slugify(str(name))}")
        return None

    def package(self, data):
        if not isinstance(data, dict):
            return
        for key, value in data.items():
            if not isinstance(key, str):
                continue
            domain = key.split(" ", 1)[0]
            self.creates(domain, value)
            if domain == "automation":
                for auto in _as_list(value):
                    self.automation(auto)
                    if isinstance(auto, dict) and _is_literal(auto.get("alias")):
                        self.declare(f"automation.{slugify(str(auto['alias']))}")
            elif domain == "template":
                for block in _as_list(value):
                    self.template_block(block)
            elif domain in NAMED_DOMAINS and isinstance(value, dict):
                for name, body in value.items():
                    self.declare(f"{domain}.{name}")
                    if domain == "script":
                        self.script(body)
                    if domain == "alert" and isinstance(body, dict):
                        self.alert(body)
            elif domain == "intent_script" and isinstance(value, dict):
                for body in value.values():
                    if isinstance(body, dict):
                        for key in ("action", "actions"):
                            self.actions(body.get(key))
            elif domain == "scene":
                for scene in _as_list(value):
                    if isinstance(scene, dict) and _is_literal(scene.get("name")):
                        self.declare(f"scene.{slugify(str(scene['name']))}")
            elif domain == "zone":
                for zone in _as_list(value):
                    if isinstance(zone, dict) and _is_literal(zone.get("name")):
                        self.declare(f"zone.{slugify(str(zone['name']))}")
            elif domain == "utility_meter" and isinstance(value, dict):
                for name, body in value.items():
                    self.declare(f"sensor.{name}")
                    if isinstance(body, dict) and body.get("tariffs"):  # HA names its tariff select by the key
                        self.m.declared_options.add(f"select.{name}".lower())
            elif domain in ("mqtt", "knx"):  # a list of blocks or one, each `select:` / `sensor:` one entry or a list
                for block in _as_list(value):
                    for platform in ("select", "sensor"):
                        for item in _as_list(block.get(platform) if isinstance(block, dict) else None):
                            if isinstance(item, dict):
                                self.declare_for_options(domain, platform, item)
            elif isinstance(value, list):
                # Legacy platform lists (sensor:, binary_sensor:, light: ...): named entities.
                for item in value:
                    if isinstance(item, dict) and "platform" in item:
                        if item.get("platform") == "template":
                            self.legacy_template(domain, item)
                        elif isinstance(item.get("sensors"), dict):
                            for object_id in item["sensors"]:
                                self.declare(f"{domain}.{object_id}")
                        else:
                            self.declare_entity(domain, item)

    def declare_for_options(self, integration, domain, item):
        """One `select:` or `sensor:` entry under `mqtt:` or `knx:`, for R302: the ids HA 2026.12.0 can give it from
        the YAML. `default_entity_id` sets the object id (MQTT ignores its domain, components/mqtt/entity.py
        `_init_entity_registry`); else the name, after the device's name for MQTT (`_attr_has_entity_name`), which
        attaches the device only to an entry with a `unique_id`. An MQTT entry with no `name` is "MQTT Select" /
        "MQTT Sensor"; with an empty one and no device it is named `mqtt_<unique_id>`."""
        default = item.get("default_entity_id")
        if isinstance(default, str) and "." in default:
            self.m.declared_options.add(f"{domain}.{slugify(default.partition('.')[2])}")
            return
        name = item.get("name", f"MQTT {domain.title()}" if integration == "mqtt" else None)
        unique_id = item.get("unique_id")
        device = item.get("device") if integration != "mqtt" or unique_id is not None else None
        device = device.get("name") if isinstance(device, dict) else None
        full = " ".join(str(part) for part in (device, name) if isinstance(part, str) and part)
        if not full and integration == "mqtt" and isinstance(unique_id, str):
            full = f"mqtt_{unique_id}"
        if full:
            self.m.declared_options.add(f"{domain}.{slugify(full)}")

    def alert(self, body):
        """Each alert notifier is a call to `notify.<notifier>`."""
        for notifier in _as_list(body.get("notifiers")):
            if isinstance(notifier, str):
                line, col = self._pos(notifier, self._pos(body, (0, 0)))
                self.m.calls.append(Call(f"notify.{notifier}", "notifiers", self.path, line, col, not _is_literal(notifier)))

    def legacy_template(self, domain, item):
        """`- platform: template` with `switches:`, `lights:`, `sensors:` ...: each key names an
        entity, and its list-valued options (turn_on, set_level ...) are action lists."""
        self._pos(item, (0, 0))
        for value in item.values():
            if not isinstance(value, dict):
                continue
            for object_id, entity in value.items():
                if not isinstance(entity, dict):
                    continue
                self.declare(f"{domain}.{object_id}")
                for option in entity.values():
                    if isinstance(option, (list, dict)) and any(
                        isinstance(x, dict) for x in _as_list(option)
                    ):
                        self.actions(option)


def walk(files, blueprints=()) -> Model:
    """files: iterable of (relative path, loaded data). blueprints: (relative path, "automation"
    or "script", loaded data): a blueprint body is walked like one automation or one script,
    but declares nothing, and its ids are left to `!input`."""
    model = Model()
    for path, data in files:
        _Walker(path, model).package(data)
    for path, kind, data in blueprints:
        model.blueprint_files.add(path)
        if isinstance(data, dict):
            w = _Walker(path, model)
            w.automation(data) if kind == "automation" else w.script(data)
    return model


__all__ = ["Call", "Cond", "Item", "LDict", "LList", "Model", "Ref", "StateTest", "StateTrigger", "TemplateEntity", "is_disabled", "slugify", "walk"]
