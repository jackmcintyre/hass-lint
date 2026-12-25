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
from . import docscan
from . import integrations as integ_mod
from . import mdi_icons
from . import rawstate
from . import reload as rl
from .loader import Placeholder
from .walk import CREATES, ENTITY_ID, NAMED_BY_FILES, Model, is_disabled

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
    severity: str = "error"  # "warning": printed, but does not fail the run (Q103)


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

# One entity's state, in each spelling HA templates use (#1, #3). The body is reduced first: Jinja
# comments are dropped (HA renders them as nothing), `{% if C %}true{% else %}false{% endif %}` is C
# (HA strips the output and compares it with "true": helpers/condition/conditions.py async_template,
# helpers/template render strip), and a leading `not` flips the check. What is left must be one of:
# - `is_state('<entity>', '<state>' | [states])`; `is_state_attr('<entity>', '<attribute>', <value>)`;
# - `states('<entity>')` or `states.<domain>.<object_id>.state`, compared `==`/`!=` with a quoted state on
#   either side, or tested `in`/`not in` a list of quoted states;
# - `states('<entity>') | float` (optionally with a default) compared `<` or `>` with a number.
# Left alone:
# - `states()` compared with 'unknown': states() returns 'unknown' for an entity that does not exist,
#   so the template passes where the native condition errors;
# - a state shaped like an input helper id: the native state condition reads it as that helper's state
#   (helpers/condition/conditions.py state(), cv.INPUT_ENTITY_ID).
_ENT_ID = r"[a-z0-9_]+\.[a-z0-9_]+"
_FN = r"states\(\s*(?P<qf>['\"])(?P<fn>" + _ENT_ID + r")(?P=qf)\s*\)"
_DOT = r"states\.(?P<dot>" + _ENT_ID + r")\.state"
_ENTITY = f"(?:{_FN}|{_DOT})"
_STATE = r"(?P<qs>['\"])(?P<state>[^'\"]*)(?P=qs)"
_LIST = r"\[(?P<list>[^\]]*)\]"
_NUM = r"(?P<num>-?\d+(?:\.\d+)?)"
_BOOL = r"(?P<bool>true|false|True|False)"
_IS_STATE = re.compile(
    r"is_state\(\s*(?P<qe>['\"])(?P<entity>" + _ENT_ID + r")(?P=qe)\s*,\s*(?:" + _STATE + "|" + _LIST + r")\s*\)"
)
_IS_STATE_ATTR = re.compile(
    r"is_state_attr\(\s*(?P<qe>['\"])(?P<entity>" + _ENT_ID + r")(?P=qe)\s*,\s*(?P<qa>['\"])(?P<attr>[a-z0-9_]+)(?P=qa)"
    r"\s*,\s*(?:" + _STATE + "|" + _NUM + "|" + _BOOL + r")\s*\)"
)
_CMP = re.compile(_ENTITY + r"\s*(?P<op>==|!=)\s*" + _STATE)
_CMP_REVERSED = re.compile(_STATE + r"\s*(?P<op>==|!=)\s*" + _ENTITY)
_IN = re.compile(_ENTITY + r"\s*(?P<op>not\s+in|in)\s*" + _LIST)
_NUMERIC = re.compile(
    r"states\(\s*(?P<qf>['\"])(?P<fn>" + _ENT_ID + r")(?P=qf)\s*\)\s*\|\s*float(?P<default>\([^)]*\))?\s*"
    r"(?P<op><|>)(?!=)\s*(?P<limit>-?\d+(?:\.\d+)?)"
)
_LIST_ITEM = re.compile(r"""\s*(['"])([^'"]*)\1\s*""")
_EXPR = re.compile(r"\{\{-?\s*(?P<expr>.*?)\s*-?\}\}", re.DOTALL)
_IF = re.compile(
    r"\{%-?\s*if\s+(?P<expr>.+?)\s*-?%\}\s*(?P<then>true|false)\s*(?:\{%-?\s*else\s*-?%\}\s*(?P<else>true|false)\s*)?"
    r"\{%-?\s*endif\s*-?%\}",
    re.DOTALL | re.IGNORECASE,
)
_NOT = re.compile(r"not\s*\(\s*(?P<inner>.*)\s*\)|not\s+(?P<bare>.*)", re.DOTALL)
# The native state condition reads a state shaped like this as that helper's state (core cv.INPUT_ENTITY_ID).
_INPUT_ENTITY_ID = re.compile(r"^input_(?:select|text|number|boolean|datetime)\.(?!.+__)(?!_)[\da-z_]+(?<!_)$")


@dataclass(frozen=True)
class _Check:
    entity: str
    negated: bool
    states: tuple = ()  # a state check
    typed: bool = False  # an attribute value that is a number or a boolean: written unquoted
    attribute: str | None = None
    numeric: tuple | None = None  # (side, limit, default): a numeric check
    on_missing: object = False  # the template's value for a missing entity: True, False, None (error) or "?"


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


def _quoted_list(text: str) -> list[str] | None:
    """The strings of `'a', "b"`, or None if anything else is in the list."""
    items = text.split(",")
    if items and not items[-1].strip():
        items = items[:-1]  # a trailing comma
    out = []
    for item in items:
        m = _LIST_ITEM.fullmatch(item)
        if not m:
            return None
        out.append(m.group(2))
    return out or None


def _strip_comments(body: str) -> str:
    """Drop `{# ... #}` comments at template level. Inside `{{ }}` or `{% %}`, `{#` is not a comment
    (in a string literal it is text), so those blocks are copied as they are, quotes respected."""
    out, i, n = [], 0, len(body)
    while i < n:
        if body.startswith("{#", i):
            end = body.find("#}", i + 2)
            if end < 0:
                return body
            i = end + 2
            continue
        if body.startswith("{{", i) or body.startswith("{%", i):
            close = "}}" if body[i + 1] == "{" else "%}"
            j, quote = i + 2, None
            while j < n:
                c = body[j]
                if quote:
                    if c == quote:
                        quote = None
                elif c in "'\"":
                    quote = c
                elif body.startswith(close, j):
                    break
                j += 1
            out.append(body[i : j + 2])
            i = j + 2
            continue
        out.append(body[i])
        i += 1
    return "".join(out)


def _expression(body: str) -> tuple[str, bool] | None:
    """The one expression a template condition tests, and whether its output is inverted."""
    body = _strip_comments(body).strip()
    m = _EXPR.fullmatch(body)
    if m:
        return m.group("expr"), False
    m = _IF.fullmatch(body)
    if m:
        then, other = m.group("then").lower(), (m.group("else") or "").lower()
        # With no else the output is empty when the test is false, and only "true" passes, so
        # `{% if C %}true{% endif %}` is C; `{% if C %}false{% endif %}` never passes.
        if other == "" and then == "true":
            return m.group("expr").strip(), False
        if other and then != other:
            return m.group("expr").strip(), then == "false"
    return None


def _check(body: str) -> _Check | None:
    found = _expression(body)
    if found is None:
        return None
    expr, negated = found
    while True:  # peel `not x` and `not (x)`
        m = _NOT.fullmatch(expr)
        if not m:
            break
        expr, negated = (m.group("inner") if m.group("inner") is not None else m.group("bare")).strip(), not negated
    m = _NUMERIC.fullmatch(expr)
    if m:
        if negated:
            return None
        side = "below" if m.group("op") == "<" else "above"
        default = m.group("default")
        on_missing: object = None  # `float` with no default raises on 'unknown'
        if default:
            try:
                d = float(default.strip("() "))
            except ValueError:
                on_missing = "?"
            else:
                on_missing = d < float(m.group("limit")) if side == "below" else d > float(m.group("limit"))
        return _Check(m.group("fn"), False, numeric=(side, m.group("limit"), default), on_missing=on_missing)
    for pattern in (_IS_STATE, _IS_STATE_ATTR, _CMP, _CMP_REVERSED, _IN):
        m = pattern.fullmatch(expr)
        if not m:
            continue
        groups = m.groupdict()
        attribute = groups.get("attr")
        if "entity" in groups:  # is_state, is_state_attr
            entity, form = m.group("entity"), "is_state"
        else:
            entity, form = m.group("dot") or m.group("fn"), ("dot" if m.group("dot") else "states")
        if groups.get("list") is not None:
            states = _quoted_list(m.group("list"))
        elif groups.get("num") is not None:
            states = [m.group("num")]
        elif groups.get("bool") is not None:
            states = [m.group("bool").lower()]
        else:
            states = [m.group("state")]
        if not states:
            return None
        op = groups.get("op") or ""
        if op in ("!=", "not in") or (op.startswith("not") and op.endswith("in")):
            negated = not negated
        if form == "states" and "unknown" in states:
            return None
        if any(_INPUT_ENTITY_ID.match(s) for s in states):
            return None
        # A missing entity: is_state/is_state_attr give False, states() gives 'unknown' (not in `states`),
        # and states.<entity> is None, so `.state` is undefined, which equals no state. The bare check is
        # false; the template's value is `negated`.
        typed = groups.get("num") is not None or groups.get("bool") is not None
        return _Check(entity, negated, tuple(states), typed, attribute, on_missing=negated)
    return None


