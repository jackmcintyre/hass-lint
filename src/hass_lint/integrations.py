"""Custom integrations (0.6.0): the Integration Quality Scale rules that core checks in its own
integrations and that nothing checks in a custom one.

Core's hassfest skips its whole Quality Scale plugin for custom integrations
(`script/hassfest/quality_scale.py`, `validate_iqs_file`: `if not integration.core: return`), and
core's pylint plugin targets core's own module layout. So each rule here reimplements the check
core runs, names it, and links the rule page. The scale has no tiers for custom integrations; its
rules are "still a good guide" (contributors.home-assistant.io/core/quality-scale/tiers/), and every
message says so.

Only Python source, `manifest.json` and `quality_scale.yaml` are read, and only inside the
integration's own folder (after symlinks). In `quality_scale.yaml` only `exempt` entries are read:
an exempt with a `comment:` is an opt-out for that rule across the integration.
"""

from __future__ import annotations

import ast
import io
import json
import tokenize
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# Entity platforms (homeassistant.const.Platform, HA 2026.12).
PLATFORMS = frozenset(
    "ai_task air_quality alarm_control_panel assist_satellite binary_sensor button calendar camera "
    "climate conversation cover date datetime device_tracker event fan geo_location humidifier image "
    "image_processing infrared lawn_mower light lock media_player notify number radio_frequency remote "
    "scene select sensor siren stt switch text time timer_list todo tts update vacuum valve wake_word "
    "water_heater weather".split()
)
MAX_MODULE_BYTES = 5 * 1024 * 1024

URL = "https://contributors.home-assistant.io/core/quality-scale/{}/"
GUIDE = ('The scale is a guide for custom integrations, not a requirement: "the rules of the scale '
         'are still a good guide" (contributors.home-assistant.io/core/quality-scale/tiers/)')

# code -> (rule page, tier, the core check it mirrors)
RULES = {
    "Q101": ("runtime-data", "Bronze",
             "hassfest's runtime-data validator and pylint's `home-assistant-use-runtime-data`"),
    "Q102": ("action-setup", "Bronze", "pylint's `home-assistant-service-registered-in-setup-entry`"),
    "Q103": ("unique-config-entry", "Bronze", "hassfest's unique-config-entry validator"),
    "Q104": ("test-before-setup", "Bronze", "hassfest's test-before-setup validator"),
    "Q105": ("common-modules", "Bronze", "pylint's `home-assistant-enforce-class-module`"),
    "Q201": ("config-entry-unloading", "Silver", "pylint's `home-assistant-missing-config-entry-unloading`"),
    "Q202": ("parallel-updates", "Silver", "pylint's `home-assistant-missing-parallel-updates`"),
}
BY_RULE = {rule: code for code, (rule, _t, _c) in RULES.items()}


def cite(code: str) -> str:
    rule, tier, check = RULES[code]
    return (f"Quality Scale {tier} rule {rule} ({URL.format(rule)}), checked the way core checks its own "
            f"integrations with {check}. {GUIDE}. To keep it, mark {rule} `exempt` with a `comment:` in "
            f"quality_scale.yaml, or add `# hass-lint: ignore[{code}] <reason>` on the line above")


@dataclass
class Module:
    rel: str          # shown path
    parts: tuple      # path inside the integration
    tree: ast.Module

    @property
    def top(self) -> str:
        """The integration module this file belongs to, as core names it: `sensor` for sensor.py
        and for sensor/__init__.py, `coordinator` for coordinator/api.py."""
        return self.parts[0].removesuffix(".py")

    def function(self, name):
        for item in self.tree.body:
            if isinstance(item, ast.AsyncFunctionDef | ast.FunctionDef) and item.name == name:
                return item
        return None


@dataclass
class Integration:
    folder: Path
    rel: str
    manifest: dict
    modules: list[Module] = field(default_factory=list)
    exempt: set[str] = field(default_factory=set)  # codes opted out in quality_scale.yaml

    @property
    def domain(self) -> str:
        return str(self.manifest.get("domain", self.folder.name))

    @property
    def config_flow(self) -> bool:
        return bool(self.manifest.get("config_flow"))

    def module(self, *parts) -> Module | None:
        return next((m for m in self.modules if m.parts == parts), None)


