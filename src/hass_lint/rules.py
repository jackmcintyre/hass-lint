"""The rules. Each is a function over the walk that returns findings.

Messages are written as the fix, so an agent can act on one line with no human.
Each rule cites the official Home Assistant source it rests on first. The
`home-assistant-best-practices` skill in github.com/homeassistant-ai/skills (MIT)
is credited second, as the community collection the rule ideas came from.
"""

from __future__ import annotations

import difflib
import fnmatch
import re
from dataclasses import dataclass

from . import deprecations as dep
from .walk import Model

# The docs are not versioned; they are read at the HA release the deprecation table
# was generated from (tools/gen_deprecations.py).
HA_DOCS = "HA " + ".".join(dep.CORE_VERSION.split(".")[:2]) + " docs"


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    col: int
    code: str
    slug: str
    message: str


def _ignore_hint(code: str) -> str:
    return f"`# hass-lint: ignore[{code}] <reason>` on the line above"


# --- T101 native-first-condition -------------------------------------------------
# Official: the Template condition page (home-assistant.io/conditions/template/):
# "Use it when no other condition can check what you need"; and the contributors YAML
# style page (contributors.home-assistant.io/writing/reference/yaml/): "If plain YAML
# can do the job, use that instead." Credit: homeassistant-ai skill, "native conditions
# before templates".
#
# `>=` and `<=` are not flagged: numeric_state's above/below exclude the limit, and
# HA's automation troubleshooting docs recommend a template with `>=` for a sensor
# with decimals. `|int` is not flagged either: HA's int filter truncates, so `|int > 5`
# is false at 5.5 where `above: 5` is true; the native form would change behaviour.

_T101_SOURCE = (
    f". {HA_DOCS}: \"Use it when no other condition can check what you need\" (Template condition) and "
    "\"If plain YAML can do the job, use that instead\" (YAML style guide for HA's documentation examples)"
)

_Q = r"""(['"])"""
_ID = r"([a-z0-9_]+\.[a-z0-9_]+)"
# One entity's state, in each spelling HA templates use (#1):
# - `is_state('<entity>', '<state>')` or with a list of states, optionally under `not`;
# - `states('<entity>')` or `states.<domain>.<object_id>.state`, compared `==`/`!=` with a quoted
#   state on either side, or tested `in`/`not in` a list of quoted states.
# `states()` comparisons with 'unknown' are left alone: states() returns 'unknown' for an entity that
# does not exist, so the template passes where the native condition would not.
_OPEN, _CLOSE = r"^\{\{-?\s*", r"\s*-?\}\}$"
_FN = r"states\(\s*(?P<qf>['\"])(?P<fn>[a-z0-9_]+\.[a-z0-9_]+)(?P=qf)\s*\)"
_DOT = r"states\.(?P<dot>[a-z0-9_]+\.[a-z0-9_]+)\.state"
_ENTITY = f"(?:{_FN}|{_DOT})"
_STATE = r"(?P<qs>['\"])(?P<state>[^'\"]*)(?P=qs)"
_LIST = r"\[(?P<list>[^\]]*)\]"
_IS_STATE = re.compile(
    _OPEN + r"(?P<not>not\s+)?is_state\(\s*(?P<qe>['\"])(?P<entity>[a-z0-9_]+\.[a-z0-9_]+)(?P=qe)\s*,\s*"
    + f"(?:{_STATE}|{_LIST})" + r"\s*\)" + _CLOSE
)
_CMP = re.compile(_OPEN + _ENTITY + r"\s*(?P<op>==|!=)\s*" + _STATE + _CLOSE)
_CMP_REVERSED = re.compile(_OPEN + _STATE + r"\s*(?P<op>==|!=)\s*" + _ENTITY + _CLOSE)
_IN = re.compile(_OPEN + _ENTITY + r"\s*(?P<op>not\s+in|in)\s*" + _LIST + _CLOSE)
_LIST_ITEM = re.compile(r"""\s*(['"])([^'"]*)\1\s*""")
_NUMERIC = re.compile(
    r"^\{\{-?\s*states\(\s*" + _Q + _ID + r"\1\s*\)\s*\|\s*(float)(\([^)]*\))?\s*(<|>)(?!=)\s*(-?\d+(?:\.\d+)?)\s*-?\}\}$"
)


