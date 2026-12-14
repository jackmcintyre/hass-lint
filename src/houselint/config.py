"""houselint.toml: three keys in slice 1 (paths, inventory, routes)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

KNOWN_KEYS = {"paths", "inventory", "routes"}


class ConfigError(Exception):
    pass


@dataclass
class Config:
    root: Path
    name: str = "houselint.toml"
    paths: list[str] = field(default_factory=lambda: ["."])
    inventory: set[str] | None = None
    inventory_name: str = ""
    routes: dict = field(default_factory=dict)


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


def load(config_path: Path | None, inventory_override: Path | None) -> Config:
    if config_path is None:
        default = Path("houselint.toml")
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
        cfg.routes = _routes(raw.get("routes", {}))
        if "inventory" in raw and inventory_override is None:
            inventory_override = cfg.root / raw["inventory"]
    if inventory_override is not None:
        cfg.inventory = read_inventory(inventory_override)
        cfg.inventory_name = inventory_override.name
    return cfg