def folders(base: Path) -> list[tuple[Path, Path]]:
    """(integration folder, the folder it must stay inside): an integration folder (it has
    manifest.json), or a custom_components folder of them."""
    if (base / "manifest.json").is_file():
        return [(base, base)]
    return [(p, base) for p in sorted(base.iterdir()) if p.is_dir() and (p / "manifest.json").is_file()]


# A file that cannot be read or parsed is a note and is skipped: never an exit, never a traceback.
UNREADABLE = (OSError, ValueError, SyntaxError, RecursionError, MemoryError)


def string_spans(text: str):
    """((line, col), (line, col)) spans of string literals, 0-based lines, so an opt-out marker
    inside a string is text, not a comment."""
    spans, start = [], None
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            kind = tokenize.tok_name[tok.type]
            if kind == "STRING":
                spans.append(((tok.start[0] - 1, tok.start[1]), (tok.end[0] - 1, tok.end[1])))
            elif kind in ("FSTRING_START", "TSTRING_START") and start is None:
                start = tok.start
            elif kind in ("FSTRING_END", "TSTRING_END") and start is not None:
                spans.append(((start[0] - 1, start[1]), (tok.end[0] - 1, tok.end[1])))
                start = None
    except (tokenize.TokenError, SyntaxError):
        pass
    return spans


def _outside(path: Path, inside: Path) -> bool:
    return not path.resolve().is_relative_to(inside)


def load(folder: Path, bound: Path, shown, files: dict, notes: list, meta: list, finding) -> Integration | None:
    """Read one integration. Every file it reads must stay inside `bound` (the folder named in the
    config or on the command line) on its real path, after symlinks; a refusal is a note that names
    only the link, never where it points. `shown(path)` gives the path to print; `files` collects each
    module's text for opt-out comments; a file that cannot be read is a note, never an exit."""
    if _outside(folder, bound.resolve()):
        notes.append(f"{shown(folder)}: refusing to read {folder.name}: it resolves outside {bound.name}; not read")
        return None
    real = folder.resolve()
    if _outside(folder / "manifest.json", real):
        notes.append(f"{shown(folder / 'manifest.json')}: refusing to read manifest.json: it resolves outside "
                     f"{folder.name}; integration not checked")
        return None
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8-sig"))
    except UNREADABLE:
        notes.append(f"{shown(folder / 'manifest.json')}: not valid JSON; integration not checked")
        return None
    if not isinstance(manifest, dict):
        notes.append(f"{shown(folder / 'manifest.json')}: not a JSON object; integration not checked")
        return None
    integ = Integration(real, shown(folder), manifest)
    for f in sorted(folder.rglob("*.py")):
        if "__pycache__" in f.parts or not f.is_file():
            continue
        target = f.resolve()
        if not target.is_relative_to(real):
            notes.append(f"{shown(f)}: refusing to read {f.name}: it resolves outside {folder.name}; not read")
            continue
        try:
            if target.stat().st_size > MAX_MODULE_BYTES:
                notes.append(f"{shown(f)}: over 5 MiB; not checked")
                continue
            text = target.read_text(encoding="utf-8-sig")  # a BOM is valid Python source
        except OSError as err:
            notes.append(f"{shown(f)}: cannot be read ({type(err).__name__}); module not checked")
            continue
        except UNREADABLE:
            notes.append(f"{shown(f)}: not valid Python 3 source; module not checked")
            continue
        try:
            tree = ast.parse(text, f.name)
        except UNREADABLE:
            notes.append(f"{shown(f)}: not valid Python 3 source; module not checked")
            continue
        rel = shown(f)
        files[rel] = (text, string_spans(text))
        integ.modules.append(Module(rel, f.relative_to(folder).parts, tree))
    _exemptions(integ, folder / "quality_scale.yaml", shown, notes, meta, finding)
    return integ