def _template_body(cond) -> str | None:
    if isinstance(cond, str):
        return cond.strip()
    if isinstance(cond, dict) and cond.get("condition") == "template":
        body = cond.get("value_template")
        if isinstance(body, str):
            return body.strip()
    if isinstance(cond, dict) and isinstance(cond.get("condition"), str) and "{{" in cond["condition"]:
        return cond["condition"].strip()  # shorthand step: `- condition: "{{ ... }}"`
    return None


def _missing(entity: str, dot: bool = False) -> str:
    """As a step, a condition that errors is logged and counts as False (helpers/script.py:1052-1054
    at 2026.12.2). is_state() and states() raise nothing on a missing entity, so the template logs
    nothing; `states.<entity>` is None, and HA's template docs show "'None' has no attribute 'state'"."""
    if dot:
        return (f"If {entity} is missing, the native step logs a WARNING and counts as false, while "
                f"`states.{entity}` is None and the template reads an undefined value (HA's template docs: "
                f"\"'None' has no attribute 'state'\"). ")
    return (f"If {entity} is missing, the native step logs a WARNING and counts as false; the template "
            f"logs nothing. ")


def _quoted_list(text: str) -> list[str] | None:
    """The strings of `'a', "b"`, or None if anything else is in the list."""
    items = [x for x in text.split(",")]
    if items and not items[-1].strip():
        items = items[:-1]  # a trailing comma
    out = []
    for item in items:
        m = _LIST_ITEM.fullmatch(item)
        if not m:
            return None
        out.append(m.group(2))
    return out or None


def _state_check(body: str):
    """(entity, states, negated, dot) for a template that only checks one entity's state, else None.
    `dot` is True for the `states.<entity>.state` spelling."""
    m = _IS_STATE.match(body)
    if m:
        states = [m.group("state")] if m.group("qs") else _quoted_list(m.group("list"))
        if states:
            return m.group("entity"), states, bool(m.group("not")), False
        return None
    for pattern in (_CMP, _CMP_REVERSED, _IN):
        m = pattern.match(body)
        if not m:
            continue
        dot = m.group("dot") is not None
        entity = m.group("dot") or m.group("fn")
        if pattern is _IN:
            states, negated = _quoted_list(m.group("list")), m.group("op") != "in"
        else:
            states, negated = [m.group("state")], m.group("op") == "!="
        if not states or (not dot and "unknown" in states):
            return None
        return entity, states, negated, dot
    return None


def _state_value(states: list[str]) -> str:
    if len(states) == 1:
        return f'`state: "{states[0]}"`'
    return "`state: [" + ", ".join(f'"{x}"' for x in states) + "]`"


def t101(model: Model, _config) -> list[Finding]:
    out = []
    for cond in model.conds:
        if cond.ctx == "repeat":
            # A loop's while/until. A missing entity makes the native condition an error (None),
            # while an is_state template is quietly False. `until` ends the loop on True or None
            # (helpers/script.py:1217 at 2026.12.2), so there native ends the loop and the template
            # loops on. `while` ends it on False or None (:1173), so a plain is_state `while` ends
            # either way, but a `not is_state` or a default-number template does not. The skip
            # covers both rather than telling the safe `while` shape apart; T101 says nothing.
            continue
        body = _template_body(cond.node)
        if body is None:
            continue
        check = _state_check(body)
        if check:
            entity, states, negated, dot = check
            native = f"`condition: state`, `entity_id: {entity}`, {_state_value(states)}"
            if negated:
                msg = (
                    f"this template only checks one entity's state; use `condition: not` with {native} inside it. "
                    f"Not a state condition on the other states (such as `state: \"off\"`): like the template, "
                    f"`not` also passes when {entity} is unavailable or unknown, and a state condition would not. "
                    f"The native form fails closed if {entity} is missing and the template fails open. "
                    + _missing(entity, dot) +
                    f"If this is a "
                    f"safety path that must still run, keep the template and add {_ignore_hint('T101')} saying so"
                    + _T101_SOURCE
                )
            else:
                msg = (
                    f"this template only checks one entity's state; use {native} instead. "
                    + _missing(entity, dot) +
                    f"If it must stay a template, add {_ignore_hint('T101')}" + _T101_SOURCE
                )
            out.append(Finding(cond.file, cond.line, cond.col, "T101", "native-first-condition", msg))
            continue
        m = _NUMERIC.match(body)
        if m:
            entity, cast, default, op, limit = m.group(2), m.group(3), m.group(4), m.group(5), m.group(6)
            side = "below" if op == "<" else "above"
            msg = f"this template only compares one entity's number; use `condition: numeric_state`, `entity_id: {entity}`, `{side}: {limit}` instead"
            if default:
                msg += (
                    f". Note numeric_state is false, quietly, when the state is unavailable or unknown, while "
                    f"`{cast}{default}` turns those states into a number, so the template can pass"
                )
            msg += ". " + _missing(entity) + f"If the template's behaviour is needed, add {_ignore_hint('T101')}" + _T101_SOURCE
            out.append(Finding(cond.file, cond.line, cond.col, "T101", "native-first-condition", msg))
    return out


