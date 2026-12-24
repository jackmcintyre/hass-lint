"""What the structural rules read in every loaded YAML document (K203, K204, K205, L101, L102, R303, D105).

A document is the data the loader built for one file: configuration.yaml with its includes
resolved, a package, a blueprint, a YAML dashboard or a storage-mode dashboard. The scans look at
every mapping in it, wherever it sits, so a service call is found in an automation, a script, a
template block, a blueprint and a dashboard card alike. Each finding is a usage tuple
`(code, file, line, col, detail)`, the same shape T103 and T104 use.

Nothing here resolves a template: a name, a key or a value that holds `{{` or `{%` is left alone.
"""

from __future__ import annotations

import re

from .loader import Node, Placeholder
from .mdi_icons import NAMES as ICONS

# --- K204 script-turn-on-data -------------------------------------------------------
# Official: homeassistant/components/script/services.py (HA 2026.12.0). SCRIPT_TURN_ONOFF_SCHEMA (:18) is
# make_entity_service_schema({Optional("variables"): {str: match_all}}) and is the schema of script.turn_on
# (:78), script.turn_off (:82-84) and script.toggle (:87). The entity service schema it builds
# (helpers/config_validation.py, _make_entity_service_schema :1490) takes `variables`, the target fields
# in ENTITY_SERVICE_FIELDS (:1384: entity_id, device_id, area_id, floor_id, label_id, exclude) and the
# frontend's `metadata`, and prevents any other key: HA answers "not a valid option at '<key>'".
SCRIPT_SERVICES = frozenset({"script.turn_on", "script.turn_off", "script.toggle"})
SCRIPT_DATA_KEYS = frozenset({"variables", "entity_id", "device_id", "area_id", "floor_id", "label_id", "exclude", "metadata"})
CALL_KEYS = ("action", "service", "perform_action")  # an action step; a dashboard's `perform_action`
RELOAD_ENTRY = "homeassistant.reload_config_entry"  # D105
# `data` and `data_template` are both rendered and merged into the one service data the schema checks
# (helpers/service.py :331-343, async_prepare_call_from_config).
DATA_KEYS = ("data", "data_template")

# --- L101 unknown-playback-control --------------------------------------------------
# Official: home-assistant/frontend, src/panels/lovelace/card-features/types.ts, MEDIA_PLAYER_PLAYBACK_CONTROLS
# (:81), read at tag 20261125.4 (the frontend HA core 2026.12.0 pins, home-assistant-frontend==20261125.4) on
# 22 Dec 2026; the list is identical at 20261125.7 (the latest release that day) and at 20260930.5. The feature
# looks each name up in a table keyed by these names (media-player-playback-controls.ts,
# MEDIA_PLAYER_PLAYBACK_CONTROLS_FEATURES[control].some(...) in supportsMediaPlayerPlaybackControl), so a name
# outside the list raises a TypeError when the feature renders.
PLAYBACK_CONTROLS = (
    "turn_on",
    "turn_off",
    "power",
    "media_play",
    "media_pause",
    "media_play_pause",
    "media_stop",
    "media_previous_track",
    "media_next_track",
    "volume_down",
    "volume_up",
    "volume_mute",
    "shuffle",
    "repeat",
)


# --- L102 unknown-icon ---------------------------------------------------------------
# Official: home-assistant/frontend src/components/ha-icon.ts (tag 20261125.7). It takes the text between the
# first and second `:` as the name (`split(":", 2)`), draws its own few, then looks the name up in the chunks
# built from @mdi/svg; a name in none leaves ha-svg-icon with no path, and nothing is logged. `cv.icon` strips
# the value and only asks for `prefix:name`, so the config check passes. The list is mdi_icons.py.
_ICON = re.compile(r"mdi:([A-Za-z0-9_-]+)(?::\S*)?")  # anything else is templated or filled in later


def _unknown_icons(node: dict, here: tuple):
    """L102: an unknown `mdi:` name under a key of `node` that names an icon. `notification_icon` is drawn by
    the companion app from its own icon set, not by HA's frontend."""
    for key, value in node.items():
        if not isinstance(key, str) or "icon" not in key.lower() or key == "notification_icon":
            continue
        m = _ICON.fullmatch(value.strip()) if isinstance(value, str) else None
        # a trailing `-` is the start of a name a card finishes, such as `mdi:battery-`
        if m and not m.group(1).endswith("-") and m.group(1) not in ICONS:
            yield ("L102", *_where(value, here[0], here[1:]), (str(value).strip(), m.group(1)))


