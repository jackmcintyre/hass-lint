"""Templates inside the checked YAML (0.7.0).

Every string in the YAML that holds `{{` or `{%` is a template to Home Assistant: value_template,
template conditions, action data, template entities, trigger and script variables. Each one is read
with the same Jinja scan as a macro file (beyond.scan_jinja), so T102 and R301 behave the same in both
places, and T103/T104 (beyond.scan_usages) and T107 (rawstate.usages) run on both.

What a YAML template can see that a macro file cannot: `trigger`, `this`, and the automation's or
script's variables. Their values are not known before run time, so a conversion of one counts as
unknown and is not reported (the same as a macro parameter).

Lines and columns point into the YAML file. A block scalar (`|`, `>-`) is scanned line by line as it
is written, with its indentation removed, so a finding on its fourth line is reported on that line of
the file. Folding (`>`) only turns line breaks into spaces, which Jinja reads the same way.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import beyond, macros, rawstate
from .loader import LStr
from .walk import StateTest, is_disabled

# An automation's, script's or field's `description` is text HA shows and never renders. Under an action's
# `data:` it is a value like any other (todo.add_item, calendar.create_event) and is rendered.
DATA_KEYS = ("data", "data_template")
# `trigger.to_state.state`, `trigger.event.data.new_state.state`, `this.state`: known only at run time, and
# so is a bare `to_state`/`from_state`/`new_state`/`old_state` (in an automation, a variable taken from the
# trigger). A local `{% set cur_state = states.sensor.a %}` read as `cur_state.state` is not one of them.
_RUN_TIME = re.compile(r"^(?:trigger\.|this\.|(?:to|from|new|old)_state\.)")
# A template entity's availability template renders first, and its other templates render only when it is
# True: core helpers/event.py:878-901 (has_super_template, documented at :1227-1229), set up by
# components/template/template_entity.py:526-552; a trigger-based entity renders them only after it passes
# (components/template/trigger_entity.py:373). So what it guards is guarded in `state` and the attributes.
# Only a template entity's availability gates the rest: the `template:` integration, or a legacy
# `platform: template` entry. MQTT's availability_template does not gate value_template, and a `variables:`
# action with keys called availability and state is not an entity.
AVAILABILITY = ("availability", "availability_template")
GUARDED_BY_AVAILABILITY = ("state", "attributes", "value_template", "attribute_templates")
NOT_GATED = ("variables", "mqtt", "data", "data_template")
_IGNORE = re.compile(r"\{#\s*hass-lint:\s*ignore\[([A-Za-z0-9,\s]*)\]\s*(.*?)\s*#\}")


@dataclass
class Scanned:
    refs: list = field(default_factory=list)
    conversions: list = field(default_factory=list)
    usages: list = field(default_factory=list)  # (code, file, line, col, detail)
    ignores: dict = field(default_factory=dict)  # file -> {line: (codes, reason, comment-only line?)}
    imports: list = field(default_factory=list)  # macros.Import, placed in the YAML (T105, T106)
    state_tests: list = field(default_factory=list)  # walk.StateTest (R302)


# What a template can read as variables (T106: a macro that reads one needs `with context`). HA docs:
# - an automation, script or trigger-based template block: the keys of its `variables:` and
#   `trigger_variables:` (template.markdown "Trigger variables": "also available in `variables`,
#   `conditions`, `actions`, and entity templates") and a script's `fields:`. Counted for the whole item,
#   wherever in it they are set. A `variables:` under an action's `data:` is passed to another script, so
#   it is not this item's;
# - `trigger` and `this` where a trigger runs: an automation (Automation trigger data: "`this`: The state
#   of the automation itself") and a trigger-based template block;
# - `this` in every template entity (Template: "State-based and trigger-based template entities have the
#   special template variable `this`") and in a script (core components/script/entity.py: `script_vars =
#   {"this": this, ...}`; the script docs do not say);
# - a template block's or entity's own `variables:`, state-based too (core components/template/config.py);
# - in a trigger's own templates (rendered before any trigger has run): in an automation, `this` and the
#   `trigger_variables:` (core components/automation/entity.py:831-844 renders trigger_variables over
#   `{"this": this}`, and helpers/script_variables.py:42-47 keeps those run variables); in a trigger-based
#   template block, the `trigger_variables:` only (components/template/coordinator.py:140-156 renders them
#   with no variables at all). Not followed: a state trigger's `for:` renders with `trigger` too
#   (components/homeassistant/triggers/state.py:243-247), and a trigger's own `variables:` render with the run
#   variables, `trigger` among them (helpers/trigger/__init__.py:568, :581);
# - `repeat` inside a repeat (Repeat: "the `repeat` variable shows which round is running") and `wait` in
#   an action sequence (Wait for a template: "the `wait` variable shows the result").
OWNERS = ("triggers", "trigger", "actions", "action", "sequence")
SEQUENCES = ("actions", "action", "sequence")


def _variable_keys(data, out=None) -> set:
    out = set() if out is None else out
    if isinstance(data, dict):
        for key, value in data.items():
            if key in DATA_KEYS:
                continue  # passed on to the action it calls
            if key in ("variables", "trigger_variables") and isinstance(value, dict):
                out |= {str(k) for k in value}
            _variable_keys(value, out)
    elif isinstance(data, list):
        for value in data:
            _variable_keys(value, out)
    return out


def _item_names(data: dict) -> frozenset:
    fields = data.get("fields")
    names = _variable_keys(data) | (set(map(str, fields)) if isinstance(fields, dict) else set())
    if "triggers" in data or "trigger" in data:
        names |= {"trigger", "this"}
    if "sequence" in data:  # a script
        names.add("this")
    return frozenset(names)


def _trigger_names(data: dict) -> frozenset:
    tv = data.get("trigger_variables")
    return frozenset(map(str, tv)) if isinstance(tv, dict) else frozenset()


def _availability_guards(value) -> frozenset:
    """Entity ids an availability template guards, when its whole body is one `{{ test }}`. Only entity
    ids count: a variable name in it means nothing to the entity's other templates."""
    if not isinstance(value, str):
        return frozenset()
    m = re.fullmatch(r"\s*\{\{-?(.*?)-?\}\}\s*", str(value), re.DOTALL)
    if not m or "{{" in m.group(1):
        return frozenset()
    return frozenset(beyond.avail_guards(m.group(1)))