def _state_value(states, typed: bool = False) -> str:
    """The `state:` line. An attribute is compared as it is, with no conversion (core
    STATE_CONDITION_ATTRIBUTE_SCHEMA is match_all), so a number or a boolean stays unquoted."""
    if typed:
        return f"`state: {states[0]}`"
    if len(states) == 1:
        return f'`state: "{states[0]}"`'
    return "`state: [" + ", ".join(f'"{x}"' for x in states) + "]`"


def _on_missing(entity: str, passes: object, nots: int, shared: bool = False) -> str:
    """What happens when the entity is missing. A state or numeric_state condition on a missing entity
    raises, and `not` re-raises it when no child is true (helpers/condition/conditions.py), so the native
    form stops the run with an error. The template does whatever its value says. Inside a `not` with other
    conditions in the block, `and` returns False on a false sibling even after an error and `or` passes on
    a true one, so the outcome depends on the siblings: say that instead of guessing."""
    where = " (it sits under `condition: not`)" if nots else ""
    if nots and shared and passes is not None:
        return (f"If {entity} is missing, the native form raises an error where this template does not; whether "
                f"that stops the run depends on the other conditions in this `not` block. ")
    if passes is None:
        if nots and shared:
            return f"If {entity} is missing, both forms raise an error. "
        return f"If {entity} is missing, both forms stop the run with an error. "
    if passes == "?":
        return (f"If {entity} is missing, the native form stops the run with an error, and this template "
                f"uses its default instead{where}. ")
    if nots % 2:
        passes = not passes
    if passes:
        return (f"If {entity} is missing, this template passes{where} and the run continues; the native form "
                f"stops it with an error. If the step must fail open, keep the template and add "
                f"{_ignore_hint('T101')}. ")
    return (f"If {entity} is missing, both forms stop the run: the native form with an error in the log, this "
            f"template quietly{where}. ")


def _unavailable_float(entity: str, nots: int, shared: bool) -> str:
    """`float` with no default raises on 'unavailable' or 'unknown'; numeric_state is quietly false there
    (helpers/condition/conditions.py async_numeric_state). Under an odd number of `not`s the native form
    then passes where the template stops the run."""
    if nots and shared:
        return (f"If {entity} is unavailable or unknown, this template raises an error and the native form is "
                f"false; whether that stops the run depends on the other conditions in this `not` block. ")
    if nots % 2:
        return (f"If {entity} is unavailable or unknown, this template raises an error and stops the run, while "
                f"the native form is false, so the `not` passes and the run continues. ")
    return (f"If {entity} is unavailable or unknown, both forms stop the run: this template with an error, the "
            f"native form quietly. ")


def _fails_open(passes: object, nots: int) -> bool:
    return isinstance(passes, bool) and passes != bool(nots % 2)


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
        check = _check(body)
        if check is None:
            continue
        entity = check.entity
        if check.numeric:
            side, limit, default = check.numeric
            msg = (f"this template only compares one entity's number; use `condition: numeric_state`, "
                   f"`entity_id: {entity}`, `{side}: {limit}` instead. ")
            if default:
                msg += (f"Note numeric_state is false, quietly, when the state is unavailable or unknown, while "
                        f"`float{default}` turns those states into a number, so the template can pass. ")
        else:
            native = f"`condition: state`, `entity_id: {entity}`, "
            if check.attribute:
                native += f"`attribute: {check.attribute}`, "
            native += _state_value(check.states, check.typed)
            if check.negated:
                msg = f"this template only checks one entity's state; use `condition: not` with {native} inside it. "
                others = [s for s in ("unavailable", "unknown") if s not in check.states]
                if others and not check.attribute:
                    msg += (f"Not a state condition on the other states (such as `state: \"off\"`): like the "
                            f"template, `not` also passes when {entity} is {' or '.join(others)}, and a state "
                            f"condition on the other states would not. ")
            else:
                msg = f"this template only checks one entity's state; use {native} instead. "
        msg += _on_missing(entity, check.on_missing, cond.nots, cond.shared)
        if check.numeric and not check.numeric[2]:
            msg += _unavailable_float(entity, cond.nots, cond.shared)
        if not _fails_open(check.on_missing, cond.nots) or cond.shared:
            msg += f"If it must stay a template, add {_ignore_hint('T101')}"
        else:
            msg = msg.rstrip(". ")
        out.append(Finding(cond.file, cond.line, cond.col, "T101", "native-first-condition", msg.rstrip(". ") + _T101_SOURCE))
    return out


# --- T108 condition-ends-in-value -------------------------------------------------------
# Official: a template condition passes only when the text it renders is `true` (HA core
# helpers/condition/conditions.py:462, `value.lower() == "true"`), and Jinja's `and`/`or` hand back one of their
# operands, not a boolean. So a chain ending in a bare read renders what was read. A warning: a state can be the
# text `true`. An attribute that holds `true` passes, and an integration or a template entity may hold one under
# almost any name, so `state_attr()` is read only for the few names below. Every other name is a miss.
# The advice must not change a condition that passes or fails rightly today: `| bool(false)` never raises and keeps
# True, False, `true`, `false` and a missing value as they were. A plain `| bool` raises on `unavailable`.

# Text or a time wherever core defines them, and nothing has reason to hold a boolean under them
_TEXT_ATTRIBUTES = frozenset((
    # what a media player is playing and from where: ids, titles, and app and input names
    "media_content_id", "media_content_type", "media_title", "media_artist", "media_album_name",
    "media_series_title", "media_playlist", "media_channel", "app_id", "app_name", "source",
    # the mode or effect in use: one name out of the entity's own list of names
    "sound_mode", "effect", "preset_mode", "fan_mode", "swing_mode", "hvac_action",
    # a display name, a picture's URL and the time an automation or script last ran
    "friendly_name", "entity_picture", "last_triggered",
))
_SET_TAG = re.compile(r"\{%-?\s*set\s+\w+\s*=(?:(?!%\}).)*%\}\s*", re.DOTALL)


def _closing(toks: list, at: int) -> int:
    """The index of the bracket that closes the one at `at`. The expression has parsed, so there is one."""
    depth = 0
    for i in range(at, len(toks)):
        if toks[i][0] == "op" and toks[i][1] in ("(", "[", "{"):
            depth += 1
        elif toks[i][0] == "op" and toks[i][1] in (")", "]", "}"):
            depth -= 1
            if not depth:
                break
    return i


def _last_operand(toks: list) -> list | None:
    """The tokens of the last operand of the `and`/`or` chain `toks` is, brackets opened; None when it is no chain."""
    chain = False
    while toks:
        depth, cut = 0, None
        for i, (kind, value, *_) in enumerate(toks):
            if kind == "op":
                depth += value in ("(", "[", "{")
                depth -= value in (")", "]", "}")
            if not depth and value in ("if", ",") and kind != "str":
                return None  # an inline `if` or a tuple: the chain is not what is rendered
            if not depth and value in ("and", "or") and kind == "name":
                cut = i
        if cut is not None:
            toks, chain = toks[cut + 1 :], True
        elif toks[0][1] == "(" and toks[0][0] == "op" and _closing(toks, 0) == len(toks) - 1:
            toks = toks[1:-1]
        else:
            return toks if chain else None
    return None


def _ends_in_read(body: str) -> tuple[str, str] | None:
    """(`states` or `state_attr`, the call as written) when the whole template is one `{{ }}` (after comments and
    `{% set %}`) holding a chain that ends in that call."""
    body = _strip_comments(body).strip()
    while m := _SET_TAG.match(body):
        body = body[m.end() :]
    m = _EXPR.fullmatch(body)
    if not m:
        return None
    expr = m.group("expr")
    try:
        parser = rawstate._Parser(expr, 0, len(expr), set(), [], set())
        parser.tuple_()
        parser.done()
    except (rawstate._Bail, RecursionError):
        return None
    last = _last_operand(parser.toks)
    if not last or len(last) < 4 or last[0][1] not in ("states", "state_attr") or last[1][1] != "(":
        return None
    if _closing(last, 1) != len(last) - 1:
        return None  # a filter, a test or a comparison follows the call
    if last[0][1] == "state_attr":
        comma, name = last[-3], last[-2]
        if comma[1] != "," or name[0] != "str" or name[1][1:-1] not in _TEXT_ATTRIBUTES:
            return None  # any other attribute may be a boolean, which passes
    return last[0][1], " ".join(expr[last[0][2] : last[-1][3]].split())