def _exemptions(integ, path, shown, notes, meta, finding):
    """`rules: <rule>: {status: exempt, comment: ...}`: the comment is the reason, as core's schema
    requires. An exempt with no comment suppresses nothing and is itself an H001 finding."""
    if not path.is_file():
        return
    if _outside(path, integ.folder):
        notes.append(f"{shown(path)}: refusing to read quality_scale.yaml: it resolves outside "
                     f"{integ.folder.name}; its exemptions are not read")
        return
    try:
        root = yaml.compose(path.read_text(encoding="utf-8-sig"))
    except (*UNREADABLE, yaml.YAMLError):
        notes.append(f"{shown(path)}: does not parse; its exemptions are not read")
        return
    rules = _get(root, "rules")
    if not isinstance(rules, yaml.MappingNode):
        return
    for key, value in rules.value:
        code = BY_RULE.get(key.value) if isinstance(key, yaml.ScalarNode) else None
        if code is None:
            continue
        status = value.value if isinstance(value, yaml.ScalarNode) else _scalar(_get(value, "status"))
        if status != "exempt":
            continue
        comment = _scalar(_get(value, "comment")) if isinstance(value, yaml.MappingNode) else None
        if comment and comment.strip():
            integ.exempt.add(code)
        else:
            meta.append(finding(shown(path), key.start_mark.line + 1, key.start_mark.column + 1, "H001",
                                "ignore-needs-reason",
                                f"`{key.value}` is exempt with no `comment:`; say why (core's quality_scale.yaml "
                                f"schema requires it). It suppresses nothing until it does"))


def _get(node, name):
    if isinstance(node, yaml.MappingNode):
        for k, v in node.value:
            if isinstance(k, yaml.ScalarNode) and k.value == name:
                return v
    return None


def _scalar(node):
    return node.value if isinstance(node, yaml.ScalarNode) else None


# --- helpers over the AST ------------------------------------------------------------------


def name_of(node) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):  # CoordinatorEntity[FooCoordinator]
        return name_of(node.value)
    return None


def _aliases(tree) -> dict:
    """`from x import SwitchEntity as SwitchDevice`: SwitchDevice -> SwitchEntity."""
    return {a.asname: a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
            for a in n.names if a.asname}


def _parents(tree):
    out = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            out[child] = node
    return out


def _enclosing_function(node, parents):
    node = parents.get(node)
    # A lambda is not a function here, as in core (astroid's FunctionDef): hass.data[DOMAIN] in a lambda
    # inside async_unload_entry counts as inside async_unload_entry.
    while node is not None and not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        node = parents.get(node)
    return node


def _is_hass_data(node) -> bool:
    """`hass.data` or `self.hass.data`, as core's pylint check matches it."""
    if not (isinstance(node, ast.Attribute) and node.attr == "data"):
        return False
    owner = node.value
    return (isinstance(owner, ast.Name) and owner.id == "hass") or (
        isinstance(owner, ast.Attribute) and owner.attr == "hass"
        and isinstance(owner.value, ast.Name) and owner.value.id == "self")


def _is_domain(node) -> bool:
    return isinstance(node, ast.Name) and node.id == "DOMAIN"


# --- the rules ---------------------------------------------------------------------------------

RUNTIME_SKIP_MODULES = {"application_credentials", "config_flow", "const", "diagnostics"}
RUNTIME_SKIP_FUNCTIONS = {"async_migrate_entry", "async_remove_entry", "async_unload_entry"}


def q101(integ: Integration, out: list):
    """runtime-data. hassfest: `async_setup_entry` in __init__.py sets `<entry>.runtime_data`.
    pylint: no `hass.data[DOMAIN]`, `hass.data.setdefault(DOMAIN, ...)` or `hass.data.get(DOMAIN)`
    outside config_flow/const/diagnostics/application_credentials and the unload/remove/migrate
    functions; deleting (`del`, `.pop`) is allowed. Both only for a config-flow integration:
    a YAML-only one has no entry to keep data on."""
    if not integ.config_flow:
        return
    init = integ.module("__init__.py")
    setup = init.function("async_setup_entry") if init else None
    if isinstance(setup, ast.AsyncFunctionDef) and len(setup.args.args) == 2:
        arg = setup.args.args[1].arg
        sets = any(isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == arg
                   and n.attr == "runtime_data" and isinstance(n.ctx, ast.Store) for n in ast.walk(setup))
        if not sets:
            out.append((init.rel, setup.lineno, setup.col_offset + 1, "Q101",
                        (f"`async_setup_entry` never sets `{arg}.runtime_data`; keep what the entry needs there: "
                        f"`{arg}.runtime_data = coordinator`, typed with `type MyConfigEntry = ConfigEntry[MyCoordinator]`")))
    for mod in integ.modules:
        if mod.top in RUNTIME_SKIP_MODULES:
            continue
        parents = None
        for node in ast.walk(mod.tree):
            hit = None
            if isinstance(node, ast.Subscript) and _is_hass_data(node.value) and _is_domain(node.slice):
                hit = "hass.data[DOMAIN]"
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr in ("setdefault", "get") and _is_hass_data(node.func.value)
                  and node.args and _is_domain(node.args[0])):
                hit = f"hass.data.{node.func.attr}(DOMAIN, ...)"
            if hit is None:
                continue
            parents = parents or _parents(mod.tree)
            up = parents.get(node)
            if isinstance(up, ast.Delete) or (isinstance(up, ast.Attribute) and up.attr == "pop"
                                              and isinstance(parents.get(up), ast.Call)):
                continue
            func = _enclosing_function(node, parents)
            if func is not None and getattr(func, "name", None) in RUNTIME_SKIP_FUNCTIONS:
                continue
            out.append((mod.rel, node.lineno, node.col_offset + 1, "Q101",
                        (f"`{hit}` keeps per-entry data in a shared dict; keep it on the config entry instead "
                        f"(`entry.runtime_data`), which HA types and clears on unload")))