def strings(data, out=None, seen=None, outer=frozenset(), in_data=False, gated=False, names=frozenset(),
            owned=False, trigger=False):
    """(template string, guards from its entity's availability, the variables it can read) for each
    template string under `data`, once (an included file can be reached twice). `owned`: the walk is inside
    an automation, script or trigger-based template block, whose variables are already in `names`.
    `trigger`: the walk is inside the item's triggers, where `names` is what a trigger's templates see when
    it is set up. A state trigger's `for:` and a trigger's own `variables:` render later, with `trigger` too
    (README, Known limits)."""
    out = [] if out is None else out
    seen = set() if seen is None else seen
    if isinstance(data, dict):
        owner = not owned and any(k in data for k in OWNERS)
        if owner:
            names, owned = names | _item_names(data), True
        if gated and isinstance(data.get("variables"), dict):  # a template block's or entity's own
            names = names | frozenset(map(str, data["variables"]))
        gated = gated or data.get("platform") == "template"
        avail = next((_availability_guards(data[k]) for k in AVAILABILITY if k in data), frozenset()) \
            if gated else frozenset()
        for key, value in data.items():
            if key == "blueprint" or (key == "description" and not in_data):
                continue  # a blueprint's own metadata, and descriptions HA only shows
            here = outer | avail if key in GUARDED_BY_AVAILABILITY else outer
            inner = (gated or key == "template") and key not in NOT_GATED and data.get("platform") != "mqtt"
            extra = ({"this"} if inner else set()) | ({"repeat"} if key == "repeat" else set()) \
                | ({"wait"} if key in SEQUENCES and owned else set())
            starts = owner and key in ("triggers", "trigger")
            if starts:  # `gated`: under `template:`, so a trigger-based template block
                child = _trigger_names(data) if gated else _trigger_names(data) | {"this"}
            else:
                child = names if trigger else names | extra
            strings(value, out, seen, here, in_data or key in DATA_KEYS, inner, child, owned, trigger or starts)
    elif isinstance(data, list):
        for value in data:
            strings(value, out, seen, outer, in_data, gated, names, owned, trigger)
    elif isinstance(data, LStr) and ("{{" in data or "{%" in data):
        key = (data.file, data.line, data.col)
        if key not in seen:
            seen.add(key)
            out.append((data, outer, names))
    return out


def _switched_off(data, out: set, off=False) -> set:
    """Where each string under an item with `enabled: false` starts: HA never renders it (T107)."""
    if isinstance(data, dict):
        off = off or is_disabled(data)
        for value in data.values():
            _switched_off(value, out, off)
    elif isinstance(data, list):
        for value in data:
            _switched_off(value, out, off)
    elif off and isinstance(data, LStr):
        out.add((data.file, data.line, data.col))
    return out


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


_DOUBLE = {'"': '"', "\\": "\\", "/": "/", " ": " ", "t": " ", "n": " ", "r": " ", "0": " "}


def _unquote(seg: str, first: int, style):
    """The template text of one written line of a quoted scalar, and the file column (0-based) of each
    of its characters. None when it holds an escape this cannot map."""
    chars, cols, i = [], [], 0
    while i < len(seg):
        c = seg[i]
        if style == "'" and seg.startswith("''", i):
            chars.append("'")
            cols.append(first + i)
            i += 2
            continue
        if style == '"' and c == "\\":
            if i + 1 == len(seg):
                break  # an escaped line break: the next line joins on with nothing between
            if seg[i + 1] not in _DOUBLE:
                return None
            chars.append(_DOUBLE[seg[i + 1]])
            cols.append(first + i)
            i += 2
            continue
        chars.append(c)
        cols.append(first + i)
        i += 1
    return "".join(chars), cols