def t108(model: Model, _config) -> list[Finding]:
    out = []
    for c in model.conds:
        body = _template_body(c.node)
        found = None if body is None or c.off else _ends_in_read(body)
        if not found:
            continue
        fn, call = found
        at = c.node if isinstance(c.node, str) else c.node.get("value_template", c.node.get("condition"))
        if fn == "states":
            gives = ("the state itself, and passes only if the state is the text `true`. For an on/off state add "
                     "`| bool(false)`; for any other, compare it with the state that should pass")
        else:
            gives = ("the attribute itself, and passes only if that is `true`, a boolean or the text. If it holds "
                     "true/false, add `| bool(false)`; otherwise compare it with the value that should pass, or, if any "
                     "value should, test `is not none`")
        msg = (f"this condition's `and`/`or` chain ends in `{call}`. A chain hands back one of its values, and a "
               f"template condition passes only on the text `true`, so that part renders {gives} (HA core "
               f"{dep.CORE_VERSION}, helpers/condition/conditions.py:462)")
        out.append(Finding(getattr(at, "file", "") or c.file, getattr(at, "line", 0) or c.line,
                           getattr(at, "col", 0) or c.col, "T108", "condition-ends-in-value", msg, "warning"))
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
        )
        if ref.where in ("macro file", "template"):
            msg += ("Only ids written literally in a state function (`states('x.y')`, `is_state('x.y', ...)` "
                    "and the like) or as `states.x.y` are checked. HA renders an unknown id as unknown or none, "
                    "without an error")
        elif ref.where == "dashboard":
            msg += ("Only the keys HA's card docs define for entities are read, not custom cards' own keys. "
                    "The card shows \"Entity not available\" instead")
        else:
            msg += f"HA {dep.CORE_VERSION} only logs a warning at runtime for an unknown target"
        out.append(Finding(ref.file, ref.line, ref.col, "R301", "unknown-entity", msg))
    return out


# --- R302 impossible-state --------------------------------------------------------
# Official: an enum sensor raises "provides state value '...', which is not in the list of options provided"
# (homeassistant/components/sensor/entity.py, HA 2026.12.0) and a select entity reports no current option outside its
# list (components/select/entity.py `state`). State triggers, state conditions and `is_state` compare the exact text
# (helpers/condition/conditions.py `state`, helpers/event.py `process_state_match`,
# helpers/template/extensions/state.py `is_state`), so a state outside the options never matches.

_ANY_STATES = ("unknown", "unavailable")  # any entity can hold these
_EMPTY_STATES = ("none", "None", "")  # quiet beside unknown or unavailable: the usual "no value" guard
_SHOWN_OPTIONS = 8


def _nearest(value: str, options: list) -> str | None:
    folded = {o.casefold(): o for o in reversed(options)}
    close = difflib.get_close_matches(value.casefold(), list(folded), n=1, cutoff=0.7)
    return folded[close[0]] if close else None


def _one_line(value: str) -> str:
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in value)


def r302(model: Model, config) -> list[Finding]:
    if config.options is None:
        return []
    out = []
    for test in model.state_tests:
        ids = list(dict.fromkeys(test.entity_ids))
        if any(e not in config.options or e in model.declared or e in model.declared_options or e in model.set_options
               or (e.startswith("input_select.") and "*" in model.set_options) for e in ids):
            continue  # one entity whose states are not known could be the one that has the value
        options = list(dict.fromkeys(o for e in ids for o in config.options[e]))
        guard = any(value in _ANY_STATES for value, *_ in test.values)
        for value, file, line, col in test.values:
            if value in options or value in _ANY_STATES or ENTITY_ID.match(value) or (guard and value in _EMPTY_STATES):
                continue  # an entity id: a state condition reads the state of that input helper
            shown = ", ".join(f"`{o}`" for o in options[:_SHOWN_OPTIONS])
            if len(options) > _SHOWN_OPTIONS:
                shown += f" and {len(options) - _SHOWN_OPTIONS} more"
            names = _list(ids)
            said = _one_line(value)
            subject = f"`{said}` is not a state {names} can have" if len(ids) == 1 else \
                f"`{said}` is not a state any of {names} can have"
            close = _nearest(value, options)
            hint = f" Did you mean `{close}`?" if close else ""
            ignore = _template_ignore("R302", file) if test.where in ("template", "macro file") else _ignore_hint("R302")
            msg = (f"{subject}: the options in {config.options_name} are {shown}. HA compares the exact text, so this "
                   f"{test.where} never matches it.{hint} Use an option, or add {ignore} (HA 2026.12.0 refuses "
                   "a state outside an enum sensor's or a select's options)")
            out.append(Finding(file, line, col, "R302", "impossible-state", msg))
    return out


# --- R303 unknown-action -----------------------------------------------------------
# Official: core `ServiceRegistry.async_call` lowercases the name and raises ServiceNotFound, "Action x.y not
# found" (homeassistant/core.py, components/homeassistant/strings.json). A script run stops there even with
# `continue_on_error` (helpers/script.py CONFIGURATION_ERRORS), and an automation raises the repair
# "<name> uses an unknown action" (components/automation/entity.py). An alert logs it and moves on
# (components/alert/entity.py). HA 2026.12.0, the same in 2026.12.3.


def r303(model: Model, config) -> list[Finding]:
    if not config.actions:
        return []
    scripts = {e for e in model.declared if e.startswith("script.")}
    known = config.actions | model.actions | scripts
    listed = {action.split(".", 1)[0] for action in config.actions}
    unread = model.unread | (model.domains & NAMED_BY_FILES)
    calls = [(c.name, c.file, c.line, c.col, c.key) for c in model.calls + model.other_calls
             if not c.templated and not c.off]
    calls += [(name, file, line, col, "tap") for code, file, line, col, name in model.usages if code == "R303"]
    out = []
    for name, file, line, col, key in calls:
        action = name.lower()
        if not ENTITY_ID.fullmatch(action) or action in known or action.startswith(tuple(model.action_prefixes)):
            continue  # a name that is not `domain.action` fails HA's config check instead
        domain = action.split(".", 1)[0]
        if domain in unread or ("*" in unread and domain in CREATES):
            continue
        # No action of this domain in the list: it may be older than the integration the YAML sets up, or the
        # blueprint may have a branch for an integration its user does not run. The config holds its scripts.
        if domain != "script" and domain not in listed and (domain in model.domains or file in model.blueprint_files):
            continue
        if key == "notifiers":
            what = (f"HA logs \"Failed to call {action}, retrying at next notification interval\" and this "
                    f"notifier gets nothing")
        elif key == "tap":
            what = f"HA refuses the tap with \"Action {action} not found\""
        else:
            what = (f"HA loads the config, and each call raises \"Action {action} not found\", which stops a script "
                    f"run even with `continue_on_error: true`; in an automation HA also raises the repair "
                    f"\"uses an unknown action\"")
        msg = (f"`{name}` is not an action HA has: it is not in {config.actions_name}, and hass-lint finds nothing "
               f"in the config that creates it. {what}. Correct the name, make the list again if the action is new, or add "
               f"{_ignore_hint('R303')} (HA core 2026.12.0, core.py `ServiceRegistry.async_call`)")
        out.append(Finding(file, line, col, "R303", "unknown-action", msg))
    return out


# --- T102 conversion-needs-default ---------------------------------------------------
# Official: HA docs, "Troubleshooting template errors" (https://www.home-assistant.io/docs/templating/errors/): "float got invalid input 'unavailable'
# when rendering template '...' but no default was specified" (the same message comes from `int`).
# Resolution: "Give the function a default value to use instead, for example, `| float(0)`".
# Checked in macro files (custom_templates/*.jinja), where a macro is rendered from every
# template that imports it, and (0.7.0) in every template inside the checked YAML. In YAML, a value
# from `trigger`, `this` or the automation's variables is known only at run time, so it is not reported.


def _template_ignore(code: str, file: str) -> str:
    if file.endswith(".jinja"):
        return f"`{{# hass-lint: ignore[{code}] <reason> #}}` on the line above"
    return (f"`# hass-lint: ignore[{code}] <reason>` on the line above, or "
            f"`{{# hass-lint: ignore[{code}] <reason> #}}` on the line above inside a multi-line template")


def t102(model: Model, _config) -> list[Finding]:
    out = []
    for c in model.conversions:
        written = f"`| {c.name}`" if c.form == "filter" else f"`{c.name}(...)`"
        example = (f"`| {c.name}(0, default=0)`" if c.name == "round" else f"`| {c.name}(0)`") if c.form == "filter" \
            else "`strptime(value, format, none)`" if c.name == "strptime" else f"`{c.name}(value, 0)`"
        origin = f"`{c.read}`" + (f" (through `{{% set {' -> '.join(c.via)} %}}`)" if c.via else "")
        msg = (f"{written} has no default and converts a value read from state, {origin}: when the entity "
               f"is unavailable or unknown, or the attribute is missing, the template stops "
               f"with \"{c.name} got invalid input ... but no default was specified\". Give it a default, such "
               f"as {example}, or check the value first (`has_value` for an entity's state). If the value is "
               f"checked before this line, add {_template_ignore('T102', c.file)}"
               ' (HA docs, "Troubleshooting template errors", https://www.home-assistant.io/docs/templating/errors/)')
        out.append(Finding(c.file, c.line, c.col, "T102", "conversion-needs-default", msg))
    return out


# --- T107 raw-state-as-number ----------------------------------------------------------
# Official: the same HA docs page, "TypeError: can only concatenate str (not \"int\") to str": "every state is
# stored as text". What each operator does with text and a number is read in HA 2026.12.0: `==` is never
# true and `!=` always, `*` with a whole number repeats the text, the rest raise. rawstate.py finds them.

_ERRORS_PAGE = 'HA docs, "Troubleshooting template errors", https://www.home-assistant.io/docs/templating/errors/'
_RAISES = "Home Assistant raises a TypeError when the template renders"


