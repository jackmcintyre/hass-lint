"""The slice-1 rules. Each is a function over the walk that returns findings.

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

from .walk import Model


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    col: int
    code: str
    slug: str
    message: str


def _ignore_hint(code: str) -> str:
    return f"`# houselint: ignore[{code}] <reason>` on the line above"


# --- T101 native-first-condition -------------------------------------------------
# Official: the Template condition page (home-assistant.io/conditions/template/):
# "Use it when no other condition can check what you need"; and the contributors YAML
# style page (contributors.home-assistant.io/writing/reference/yaml/): "If plain YAML
# can do the job, use that instead." Credit: homeassistant-ai skill, "native conditions
# before templates".
#
# `>=` and `<=` are not flagged: numeric_state's above/below exclude the limit, and
# HA's automation troubleshooting docs recommend a template with `>=` for a sensor
# with decimals.

_T101_SOURCE = (
    ". HA's docs: \"Use it when no other condition can check what you need\" (Template condition) and "
    "\"If plain YAML can do the job, use that instead\" (YAML style guide)"
)

_Q = r"""(['"])"""
_ID = r"([a-z0-9_]+\.[a-z0-9_]+)"
_IS_STATE = re.compile(r"^\{\{-?\s*(not\s+)?is_state\(\s*" + _Q + _ID + r"\2\s*,\s*" + _Q + r"([^'\"]*)\4\s*\)\s*-?\}\}$")
_NUMERIC = re.compile(
    r"^\{\{-?\s*states\(\s*" + _Q + _ID + r"\1\s*\)\s*\|\s*(float|int)(\([^)]*\))?\s*(<|>)(?!=)\s*(-?[\d.]+)\s*-?\}\}$"
)


def _template_body(cond) -> str | None:
    if isinstance(cond, str):
        return cond.strip()
    if isinstance(cond, dict) and cond.get("condition") == "template":
        body = cond.get("value_template")
        if isinstance(body, str):
            return body.strip()
    return None


def t101(model: Model, _config) -> list[Finding]:
    out = []
    for cond in model.conds:
        body = _template_body(cond.node)
        if body is None:
            continue
        m = _IS_STATE.match(body)
        if m:
            negated, entity, state = m.group(1), m.group(3), m.group(5)
            native = f'`condition: state`, `entity_id: {entity}`, `state: "{state}"`'
            if negated:
                msg = (
                    f"this template only checks one entity's state; use `condition: not` with {native} inside it. "
                    f"The native form fails closed if {entity} is missing and the template fails open: if this is a "
                    f"safety path that must still run, keep the template and add {_ignore_hint('T101')} saying so"
                    + _T101_SOURCE
                )
            else:
                msg = (
                    f"this template only checks one entity's state; use {native} instead. "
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
                    f". Note `{cast}{default}` turns an unavailable state into a number, while numeric_state "
                    "treats it as not matching"
                )
            msg += f". If the template's behaviour is needed, add {_ignore_hint('T101')}" + _T101_SOURCE
            out.append(Finding(cond.file, cond.line, cond.col, "T101", "native-first-condition", msg))
    return out


# --- A201 route-via-script --------------------------------------------------------
# Official principle only: "shared steps in a script" (home-assistant.io docs, "which
# tool to use"). The routes themselves are each repo's own policy, for example every phone
# notification through script.notify_everyone. Matches `action:` and `service:`.


def _allowed(route: dict, file: str, name: str) -> bool:
    for file_glob, names in route.get("allow", {}).items():
        if fnmatch.fnmatchcase(file, file_glob) and any(fnmatch.fnmatchcase(name, n.lower()) for n in names):
            return True
    return False


def a201(model: Model, config) -> list[Finding]:
    out = []
    for call in model.calls:
        for pattern, route in config.routes.items():
            name = call.name.lower()  # HA lowercases service names
            if fnmatch.fnmatchcase(name, pattern.lower()) and not _allowed(route, call.file, name):
                via = route["via"]
                msg = (
                    f"call `{via}` instead of `{call.name}` (route `{pattern}` in {config.name}). "
                    f"If this file must call it directly, add it to that route's allow list, "
                    f"or add {_ignore_hint('A201')}"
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
        if ref.entity_id in known:
            continue
        domain = ref.entity_id.split(".", 1)[0]
        same_domain = [e for e in known if e.startswith(domain + ".")]
        close = difflib.get_close_matches(ref.entity_id, same_domain, n=1, cutoff=0.8)
        hint = f" Did you mean `{close[0]}`?" if close else ""
        written = f"`{ref.raw}` (read as `{ref.entity_id}`)" if ref.raw and ref.raw != ref.entity_id else f"`{ref.entity_id}`"
        msg = (
            f"{written} in this {ref.where} is not in the entity inventory ({config.inventory_name}) "
            f"and no package here declares it; correct the id or declare the entity.{hint} "
            f"Only literal ids are checked, not ids inside templates"
        )
        out.append(Finding(ref.file, ref.line, ref.col, "R301", "unknown-entity", msg))
    return out


RULES = (t101, a201, r301)