# --- A201 route-via-script --------------------------------------------------------
# Official principle only: HA's "which tool to use" docs advise putting steps that
# several automations share in a script. The routes themselves are each repo's own policy, for example every phone
# notification through script.notify_everyone. Matches `action:` and `service:`.


def _allowed(route: dict, file: str, name: str) -> bool:
    for file_glob, names in route.get("allow", {}).items():
        if fnmatch.fnmatchcase(file, file_glob) and any(fnmatch.fnmatchcase(name, n.lower()) for n in names):
            return True
    return False


_TEMPLATE_SPAN = re.compile(r"\{[{%].*?[}%]\}")


def _routed(name: str, pattern: str, templated: bool) -> bool:
    """A literal name must match the route's glob. A templated name is flagged only when its
    fixed start already reaches past the glob's fixed start (`notify.mobile_app_{{ who }}`
    for `notify.mobile_app_*`), so it can only resolve inside the route."""
    if not templated:
        return fnmatch.fnmatchcase(name, pattern)
    fixed = name.split("{", 1)[0]
    pattern_fixed = re.split(r"[*?\[]", pattern, maxsplit=1)[0]
    return bool(pattern_fixed) and fixed.startswith(pattern_fixed)


def a201(model: Model, config) -> list[Finding]:
    out = []
    for call in model.calls:
        for pattern, route in config.routes.items():
            name = call.name.lower()  # HA lowercases service names
            if call.templated:
                name = _TEMPLATE_SPAN.sub("*", name)
            if _routed(name, pattern.lower(), call.templated) and not _allowed(route, call.file, name):
                via = route["via"]
                if call.key == "notifiers":
                    msg = (
                        f"this alert notifier calls `{call.name}` directly, not through `{via}` (route `{pattern}` "
                        f"in {config.name}). An alert can only call notify services, so trigger an automation "
                        f"that calls `{via}` instead, add this file to the route's allow list, or add "
                        f"{_ignore_hint('A201')}. This is your repo's rule, not HA guidance"
                    )
                else:
                    what = f"`{call.name}` can only resolve to `{pattern}`, so " if call.templated else ""
                    msg = (
                        f"{what}call `{via}` instead of `{call.name}` (route `{pattern}` in {config.name}). "
                        f"If this file must call it directly, add it to that route's allow list, "
                        f"or add {_ignore_hint('A201')}. This is your repo's rule, not HA guidance"
                    )
                out.append(Finding(call.file, call.line, call.col, "A201", "route-via-script", msg))
                break
    return out


# --- R301 unknown-entity ----------------------------------------------------------
# Official: HA core logs a warning at runtime when an action targets an unknown
# entity (home-assistant/core, homeassistant/helpers/target.py). Spook reports the same class of problem
# at runtime. R301 catches it before merge. Credit: homeassistant-ai skill, entity references.