def _raw_outcome(op: str, state: str, num: str) -> str:
    if op in ("==", "!="):
        return (f"`{op}` compares {state}, which is text, with a number, so it is "
                f"{'never' if op == '==' else 'always'} true")
    if op in ("in", "not in"):
        return (f"`{op}` looks for {state}, which is text, in a list of numbers, so it is "
                f"{'never' if op == 'in' else 'always'} true")
    if op == "*":
        repeats = "repeats the text instead of multiplying (`'5' * 2` is `'55'`; zero or less gives `''`)"
        raises = "raises a TypeError"
        does = repeats if num == "int" else raises if num == "float" else \
            f"{repeats} with a whole number and {raises} with a decimal"
        return f"`*` with {state}, which is text, and a number {does}"
    return f"`{op}` with {state}, which is text, and a number: {_RAISES}"


def _raw_advice(op: str, read: str, file: str) -> str:
    unit = ", and drop `with_unit`, which adds text `float` cannot read" if "with_unit" in read else ""
    convert = (f"convert the state first, with `| float(<default>)` directly after it (a filter binds only to the "
               f"value before it){unit}; choose the default for what should happen when the entity is unavailable "
               f"or unknown")
    if op in ("==", "!=", "<", "<=", ">", ">=", "in", "not in"):  # the state may be `on`, which `float` cannot read
        convert = f"If the state is a number, {convert}. If it is text such as `on`, compare it with that text instead"
    else:
        convert = convert[0].upper() + convert[1:]
    return (f"{convert}. To keep it, add {_template_ignore('T107', file)} ({_ERRORS_PAGE})")


def t107(model: Model, _config) -> list[Finding]:
    out = []
    for code, file, line, col, detail in model.usages:
        if code != "T107":
            continue
        op, read, num = detail
        outcome = _raw_outcome(op, f"the state `{read}`", num)
        if "default=" in read:  # `states()` refuses it, whatever is done with the result
            outcome = (f"`states()` takes no `default`, so `{read}` raises a TypeError; give the default to `float`, "
                       f"as the state is text")
        msg = f"{outcome}. {_raw_advice(op, read, file)}"
        out.append(Finding(file, line, col, "T107", "raw-state-as-number", msg))
    return out


# --- T103 states-dot-state ------------------------------------------------------------
# Official: HA docs, "Troubleshooting template errors", "UndefinedError: 'None' has no attribute
# 'state'": `states.sensor.temperature.state` fails when the entity does not exist or is not set up
# yet. Resolution: "Use `states('sensor.temperature')` instead. The function version returns the text
# 'unknown' for missing entities instead of raising an error, which is safer."



def t103(model: Model, _config) -> list[Finding]:
    out = []
    for code, file, line, col, eid in model.usages:
        if code != "T103":
            continue
        msg = (f"`states.{eid}.state` reads the state through the state object: when `{eid}` does not exist "
               f"or is not set up yet, `states.{eid}` is none and the template fails with \"'None' has no "
               f"attribute 'state'\" once the value is used. Use `states('{eid}')`, which gives 'unknown' "
               f"instead. To keep it, add {_template_ignore('T103', file)} ({_ERRORS_PAGE})")
        out.append(Finding(file, line, col, "T103", "states-dot-state", msg))
    return out


# --- T104 template-mutation ------------------------------------------------------------
# Official: HA docs, "Troubleshooting template errors", "SecurityError: access to attribute 'append'
# of 'list' object is unsafe": "Templates run in a protected environment that doesn't allow changing
# lists or dictionaries ... Calling `append`, `update`, or `pop` causes this error right away".
# Resolution: build a new list, or use a namespace. HA's TemplateEnvironment is Jinja's
# ImmutableSandboxedEnvironment (core helpers/template/__init__.py), which refuses each method in
# beyond.MUTATORS.


def t104(model: Model, _config) -> list[Finding]:
    out = []
    for code, file, line, col, method in model.usages:
        if code != "T104":
            continue
        msg = (f"`.{method}(...)` changes a list, dictionary or set in place, which HA's template sandbox "
               f"refuses: the template fails with \"SecurityError: access to attribute '{method}' ... is "
               f"unsafe\". Build a new value instead, such as `{{% set items = items + ['new'] %}}`, or collect "
               f"values in a loop with a `namespace`. To keep it, add {_template_ignore('T104', file)} "
               f"({_ERRORS_PAGE})")
        out.append(Finding(file, line, col, "T104", "template-mutation", msg))
    return out


# --- T105 macro-import-not-found, T106 macro-needs-context ------------------------------------
# Official: HA docs, Templating, "Custom templates and macros" (home-assistant.io
# source/_docs/templating/custom-templates.markdown,
# `current` branch read 15 Dec 2026; line numbers as of that read): a file is imported by "its full file name,
# including `.jinja`" (:21) and "include the subfolder in the name" (:33); "Home Assistant skips larger
# files [over 5 MiB], so importing them fails" (:35); "An imported macro doesn't see the variables of the
# template that imports it, such as `trigger`, `this`, or variables you set with `{% set %}` ... add
# `with context` to the import" (:81). Core's loader keys files by their path under custom_templates/
# and raises TemplateNotFound for any other name (helpers/template/__init__.py). See macros.py.

_MACROS_PAGE = 'HA docs, "Custom templates and macros", https://www.home-assistant.io/docs/templating/custom-templates/'


def _not_found(name: str, library: dict) -> str:
    """Why `name` is not one of HA's macro files, and a name that would load."""
    if name in library:  # over 5 MiB
        return (f"`{name}` is over 5 MiB, so HA skips it when it loads custom templates and the import fails "
                f"with TemplateNotFound. Split the file, or move what this template needs into a smaller one")
    loadable = sorted(n for n, (_path, big, _info) in library.items() if not big)
    want = name if name.endswith(".jinja") else name + ".jinja"
    base = want.rsplit("/", 1)[-1]
    same = [n for n in loadable if n.rsplit("/", 1)[-1] == base]
    if not name.endswith(".jinja"):
        why = "HA loads only `.jinja` files and imports them by their full file name, including `.jinja`"
    else:
        why = "HA imports a macro file by its path under custom_templates/, including any subfolder"
    if same:
        fix = f"Use `'{same[0]}'`" + (f" (also found: {', '.join(same[1:])})" if same[1:] else "")
    else:
        stems = {n.removesuffix(".jinja"): n for n in loadable}
        close = difflib.get_close_matches(want.removesuffix(".jinja"), sorted(stems), n=1)
        fix = (f"The closest file is `'{stems[close[0]]}'`" if close else
               "No file of that name is in custom_templates/" if library else "custom_templates/ holds no `.jinja` files")
    return f"`'{name}'` is not a macro file HA loads, so the template fails with TemplateNotFound: {why}. {fix}"


def t105(model: Model, _config) -> list[Finding]:
    out = []
    for imp in model.imports:
        library = model.library_of(imp.file)
        if library is None or imp.ignore_missing:
            continue  # no whole custom_templates folder is known for this file
        entry = library.get(imp.name)
        if entry is not None and not entry[1]:
            continue
        msg = (f"{_not_found(imp.name, library)}. To keep it, add {_template_ignore('T105', imp.file)} "
               f"({_MACROS_PAGE})")
        out.append(Finding(imp.file, imp.line, imp.col, "T105", "macro-import-not-found", msg))
    return out


def t106(model: Model, _config) -> list[Finding]:
    out = []
    for imp in model.imports:
        if imp.names is None or imp.kind == "include":
            continue
        entry = (model.library_of(imp.file) or {}).get(imp.name)
        info = entry[2] if entry else None
        if info is None:
            continue
        # With context, Jinja passes the variables set when the import runs; one set later (a `{% set %}`
        # after the import, a loop the import is not inside) is still unseen. Real Jinja, probed 15 Dec 2026.
        wanted = imp.names - imp.at_import if imp.context else imp.names
        hits = []
        if info.top & wanted:  # read when the file is imported, whichever macro is used
            hits.append(("the file's top level", sorted(info.top & wanted)))
        used = sorted(info.own) if imp.every else imp.macros
        read = info.reads(used, wanted)  # only the names this importer has, through the macros each calls
        for m in used:
            got = read.get(m)
            if got:
                hits.append((f"`{m}`", sorted(got)))
        if not hits:
            continue
        found = sorted({n for _who, names in hits for n in names})
        late = [n for n in found if n not in imp.at_import]
        first = found[0]
        what = "; ".join(f"{who} reads {', '.join(f'`{n}`' for n in names)}" for who, names in hits)
        clause = imp.clause if imp.kind == "from" else f"as {imp.clause}"
        verb = "import" if imp.kind == "from" else ""
        fixed = f"`{{% {'from' if imp.kind == 'from' else 'import'} '{imp.name}' {verb + ' ' if verb else ''}{clause} with context %}}`"
        if late:
            names = ", ".join(f"`{n}`" for n in late)
            how = (f"Pass it as an argument. `with context` does not help here: Jinja passes the template's "
                   f"variables when the import runs, and {names} is set after it (a later `{{% set %}}`, or a loop "
                   f"the import is not inside); importing after the set or inside the loop with context also works")
        else:
            how = f"Pass it as an argument, or import with context: {fixed}"
        msg = (f"In `{imp.name}`, {what}, but an imported macro file does not see the variables of the template "
               f"that imports it, so there `{first}` is undefined: it prints as nothing, and reading an attribute "
               f"of it (`{first}.id`) fails the template. {how}. To keep it, add "
               f"{_template_ignore('T106', imp.file)} ({_MACROS_PAGE})")
        out.append(Finding(imp.file, imp.line, imp.col, "T106", "macro-needs-context", msg))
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