def _registers_service(call: ast.Call) -> bool:
    f = call.func
    if isinstance(f, ast.Attribute):
        if f.attr in ("async_register", "register") and isinstance(f.value, ast.Attribute) and f.value.attr == "services":
            return True
        return f.attr in ("async_register_admin_service", "async_setup_services")
    return isinstance(f, ast.Name) and f.id in ("async_register_admin_service", "async_setup_services")


def _registrations(func, mod: Module, seen: set) -> list:
    seen.add(func.name)
    found = []
    for node in ast.walk(func):
        if not isinstance(node, ast.Call):
            continue
        if _registers_service(node):
            found.append(node)
        elif isinstance(node.func, ast.Name) and node.func.id not in seen:
            local = mod.function(node.func.id)
            if local is not None:
                found += _registrations(local, mod, seen)
    return found


def q102(integ: Integration, out: list):
    """action-setup: an action registered in a top-level `async_setup_entry`, or in a function of
    the same module it calls. Entity services (`async_register_entity_service`) are allowed."""
    for mod in integ.modules:
        setup = mod.function("async_setup_entry")
        if not isinstance(setup, ast.AsyncFunctionDef):
            continue
        for call in _registrations(setup, mod, set()):
            out.append((mod.rel, call.lineno, call.col_offset + 1, "Q102",
                        (f"`{ast.unparse(call.func)}` registers an action in `async_setup_entry`, so the action "
                        f"exists only while an entry is loaded and HA cannot validate automations that use it; "
                        f"register it in `async_setup` (`async_setup_services(hass)` in services.py) and check "
                        f"the entry inside the action")))


def _attr_call(tree, name) -> bool:
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == name
               for n in ast.walk(tree))


def q103(integ: Integration, out: list):
    """unique-config-entry: the flow calls `_async_abort_entries_match`, or both
    `async_set_unique_id` and `_abort_if_unique_id_configured`, or `single_config_entry` is set.
    A flow that loops over its own entries meets the intent and fails this, so it is a warning."""
    flow = integ.module("config_flow.py")
    if not integ.config_flow or flow is None or integ.manifest.get("single_config_entry"):
        return  # no config_flow.py with `config_flow: true` is hassfest's own error
    t = flow.tree
    if _attr_call(t, "_async_abort_entries_match") or (
            _attr_call(t, "async_set_unique_id") and _attr_call(t, "_abort_if_unique_id_configured")):
        return
    bases = [(n, b) for n in ast.walk(t) if isinstance(n, ast.ClassDef) for b in n.bases]
    if any(name_of(b) == "InfraredConsumerConfigFlow" for _, b in bases):
        own_user = any(isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name == "async_step_user"
                       for n in ast.walk(t))
        if not own_user or _attr_call(t, "_async_abort_infrared_entities_match"):
            return
    cls = next((n for n, b in bases if name_of(b) == "ConfigFlow"), None) or next(
        (n for n in t.body if isinstance(n, ast.ClassDef)), None)
    line, col = (cls.lineno, cls.col_offset + 1) if cls else (1, 1)
    out.append((flow.rel, line, col, "Q103",
                ("the config flow does not stop the same device or service being set up twice; call "
                "`await self.async_set_unique_id(<stable id>)` then `self._abort_if_unique_id_configured()`, or "
                "`self._async_abort_entries_match({...})`, or set `\"single_config_entry\": true` in manifest.json. "
                "A check of your own (a loop over `_async_current_entries()`) meets the rule but not this test, "
                "so this is a warning")))