def r301(model: Model, config) -> list[Finding]:
    if config.inventory is None:
        return []
    known = config.inventory | model.declared
    out = []
    for ref in model.refs:
        if ref.entity_id in known or ref.file in model.blueprint_files:
            continue  # a blueprint's ids are its users' to choose (`!input`), not this repo's
        domain = ref.entity_id.split(".", 1)[0]
        same_domain = [e for e in known if e.startswith(domain + ".")]
        close = difflib.get_close_matches(ref.entity_id, same_domain, n=1, cutoff=0.8)
        hint = f" Did you mean `{close[0]}`?" if close else ""
        written = f"`{ref.raw}` (read as `{ref.entity_id}`)" if ref.raw and ref.raw != ref.entity_id else f"`{ref.entity_id}`"
        msg = (
            f"{written} in this {ref.where} is not in the entity inventory ({config.inventory_name}) "
            f"and no package here declares it; correct the id or declare the entity.{hint} "
            f"Only literal ids are checked, not ids inside templates. HA {dep.CORE_VERSION} only logs a "
            f"warning at runtime for an unknown target"
        )
        out.append(Finding(ref.file, ref.line, ref.col, "R301", "unknown-entity", msg))
    return out


# --- K201 mixed-keys, K202 legacy-keys ----------------------------------------------
# Official: HA docs, Automation YAML, "Older YAML syntax": "`service:` in an action is now
# `action:`" (2024.8), "`platform:` in a trigger is now `trigger:`" and the top-level keys are
# now plural (2024.10); "Use either the old key or the new key, not both in the same place."
# Core: cv.renamed in automation/config.py and template/config.py, and the renamed-key
# check in helpers/config_validation.py, which refuse both keys together.

_OLDER_SYNTAX = f"{HA_DOCS}, Automation YAML, Older YAML syntax"
_BLOCK_KEYS = (("trigger", "triggers"), ("condition", "conditions"), ("action", "actions"))
_KEY_SHAPES = {
    "automation": _BLOCK_KEYS,
    "template": _BLOCK_KEYS,
    "trigger": (("platform", "trigger"),),
    "step": (("service", "action"),),
}
_RENAMED_IN = {"service": "2024.8", "platform": "2024.10", "trigger": "2024.10", "condition": "2024.10", "action": "2024.10"}
# The docs' own sentences, verbatim (Automation YAML, "Older YAML syntax").
_DOCS_SAYS = {
    "step": "`service:` in an action is now `action:`.",
    "trigger": "`platform:` in a trigger is now `trigger:`.",
    "automation": (
        "The top-level `trigger:`, `condition:`, and `action:` keys of an automation are now "
        "`triggers:`, `conditions:`, and `actions:`."
    ),
}
_TEMPLATE_CORE = "homeassistant/components/template/config.py, cv.renamed"


def _key_pos(item, key):
    lines = getattr(item.node, "key_lines", {})
    return lines.get(key, item.line), item.col


def k201(model: Model, _config) -> list[Finding]:
    out = []
    for item in model.items:
        for old, new in _KEY_SHAPES.get(item.kind, ()):
            if old in item.node and new in item.node:
                if old in ("platform", "service"):
                    fix = (
                        f"keep the key with the value you want and remove the other; for both, "
                        f"add a separate {'trigger' if old == 'platform' else 'action'}"
                    )
                else:
                    fix = f"move the items under `{old}:` into `{new}:` and remove `{old}:`"
                line, col = _key_pos(item, old)
                msg = (
                    f"`{old}:` and `{new}:` are both here, so Home Assistant will not set this up "
                    f"(\"Cannot specify both '{old}' and '{new}'\"); {fix}. {_OLDER_SYNTAX}: "
                    f"\"Use either the old key or the new key, not both in the same place\""
                )
                out.append(Finding(item.file, line, col, "K201", "mixed-keys", msg))
    return out


def k202(model: Model, _config) -> list[Finding]:
    out = []
    for item in model.items:
        for old, new in _KEY_SHAPES.get(item.kind, ()):
            if old in item.node and new not in item.node:
                if item.kind in ("automation", "template") and not isinstance(item.node.get(old), (list, dict)):
                    continue  # `action: notify.x` at block level is not the action list
                line, col = _key_pos(item, old)
                if item.kind == "template":
                    source = f"HA {dep.CORE_VERSION} renames `{old}` to `{new}` in template blocks ({_TEMPLATE_CORE})"
                else:
                    source = f"{_OLDER_SYNTAX}: \"{_DOCS_SAYS[item.kind]}\" (renamed in HA {_RENAMED_IN[old]})"
                msg = (
                    f"use `{new}:` instead of `{old}:`. HA still accepts `{old}:`; {source}. "
                    f"K202 is off by default; drop it from `select` in hass-lint.toml if you keep the old keys on purpose"
                )
                out.append(Finding(item.file, line, col, "K202", "legacy-keys", msg))
    return out


