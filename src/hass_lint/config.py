"""hass-lint.toml: paths, inventory, routes, and select/ignore to switch rules on or off."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .walk import ENTITY_ID

KNOWN_KEYS = {"paths", "inventory", "options", "actions", "routes", "select", "ignore", "severity", "templates", "dashboards", "integrations"}
# Off unless selected: K202 is a recommendation HA says it has no plans to enforce, and on
# older configs it fires on nearly every automation (5,417 times on the Dec 2026 corpus).
DEFAULT_OFF = {"K202"}


class ConfigError(Exception):
    pass


@dataclass
class Config:
    root: Path
    name: str = "hass-lint.toml"
    paths: list[str] = field(default_factory=lambda: ["."])
    # Macro-file folders and dashboard files or folders, read on top of `paths`. A config folder
    # (one with configuration.yaml) also brings its own custom_templates/ and dashboards.
    templates: list[str] = field(default_factory=list)
    dashboards: list[str] = field(default_factory=list)
    # Custom integration folders, or custom_components folders of them (Q rules). A config folder
    # brings its own custom_components/.
    integrations: list[str] = field(default_factory=list)
    inventory: set[str] | None = None
    inventory_name: str = ""
    # Each entity's fixed states, from the options file (R302); None: no file, so the rule does not run.
    options: dict[str, list[str]] | None = None
    options_name: str = ""
    # The actions a running HA has, from the actions file (R303); None: no file, so the rule does not run.
    actions: set[str] | None = None
    actions_name: str = ""
    routes: dict = field(default_factory=dict)
    select: list[str] | None = None  # None: the default set
    ignore: list[str] = field(default_factory=list)
    # A rule's severity, where it differs from the rule's own: `[severity]` maps a rule code to "error" or "warning".
    severity: dict[str, str] = field(default_factory=dict)

    def enabled(self, code: str) -> bool:
        """Ruff-style: `select` replaces the default set (every rule but DEFAULT_OFF); a code
        runs when a `select` entry is a prefix of it, or is ALL, and no `ignore` entry is."""
        if self.select is None:
            chosen = code not in DEFAULT_OFF
        else:
            chosen = any(s == "ALL" or code.startswith(s) for s in self.select)
        return chosen and not any(code.startswith(i) for i in self.ignore)


def read_inventory(path: Path) -> set[str]:
    """One entity id per line; blank lines and `#` comments are skipped."""
    if not path.is_file():
        raise ConfigError(f"inventory file not found: {path}")
    ids = set()
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            ids.add(line.lower())
    return ids


def read_options(path: Path) -> dict[str, list[str]]:
    """One option per line: the entity id, one space, then the option exactly as HA has it (spaces and all).
    Blank lines and lines that start with `#` are skipped; a `#` inside an option is part of it."""
    if not path.is_file():
        raise ConfigError(f"options file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8-sig")  # universal newlines: a CRLF file reads the same
    except UnicodeDecodeError:
        raise ConfigError(f"{path}: the options file is not UTF-8 text") from None
    out: dict[str, list[str]] = {}
    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        entity, _space, option = line.partition(" ")
        if not ENTITY_ID.fullmatch(entity) or not option:
            raise ConfigError(f"{path}:{n}: expected `<entity_id> <option>`, one option per line")
        out.setdefault(entity.lower(), []).append(option)
    return out


# A domain, a dot and the rest, no space: a python_script file may be named with a character no config could call.
ACTION_LINE = re.compile(r"[^\s.]+\.\S+")


def read_actions(path: Path) -> set[str]:
    """One `<domain>.<action>` per line; blank lines and `#` comments are skipped."""
    if not path.is_file():
        raise ConfigError(f"actions file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise ConfigError(f"{path}: the actions file is not UTF-8 text") from None
    except OSError as err:
        raise ConfigError(f"{path}: the actions file cannot be read ({type(err).__name__})") from None
    out = set()
    for n, line in enumerate(text.split("\n"), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if not ACTION_LINE.fullmatch(line):
            raise ConfigError(f"{path}:{n}: expected `<domain>.<action>`, one action per line")
        out.add(line.lower())
    return out


def _routes(raw) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError('`routes` must be a table of `"pattern" = "script.x"` or `{via = ..., allow = {...}}`')
    out = {}
    for pattern, spec in raw.items():
        if isinstance(spec, str):
            spec = {"via": spec}
        if not isinstance(spec, dict) or not isinstance(spec.get("via"), str):
            raise ConfigError(f'route `{pattern}` needs `via = "script.<name>"`')
        unknown = set(spec) - {"via", "allow"}
        if unknown:
            raise ConfigError(f"route `{pattern}` has unknown keys: {', '.join(sorted(unknown))}")
        allow = spec.get("allow", {})
        if not isinstance(allow, dict) or not all(
            isinstance(v, list) and all(isinstance(x, str) for x in v) for v in allow.values()
        ):
            raise ConfigError(f"route `{pattern}`: `allow` maps a file glob to a list of action globs")
        out[pattern] = {"via": spec["via"], "allow": allow}
    return out


def _codes(value, key, where) -> list[str]:
    from .rules import CODES  # noqa: PLC0415 - rules imports nothing from here

    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f'{where}: `{key}` is a list of rule codes or prefixes, such as ["K202"] or ["D"]')
    for v in value:
        if v != "ALL" and not any(c.startswith(v) for c in CODES):
            raise ConfigError(f"{where}: `{key}` names no rule: {v} (rules: {', '.join(CODES)})")
    return value


def _severity(raw, where) -> dict:
    from .rules import CODES  # noqa: PLC0415 - rules imports nothing from here

    if not isinstance(raw, dict):
        raise ConfigError(f'{where}: `severity` is a table of rule codes, such as `S103 = "error"`')
    for code, level in raw.items():
        if code not in CODES:
            raise ConfigError(f"{where}: `severity` names no rule: {code} (rules: {', '.join(CODES)})")
        if level not in ("error", "warning"):
            raise ConfigError(f'{where}: `severity` for {code} is "error" or "warning", not {level!r}')
    return dict(raw)


def load(config_path: Path | None, inventory_override: Path | None, options_override: Path | None = None,
         actions_override: Path | None = None) -> Config:
    if config_path is None:
        default = Path("hass-lint.toml")
        config_path = default if default.is_file() else None
    if config_path is None:
        cfg = Config(root=Path.cwd())
    else:
        try:
            raw = tomllib.loads(config_path.read_text())
        except FileNotFoundError:
            raise ConfigError(f"config file not found: {config_path}") from None
        except tomllib.TOMLDecodeError as err:
            raise ConfigError(f"{config_path}: {err}") from None
        unknown = set(raw) - KNOWN_KEYS
        if unknown:
            raise ConfigError(f"{config_path}: unknown keys: {', '.join(sorted(unknown))}")
        cfg = Config(root=config_path.resolve().parent, name=config_path.name)
        if "paths" in raw:
            if not isinstance(raw["paths"], list) or not all(isinstance(p, str) for p in raw["paths"]):
                raise ConfigError(f"{config_path}: `paths` is a list of directories")
            cfg.paths = raw["paths"]
        for key in ("templates", "dashboards", "integrations"):
            if key in raw:
                if not isinstance(raw[key], list) or not all(isinstance(p, str) for p in raw[key]):
                    raise ConfigError(f"{config_path}: `{key}` is a list of paths")
                cfg.__dict__[key] = raw[key]
        cfg.routes = _routes(raw.get("routes", {}))
        for key in ("select", "ignore"):
            if key in raw:
                cfg.__dict__[key] = _codes(raw[key], key, config_path)
        if "severity" in raw:
            cfg.severity = _severity(raw["severity"], config_path)
        if "inventory" in raw and inventory_override is None:
            inventory_override = cfg.root / raw["inventory"]
        if "options" in raw and options_override is None:
            if not isinstance(raw["options"], str):
                raise ConfigError(f"{config_path}: `options` is the path of one file")
            options_override = cfg.root / raw["options"]
        if "actions" in raw and actions_override is None:
            if not isinstance(raw["actions"], str):
                raise ConfigError(f"{config_path}: `actions` is the path of one file")
            actions_override = cfg.root / raw["actions"]
    if inventory_override is not None:
        cfg.inventory = read_inventory(inventory_override)
        cfg.inventory_name = inventory_override.name
    if options_override is not None:
        cfg.options = read_options(options_override)
        cfg.options_name = options_override.name
    if actions_override is not None:
        cfg.actions = read_actions(actions_override)
        cfg.actions_name = actions_override.name
    return cfg