def source(lines: list[str], s: LStr):
    """(text to scan, where) for one template string. `where[i]` is (file line, columns) for line i + 1
    of the text, where columns[k] is the file column (0-based) of its character k. Falls back to the
    parsed value, every finding placed at the string's start, when the written form cannot be mapped."""
    fallback = (str(s), None)
    if s.end is None or not s.line:
        return fallback
    l0, c0 = s.line - 1, s.col - 1
    l1, c1 = s.end
    text, where = [], []
    if s.style in ("|", ">"):
        body = lines[l0 + 1 : l1 + 1 if c1 > 0 else l1]
        indent = min((len(x) - len(x.lstrip(" ")) for x in body if x.strip()), default=0)
        for k, x in enumerate(body):
            text.append(x[indent:])
            where.append((l0 + 2 + k, list(range(indent, max(indent, len(x))))))
    else:
        quoted = s.style in ("'", '"')
        for i in range(l0, min(l1, len(lines) - 1) + 1):
            line = lines[i]
            first = c0 + (1 if quoted else 0) if i == l0 else 0
            stop = c1 - (1 if quoted else 0) if i == l1 else len(line)
            seg = line[first:stop]
            if i != l0:
                lead = len(seg) - len(seg.lstrip())
                seg, first = seg[lead:], first + lead
            got = _unquote(seg, first, s.style) if quoted else (seg, list(range(first, first + len(seg))))
            if got is None:
                return fallback
            text.append(got[0])
            where.append((i + 1, got[1]))
    joined = "\n".join(text)
    if _squash(joined) != _squash(str(s)):
        return fallback
    return joined, where


def scan(loaded: list, files: dict) -> Scanned:
    """Scan every template string in the loaded YAML. `loaded` is [(rel, data)], `files` maps each
    file read to (text, spans)."""
    out = Scanned()
    found, off = [], set()
    for _rel, data in loaded:
        strings(data, found)
        _switched_off(data, off)
    lines_of = {}
    for s, outer, owner in found:
        rel = s.file
        if rel not in lines_of:
            text = files.get(rel, ("", []))[0]
            lines_of[rel] = text.split("\n")
        text, where = source(lines_of[rel], s)

        def place(line, col, where=where, s=s):
            if where is None or not 1 <= line <= len(where):
                return s.line, s.col
            file_line, cols = where[line - 1]
            return file_line, (cols[col - 1] + 1) if 0 < col <= len(cols) else s.col

        refs, conversions = beyond.scan_jinja(text, rel, outer)
        for r in refs:
            r.line, r.col = place(r.line, r.col)
            r.where = "template"
        out.refs += refs
        for c in conversions:
            if _RUN_TIME.match(c.read):
                continue
            c.line, c.col = place(c.line, c.col)
            out.conversions.append(c)
        pos = beyond.line_col(text)
        sets = macros.template_names(text)
        names = owner | {n for n, _a, _b in sets}
        for imp in macros.imports(text):
            imp.file, imp.names = rel, names
            imp.at_import = owner | {n for n, a, b in sets if a < imp.offset < b}
            imp.line, imp.col = place(*pos(imp.offset))
            out.imports.append(imp)
        # The literals come from the value YAML gives HA, with line breaks folded as YAML folds them; the text as
        # written only says where each one is. If the two do not line up, a finding points at the string's start.
        tests, written = list(beyond.state_tests(str(s))), list(beyond.state_tests(text))
        lined_up = [(e, len(v)) for e, v in tests] == [(e, len(v)) for e, v in written]
        for i, (entity, literals) in enumerate(tests):
            at = [place(*pos(offset)) for offset, _ in written[i][1]] if lined_up else [(s.line, s.col)] * len(literals)
            out.state_tests.append(
                StateTest([entity], [(value, rel, *where_) for (_, value), where_ in zip(literals, at)], "template"))
        raw = [] if (rel, s.line, s.col) in off else rawstate.usages(text)
        for u in beyond.scan_usages(text) + raw:
            line, col = place(*pos(u.offset))
            out.usages.append((u.code, rel, line, col, u.detail))
        for n, line_text in enumerate(text.split("\n"), 1):
            m = _IGNORE.search(line_text)
            if m and where is not None:
                codes = {c.strip() for c in m.group(1).split(",") if c.strip()}
                comment_only = line_text.strip().startswith("{#") and line_text.strip().endswith("#}")
                out.ignores.setdefault(rel, {})[where[n - 1][0]] = (codes, m.group(2).strip(), comment_only)
    return out