SETUP_EXCEPTIONS = {"ConfigEntryNotReady", "ConfigEntryAuthFailed", "ConfigEntryError"}
SETUP_HELPERS = {"async_config_entry_first_refresh", "async_ensure_token_valid"}


def _raised(exc) -> set:
    if isinstance(exc, ast.Call):
        return _raised(exc.func)
    if isinstance(exc, ast.Name):
        return {exc.id}
    if isinstance(exc, ast.Attribute):  # errors.ConfigEntryNotReady
        return {exc.attr} | _raised(exc.value)
    return set()


def q104(integ: Integration, out: list):
    """test-before-setup: `async_setup_entry` awaits `async_config_entry_first_refresh` or
    `async_ensure_token_valid`, or the integration raises ConfigEntryNotReady, ConfigEntryAuthFailed
    or ConfigEntryError somewhere. `iot_class: calculated` is the page's local-calculation exception."""
    init = integ.module("__init__.py")
    setup = init.function("async_setup_entry") if init else None
    if not integ.config_flow or not isinstance(setup, ast.AsyncFunctionDef) or integ.manifest.get("iot_class") == "calculated":
        return
    awaited = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in SETUP_HELPERS
                  for a in ast.walk(setup) if isinstance(a, ast.Await) for n in ast.walk(a))
    raised = any(isinstance(n, ast.Raise) and _raised(n.exc) & SETUP_EXCEPTIONS
                 for m in integ.modules for n in ast.walk(m.tree))
    if awaited or raised:
        return
    out.append((init.rel, setup.lineno, setup.col_offset + 1, "Q104",
                ("`async_setup_entry` sets up without checking the device or service can be reached; "
                "`await coordinator.async_config_entry_first_refresh()`, or raise `ConfigEntryNotReady` "
                "(offline), `ConfigEntryAuthFailed` (bad credentials) or `ConfigEntryError` (will not recover), "
                "so HA retries or asks instead of loading a broken entry")))


COORDINATORS = {"DataUpdateCoordinator", "TimestampDataUpdateCoordinator"}
BASE_ENTITIES = {"BaseCoordinatorEntity", "CoordinatorEntity", "Entity", "EntityDescription",
                 "ManualTriggerEntity", "RestoreEntity", "ToggleEntity", "ToggleEntityDescription",
                 "TriggerBaseEntity"}
# The platform classes (core's class_module.py): a class that also derives from one of these is a
# platform entity, not a base entity.
PLATFORM_CLASSES = set(
    "AirQualityEntity AlarmControlPanelEntity AlarmControlPanelEntityDescription AssistSatelliteEntity "
    "AssistSatelliteEntityDescription BinarySensorEntity BinarySensorEntityDescription ButtonEntity "
    "ButtonEntityDescription CalendarEntity CalendarEntityDescription Camera CameraEntityDescription "
    "ClimateEntity ClimateEntityDescription ConversationEntity CoordinatorWeatherEntity CoverEntity "
    "CoverEntityDescription DateEntity DateEntityDescription DateTimeEntity DateTimeEntityDescription "
    "DeviceTrackerEntity EventEntity EventEntityDescription FanEntity FanEntityDescription GeolocationEvent "
    "HumidifierEntity HumidifierEntityDescription ImageEntity ImageEntityDescription ImageProcessingEntity "
    "ImageProcessingEntityDescription ImageProcessingFaceEntity InfraredEmitterEntity "
    "InfraredEmitterEntityDescription InfraredReceiverEntity InfraredReceiverEntityDescription LawnMowerEntity "
    "LawnMowerEntityDescription LightEntity LightEntityDescription LockEntity LockEntityDescription "
    "MediaPlayerEntity MediaPlayerEntityDescription NotifyEntity NotifyEntityDescription NumberEntity "
    "NumberEntityDescription RadioFrequencyReceiverEntity RadioFrequencyReceiverEntityDescription "
    "RadioFrequencyTransmitterEntity RadioFrequencyTransmitterEntityDescription RemoteEntity "
    "RemoteEntityDescription RestoreClimate RestoreNumber RestoreSensor ScannerEntity ScannerEntityDescription "
    "SelectEntity SelectEntityDescription SensorEntity SensorEntityDescription SingleCoordinatorWeatherEntity "
    "SirenEntity SirenEntityDescription SpeechToTextEntity StateVacuumEntity SwitchEntity "
    "SwitchEntityDescription TextEntity TextEntityDescription TextToSpeechEntity TimeEntity "
    "TimeEntityDescription TimerListEntity TodoListEntity TrackerEntity TrackerEntityDescription UpdateEntity "
    "UpdateEntityDescription VacuumEntityDescription WakeWordDetectionEntity WaterHeaterEntity WeatherEntity "
    "WeatherEntityDescription".split())