# --- K205 boolean-in-mode-list --------------------------------------------------------
# Official: YAML 1.1 reads an unquoted `off` or `on` as a boolean, and HA's lists of modes are text. A card feature
# keeps only the configured modes the entity has (frontend card-features/common/filter-modes.ts, tag 20261125.7).
# MQTT and template platforms take the list as it is (`probatio.EnsureList()`: components/mqtt/climate.py:259 and
# :326, mqtt/fan.py:149, template/fan.py:85), and the entity then has a mode no call can name.
MODE_KEYS = ("hvac_modes", "fan_modes", "preset_modes", "swing_modes")


def _templated(value) -> bool:
    return isinstance(value, str) and ("{{" in value or "{%" in value or "{#" in value)


def _placeholder(value) -> bool:
    """A name a custom card layer may fill in before the frontend reads it (`[[var]]`, `${...}`, a template)."""
    return isinstance(value, str) and ("{" in value or "[[" in value or "$" in value)


def _shown(value) -> str:
    return {None: "null", True: "true", False: "false"}.get(value, str(value)) if not isinstance(value, str) else value


def _where(node, file: str, fallback: tuple) -> tuple:
    """(file, line, col) of a value that carries a position, else the fallback."""
    if isinstance(node, Node) and node.line:
        return node.file or file, node.line, node.col
    return (file, *fallback)


def _mappings(root):
    """Every mapping under `root`, found without recursion."""
    stack = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            yield node
            stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
        elif isinstance(node, list):
            stack.extend(v for v in node if isinstance(v, (dict, list)))


def _script_call(node: dict) -> str | None:
    for key in CALL_KEYS:
        value = node.get(key)
        if isinstance(value, str) and not _templated(value) and value.strip().lower() in SCRIPT_SERVICES:
            return value.strip().lower()
    return None


def scan(documents) -> list[tuple]:
    """K204, K205, L101, L102, R303 and D105 usages in `documents`: (relative path, loaded data) pairs."""
    out = []
    for rel, root in documents:
        for node in _mappings(root):
            here = _where(node, rel, (0, 0))
            out += _unknown_icons(node, here)
            for key in MODE_KEYS:
                modes = node.get(key)
                if isinstance(modes, list) and any(isinstance(mode, bool) for mode in modes):
                    found = sorted({_shown(mode) for mode in modes if isinstance(mode, bool)})
                    out.append(("K205", *_where(modes, here[0], here[1:]), (key, found)))
            name = _script_call(node)
            if name:
                for data_key in DATA_KEYS:
                    data = node.get(data_key)
                    if not isinstance(data, dict):
                        continue  # a template string or an !input: not resolved
                    lines = getattr(data, "key_lines", {})
                    d_file, d_line, d_col = _where(data, here[0], here[1:])
                    for key in data:
                        if _templated(key) or key in SCRIPT_DATA_KEYS:
                            continue
                        out.append(("K204", d_file, lines.get(key, d_line), d_col, (name, str(key), data_key)))
            # A tap action (R303): the frontend calls `perform_action`, or the older `service`
            # (home-assistant/frontend src/panels/lovelace/common/handle-action.ts, tag 20261125.4).
            if node.get("action") in ("perform-action", "call-service"):
                value = node.get("perform_action") or node.get("service")
                if isinstance(value, str) and not _placeholder(value):
                    out.append(("R303", *_where(value, here[0], here[1:]), str(value)))
                    if str(value).lower() == RELOAD_ENTRY:
                        out.append(("D105", *_where(value, here[0], here[1:]), node))
            if node.get("type") == "media-player-playback" and isinstance(node.get("controls"), list):
                for control in node["controls"]:
                    if isinstance(control, (dict, list, tuple)) or _placeholder(control) or isinstance(control, Placeholder):
                        continue  # not a name to read, or one a template or a custom card fills in
                    if control not in PLAYBACK_CONTROLS:  # a string, or a number, boolean or null that is no name
                        out.append(("L101", *_where(control, here[0], here[1:]), _shown(control)))
    return out


def duplicates(found) -> list[tuple]:
    """K203 usages from the repeated keys the loader recorded."""
    return [("K203", d.file, d.line, d.col, d) for d in found]


__all__ = ["duplicates", "scan"]