# --- D1xx deprecated-with-deadline -----------------------------------------------------
# Official: what HA core raises as a repair, with the version that removes it. The table
# is generated from core (src/hass_lint/deprecations.py), never typed by hand.


def _deadline(breaks) -> str:
    return f"it stops working in HA {breaks}" if breaks else "HA has set no removal version"


def d101(model: Model, _config) -> list[Finding]:
    tb = dep.TRIGGER_BEHAVIOR
    out = []
    for item in model.of("trigger"):
        options = item.node.get("options")
        if not isinstance(options, dict):
            continue
        value = options.get("behavior")
        if isinstance(value, str) and value in tb["renames"]:
            line = getattr(options, "key_lines", {}).get("behavior", item.line)
            msg = (
                f"trigger `behavior: {value}` is renamed `behavior: {tb['renames'][value]}`; change it. "
                f"HA {dep.CORE_VERSION} raises the repair \"{tb['repair']}\" and {_deadline(tb['breaks'])} "
                f"({tb['ref']})"
            )
            out.append(Finding(item.file, line, item.col, "D101", "deprecated-trigger-behavior", msg))
    return out


def d102(model: Model, _config) -> list[Finding]:
    by_domain = {}
    for opt in dep.TEMPLATE_OPTIONS:
        by_domain.setdefault(opt["domain"], []).append(opt)
    out = []
    for item in model.of("entity"):
        for opt in by_domain.get(item.domain, ()):
            holder = item.node.get(opt["parent"]) if opt["parent"] else item.node
            if not isinstance(holder, dict):
                continue
            for old, new in opt["renames"].items():
                if old not in holder:
                    continue
                line = getattr(holder, "key_lines", {}).get(old, item.line)
                if opt["parent"]:
                    fix = f"move `{old}` out of `{opt['parent']}:` to the entity's own `{new}:` option"
                else:
                    fix = f"rename `{old}:` to `{new}:`"
                    if "mireds" in opt["repair"]:
                        fix += " and give the value in kelvin, not mireds"
                msg = (
                    f"{fix}. HA {dep.CORE_VERSION} raises the repair \"{opt['repair']}\" and "
                    f"{_deadline(opt['breaks'])} ({opt['ref']})"
                )
                out.append(Finding(item.file, line, item.col, "D102", "deprecated-template-option", msg))
    return out


def d103(model: Model, _config) -> list[Finding]:
    ta = dep.TEMPLATE_ACTIONS_WITHOUT_TRIGGER
    out = []
    for item in model.of("template"):
        has_actions = any(k in item.node for k in ("actions", "action"))
        has_trigger = any(k in item.node for k in ("triggers", "trigger"))
        if has_actions and not has_trigger:
            key = "actions" if "actions" in item.node else "action"
            line, col = _key_pos(item, key)
            msg = (
                f"`{key}:` in a template block only runs with a trigger; add `triggers:` to this block, or move "
                f"the actions to an automation. HA {dep.CORE_VERSION} reports it as invalid and raises the repair "
                f"\"{ta['repair']}\"; {_deadline(ta['breaks'])} ({ta['ref']})"
            )
            out.append(Finding(item.file, line, col, "D103", "template-actions-need-trigger", msg))
    return out


# (code, slug, origin, function). "official" rules quote HA; "house" rules are each repo's
# own and run only when configured. `select` and `ignore` in hass-lint.toml pick from these.
REGISTRY = (
    ("T101", "native-first-condition", "official", t101),
    ("A201", "route-via-script", "house", a201),
    ("R301", "unknown-entity", "official", r301),
    ("K201", "mixed-keys", "official", k201),
    ("K202", "legacy-keys", "official", k202),
    ("D101", "deprecated-trigger-behavior", "official", d101),
    ("D102", "deprecated-template-option", "official", d102),
    ("D103", "template-actions-need-trigger", "official", d103),
)
RULES = tuple(fn for *_, fn in REGISTRY)
CODES = tuple(code for code, *_ in REGISTRY)