# --- K203 duplicate-key -----------------------------------------------------------------
# Official: HA loads every YAML file with annotatedyaml (home-assistant-libs/annotatedyaml, 1.0.2 with HA
# 2026.12.0). constructors.py applies the merges (`loader.flatten_mapping`, :24) and then logs
# `YAML file %s contains duplicate key "%s". Check lines %d and %d` (:60-66) for a key that appears twice in a
# mapping, whether both are written there or one comes in through `<<`. The value still resolves (one of the
# two is kept), but the warning repeats on every load. Read on the pairs after the merge: hass-lint's own loader
# does the same (loader.Tree._find_duplicates) before it builds a dict, which would hide the repeat.
# JSON storage dashboards (.storage/lovelace*) are not read by that loader, so they are not checked.

_ANNOTATEDYAML = "annotatedyaml constructors.py, which HA loads every YAML file with (HA 2026.12.0)"


def k203(model: Model, _config) -> list[Finding]:
    out = []
    for code, file, line, col, d in model.usages:
        if code != "K203":
            continue
        if d.first_merged and d.second_merged:
            how = f"two merged mappings both set it (lines {d.first} and {d.second})"
            fix = "remove it from one of them, or merge only one of the two"
        elif d.first_merged:
            how = f"a merged anchor sets it (line {d.first}) and this mapping sets it again (line {d.second})"
            fix = "remove the override here, or drop the key from the anchor if only some users need it"
        else:
            how = f"it is written twice in this mapping (lines {d.first} and {d.second})"
            fix = "remove one of them"
        logged = d.logged or d.key
        shown = f"`{d.key}` (HA reads it as `{d.logged}`)" if d.logged else f"`{d.key}`"
        msg = (f"the key {shown} is repeated after YAML merges are applied: {how}. HA keeps one of the values and logs "
               f"`contains duplicate key \"{logged}\"` every time it loads the file. {fix[0].upper()}{fix[1:]}. To keep it, "
               f"add {_ignore_hint('K203')} ({_ANNOTATEDYAML})")
        out.append(Finding(file, line, col, "K203", "duplicate-key", msg))
    return out


# --- K204 script-turn-on-data ------------------------------------------------------------
# Official: HA core, homeassistant/components/script/services.py (2026.12.0): SCRIPT_TURN_ONOFF_SCHEMA (:18)
# takes a target and `variables` only, for script.turn_on (:78), script.turn_off (:82-84) and script.toggle
# (:87). The entity service schema it is built from (helpers/config_validation.py, :1384 and :1490) also
# takes the target fields in `data` (entity_id, device_id, area_id, floor_id, label_id, exclude) and the
# frontend's `metadata`; any other key is refused, "not a valid option at '<key>'". A script's own fields
# are passed by calling the script (`script.<name>`), or inside `variables:`. Checked in `action:`,
# `service:` and `perform_action:` (a dashboard's tap action), under `data:` or `data_template:`. A name, a key or `data`
# that is a template is not resolved, so it is not reported. See docscan.py.


def k204(model: Model, _config) -> list[Finding]:
    out = []
    for code, file, line, col, (name, key, data_key) in (u for u in model.usages if u[0] == "K204"):
        msg = (f"`{name}` takes only `variables` in `{data_key}:` (and the target fields), so HA refuses the call "
               f"with \"not a valid option at '{key}'\". Call the script itself instead, `action: script.<name>` with "
               f"`{key}` under `data:` (or `perform_action:` on a dashboard), or pass it as `variables: {{{key}: ...}}`. "
               f"To keep it, add {_ignore_hint('K204')} (HA core 2026.12.0, components/script/services.py "
               f"SCRIPT_TURN_ONOFF_SCHEMA, which script.turn_on, turn_off and toggle share)")
        out.append(Finding(file, line, col, "K204", "script-turn-on-data", msg))
    return out


# --- K205 boolean-in-mode-list -------------------------------------------------------
# What HA does with one: docscan.py. A warning while the false-alarm rate is untested: a custom card may read these
# keys its own way.


def k205(model: Model, _config) -> list[Finding]:
    out = []
    for code, file, line, col, detail in model.usages:
        if code != "K205":
            continue
        key, found = detail
        written = " and ".join(f"`{value}`" for value in found)
        # MQTT and template entities take these as written-out lists; neither does so for `hvac_modes`
        entity = "" if key == "hvac_modes" else ", and an MQTT or template entity gets a mode that cannot be selected"
        msg = (f"`{key}` holds the boolean {written}: YAML reads an unquoted `off`, `on`, `no` or `yes` as one, and no "
               f"mode is a boolean. A card feature draws no button for it{entity}. Quote the word, such as `'off'` (HA frontend "
               f"card-features/common/filter-modes.ts; HA core {dep.CORE_VERSION} components/climate/entity.py:455-466, "
               f"components/fan/entity.py:129-136)")
        out.append(Finding(file, line, col, "K205", "boolean-in-mode-list", msg, "warning"))
    return out


# --- L101 unknown-playback-control -------------------------------------------------------
# Official: home-assistant/frontend, src/panels/lovelace/card-features/types.ts, MEDIA_PLAYER_PLAYBACK_CONTROLS:
# a `media-player-playback` card feature takes `controls:` names from that list (docscan.PLAYBACK_CONTROLS, read
# at tag 20261125.4 on 22 Dec 2026). The frontend looks each name up in a table keyed by the list
# (media-player-playback-controls.ts), so an unknown name such as `previous` or `play_pause` raises when the
# feature renders and the row of buttons is not drawn.


def l101(model: Model, _config) -> list[Finding]:
    out = []
    for code, file, line, col, control in model.usages:
        if code != "L101":
            continue
        close = difflib.get_close_matches(control, docscan.PLAYBACK_CONTROLS, n=1, cutoff=0.5)
        hint = f" Did you mean `{close[0]}`?" if close else ""
        msg = (f"`{control}` is not a control of the `media-player-playback` card feature.{hint} The frontend accepts "
               f"{', '.join(f'`{c}`' for c in docscan.PLAYBACK_CONTROLS)}, and an unknown name makes it fail when "
               f"the feature renders, so no playback buttons are drawn. Use one of those names. To keep it, add "
               f"{_ignore_hint('L101')} (home-assistant/frontend src/panels/lovelace/card-features/types.ts, "
               f"MEDIA_PLAYER_PLAYBACK_CONTROLS, tag 20261125.4)")
        out.append(Finding(file, line, col, "L101", "unknown-playback-control", msg))
    return out


# --- S1xx state across a template reload ---------------------------------------------------
# Official: HA core 2026.12.0. `template.reload` (components/template/services.py:15-43) removes every entity of the
# template platform and creates them again (helpers/reload.py:92-97 and helpers/entity_platform.py:1211-1235). An entity
# with a `unique_id` is written as `unavailable` while it is gone; one without is removed from the state machine
# (helpers/entity.py:1538-1552). reload.py has the replay each rule reads.

_RELOAD = "HA core 2026.12.0"
_TRIGGER_FACT = (
    "A trigger-based template entity restores its state and attributes after a reload "
    "(components/template/trigger_entity.py:63-86)."
)
# Only a trigger-based entity's state and attributes are restored after a reload, not a pending wait, so its own `for:`
# and `delay_*` are no way round one (checked in HA core with a reload, review r1).
_KEEP_WAIT = (
    "A trigger-based template entity's attributes are restored after a reload "
    "(components/template/trigger_entity.py:63-86), but its own pending `for:` or delay is not, so moving the wait into "
    "that entity's own `for:` or `delay_*` does not help."
)


def _known(model: Model) -> dict:
    """The template entities the config defines, by entity id (hass-lint's own declare logic)."""
    known: dict = {}
    for entity in model.template_entities:
        if entity.entity_id:
            known.setdefault(entity.entity_id, []).append(entity)
    return known


def _list(ids) -> str:
    return ", ".join(f"`{i}`" for i in ids)


def _state_triggers(model: Model):
    """(trigger, hits, lacking): each automation state trigger that names a template entity the config defines.
    `hits` are those entity ids; `lacking` the ones with no `unique_id` on any declaration."""
    known = _known(model)
    for trig in model.state_triggers:
        node = trig.node
        if node.get("attribute") or not rl.readable(node):
            continue  # from / to then compare an attribute, which a reload reports differently: not read
        hits = [e for e in dict.fromkeys(trig.entity_ids) if e in known]
        if hits:
            yield trig, hits, [e for e in hits if not any(t.unique_id for t in known[e])]