def q105(integ: Integration, out: list):
    """common-modules: a DataUpdateCoordinator subclass outside coordinator.py, and a base entity
    (deriving straight from Entity, CoordinatorEntity and the like, and from no platform class)
    outside entity.py. Ancestors are followed through the integration's own classes."""
    classes, aliases = {}, {}
    for mod in integ.modules:
        for n in ast.walk(mod.tree):
            if isinstance(n, ast.ClassDef):
                classes.setdefault(n.name, n)
                aliases[n] = _aliases(mod.tree)

    def base_names(cls):
        return [aliases[cls].get(name, name) for name in map(name_of, cls.bases) if name]

    def ancestors(cls, seen):
        for name in base_names(cls):
            if name and name not in seen:
                seen.add(name)
                yield name
                if name in classes:
                    yield from ancestors(classes[name], seen)

    for mod in integ.modules:
        for n in ast.walk(mod.tree):
            if not isinstance(n, ast.ClassDef):
                continue
            above = set(ancestors(n, {n.name}))
            direct = set(base_names(n))
            if mod.top != "entity" and direct & BASE_ENTITIES and not above & PLATFORM_CLASSES:
                base = min(direct & BASE_ENTITIES)
                out.append((mod.rel, n.lineno, n.col_offset + 1, "Q105",
                            (f"`{n.name}` is a base entity (it derives from `{base}`); move it to entity.py, "
                            f"where every platform imports it from")))
            elif mod.top != "coordinator" and above & COORDINATORS:
                out.append((mod.rel, n.lineno, n.col_offset + 1, "Q105",
                            f"`{n.name}` is a `DataUpdateCoordinator`; move it to coordinator.py"))


def q201(integ: Integration, out: list):
    """config-entry-unloading: __init__.py with a top-level `async_setup_entry` and no top-level
    `async def async_unload_entry`."""
    init = integ.module("__init__.py")
    setup = init.function("async_setup_entry") if init else None
    if setup is None or isinstance(init.function("async_unload_entry"), ast.AsyncFunctionDef):
        return
    out.append((init.rel, setup.lineno, setup.col_offset + 1, "Q201",
                ("the integration sets up config entries but cannot unload them; add "
                "`async def async_unload_entry(hass, entry)` returning "
                "`await hass.config_entries.async_unload_platforms(entry, PLATFORMS)`, and register listeners "
                "with `entry.async_on_unload(...)` so they go with it")))


SETUP_FUNCS = ("async_setup_entry", "async_setup_platform", "setup_platform")


def q202(integ: Integration, out: list):
    """parallel-updates: a platform module (sensor.py or sensor/__init__.py) that sets up entities
    and has no module-level `PARALLEL_UPDATES`. A file named like a platform that sets nothing up is
    not loaded as one, so it is left alone."""
    for mod in integ.modules:
        if mod.top not in PLATFORMS or mod.parts not in ((f"{mod.top}.py",), (mod.top, "__init__.py")):
            continue
        setup = next((mod.function(f) for f in SETUP_FUNCS if mod.function(f)), None)
        if setup is None:
            continue
        has = any((isinstance(s, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PARALLEL_UPDATES"
                                                     for t in s.targets))
                  or (isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)
                      and s.target.id == "PARALLEL_UPDATES" and s.value is not None)
                  for s in mod.tree.body)
        if not has:
            out.append((mod.rel, setup.lineno, setup.col_offset + 1, "Q202",
                        (f"the {mod.top} platform has no module-level `PARALLEL_UPDATES`, so HA picks a default "
                        f"for it; set it at the top of the module: `PARALLEL_UPDATES = 0` when a coordinator "
                        f"fetches the data and entities only read it, `1` when each update or action talks to "
                        f"the device")))


CHECKS = {"Q101": q101, "Q102": q102, "Q103": q103, "Q104": q104, "Q105": q105, "Q201": q201, "Q202": q202}
SLUGS = {code: rule for code, (rule, _t, _c) in RULES.items()}


def findings(code: str, integrations: list[Integration]) -> list[tuple]:
    out = []
    for integ in integrations:
        if code not in integ.exempt:
            CHECKS[code](integ, out)
    return out