# --- S101 reload-cancels-for ------------------------------------------------------------
# Official: a state trigger's `for:` is an async_track_same_state wait (components/homeassistant/triggers/state.py:255-279)
# that helpers/event.py:1278-1286 cancels the moment the entity is no longer in the state that started it, and
# `_check_same_state` (state.py:255-271) counts a missing state, and any other value, as no longer the same. A reload
# takes a template entity to unavailable (or removes it), so a pending wait on one is cancelled. With `from:` or
# `not_from:` ruling the return out nothing starts it again; without them the return starts a new wait from zero. A
# trigger whose `to:` is only unavailable or unknown is the hold that guards the way out, and is left alone. So is a
# positive `from:` with no `to:` on an entity with a `unique_id` (state.py:264-268 keeps the wait while the entity is
# no longer in the `from` state), and a `for:` of zero (state.py:231 runs it at once).


def s101(model: Model, _config) -> list[Finding]:
    out = []
    for trig, hits, lacking in _state_triggers(model):
        node = trig.node
        if not rl.waits(node, not lacking):
            continue
        again = rl.restarts(node, not lacking)
        fate = (
            "The return then starts the wait again from zero, so a wait that was nearly over starts over."
            if again
            else "Nothing starts it again, because `from:` or `not_from:` rules the return out, so the wait is lost."
        )
        gone = "unavailable" if not lacking else f"unavailable (removed, for {_list(lacking)}, which has no `unique_id`)"
        msg = (f"`for:` on a state trigger of {_list(hits)} does not survive a template reload: the reload takes the entity "
               f"to {gone} and back, which cancels the pending wait. {fate} {_KEEP_WAIT} To accept it, add "
               f"{_ignore_hint('S101')} "
               f"({_RELOAD}: components/homeassistant/triggers/state.py:255-279, helpers/event.py:1278-1286)")
        out.append(Finding(trig.file, trig.line, trig.col, "S101", "reload-cancels-for", msg))
    return out


# --- S102 reload-refires-trigger --------------------------------------------------------
# Official: the trigger tests the old and new state against from / not_from and to / not_to and nothing else
# (state.py:176-209), so the return `unavailable -> <state>` fires a trigger that has no `from:` or `not_from:`
# (and a trigger with no `to:` fires on the way out as well). `not_from: [unavailable, unknown]` rules the return
# out only for an entity with a `unique_id`: without one the reload removes the entity and adds it back with
# `old_state` none, and process_state_match(..., invert=True) (helpers/event.py:1758-1769) matches none against a
# `not_` list, so the trigger fires anyway. The fixes that work there are a `unique_id` (for a trigger that has the
# `not_` list) or a positive `from:` / `to:` (a `unique_id` alone does not stop a trigger with no from side). An
# automation with an enabled condition that reads `trigger.from_state` or `trigger.to_state` is left alone: its author
# handles the transition, and whether the expression handles it rightly cannot be judged from the YAML.

_TRANSITION = re.compile(r"""\btrigger\s*(?:\.\s*(?:from|to)_state\b|\[\s*(['"])(?:from|to)_state\1\s*\])""")


def _reads_transition(cond) -> bool:
    """Whether an enabled condition (or one nested in it) reads the trigger's old or new state."""
    if isinstance(cond, str):
        return bool(_TRANSITION.search(_strip_comments(cond)))
    if isinstance(cond, list):
        return any(map(_reads_transition, cond))
    if isinstance(cond, dict) and not is_disabled(cond):
        return any(_reads_transition(v) for k, v in cond.items() if k not in ("alias", "note"))
    return False


def _named(state) -> str:
    return {None: "no state", rl.ANY: "any state"}.get(state, f"`{state}`")


def _exclude(node, side: str, mixed: bool) -> str:
    """How to stop `unavailable` matching the `from` or `to` side of the trigger on a registered entity, in keys the
    trigger can take: HA refuses `from:` beside `not_from:` and `to:` beside `not_to:` (state.py:72-86). `mixed` is a
    trigger that also names an entity with no `unique_id`, where a new `not_` list would not cover that one."""
    not_side = f"not_{side}"
    if not_side in node:
        return f"add `unavailable` to `{not_side}:`"
    if side not in node:
        if mixed:
            return f"add a `{side}:` list of the states you want"
        if side == "to":
            return "add `not_to: [unavailable, unknown]`"
        return "add `not_from: [unavailable, unknown]` or an explicit `from:`"
    values = rl.as_set(node[side])
    if values is None:  # the key is written with no value
        return f"list the states you want in `{side}:`"
    if side == "from":
        return "name only real states in `from:`, not `unavailable`"
    if values <= set(rl.GAPS):
        return "give it a non-zero `for:` (the return cancels the hold)"
    return "take `unavailable` out of `to:`"


def _sides(legs) -> list[str]:
    """The sides of the trigger the legs get through: `from` for the return (an old state of unavailable, unknown or
    none), `to` for the way out."""
    back = [leg for leg in legs if leg[0] in (*rl.GAPS, None)]
    return (["from"] if back else []) + (["to"] if len(back) < len(legs) else [])


def _fixes(node, legs, registered: bool, mixed: bool) -> list[str]:
    """One fix per way the reload fires the trigger. Only a fix that HA's own behaviour backs (checked with a reload,
    review r1)."""
    if registered:
        return [_exclude(node, side, mixed) for side in reversed(_sides(legs))]
    # no unique_id: the missing state matches every `not_` list, so only a positive list stops it, or a `unique_id`
    # for a side that has a `not_` list (a `unique_id` alone still refires a side that has none)
    sides = _sides(legs)
    bare = [side for side in sides if f"not_{side}" not in node]
    listed = [side for side in sides if side not in bare]
    fixes = []
    for side in bare:
        how = f"list the states you want in `{side}:`" if side in node else f"add a positive `{side}:` list of the states you want"
        fixes.append(f"{how} (a `unique_id` alone does not stop it)")
    if listed:
        # what would still fire once the entity has a unique_id (`not_from: unknown` lets `unavailable` through)
        also = [_exclude(node, side, False) for side in _sides(rl.firing(node, True)) if side not in bare]
        lists = " and ".join(f"`not_{side}:`" for side in listed)
        positive = " and ".join(f"`{side}:`" for side in listed)
        fixes.append(f"add a `unique_id`{''.join(f' and {a}' for a in also)}, or replace {lists} with a positive "
                     f"{positive} list")
    return fixes


def s102(model: Model, _config) -> list[Finding]:
    out = []
    for trig, hits, lacking in _state_triggers(model):
        node = trig.node
        if _reads_transition(trig.conditions):
            continue
        parts = []
        for ids, registered in ((lacking, False), ([h for h in hits if h not in lacking], True)):
            legs = rl.firing(node, registered) if ids else []
            if legs:
                parts.append((ids, registered, legs))
        if not parts:
            continue
        texts = []
        for ids, registered, legs in parts:
            back = [leg for leg in legs if leg[0] in (*rl.GAPS, None)]
            shown = back[0] if back else legs[0]
            how = f"{_named(shown[0])} -> {_named(shown[1])}"
            advice = ". Also ".join(_fixes(node, legs, registered, bool(lacking)))
            advice = advice[0].upper() + advice[1:]
            if registered:
                texts.append(f"the reload takes {_list(ids)} to unavailable and back ({how}), and this trigger reads that as a "
                             f"real change. {advice}.")
            else:
                texts.append(f"{_list(ids)} has no `unique_id`, so the reload removes it and adds it back ({how}), and "
                             f"that counts as a change. {advice}.")
        cites = "helpers/event.py:1758-1769, helpers/entity.py:1538-1552" if any(not r for _, r, _ in parts) \
            else "components/homeassistant/triggers/state.py:176-209"
        msg = (f"a state trigger of {_list(hits)} fires again after a template reload: {' '.join([texts[0], *(x[0].upper() + x[1:] for x in texts[1:])])} To keep it, add "
               f"{_ignore_hint('S102')} ({_RELOAD}: {cites})")
        out.append(Finding(trig.file, trig.line, trig.col, "S102", "reload-refires-trigger", msg))
    return out


# --- S103 reload-restarts-delay ---------------------------------------------------------
# Official: a state-based template binary sensor holds `delay_on` / `delay_off` in a call_later that
# `_call_on_remove_callbacks` cancels (components/template/binary_sensor.py:237-241), so a reload cuts a pending delay
# short. A literal delay starts again. A templated one is not yet rendered when the new entity first renders its state
# (binary_sensor.py:156-171,216-221), so the state changes at once. A state that had already settled is restored when the entity is created again (template_entity.py:655,
# binary_sensor.py:139,173-176), so only a delay still counting down is lost. A trigger-based entity is left alone.


def _state_based(model: Model):
    return [e for e in model.template_entities if not e.trigger_based]


def s103(model: Model, _config) -> list[Finding]:
    out = []
    for ent in _state_based(model):
        kept = [k for k in ("delay_on", "delay_off") if rl.is_wait(ent.node.get(k))]
        if not kept:
            continue
        keys = " and ".join(f"`{k}`" for k in kept)
        msg = (f"{keys} on a state-based template entity: a template reload removes the entity and creates it again, so a "
               f"pending delay is cut short: it starts again, or, when the delay is a template, ends at once (a delay that "
               f"had already run out is restored as it was). {_KEEP_WAIT} To accept it, "
               f"add {_ignore_hint('S103')} ({_RELOAD}: components/template/binary_sensor.py:237-241, "
               f"template_entity.py:655)")
        out.append(Finding(ent.file, ent.line, ent.col, "S103", "reload-restarts-delay", msg, "warning"))
    return out


# --- S104 reload-resets-this ------------------------------------------------------------
# Official: the first render of a state-based template entity runs in async_added_to_hass, before the entity has
# written a state (template_entity.py:520-558, 647-655), and `this` reads the state machine (helpers/template/states.py:
# 470-476): `unavailable` for an entity with a `unique_id`, whose removal wrote it, and `unknown` for one without. A
# template that reads its own state or attributes therefore sees that, not its last value, after a reload. Reads
# that only derive from the entity's own state (an `icon`, `picture`, `name`, or an attribute worked out from
# `this.state`) are drawn again as soon as the state is written, so they are not reported; reads of its own
# attributes (`this.attributes`, `state_attr(this.entity_id, ...)`) and of its own state in any other template are.
# A bare `this.entity_id` is only a name. Many reads cope with unavailable, so this is a warning.

_THIS_ATTRS = re.compile(r"\bthis\s*(?:\.\s*attributes\b|\[)|\b(?:state_attr|is_state_attr)\s*\(\s*this\.entity_id\b")
_THIS_STATE = re.compile(
    r"\bthis\s*\.\s*(?:state|last_changed|last_updated|last_reported)\b"
    r"|\b(?:states|is_state|has_value|state_translated)\s*\(\s*this\.entity_id\b"
)
_DERIVED = ("icon", "picture", "name", "attributes")  # drawn again once the entity's own state is written


def _own_id_reads(entity_id: str):
    """The patterns for a read of the entity's own state or attributes by its literal id (`states('sensor.x')`,
    `state_attr('sensor.x', ...)`, `states.sensor.x`), the same first-render problem as `this`."""
    quoted = r"\(\s*(['\"])" + re.escape(entity_id) + r"\1"
    domain, name = entity_id.split(".", 1)
    attrs = re.compile(rf"\b(?:state_attr|is_state_attr){quoted}|\bstates\s*\.\s*{domain}\s*\.\s*{re.escape(name)}\s*\.\s*attributes\b")
    state = re.compile(rf"\b(?:states|is_state|has_value|state_translated){quoted}"
                       rf"|\bstates\s*\.\s*{domain}\s*\.\s*{re.escape(name)}\b(?!\s*\.\s*attributes)")
    return attrs, state


def _templates(value):
    """The template strings in a value, comments dropped. A list of mappings is an action sequence (turn_on,
    set_value ...), which runs on a call, so it is skipped."""
    if isinstance(value, str):
        if "{{" in value or "{%" in value:
            yield _strip_comments(value)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _templates(v)
    elif isinstance(value, list) and not any(isinstance(v, dict) for v in value):
        for v in value:
            yield from _templates(v)


def _rendered(ent) -> list:
    """(key, value) of each option that renders with the entity. Of the options that are mappings only `attributes`
    and `variables` do; any other is one action call (`select_option:`, `turn_on:`), which runs on a call."""
    return [
        (k, v)
        for k, v in ent.node.items()
        if k not in ("delay_on", "delay_off") and (k in ("attributes", "variables") or not isinstance(v, dict))
    ]


_ANY_READ = re.compile(r"\bstates\b|\b(?:is_state|is_state_attr|state_attr|has_value|state_translated|expand)\s*\(")


def _reads_this(value, own_state=True, own_id=None) -> bool:
    """Whether a template value reads the entity's own attributes, or (when `own_state`) its own state, through `this`
    or by its own literal entity id."""
    attrs, state = [_THIS_ATTRS], [_THIS_STATE]
    if own_id:
        by_id = _own_id_reads(own_id)
        attrs.append(by_id[0])
        state.append(by_id[1])
    return any(
        any(r.search(text) for r in attrs) or (own_state and any(r.search(text) for r in state))
        for text in _templates(value)
    )


def _mirrors(ent) -> bool:
    """Whether the only entity the template reads is a state read of the id this entity's name gives it. Another entity
    may already hold that id (HA then gives this one a `_2` id and the read is not a self-read); a static check cannot
    tell, so the shape is not reported."""
    texts = [t for _, v in _rendered(ent) for t in _templates(v)]
    reads = sum(len(_ANY_READ.findall(t)) for t in texts)
    attrs, state = _own_id_reads(ent.entity_id)
    # a read of its own attributes is the memory idiom (a `since` kept in an attribute), not a mirror
    return reads > 0 and not any(attrs.search(t) for t in texts) and reads == sum(len(state.findall(t)) for t in texts)


def s104(model: Model, _config) -> list[Finding]:
    out = []
    for ent in _state_based(model):
        reads = _rendered(ent)
        if not any(_reads_this(v, k not in _DERIVED) for k, v in reads) and not (
            ent.entity_id
            and any(_reads_this(v, k not in _DERIVED, ent.entity_id) for k, v in reads)
            and not _mirrors(ent)
        ):
            continue
        first = "`unavailable`" if ent.unique_id else "`unknown` (it has no `unique_id`)"
        msg = (f"this state-based template entity reads its own state or attributes (through `this`, or by its own entity id): "
               f"on the first render after a template reload its own state is {first} and its attributes do not hold their "
               f"last values, because the reload removed the entity's state before creating it again. A value it keeps there "
               f"is gone, and a state worked out from it is wrong until the entity renders again. Allow for that value, or "
               f"make the entity trigger-based. {_TRIGGER_FACT} If the read copes with it, add {_ignore_hint('S104')} "
               f"({_RELOAD}: components/template/template_entity.py:520-558, helpers/template/states.py:470-476)")
        out.append(Finding(ent.file, ent.line, ent.col, "S104", "reload-resets-this", msg, "warning"))
    return out


# --- S105 reload-resets-for -------------------------------------------------------------
# Official: a state condition's `for:` is `now - for > last_changed` (helpers/condition/conditions.py:287-289), and
# the entity a reload makes again has a new `last_changed`, so the condition is false until the `for:` has passed.
# HA refuses `for:` beside `attribute:`. A test of `unavailable` alone is left alone, as the trigger's hold is in S101;
# so is `match: any` with an entity that is not a template one, which can still answer.


def _state_conditions_with_for(model: Model):
    """(condition, hits): each enabled state condition with a `for:` that a template entity has to start over."""
    known = _known(model)
    for cond in model.conds:
        node = cond.node
        if cond.off or not isinstance(node, dict) or node.get("condition") != "state" or "attribute" in node:
            continue
        values = node.get("state")
        values = values if isinstance(values, list) else [values]
        if not rl.is_wait(node.get("for")) or not all(isinstance(v, str) for v in values) or set(values) <= set(rl.GAPS):
            continue
        ids = node.get("entity_id")
        ids = [p.strip().lower() for i in (ids if isinstance(ids, list) else [ids]) for p in str(i).split(",")]
        hits = [e for e in dict.fromkeys(ids) if e in known]
        match = str(node.get("match")).lower()  # HA lowercases it
        if hits and (match != "any" or all(i in known for i in ids)):
            yield cond, hits


def s105(model: Model, _config) -> list[Finding]:
    out = []
    for cond, hits in _state_conditions_with_for(model):
        effect = ("this test is false, and it is inside a `not`, so the `not` can pass too early" if cond.nots % 2
                  else "this condition is false")
        msg = (f"`for:` on a state condition of {_list(hits)} starts over at every template reload: the reload makes the "
               f"entity again with a new `last_changed`, so until the `for:` has passed once more {effect}, although "
               f"nothing changed. A restart does this to every entity. To keep the wait across a reload, record when it "
               f"began in an `input_datetime`, from a trigger that names real states in both `from:` and `to:` (one with "
               f"only `to:` fires again on the reload), and test how old that is (a change during the reload "
               f"itself is missed); or, where the template only copies an entity that is not a template one, put the `for:` on that entity. To accept it, add "
               f"{_ignore_hint('S105')} ({_RELOAD}: helpers/condition/conditions.py:287-289)")
        out.append(Finding(cond.file, cond.line, cond.col, "S105", "reload-resets-for", msg, "warning"))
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


# --- D104 incomplete-template-options ---------------------------------------------------
# Official: core components/template/const.py, `DeprecatedTemplateOptions(requires_mapped_option=True)`
# (an option needs its action) and `IncompleteTemplateOptionGroup` (options that need each other). The
# tables are generated; the logic below is each class's `deprecated_options`. Core raises one repair per
# entity and kind, so this is one finding per entity naming every option in it. Template blueprints are
# not read.


def _names(keys) -> str:
    return " and ".join(f"`{k}:`" for k in keys)


def _missing_actions(holder, actions: dict):
    named = [k for k in holder if k in actions and actions[k] not in holder]
    if not named:
        return [], ""
    # D102 asks for `temperature:` to be renamed: say the new name needs the same action
    renamed = {"temperature": " (still needed once it is renamed to `temperature_kelvin:`)"}
    msg = ", ".join(f"`{k}:` needs a `{actions[k]}:` action{renamed.get(k, '')}" for k in named)
    return named, f"{msg}; add the action, or remove the option"


def _incomplete_group(holder, group: dict):
    options, list_option = group["options"], group["list_option"]
    value = holder.get(list_option)
    # Core: the list is only set when it has items. HA makes a key with no value an empty list too.
    empty = value is None or (isinstance(value, list) and not value)
    named = [k for k in options if k in holder and not (k == list_option and empty)]
    missing = [k for k in options[1:] if k not in named]
    remove = named
    if isinstance(value, Placeholder):
        # `!secret`, `!env_var`, an unread include: it may hold items or none. Report only what core reports
        # either way; removing the others alone would leave a list core still reports, so it goes too.
        named = [k for k in named if k != list_option]
    if not named or not missing:
        return [], ""
    msg = (f"{_names(named)} {'is' if len(named) == 1 else 'are'} set without {_names(missing)}; add "
           f"{'it' if len(missing) == 1 else 'them'}, or remove {_names(remove)}")
    if list_option in missing and list_option in holder:
        msg += f" (an empty `{list_option}:` counts as not set)"
    return named, msg


def d104(model: Model, _config) -> list[Finding]:
    checks = [(t["domain"], t, _missing_actions, t["actions"]) for t in dep.TEMPLATE_REQUIRED_ACTIONS]
    checks += [(g["domain"], g, _incomplete_group, g) for g in dep.TEMPLATE_OPTION_GROUPS]
    out = []
    for item in model.of("entity"):
        for domain, table, check, arg in checks:
            if item.domain != domain:
                continue
            named, msg = check(item.node, arg)
            if not named:
                continue
            key_lines = getattr(item.node, "key_lines", {})
            line = min(key_lines.get(k, item.line) for k in named)
            msg += (f". HA {dep.CORE_VERSION} raises the repair \"{table['repair']}\" and "
                    f"{_deadline(table['breaks'])} ({table['ref']})")
            out.append(Finding(item.file, line, item.col, "D104", "incomplete-template-options", msg))
    return out


# --- L102 unknown-icon ---------------------------------------------------------------
# What HA does, and where the list comes from: docscan.py and tools/gen_mdi_icons.py. A warning: the list is
# that of one HA release, and a newer release may draw names this one does not.

_suggestions: dict = {}


def _near(name: str) -> list:
    if name not in _suggestions:  # ~30 ms over the whole set, and one config repeats a name
        _suggestions[name] = difflib.get_close_matches(name.lower(), mdi_icons.NAMES, n=2)
    return _suggestions[name]


def l102(model: Model, _config) -> list[Finding]:
    out = []
    for code, file, line, col, detail in model.usages:
        if code != "L102":
            continue
        value, name = detail
        near = " or ".join(f"`mdi:{n}`" for n in _near(name))
        msg = (f"`{value}` is not an icon in @mdi/svg {mdi_icons.MDI_VERSION}, the set Home Assistant "
               f"{mdi_icons.HA_VERSION} ships, so an empty space is drawn there and nothing is logged. "
               + (f"Did you mean {near}? " if near else "Pick a name from that set. ")
               + f"If your Home Assistant is newer and draws it, add {_ignore_hint('L102')} "
               f"(home-assistant/frontend {mdi_icons.FRONTEND_VERSION}, src/components/ha-icon.ts)")
        out.append(Finding(file, line, col, "L102", "unknown-icon", msg, "warning"))
    return out


# --- D105 reload-config-entry-by-target -----------------------------------------------
# Official: core components/homeassistant/services.py:269-280 logs a warning when the call holds any target id.
# What reaches it (helpers/service.py `async_prepare_call_from_config`): `data:`, then `data_template:`, then
# `target:`, then a step's own `entity_id:`, merged in that order. helpers/target.py `TargetSelection` counts an
# id unless it is missing, empty or "none". A dashboard's tap action sends `data:` (or `service_data:`) and
# `target:` only (frontend src/panels/lovelace/common/handle-action.ts).

_TARGET_IDS = ("entity_id", "device_id", "area_id", "floor_id", "label_id")


def _counts(key: str, value) -> bool:
    """Whether HA takes `value` under `key` as a target."""
    if value is None or value == []:
        return False
    if key == "entity_id":  # HA lowercases these, and refuses "" outright
        return not (isinstance(value, str) and value.lower() in ("none", ""))
    return value != "none"


def _unread(value) -> bool:
    """A value only HA knows: a template, `!input`, `!secret`, or a custom card's own placeholder."""
    if isinstance(value, list):
        return all(map(_unread, value))
    return isinstance(value, Placeholder) or docscan._placeholder(value)


def _by_target(holders) -> list:
    """The target fields a call holds, or [] when HA logs nothing or the YAML does not settle it. `holders` are what
    the call sends, in HA's merge order."""
    sent, opaque = {}, False
    for holder, is_data in holders:
        if isinstance(holder, dict):
            sent.update(holder)
        elif holder is not None and is_data:
            opaque = True  # the whole `data:` is a template: it may hold `entry_id`
    fields = [k for k in _TARGET_IDS if k in sent and _counts(k, sent[k])]
    # beside an `entry_id`, a template that renders nothing leaves a good call
    if (opaque or "entry_id" in sent) and all(_unread(sent[k]) for k in fields):
        return []
    return fields


def d105(model: Model, _config) -> list[Finding]:
    calls = []
    for c in model.calls + model.other_calls:
        if c.name.lower() == docscan.RELOAD_ENTRY and not c.off:
            step = c.step
            own = {"entity_id": step["entity_id"]} if "entity_id" in step else None
            holders = [(step.get("data"), True), (step.get("data_template"), True),
                       (step.get("target"), False), (own, False)]
            calls.append((c.file, c.line, c.col, holders))
    for code, file, line, col, tap in model.usages:
        if code == "D105":
            data = tap.get("data") if tap.get("data") is not None else tap.get("service_data")
            calls.append((file, line, col, [(data, True), (tap.get("target"), False)]))
    out = []
    for file, line, col, holders in calls:
        fields = _by_target(holders)
        if not fields:
            continue
        msg = (f"`{docscan.RELOAD_ENTRY}` is given a target ({', '.join(f'`{k}`' for k in fields)}). Name the config "
               f"entry instead, with `entry_id:` under `data:`, and remove the target; `entry_id:` beside a target does "
               f"not stop the warning. In an automation or script `{{{{ config_entry_id('sensor.x') }}}}` gives the id "
               f"(for a device or area, name one of its entities). A dashboard renders no templates: render that one in "
               f"Settings > Tools > Template and copy the id. HA logs \"Reloading a config entry by "
               f"target is deprecated\" on each call and {_deadline('2027.4')} "
               f"(HA core {dep.CORE_VERSION}, components/homeassistant/services.py:269-280)")
        out.append(Finding(file, line, col, "D105", "reload-config-entry-by-target", msg))
    return out


# --- Q1xx/Q2xx Integration Quality Scale (Bronze/Silver) -----------------------------
# Official: each rule page at contributors.home-assistant.io/core/quality-scale/<rule>/, checked
# as core checks its own integrations. See integrations.py.
WARN = {"Q103"}


def _quality(code):
    def rule(model: Model, _config) -> list[Finding]:
        return [Finding(f, line, col, c, integ_mod.SLUGS[c], f"{msg}. {integ_mod.cite(c)}",
                        "warning" if c in WARN else "error")
                for f, line, col, c, msg in integ_mod.findings(code, model.integrations)]
    rule.__name__ = code.lower()
    return rule


# (code, slug, origin, function). "official" rules quote HA; "house" rules are each repo's
# own and run only when configured. `select` and `ignore` in hass-lint.toml pick from these.
REGISTRY = (
    ("T101", "native-first-condition", "official", t101),
    ("A201", "route-via-script", "house", a201),
    ("R301", "unknown-entity", "official", r301),
    ("R302", "impossible-state", "official", r302),
    ("R303", "unknown-action", "official", r303),
    ("T102", "conversion-needs-default", "official", t102),
    ("T103", "states-dot-state", "official", t103),
    ("T104", "template-mutation", "official", t104),
    ("T105", "macro-import-not-found", "official", t105),
    ("T106", "macro-needs-context", "official", t106),
    ("T107", "raw-state-as-number", "official", t107),
    ("T108", "condition-ends-in-value", "official", t108),
    ("K201", "mixed-keys", "official", k201),
    ("K202", "legacy-keys", "official", k202),
    ("K203", "duplicate-key", "official", k203),
    ("K204", "script-turn-on-data", "official", k204),
    ("K205", "boolean-in-mode-list", "official", k205),
    ("L101", "unknown-playback-control", "official", l101),
    ("L102", "unknown-icon", "official", l102),
    ("S101", "reload-cancels-for", "official", s101),
    ("S102", "reload-refires-trigger", "official", s102),
    ("S103", "reload-restarts-delay", "official", s103),
    ("S104", "reload-resets-this", "official", s104),
    ("S105", "reload-resets-for", "official", s105),
    ("D101", "deprecated-trigger-behavior", "official", d101),
    ("D102", "deprecated-template-option", "official", d102),
    ("D103", "template-actions-need-trigger", "official", d103),
    ("D104", "incomplete-template-options", "official", d104),
    ("D105", "reload-config-entry-by-target", "official", d105),
) + tuple((code, integ_mod.SLUGS[code], "official", _quality(code)) for code in integ_mod.RULES)
RULES = tuple(fn for *_, fn in REGISTRY)
CODES = tuple(code for code, *_ in REGISTRY)
