"""Files beyond the YAML config: Jinja macro files and dashboards.

Macro files. HA loads every `.jinja` file in the `custom_templates` folder of the config
directory and its subfolders, at start and on `homeassistant.reload_custom_templates`, and skips
files over 5 MiB; templates use them with `{% from 'x.jinja' import m %}` or `{% include %}`
(HA docs, Templating, "Custom templates and macros"). hass-lint reads them for:
- literal entity ids passed to the state functions (`states('x.y')`, `is_state('x.y', ..)`, ...)
  or written `states.x.y`: R301 checks them against the inventory;
- `float` and `int` with no default: T102.

Dashboards. Storage-mode dashboards live in `.storage/lovelace` (the default dashboard) and
`.storage/lovelace.<url_path>` as JSON; YAML-mode dashboards are YAML files (`ui-lovelace.yaml`,
or a file named under `lovelace: dashboards:`). Their entity ids sit under the keys HA's card
docs define for them (HA docs, Dashboards, card pages): `entity`, `entities` (ids or
`{entity: ...}`), `entity_id` (action targets and data), `camera_image`, `image_entity` and
`exclude_entities`. Keys of custom cards are not read.
"""

from __future__ import annotations

import ast
import bisect
import re
import warnings
from dataclasses import dataclass
from pathlib import Path

from .walk import ENTITY_ID, Ref, _as_list

MAX_MACRO_BYTES = 5 * 1024 * 1024  # HA skips larger files
# Custom cards' template variables (decluttering-card `default:`, button-card and others' `variables:`):
# their values are defaults filled in where the template is used, often deliberately non-existent ids.
SKIP_KEYS = ("default", "variables")
DASHBOARD_KEYS = ("entity", "entities", "entity_id", "camera_image", "image_entity", "exclude_entities")


@dataclass
class Conversion:
    """`float` or `int` with no default, in a macro file."""

    name: str  # float or int
    form: str  # "filter" or "function"
    file: str
    line: int
    col: int
    read: str = ""  # the state read the value comes from, such as `states(...)`
    via: tuple = ()  # the `{% set %}` names it passes through, outermost first


# --- Jinja -----------------------------------------------------------------------


_RAW = re.compile(r"\{%-?\s*raw\s*-?%\}")
_ENDRAW = re.compile(r"\{%-?\s*endraw\s*-?%\}")


def _blocks(text: str):
    """(start, end) of each `{{ }}` and `{% %}` block's inside; `{# #}` comments are skipped.
    Quotes are respected, so a `}}` inside a string does not end the block."""
    i, n = 0, len(text)
    while i < n:
        if text.startswith("{#", i):
            end = text.find("#}", i + 2)
            i = n if end < 0 else end + 2
            continue
        raw = _RAW.match(text, i)
        if raw:  # `{% raw %}...{% endraw %}` is literal text
            end = _ENDRAW.search(text, raw.end())
            i = n if end is None else end.end()
            continue
        if text.startswith("{{", i) or text.startswith("{%", i):
            close = "}}" if text[i + 1] == "{" else "%}"
            j, quote = i + 2, None
            while j < n:
                c = text[j]
                if quote:
                    if c == "\\":
                        j += 1
                    elif c == quote:
                        quote = None
                elif c in "'\"":
                    quote = c
                elif text.startswith(close, j):
                    break
                j += 1
            yield i + 2, j
            i = j + 2
            continue
        i += 1


def _mask_strings(s: str) -> str:
    """The same text with every string literal's contents blanked, so code patterns
    never match inside a string; offsets are unchanged."""
    out, quote = [], None
    i = 0
    while i < len(s):
        c = s[i]
        if quote:
            if c == "\\" and i + 1 < len(s):
                out.append("  ")
                i += 2
                continue
            if c == quote:
                quote = None
                out.append(c)
            else:
                out.append(" ")
        else:
            if c in "'\"":
                quote = c
            out.append(c)
        i += 1
    return "".join(out)


_STATE_FNS = r"(?:states|is_state|state_attr|is_state_attr|has_value|state_translated)"
# The literal must be the whole first argument: `states('sensor.x_' ~ n)` builds an id, it does not name one.
_FN_REF = re.compile(r"(?<![\w.])" + _STATE_FNS + r"\(\s*(['\"])([a-z0-9_]+\.[a-z0-9_]+)\1(?=\s*[,)])", re.IGNORECASE)
_DOT_REF = re.compile(r"(?<![\w.])states\.([a-z0-9_]+)\.([a-z0-9_]+)\b", re.IGNORECASE)
_FILTER = re.compile(r"\|\s*(float|int|as_timestamp|round)\b")
# Where a filter's default sits among its positional arguments: round(precision, method, default)
# (core helpers/template/extensions/math.py:364-368); the others take the default first.
_FILTER_DEFAULT_AT = {"round": 2}
# A filter that always hands on a number: a conversion chained straight after it cannot fail.
_NUMERIC_BEFORE = re.compile(
    r"\|\s*(?:float|int|round|as_timestamp|length|count|abs|sum|max|min)\s*(?:\([^()]*\))?"
    r"(?:\s*\|\s*default\s*\([^()]*\))?\s*$")
_OPEN_PAREN = re.compile(r"\s*\(")
_FUNCTION = re.compile(r"(?<![\w.|])(float|int|as_timestamp|strptime)\s*\(")
# Positional arguments before a function's default: strptime(string, format, default)
# (core helpers/template/extensions/datetime.py:225-232, a global only: :53-57).
_FUNCTION_DEFAULT_AT = {"strptime": 2}


def _args(masked: str, open_at: int) -> list[str] | None:
    """The top-level arguments of the call whose `(` is at `open_at`, or None if unclosed."""
    depth, start, out = 0, open_at + 1, []
    for k in range(open_at, len(masked)):
        c = masked[k]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                out.append(masked[start:k])
                return [a.strip() for a in out if a.strip()]
        elif c == "," and depth == 1:
            out.append(masked[start:k])
            start = k + 1
    return None


def _arg_spans(masked: str, open_at: int) -> list[tuple[int, int]]:
    """(start, end) of each top-level argument of the call whose `(` is at `open_at`."""
    depth, start, out = 0, open_at + 1, []
    for k in range(open_at, len(masked)):
        c = masked[k]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                out.append((start, k))
                break
        elif c == "," and depth == 1:
            out.append((start, k))
            start = k + 1
    return [(x, y) for x, y in out if masked[x:y].strip()]


def _has_default(args: list[str], positional_before: int) -> bool:
    """A default is given by keyword, or by a positional argument after `positional_before`
    others (a filter's value is not in its own argument list; a function's is)."""
    if any(re.match(r"default\s*=", a) for a in args):
        return True
    positional = [a for a in args if not re.match(r"[a-z_]+\s*=", a)]
    return len(positional) > positional_before


# T102 flags a conversion only when its value is read from state, directly or through `{% set %}`
# (same macro, or the file outside any macro). A literal, an arithmetic result or a value already
# converted with a default is a number and is skipped. Anything else (a macro parameter, a loop
# variable, a namespace value, another macro's output) has an origin T102 cannot see: skipped too,
# and listed as a known gap. Precision first.
# `.state` / `.attributes` count only on a state object: `states.d.o`, `trigger.to_state`, `from_state`, `this`
# (a namespace attribute called `state` is not a read).
_STATE_READ = re.compile(
    r"(?<![\w.])(?:states\s*\(|states\.\w+\.\w+\b(?!\s*\.\s*(?:last_changed|last_updated|last_reported)\b)|state_attr\s*\()"
    r"|(?:\b\w*_state|(?<![\w.])this)\.(?:state|attributes)\b"
)
# A test that makes the conversion safe: HA's has_value() and is_number(), Jinja's `is number`, or the
# value compared against the missing states (`not in ['unavailable', 'unknown']`).
_COMPARE = re.compile(r"==|!=|<=|>=|<|>|\bin\b|\bis\b|\bnot\b|\band\b|\bor\b")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_NUMERIC_END = re.compile(
    r"\|\s*(?:float|int)\s*\((?!\s*\))[^()]*\)\s*$|\|\s*(?:round|as_timestamp|length|count|abs|sum|max|min)\s*(?:\([^()]*\))?(?:\s*\|\s*default\s*\([^()]*\))?\s*$"
)
_NAME = re.compile(r"[A-Za-z_]\w*")
_SET = re.compile(r"[-+]?\s*set\s+([A-Za-z_]\w*)\s*=\s*(.*?)\s*[-+]?\s*$", re.DOTALL)
_MACRO_OPEN = re.compile(r"[-+]?\s*macro\b")
_MACRO_CLOSE = re.compile(r"-?\s*endmacro\b")
STATE, NUMERIC, UNKNOWN = "state", "numeric", "unknown"


def _operand_before(s: str, bar: int) -> int:
    """The expression a filter at `s[bar] == '|'` applies to: the primary before it with its
    calls, subscripts and earlier filters (`a + b | int` converts `b`)."""
    i = bar - 1
    while True:
        while i >= 0 and s[i].isspace():
            i -= 1
        while i >= 0:
            c = s[i]
            if c in ")]":
                depth, opener = 0, "(" if c == ")" else "["
                while i >= 0:
                    if s[i] in ")]":
                        depth += 1
                    elif s[i] in "([":
                        depth -= 1
                        if depth == 0:
                            break
                    i -= 1
                i -= 1
                del opener
                continue
            if c in "'\"":
                i = s.rfind(c, 0, i) - 1
                continue
            if c.isalnum() or c in "_.":
                i -= 1
                continue
            break
        j = i
        while j >= 0 and s[j].isspace():
            j -= 1
        if j >= 0 and s[j] == "|":
            i = j - 1
            continue
        return i + 1  # where the operand starts; it runs to `bar`


def _top_level_arithmetic(e: str) -> bool:
    depth = 0
    for k, c in enumerate(e):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif depth == 0 and c in "+-*/%" and k > 0 and e[:k].strip():
            return True
    return False


def _top_level(e: str, pattern) -> bool:
    """Whether `pattern` matches outside any brackets: a comparison there makes `e` a boolean."""
    depth, flat = 0, []
    for c in e:
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        flat.append(c if depth == 0 else " ")
    return bool(pattern.search("".join(flat)))


def _unwrap(e: str) -> str:
    while e.startswith("(") and e.endswith(")"):
        args = _args(e, 0)
        if args is None or len(e) != _close(e) + 1:
            break
        e = e[1:-1].strip()
    return e


def _close(e: str) -> int:
    depth = 0
    for k, c in enumerate(e):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return k
    return -1


def _reads_as_number(e: str) -> bool:
    """A number or a boolean, by how `e` looks from outside."""
    return bool(_NUMBER.fullmatch(e) or _NUMERIC_END.search(e) or _top_level_arithmetic(e) or _top_level(e, _COMPARE))


def _classify(e: str, sets: list, at: int, depth: int = 0) -> tuple[str, str, tuple, tuple]:
    """(STATE / NUMERIC / UNKNOWN, the state read, the set names passed through, the original text
    of those sets' values)."""
    e = _unwrap(e.strip())
    if depth > 10 or not e:
        return UNKNOWN, "", (), ()
    if _reads_as_number(e):
        # `states('sensor.a') if mode == 'x' else states('sensor.b')`: the `==` is the condition's, not the value's
        for value, _held, _ruled_out, tests in _value_branches(e):
            if tests and _STATE_READ.search(_mask_strings(value)) and not _STATE_OBJECT.fullmatch(value):
                found = _classify(value, sets, at, depth + 1)
                if found[0] == STATE:
                    return found
        return NUMERIC, "", (), ()
    if re.fullmatch(r"(float|int|as_timestamp|strptime)\s*\((.*)\)", e, re.DOTALL) and _args(e, e.index("(")) is not None:
        return NUMERIC, "", (), ()  # a number, or the call raised: without a default it is reported itself
    m = _STATE_READ.search(e)
    if m:
        # `trigger.event.data.new_state.state`: keep the path, so the reader can tell it from a local set
        path = re.search(r"(?<![\w.])(?:\w+\.)+$", e[: m.start()]) if not m.group(0).startswith("states") else None
        read = (path.group(0) if path else "") + m.group(0).rstrip("( ")
        return STATE, read + ("(...)" if m.group(0).rstrip().endswith("(") else ""), (), ()
    tailed = _NAME_TAIL.fullmatch(e)
    if _NAME.fullmatch(e) or tailed:
        name = tailed.group(1) if tailed else e
        path_at = _path(sets, at)
        memo = sets.memo if hasattr(sets, "memo") else {}
        for _name, expr, offset, path, raw in sets.before(name, at):
            if any(frame[2] in ("for", "with") and frame not in path_at for frame in path):
                continue  # a set inside a {% for %} or {% with %} does not leak out of it (Jinja scoping)
            if offset not in memo:  # a set's own origin never changes: classify it once
                memo[offset] = _classify(expr, sets, offset, depth + 1)
            kind, read, via, raws = memo[offset]
            if tailed:
                if _norm_tail(tailed.group(2)) == ".state" and _holds_state_object(raw, raws):
                    origin = (raw, *raws)  # a state object's own state, however many variables it passed through
                    held = _unwrap(origin[-1].strip())
                    return STATE, (f"({held})" if "|" in _flat(_mask_strings(held)) else held) + ".state", (name, *via), origin
                # A sub-item of a variable (`f['t']`) is read from state only if the variable holds one attribute
                # (or a sub-item of it), so the sub-item is a value the attribute's own guards do not cover.
                if kind == STATE and _attr_value((raw, *raws)[-1]):
                    return kind, read, (name, *via), (raw, *raws)
                if kind == STATE or path == path_at[: len(path)]:
                    return UNKNOWN, "", (), ()
                continue
            if kind == STATE:
                return kind, read, (e, *via), (raw, *raws)
            if path == path_at[: len(path)]:
                return kind, read, (e, *via), (raw, *raws)  # it runs whenever the use does: earlier sets are overwritten
            # a set in a branch the use is not inside: an earlier set may still be what reaches the use
    return UNKNOWN, "", (), ()


def _bisect_offsets(found, at):
    lo, hi = 0, len(found)
    while lo < hi:
        mid = (lo + hi) // 2
        if found[mid][2] < at:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _path(sets, at):
    return sets.paths_at(at) if hasattr(sets, "paths_at") else ()


# Guards. A guard protects only what it names: an entity id, or a variable. It must be positive:
# `has_value(x)`, `is_number(x)`, `x is number`, `x not in [... 'unavailable' / 'unknown' ...]`,
# `x != 'unavailable'`. A guard counts where Jinja only runs the conversion after it passes: the
# branch of an `{% if %}`/`{% elif %}` whose test it is in, the left side of an inline `A if TEST else B`,
# or later in the same `and` chain (`and` short-circuits).
_ID_IN = re.compile(r"(['\"])([a-z0-9_]+\.[a-z0-9_]+)\1|(?<![\w.])states\.([a-z0-9_]+)\.([a-z0-9_]+)", re.IGNORECASE)
_VAR_ID = re.compile(r"(?<![\w.])(?:states|is_state|has_value)\s*\(\s*([A-Za-z_]\w*)\s*[,)]")
# `states(s.entity_id)`, `has_value(s.entity_id)`: the state of the state object `s`, read by its id
_OWN_ID = re.compile(r"(?<![\w.])(?:states|is_state|has_value)\s*\(\s*([A-Za-z_]\w*)\s*\.\s*entity_id\s*[,)]")
_GUARD_CALL = re.compile(r"(?<![\w.])(has_value|is_number)\s*\(")
# A subject takes sub-item access (`f['t'] is number`) only where a missing key, which is Undefined, makes the test
# false. `f['t'] not in [...]` and `f.t != 'unavailable'` are true for it, so those two take a subject without one.
_SUBJECT_ONLY = r"([A-Za-z_][\w.]*(?:\([^()]*\))?)"
_SUBJECT = _SUBJECT_ONLY[:-1] + r"(?:\s*\[[^\[\]]*\]|\s*\.\s*\w+(?:\s*\([^()]*\))?)*)"
_IS_NUMBER = re.compile(_SUBJECT + r"\s+is\s+number\b")
_GUARD_FILTER = re.compile(r"(?:(['\"])([a-z0-9_]+\.[a-z0-9_]+)\1|" + _SUBJECT + r")\s*\|\s*(is_number|has_value)\b",
                           re.IGNORECASE)  # `x | is_number`, `'sensor.a' | has_value`: HA's filter forms
_NOT_IN = re.compile(_SUBJECT_ONLY + r"\s+not\s+in\s*\[([^\]]*)\]")
_NOT_EQ = re.compile(_SUBJECT_ONLY + r"\s*!=\s*(['\"])(?:unavailable|unknown)\2")
# `state_attr(x, 'a') is not none` and `!= none`: an attribute is None when it is missing, so this guards it. A
# state is never None (`states(x)` is 'unknown'), so `states(x) is not none` is always true and guards nothing.
# Only `state_attr(...)`: a missing attribute is none there. Through `states.x.y.attributes.z` it is undefined, which
# `is not none` passes (#20), so that path is not matched and guards nothing.
_ATTR = r"state_attr\s*\([^()]*\)"
# Case matters: Jinja's only test is `none` (`is not None` raises "No test named 'None'"), `None` is a literal
# (`!= None` works), and `NONE` is an undefined name, so `!= NONE` is always true.
_NOT_NONE = re.compile(r"(?<![\w.])(" + _ATTR + r"|[A-Za-z_]\w*)\s*(?:is\s+not\s+none|!=\s*(?:none|None))\b")
_ATTR_ID = re.compile(
    r"state_attr\s*\(\s*(['\"])(?P<ai>[a-z0-9_]+\.[a-z0-9_]+)\1\s*,\s*(['\"])(?P<an>\w+)\3"
    r"|states\.(?P<di>[a-z0-9_]+\.[a-z0-9_]+)\.attributes\.(?P<dn>\w+)"
    r"|state_attr\s*\(\s*(?P<vi>[A-Za-z_]\w*)\s*,\s*(?P<vn>[^(),]+?)\s*\)",
    re.IGNORECASE,
)
# A variable followed by sub-item access: `f['t']`, `f.t`, `f.get('t')`.
_NAME_TAIL = re.compile(r"([A-Za-z_]\w*)((?:\s*\[[^\[\]]*\]|\s*\.\s*\w+(?:\s*\([^()]*\))?)+)")
_INLINE_IF = re.compile(r"\bif\b(?P<test>.*?)\belse\b", re.DOTALL)
_BREAK = re.compile(r"\b(?:or|if|elif|else)\b")
_AND = re.compile(r"\band\b")
_SET_HEAD = re.compile(r"\s*[-+]?\s*(?:set|with)\s+[\w.]+(?:\s*,\s*[\w.]+)*\s*=(?!=)")
_ASSIGN = re.compile(r"\s*[\w.]+\s*=(?!=)")  # `b = ` after a comma in `{% set a, b = ... %}` / `{% with a = 1, b = ... %}`
_ASSIGNING = re.compile(r"\s*[-+]?\s*(?:set|with)\b")
# What makes `(` a call's bracket: a name (not a keyword such as `and`) or a closing bracket before it.
_CALLEE = re.compile(r"(?:(?<![\w.])(?!(?:and|or|not|if|else|in|is)\b)[A-Za-z_][\w.]*|[)\]])\s*$")


_DICT_METHODS = frozenset(n for n in dir(dict) if not n.startswith("_"))


def _tail_end(expr: str, end: int) -> int:
    """Where the sub-item access (`['t']`, `.t`, `.get('t')`) that starts at `end` stops."""
    while True:
        j = end
        while j < len(expr) and expr[j].isspace():
            j += 1
        if expr.startswith("[", j):
            k = _close(expr[j:])
            if k < 0:
                return end
            j += k + 1
        elif expr.startswith(".", j):
            name = re.compile(r"\.\s*\w+").match(expr, j)
            if not name:
                return end
            j = name.end()
            if expr.startswith("(", j):
                k = _close(expr[j:])
                if k < 0:
                    return end
                j += k + 1
        else:
            return end
        end = j


def _norm_tail(tail: str) -> str:
    """Sub-item access with spaces dropped and one spelling per item: `['t']`, `.get('t')` and `.t` are the
    same item, except where `.t` would read as a dict method (`d.items` is the method, `d['items']` the key)."""
    tail = re.sub(r"\s+", "", tail).replace('"', "'")
    tail = re.sub(r"\.get\(('[A-Za-z_]\w*')\)", r"[\1]", tail)
    return re.sub(r"\[('[A-Za-z_]\w*')\]",
                  lambda t: t.group(0) if t.group(1)[1:-1] in _DICT_METHODS else "." + t.group(1)[1:-1], tail)


def _attr_tail(expr: str, m) -> tuple[int, int, str]:
    """For an attribute read matched by `_ATTR_ID` or `_AV_KEY`: where the read itself ends, where the sub-item
    access after it ends, and that access (`.t` for `['t']`, `.t` or `.get('t')`), or "" if the read stands alone.
    Something with a tail is a value derived from the attribute, not the attribute."""
    attr_end = m.end()
    if m.group("ai"):
        close = re.compile(r"\s*\)").match(expr, attr_end)
        attr_end = close.end() if close else attr_end
    end = _tail_end(expr, attr_end)
    return attr_end, end, _norm_tail(expr[attr_end:end])


def _attr_value(raw: str) -> bool:
    """Whether `raw` is one attribute of one entity, possibly with sub-item access, and nothing else."""
    raw = _unwrap(raw.strip())
    m = _ATTR_ID.match(raw)
    return bool(m) and not raw[_attr_tail(raw, m)[1]:].strip()


def _tail_of(raw: str) -> str:
    """The sub-item access in `f['t']`, normalised; "" for anything that is not a variable with a tail."""
    m = _NAME_TAIL.fullmatch(_unwrap(raw.strip()))
    return _norm_tail(m.group(2)) if m else ""


def _keys(expr: str) -> set[str]:
    """What an expression is about, for matching a guard to a read. `e:<id>` is an entity's state, and `n:<name>` a
    variable (or the entity whose id it holds, in `states(x)`). An attribute is `a:<id>:<attr>`, and a value
    derived from it (`state_attr(x, 'a')['t']`) is `x:<id>:<attr>:<tail>`; a variable's sub-item is
    `nx:<name>:<tail>`. Each is matched only by the same key: a guard on the state does not cover an attribute,
    a guard on an attribute does not cover another, nor the state, nor a value derived from it."""
    out, spans = set(), []
    for m in _ATTR_ID.finditer(expr):  # one attribute of an entity: what `x is not none` guards
        if m.group("vi"):  # the id is in a variable: key it by the variable and the attribute as written
            ident, attr = m.group("vi"), re.sub(r"\s+", "", m.group("vn")).replace('"', "'")
        else:
            ident, attr = (m.group("ai") or m.group("di")).lower(), m.group("an") or m.group("dn")
        end, _tail_stop, tail = _attr_tail(expr, m)
        out.add(f"x:{ident}:{attr}:{tail}" if tail else f"a:{ident}:{attr}")
        spans.append((m.start(), end))
    masked = _mask_strings(expr)
    expanded = [(m.end(), m.end() - 1 + _close(masked[m.end() - 1 :])) for m in _EXPAND_CALL.finditer(masked)]
    for m in _ID_IN.finditer(expr):
        if not any(lo <= m.start() < hi for lo, hi in spans):
            ident = (m.group(2) or f"{m.group(3)}.{m.group(4)}").lower()
            # its own key, so `has_value('group.x')` does not guard `expand('group.x') | first` (#28)
            members = ident.startswith(("group.", "zone.")) and any(lo <= m.start() < hi for lo, hi in expanded)
            out.add(("e:expand:" if members else "e:") + ident)
    if _NAME.fullmatch(expr.strip()):
        out.add("n:" + expr.strip())
    named = _NAME_TAIL.fullmatch(expr.strip())
    if named:
        out.add(f"nx:{named.group(1)}:{_norm_tail(named.group(2))}")
    for m in _VAR_ID.finditer(expr):  # `states(x)`: the entity id is in variable x
        out.add("n:" + m.group(1))
    for m in _OWN_ID.finditer(expr):  # `states(s.entity_id)`: the state of `s`
        out.add(f"nx:{m.group(1)}:.state")
    return out


# An entity id written as a literal, as `{% set x = ... %}` may spell it: `'sensor.a'`, `('sensor.a')`, `'sensor.a' | lower`.
_LITERAL_ID = re.compile(r"(['\"])([a-z0-9_]+\.[a-z0-9_]+)\1(?:\s*\|\s*lower\b(?:\s*\(\s*\))?)?", re.IGNORECASE)


def _id_held(var: str, sets, at: int) -> str:
    """The entity id the variable `var` holds at `at`, when it was set from a literal id; else ""."""
    raws = _classify(var, sets, at)[3]
    literal = _LITERAL_ID.fullmatch(_unwrap(raws[-1].strip())) if raws else None
    return literal.group(2).lower() if literal else ""


def _literal_id(key: str, sets, at: int) -> set[str]:
    """A guard on an attribute of an id held in a variable (`a:x:'v'`), as the same attribute of the literal id
    when `{% set x = 'sensor.a' %}`, so it covers a read written with the literal."""
    kind, _, rest = key.partition(":")
    if kind not in ("a", "x") or "." in rest.split(":", 1)[0]:
        return set()
    ident, *more = rest.split(":", 2 if kind == "x" else 1)
    literal = _id_held(ident, sets, at)
    if not literal:
        return set()
    attr = re.fullmatch(r"'(\w+)'", more[0])
    return {":".join([kind, literal, attr.group(1) if attr else more[0], *more[1:]])} if attr else set()


def _chain_tail(operand_raw: str, raws: tuple) -> str:
    """The sub-item access a value read through variables carries over its origin: `g | float` after
    `set g = f['t']` and `set f = state_attr(...)` is `.t` of the attribute."""
    return "".join(_tail_of(r) for r in reversed((operand_raw, *raws[:-1]))) if raws else ""


def _value_keys(operand_raw: str, via: tuple, raws: tuple) -> set[str]:
    """`_keys` of a value read through variables (`via`, set from `raws`, the last being its origin): the origin
    with the sub-item access the variables add, and each variable by the value it holds at that point."""
    if not raws:
        return _keys(operand_raw)
    out, over = set(), _tail_of(operand_raw)  # `over`: the sub-item access the read applies to the variable's value
    for k, name in enumerate(via):
        out.add(f"nx:{name}:{over}" if over else f"n:{name}")
        over = (_tail_of(raws[k]) if k < len(raws) - 1 else "") + over
    total = over
    return out | _keys(raws[-1] + total)


def _trim(raw: str) -> str:
    """A test without the whitespace control (`{{- ... -}}`, `{% if ... +%}`) a tag may carry at its edges."""
    return raw.strip().strip("-+ \t\r\n")


def _test_guards(raw: str) -> set[str]:
    """Subjects a test guards. Joined by `or`, only what every side guards; joined by `and`, what any
    side guards; `not (...)` guards nothing."""
    raw = _trim(raw)
    masked = _mask_strings(raw)
    flat = _flat(masked)
    for word in ("or", "and"):
        cuts = [m.span() for m in re.finditer(rf"\b{word}\b", flat)]
        if cuts:
            bounds = [0, *[x for span in cuts for x in span], len(raw)]
            parts = [_test_guards(raw[bounds[k] : bounds[k + 1]]) for k in range(0, len(bounds), 2)]
            return set.intersection(*parts) if word == "or" else set().union(*parts)
    part, m = raw.strip(), masked.strip()
    if re.match(r"not\b", m):
        return set()
    if m.startswith("("):  # `(G)`, or `(G) == true`: a grouping around the guard
        k = _close(m)
        if k > 0 and _TRUE_AFTER.fullmatch(m, k + 1):
            return _test_guards(part[1:k])
    return _guard_subjects(part)


# What an availability template tests, per entity and attribute: `av:<id>` for its state, `av:<id>:<attr>`
# for one attribute. A test on the state does not guard an attribute, nor one attribute another.
_AV_KEY = re.compile(
    r"state_attr\s*\(\s*(['\"])(?P<ai>[a-z0-9_]+\.[a-z0-9_]+)\1\s*,\s*(['\"])(?P<an>\w+)\3"
    r"|states\.(?P<di>[a-z0-9_]+\.[a-z0-9_]+)\.attributes\.(?P<dn>\w+)"
    r"|(?:states|has_value|is_state)\s*\(\s*(['\"])(?P<si>[a-z0-9_]+\.[a-z0-9_]+)\7"
    r"|(['\"])(?P<fi>[a-z0-9_]+\.[a-z0-9_]+)\9\s*\|\s*has_value"
    r"|states\.(?P<oi>[a-z0-9_]+\.[a-z0-9_]+)\.state\b",
    re.IGNORECASE,
)


def avail_keys(expr: str) -> set[str]:
    out = set()
    for m in _AV_KEY.finditer(expr):
        if m.group("ai") or m.group("di"):
            ident, attr = (m.group("ai") or m.group("di")).lower(), m.group("an") or m.group("dn")
            tail = _attr_tail(expr, m)[2]
            out.add(f"avx:{ident}:{attr}:{tail}" if tail else f"av:{ident}:{attr}")
        else:
            out.add("av:" + (m.group("si") or m.group("fi") or m.group("oi")).lower())
    return out


def avail_guards(raw: str) -> set[str]:
    """`avail_keys` a test guards, joined as `_test_guards` joins them: `or` keeps what every side guards."""
    raw = _trim(raw)
    masked = _mask_strings(raw)
    flat = _flat(masked)
    for word in ("or", "and"):
        cuts = [m.span() for m in re.finditer(rf"\b{word}\b", flat)]
        if cuts:
            bounds = [0, *[x for span in cuts for x in span], len(raw)]
            parts = [avail_guards(raw[bounds[k] : bounds[k + 1]]) for k in range(0, len(bounds), 2)]
            return set.intersection(*parts) if word == "or" else set().union(*parts)
    part, m = raw.strip(), masked.strip()
    if m.startswith("(") and m.endswith(")") and _flat(m).count("(") == 1:
        return avail_guards(part[1:-1])
    entities = _test_guards(part)

    def covered(k):  # a derived value (`avx:`) only by a guard on that same value
        if k.startswith("avx:"):
            return "x:" + k[4:] in entities
        return "a:" + k[3:] in entities if k.count(":") == 2 else "e:" + k.split(":")[1] in entities

    return {k for k in avail_keys(part) if covered(k)}


def _false_guards(raw: str) -> set[str]:
    """Subjects guarded once a test is known to be false, which is when a later `elif`/`else` runs.
    `not G` false means G holds; `A or B` false means both are false; `A and B` false means only that one
    of them is, so it guards what every side guards when false."""
    raw = _trim(raw)
    masked = _mask_strings(raw)
    flat = _flat(masked)
    for word in ("or", "and"):
        cuts = [m.span() for m in re.finditer(rf"\b{word}\b", flat)]
        if cuts:
            bounds = [0, *[x for span in cuts for x in span], len(raw)]
            parts = [_false_guards(raw[bounds[k] : bounds[k + 1]]) for k in range(0, len(bounds), 2)]
            return set().union(*parts) if word == "or" else set.intersection(*parts)
    part, m = raw.strip(), masked.strip()
    if m.startswith("(") and m.endswith(")") and _flat(m).count("(") == 1:
        return _false_guards(part[1:-1])
    lead = re.match(r"not\b", m)
    if lead:
        return _test_guards(part[lead.end() :])
    # `x == 'unavailable'` false is `x != 'unavailable'`; `x in [...]` false is `x not in [...]`
    # (a `not in` test false means x IS in the list: no guard)
    flipped = re.sub(r"==", "!=", part, count=1) if _flat(m).count("==") == 1 else \
        re.sub(r"\bis\s+none\b", "is not none", part, count=1) \
        if len(re.findall(r"\bis\s+none\b", _flat(m))) == 1 else \
        re.sub(r"(?<!not)\s+in\b", " not in", part, count=1) \
        if len(re.findall(r"\bin\b", _flat(m))) == 1 and not re.search(r"\bnot\s+in\b", m) else None
    return _test_guards(flipped) if flipped and flipped != part else set()


# What may follow a guard and still leave it the whole test: nothing, or a comparison that keeps it true.
_TRUE_AFTER = re.compile(r"\s*(?:==\s*(?:true|True)\b|is\s+(?:sameas\s+)?true\b|!=\s*(?:false|False)\b|is\s+not\s+(?:sameas\s+)?false\b)?\s*")


_GET_LAST = re.compile(r"\.\s*get\s*\([^()]*\)\s*$")
# What a state object's own `.state` is: `trigger.to_state.state`, `trigger.from_state.state`, `this.state`,
# `trigger.event.data.new_state.state`, `states.x.y.state`. Never after `.attributes` (that is a key of the
# attributes). A bare variable's `.state` (`new_state.state`) is decided where its origin is known, see
# `_deferred_state`. T102 assumes the entity exists (R301 checks it), so `states.x.y.state` is always there.
_STATE_OBJECT = re.compile(
    r"trigger\.(?:to_state|from_state)|trigger\.event\.data\.(?:new|old)_state|this|states\.\w+\.\w+"
    r"|states\[\s*(['\"])[a-z0-9_]+\.[a-z0-9_]+\1\s*\]")
_STATE_OBJECT_STATE = re.compile("(?:" + _STATE_OBJECT.pattern + r")\.state")
# What `.get('t')` may be called on without raising: a variable, `state_attr(...)` or an `.attributes` mapping.
_GET_BASE = re.compile(r"[A-Za-z_]\w*|state_attr\s*\([^()]*\)|(?:\w+\.)*attributes")


def _own_state(key: str) -> bool:
    """Whether the `nx:` key `nx:<name>:<tail>` is the `.state` of a state object."""
    _, name, tail = key.split(":", 2)
    return bool(_STATE_OBJECT_STATE.fullmatch(name + tail))


_EXPAND_ONE = re.compile(r"expand\s*\(")
_EXPAND_CALL = re.compile(r"(?<![\w.])expand\s*\(")
_PICK_ONE = re.compile(r"\s*(?:\|\s*(?:first|last)\b|\[\s*-?\d+\s*\])\s*")
_DOMAIN = re.compile(r"states\.(\w+)(?![\w.(\[])")  # `states.sensor`: every state of a domain, not `states.sensor.x`
# What may follow `expand(...)` or `states.<domain>` in a `{% for %}` and leave a sequence of state objects. A
# `selectattr` / `rejectattr` on `state` keeps only some states (`selectattr('state', 'is_number')` is a guard), so
# it is accepted only on another attribute (`entity_id`, `attributes.x`, `domain`).
_NOT_A_STATE = ("unknown", "unavailable", "none", "None", "")  # `is_state` values that a missing state may have


def _keeps_entities_with_a_state(args: list[str], reject: bool) -> bool:
    """The test of `selectattr('entity_id', TEST, ...)` or `rejectattr(...)` (`args`: TEST and what follows) keeps only entities
    that have a state. `selectattr`: `has_value`, `is_number`, or `is_state` with a string literal or a list of them, none of
    which a missing state may be. `rejectattr`: only `is_state` with a literal list (not a tuple) holding both `unknown` and `unavailable`.
    `is_state_attr`, a value that is not a literal and every other test keep some that have none."""
    test = re.fullmatch(r"(['\"])(\w+)\1", args[0]) if args else None
    if not test:
        return False
    if test.group(2) in ("has_value", "is_number"):
        return len(args) == 1 and not reject
    if test.group(2) != "is_state" or len(args) != 2:
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            value = ast.literal_eval(args[1])
    except Exception:
        return False
    values = list(value) if isinstance(value, list | tuple) else [value]
    if not all(isinstance(v, str) for v in values) or not values:
        return False
    if reject:
        # a list only: HA's `is_state` compares a tuple to the state as a whole, so `rejectattr` with one removes nothing
        return isinstance(value, list) and "unknown" in values and "unavailable" in values
    return all(v not in _NOT_A_STATE for v in values)


_SEQ_FILTER = re.compile(r"\s*\|\s*(selectattr|rejectattr|list|sort|reverse)\b")
_STATE_ITEM = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\s*\[\s*(['\"])state\2\s*\]")
_STATE_KEY = re.compile(r"([A-Za-z_]\w*)\s*\[\s*(['\"])state\2\s*\]")  # `s['state']`, the key `_mask_strings` blanked


def _is_state_object(raw: str) -> bool:
    """Whether `raw` is a state object: one named above, one element of `expand(...)` (`| first`, `| last`, `[0]`),
    or an inline `A if c else B` with a state object on both sides. Anything else it cannot prove is one."""
    raw = _unwrap(raw.strip())
    if _STATE_OBJECT.fullmatch(raw):
        return True
    m = _EXPAND_ONE.match(raw)
    if m:
        close = _close(raw[m.end() - 1 :])
        return close > 0 and _PICK_ONE.fullmatch(raw, m.end() + close) is not None
    m = _DOMAIN.match(raw)
    if m:
        return _PICK_ONE.fullmatch(raw, m.end()) is not None
    flat = _flat(_mask_strings(raw))
    cond = re.search(r"\sif\s", flat)
    other = re.search(r"\selse\s", flat)
    if cond and other and cond.start() < other.start():
        return _is_state_object(raw[: cond.start()]) and _is_state_object(raw[other.end() :])
    return False


def _object_branches(raw: str) -> list[str]:
    """The state objects an `A if c else B` may hold, each branch on its own; any other value is one."""
    raw = _unwrap(raw.strip())
    flat = _flat(_mask_strings(raw))
    cond = re.search(r"\sif\s", flat)
    other = re.search(r"\selse\s", flat)
    if cond and other and cond.start() < other.start():
        return _object_branches(raw[: cond.start()]) + _object_branches(raw[other.end() :])
    return [raw]


def _state_sequence(masked: str, raw: str) -> str:
    """For the iterable of a `{% for x in ... %}`: `expand(...) | first` or `states.<domain> | first` (what `x` holds,
    named as one element of it) when every item is a state object, else "". Accepted: `expand(...)` and `states.<domain>`
    alone, or followed by `| list`, `| sort(...)`, `| reverse` and `| selectattr(...)` / `| rejectattr(...)` on an
    attribute other than `state`. Anything else is not proved a sequence of state objects: a variable, a `map`, a `select`,
    a loop with its own `if` or `recursive`, an `expand` of a filtered value."""
    s = masked.rstrip()  # `raw` is the same text, so offsets agree
    lead = len(s) - len(s.lstrip())
    m = _EXPAND_ONE.match(s, lead)
    if m:
        close = _close(s[m.end() - 1 :])
        if close < 0:
            return ""
        end, head = m.end() - 1 + close + 1, "expand(...)"
    else:
        m = _DOMAIN.match(s, lead)
        if not m:
            return ""
        end, head = m.end(), f"states.{m.group(1)}"
    while s[end:].strip():
        f = _SEQ_FILTER.match(s, end)
        if not f:
            return ""
        end = f.end()
        paren = _OPEN_PAREN.match(s, end)
        if paren:
            spans = _arg_spans(s, paren.end() - 1)
            if _args(s, paren.end() - 1) is None:
                return ""
            end = paren.end() - 1 + _close(s[paren.end() - 1 :]) + 1
        if f.group(1) in ("selectattr", "rejectattr"):
            key = re.fullmatch(r"(['\"])([\w.]+)\1", raw[spans[0][0] : spans[0][1]].strip()) if paren and spans else None
            if not key or key.group(2).split(".")[0] == "state":
                return ""
            if key.group(2) == "entity_id" and _keeps_entities_with_a_state(
                    [raw[lo:hi].strip() for lo, hi in spans[1:]], f.group(1) == "rejectattr"):
                return ""  # `selectattr('entity_id', 'has_value')` keeps only entities with a state: a guard
    return head + " | first"


def _holds_state_object(raw: str, raws: tuple) -> bool:
    """Whether a variable set from `raw` holds a state object: `raw` is one, or a variable that holds one (`raws`: what
    `raw` passed through, the last being its origin)."""
    chain = (raw, *raws)
    return _is_state_object(chain[-1]) and all(_NAME.fullmatch(_unwrap(r.strip())) for r in chain[:-1])


def _deferred_state(key: str) -> bool:
    """Whether the `nx:` key is `<variable>.state`, a bare name whose `.state` is a state object's or a key,
    depending on what the variable holds: a macro parameter or one set from `states.x.y` or `trigger.to_state` is a
    state object, one set from an attribute (`battery_state = state_attr(...)`) is a dict with maybe no key `state`.
    `_name_guards` decides, as `ds:<name>`."""
    _, name, tail = key.split(":", 2)
    return tail == ".state" and _NAME.fullmatch(name) is not None and not _own_state(key)


def _defer(keys: set[str]) -> set[str]:
    return {"ds:" + k.split(":", 2)[1] if k.startswith("nx:") and _deferred_state(k) else k for k in keys}


def _raises_when_missing(subject: str, keys: set[str]) -> bool:
    """Whether `subject` is a sub-item read that is Undefined when its key is missing: a variable's or an
    attribute's `['t']`, `.t`, or the path of a state object (`trigger.to_state.attributes.t`). HA's `is_number`
    is `float(value)`, which raises on Undefined, so `is_number(f['t'])` raises where `f['t'] is number` does not.
    `.get('t')` is none for a missing key, but only on a base that exists (`f.get('t')`, not `f['t'].get('u')`),
    and a state object's own `.state` is always there (a key named `state` of a dict is not)."""
    subject = _unwrap(subject.strip())
    last = _GET_LAST.search(subject)
    if last and _GET_BASE.fullmatch(subject[: last.start()].strip()):
        return False
    return any(k.startswith("x:") or (k.startswith("nx:") and not _own_state(k) and not _deferred_state(k)) for k in keys)


def _is_number_guard(subject: str) -> set[str]:
    """What `is_number(X)` and `X | is_number` guard. Not a sub-item that is Undefined for a missing key (#17), where
    it raises itself. A bare variable is `in:f`, resolved by `_name_guards`: the value it holds may be one."""
    subject = subject.strip()
    keys = _keys(subject)
    if _NAME.fullmatch(subject):
        return (keys - {"n:" + subject}) | {"in:" + subject}
    return set() if _raises_when_missing(subject, keys) else _defer(keys)


def _state_keys(subject: str, none: bool = False) -> set[str]:
    """What `X not in ['unknown', 'unavailable']` and `X != 'unavailable'` guard, from `_keys` of X. They guard
    X as a state: a missing attribute is none, a missing key is Undefined, and neither is in the list, so the test
    passes and `float` raises. A bare name `f` may hold an attribute, so it is `ns:f` (see `_name_guards`).
    A list with `none` in it (`none`: a missing attribute is none, so it is in the list) guards a `state_attr(...)`
    read as `is not none` does, and a variable holding one; not a key or a `states.x.y.attributes.z` path, which
    are Undefined when missing. On a whole state object they guard nothing: it is never equal to a string (#28)."""
    if _STATE_OBJECT.fullmatch(subject.strip()):
        return set()
    keys = _keys(subject)
    out = {k for k in keys if k.startswith("e:") or (k.startswith("nx:") and _own_state(k))}
    out |= _defer({k for k in keys if k.startswith("nx:") and _deferred_state(k)})
    subject = subject.strip()
    if none and subject.startswith("state_attr"):
        out |= {k for k in keys if k.startswith("a:")}
    if _NAME.fullmatch(subject):
        return out | {"ns:" + subject} | ({"nn:" + subject} if none else set())
    return out | {k for k in keys if k.startswith("n:")}


# `X | regex_match(P)`, `X | regex_search(P)`, `X is match(P)`, `X is search(P)`, with `| string`, `| lower` or `| trim` after X.
_REGEX_TEST = re.compile(_SUBJECT + r"((?:\s*\|\s*(?:string|lower|trim)(?:\s*\(\s*\))?)*)"
                         r"\s*(?:\|\s*(regex_match|regex_search)|\s+is\s+(match|search))\s*(?=\()")
# What `X` may be for the pattern to have been checked on the right string: a state or one attribute read as it is (`states(x)`,
# `x.state`, `state_attr(...)`), or a variable holding one. Not `states.x.y` (a state object), `states(x)[3:]` or `.upper()`.
_REGEX_SUBJECT = re.compile(r"states\s*\([^()]*\)|state_attr\s*\([^()]*\)|[A-Za-z_]\w*(?:\s*\.\s*\w+)*\s*\.\s*state")
_REGEX_ORIGIN = re.compile("(?:" + _REGEX_SUBJECT.pattern + r")(?:\s*\|\s*(?:string|lower|trim)(?:\s*\(\s*\))?)*")
# A pattern that cannot match a missing state, read from its text and never run: it may start with `^` and a sign or spaces
# (`-?`, `\+?`, `[-+]?`, `\s*`), and then its first atom is a digit (`\d`, or a class of digits, `.`, `-`, `+` and `,` with a
# digit in it) that must match at least once (no `?`, `*`, `{0` or `{,` after it). Whatever it matches holds one of those characters,
# which 'unknown', 'unavailable', 'None', 'none' and '' do not. No `|`: an alternative could match anything.
_DIGIT_CLASS = r"\[(?=[^\]]*(?:[0-9]|\\d))(?:[0-9]-[0-9]|\\d|[0-9]|\\[.+\-,]|[.+,\-])+\]"
_NUMERIC_START = re.compile(r"(\^)?(?:-\?|\\\+\?|\[-\+\]\?|\[\+-\]\?|\\s\*)*(?:\\d|" + _DIGIT_CLASS + r")(?!\?|\*|\{0|\{,)")


def _numeric_start(pattern: str, search: bool) -> bool:
    """Whether `pattern` starts with a digit (see `_NUMERIC_START`), so it cannot match a missing state. `re.match` anchors at
    the start; `re.search` needs the `^`."""
    start = _NUMERIC_START.match(pattern)
    return bool(start) and "|" not in pattern and (bool(start.group(1)) or not search)


def _regex_guard(raw: str, m, masked: str) -> set[str]:
    """What `X | regex_match(P)` (and `regex_search`, `is match(P)`, `is search(P)`) guards, when `P` is a string literal that
    starts with a digit (`_numeric_start`), so the test is false when the value is missing. HA's `regex_match` is
    `re.compile(find, flags).match(str(value))`, `regex_search` the same with `.search`, and the tests `match` and `search` are
    the same functions (core `helpers/template/extensions/regex.py`). The arguments are `(find, ignorecase=False)`; an
    `ignorecase` that is not `true` or `false`, a third argument and another keyword leave it unresolved, and then it is not a
    guard (case does not change a digit). The pattern is never compiled or run. A pattern such as `'^[0-9.]+$'` still lets
    '1.2.3' through: the same string-value risk as `x not in ['unknown', 'unavailable']`."""
    open_at = m.end()
    spans = _arg_spans(masked, open_at)
    if not spans or len(spans) > 2 or _args(masked, open_at) is None:
        return set()
    args = [raw[lo:hi].strip() for lo, hi in spans]
    if len(args) == 2:
        keyed = re.fullmatch(r"ignorecase\s*=\s*(.+)", args[1], re.DOTALL)
        if (keyed.group(1) if keyed else args[1]).strip() not in ("true", "True", "false", "False"):
            return set()
    subject = m.group(1).strip()
    if _NAME.fullmatch(subject):
        keys = {"rs:" + subject}  # a variable: a state object's `str()` is not its state (see `_name_guards`)
    elif _REGEX_SUBJECT.fullmatch(subject):
        keys = _state_keys(subject, True)
    else:
        return set()  # a whole state object, a slice, an index, a method call: not the state string the pattern was checked on
    if args[0][:1] not in ("'", '"'):
        return set()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            pattern = ast.literal_eval(args[0])  # only decodes the string literal
    except Exception:
        return set()
    search = (m.group(3) or m.group(4)) in ("regex_search", "search")
    if not isinstance(pattern, str) or not _numeric_start(pattern, search):
        return set()
    return keys


def _has_value_keys(subject: str) -> set[str]:
    """What `has_value(X)` and `X | has_value` guard: `_keys` of X, and for `s.entity_id` the state of `s`, when `s` is a
    state object (`ds:`, decided in `_name_guards`)."""
    keys = _keys(subject)
    own = re.fullmatch(r"([A-Za-z_]\w*)\s*\.\s*entity_id", subject.strip())
    for name in [own.group(1)] if own else [m.group(1) for m in _OWN_ID.finditer(subject)]:
        keys = (keys - {f"nx:{name}:.state"}) | {"ds:" + name}
    return keys


def _guard_subjects(raw: str) -> set[str]:
    """Subjects a test guards, when the test IS the guard. A guard inside a call (`iif(is_number(x), 0, 1)`), a
    list, a string, or compared to anything but true (`... == (1 == 2)`, `... is sameas false`) gates nothing."""
    raw, out = _STATE_ITEM.sub(r"\1.state", _trim(raw)), set()  # `s['state']` is `s.state`: one spelling for the patterns

    def whole(end):  # the guard runs to the end of the test, or to a comparison that keeps it true
        return _TRUE_AFTER.fullmatch(raw, end) is not None

    m = _GUARD_CALL.match(raw)
    if m:
        args = _args(raw, m.end() - 1)
        close = _group_edge(raw, m.end(), 1)
        if args and whole(close + 1):
            out |= _is_number_guard(args[0]) if m.group(1) == "is_number" else _has_value_keys(args[0])
    m = _IS_NUMBER.match(raw)
    if m and whole(m.end()):
        out |= _keys(m.group(1))
    m = _GUARD_FILTER.match(raw)
    if m and whole(m.end()):
        if m.group(2):
            out |= {"e:" + m.group(2).lower()}
        else:
            out |= _is_number_guard(m.group(3)) if m.group(4).lower() == "is_number" else _has_value_keys(m.group(3))
    m = _NOT_IN.match(raw)
    if m and whole(m.end()) and re.search(r"unavailable|unknown", m.group(2)):
        out |= _state_keys(m.group(1), bool(re.search(r"\b(?:none|None)\b", _mask_strings(m.group(2)))))
    m = _NOT_EQ.match(raw)
    if m and whole(m.end()):
        out |= _state_keys(m.group(1))
    m = _REGEX_TEST.match(raw)
    if m:
        close = _close(_mask_strings(raw)[m.end() :])
        if close > 0 and whole(m.end() + close + 1):
            out |= _regex_guard(raw, m, _mask_strings(raw))
    m = _NOT_NONE.match(raw)
    if m and whole(m.end()):
        if _NAME.fullmatch(m.group(1)):
            out.add("nn:" + m.group(1))  # a variable: it guards an attribute it holds (see `_name_guards`)
        else:
            out |= {k for k in _keys(m.group(1)) if k.startswith("a:")}
    return out


def _bare_state_attr(raw: str) -> bool:
    """Whether `raw` is one `state_attr(...)` read and nothing after it."""
    raw = _unwrap(raw.strip())
    m = _ATTR_ID.match(raw)
    return bool(m) and raw.startswith("state_attr") and raw[_attr_tail(raw, m)[0]:].strip() == ""


def _value_branches(raw: str, held: frozenset = frozenset(), ruled_out: tuple = (), tests: tuple = ()) -> list[tuple]:
    """Each value an inline `A if c else B` (`else` optional) may hold, as (value, what its own tests guard: c for A
    and c being false for B, what each condition that must be false for it would have guarded if true, the text of
    its conditions). Any other value is one branch with no conditions."""
    raw = _unwrap(raw.strip())
    flat = _flat(_mask_strings(raw))
    cond = re.search(r"\sif\s", flat)
    other = re.search(r"\selse\s", flat)
    if not cond or (other and other.start() < cond.start()):
        return [(raw, held, ruled_out, tests)]
    test = raw[cond.end() : other.start() if other else len(raw)]
    true = frozenset(_test_guards(test))
    out = _value_branches(raw[: cond.start()], held | true, ruled_out, (*tests, test))
    if other:
        out += _value_branches(raw[other.end() :], held | _false_guards(test), (*ruled_out, true), (*tests, test))
    return out


def _subjects(keys: set[str]) -> set[str]:
    """The entity ids and variable names that guard keys are about."""
    return {k.split(":", 1)[1].removeprefix("expand:").split(":", 1)[0] for k in keys}


def _behind(test: str, sets, at: int) -> set[str]:
    """Every entity id and variable name `test` rests on: its own, and those of each value its variables were set to,
    however many sets back (`set x = states(...)`, `set ok = x != 'unavailable'`, `if ok`)."""
    seen: set[str] = set()
    todo = [(test, at)]
    while todo:
        text, where = todo.pop()
        seen |= {(m.group(2) or f"{m.group(3)}.{m.group(4)}").lower() for m in _ID_IN.finditer(text)}
        for name in set(_NAME.findall(_mask_strings(text))) - seen:
            seen.add(name)
            if hasattr(sets, "before"):
                todo += [(raw, offset) for _name, _expr, offset, _path, raw in sets.before(name, where)]
    return seen


def _name_guards(guards: set[str], keys: set[str], sets, at: int) -> set[str]:
    """Resolve the guards on a bare variable, which depend on what it holds. `f not in [...]` and `f != '...'`
    (`ns:f`) guard `f` when it holds a state, and not when it holds an attribute (a missing one is none, which is
    not in the list). `f is not none` (`nn:f`) is the opposite: a state is never none, an attribute is.
    `is_number(f)` (`in:f`) guards unless `f` was set from a sub-item that may be Undefined (`{% set f = d['t'] %}`),
    where it raises; `{% set f = d.get('t') %}` is none for a missing key, and stays a guard."""
    attribute = any(k.startswith("a:") for k in keys) and not any(k.startswith("x:") for k in keys)
    derived = any(k.startswith(("a:", "x:")) for k in keys)
    out = set(guards)
    for g in guards:
        if g.startswith("ns:") and not derived:
            origin = _classify(g[3:], sets, at)[3]
            if not (origin and _holds_state_object(origin[0], origin[1:])):  # `s not in [...]`: always true
                out.add("n:" + g[3:])
        elif g.startswith("nn:") and attribute:
            # Only a variable set, directly or through other variables, from one bare `state_attr(...)`: a filter or
            # `~` after it (`| replace(',', '.')`, `| string`) turns a missing attribute into the string 'None', and
            # `states.x.y.attributes.z` is undefined, not none, when missing.
            origin = _classify(g[3:], sets, at)[3]
            if origin and _bare_state_attr(origin[-1]) and all(_NAME.fullmatch(_unwrap(r.strip())) for r in origin[:-1]):
                out.add("n:" + g[3:])
        elif g.startswith("ds:"):
            origin = _classify(g[3:], sets, at)[3]
            # Only a macro parameter (no origin) or a variable that ends in a real state object has a `.state`; any
            # other origin (an attribute, `.attributes`, a filtered or defaulted value) is a mapping with maybe no key.
            if not origin or (_is_state_object(origin[-1])
                              and all(_NAME.fullmatch(_unwrap(r.strip())) for r in origin[:-1])):
                out.add(f"nx:{g[3:]}:.state")
        elif g.startswith("rs:"):
            origin = _classify(g[3:], sets, at)[3]
            # Only a variable set directly from a state read (a macro parameter has no origin and is left as it is): a
            # state object's `str()`, or a slice or `.upper()` of the state, is not the string the pattern was checked on.
            if not origin or (_REGEX_ORIGIN.fullmatch(_unwrap(origin[-1].strip()))
                              and all(_NAME.fullmatch(_unwrap(r.strip())) for r in origin[:-1])):
                out.add("n:" + g[3:])
        elif g.startswith("in:"):
            held = _classify(g[3:], sets, at)[3]
            if not any(_raises_when_missing(raw, _keys(raw)) for raw in held):
                out.add("n:" + g[3:])
    return out


def _guard_name(key: str) -> str:
    """The variable a guard key is about (`n:x`, `nx:x:.t`, `a:x:'v'`), or ""; a literal id or an entity is none."""
    kind, _, rest = key.partition(":")
    name = rest.split(":", 1)[0]
    return name if kind in ("n", "ns", "nn", "in", "rs", "ds", "nx", "a", "x") and _NAME.fullmatch(name) else ""


def _same_value(old: str, new: str) -> bool:
    """Whether `{% set x = new %}` after `{% set x = old %}` leaves `x` holding the same thing: the same literal
    entity id, or the same state object."""
    old, new = _unwrap(old.strip()), _unwrap(new.strip())
    a, b = _LITERAL_ID.fullmatch(old), _LITERAL_ID.fullmatch(new)
    if a and b:
        return a.group(2).lower() == b.group(2).lower()
    return _is_state_object(old) and re.sub(r"\s+", "", old) == re.sub(r"\s+", "", new)


_WITH = re.compile(r"\s*[-+]?\s*with\b\s*")
_FOR = re.compile(r"\s*[-+]?\s*for\s+(.+?)\s+in\s+(.+?)\s*[-+]?\s*$", re.DOTALL)
_BINDING = re.compile(r"\s*([A-Za-z_]\w*)\s*=(?!=)\s*")


def _with_bindings(masked: str) -> list[tuple[str, int, int]]:
    """(name, start, end) of each `name = value` of a `{% with %}` tag, offsets in `masked` (the tag's text, strings blanked)."""
    head = _WITH.match(masked)
    if not head:
        return []
    stop = len(re.sub(r"\s*[-+]?\s*$", "", masked))
    out, depth, start = [], 0, head.end()
    for k in range(head.end(), stop + 1):
        c = masked[k] if k < stop else ","
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            binding = _BINDING.match(masked, start, k)
            if binding:
                out.append((binding.group(1), binding.end(), k))
            start = k + 1
    return out


def _flat(s: str) -> str:
    """`s` with everything inside brackets blanked, so only its top level is matched."""
    depth, out = 0, []
    for c in s:
        if c in "([{":
            depth += 1
            out.append(c if depth == 1 else " ")
        elif c in ")]}":
            out.append(c if depth == 1 else " ")
            depth -= 1
        else:
            out.append(c if depth == 0 else " ")
    return "".join(out)


def _and_guard(block: str, masked: str, at: int) -> set[str]:
    """Subjects guarded by an `and` earlier in the same chain as the conversion at `at`. A grouping
    bracket (`a and (b | float > 3)`) does not change that, so the search continues outward through
    one; a call's bracket or a comma ends it."""
    out, lo, end = set(), max(0, at - 2000), at
    while True:
        depth, k = 0, end - 1
        while k >= lo:  # the start of this group: an unmatched bracket, or a top-level comma
            c = masked[k]
            if c in ")]}":
                depth += 1
            elif c in "([{":
                if depth == 0:
                    break
                depth -= 1
            elif c == "," and depth == 0:
                break
            k -= 1
        start = k + 1
        flat = _flat(masked[start:end])
        cut = 0
        # `{% set v = G and use %}`, `{% with v = G and use %}`, `{% set a, b = G and use, 1 %}`: the chain starts after `=`
        head = _SET_HEAD.match(flat) if start == 0 else None
        if not head and _ASSIGNING.match(block):
            head = _ASSIGN.match(flat)
        if head:
            cut = head.end()
        for m in _BREAK.finditer(flat):
            cut = m.end()
        last_and = None
        for m in _AND.finditer(flat, cut):
            last_and = m.start()
        if last_and is not None:
            out |= _test_guards(block[start + cut : start + last_and])
        out |= _not_or_guard(block[start:end], flat)
        grouping = k >= lo and masked[k] == "(" and not _CALLEE.search(masked[max(lo, k - 40) : k])
        if not grouping:
            return out  # a call's bracket or a comma: the chain ends here
        # An `or`/`if` at this level cancels only the guards to its left at this level:
        # `G and (A or B | float)` still runs only after G passes.
        end = k


def _not_or_guard(raw: str, flat: str) -> set[str]:
    """`not G or ... use`: the right side of an `or` runs only when the left is false, so a negated
    guard on the left guards like `G and ...`. Each `or`-joined part before the use counts when it is
    `not <guard>` with no `and` of its own (`not G and y or use` runs when y is false)."""
    begin = 0
    for m in re.finditer(r"\b(?:if|else)\b", flat):
        begin = m.end()
    ors = [m for m in re.finditer(r"\bor\b", flat) if m.start() >= begin]
    out, left = set(), begin
    for m in ors:
        part, part_flat = raw[left : m.start()], flat[left : m.start()]
        left = m.end()
        lead = re.match(r"\s*not\b", part_flat)
        if lead and not _AND.search(part_flat):
            out |= _test_guards(part[lead.end() :])
    return out


def _group_edge(masked: str, at: int, step: int) -> int:
    """From `at`, the edge of the expression group it sits in: walking left (step -1) or right (+1)
    until an unmatched bracket or a comma at the same depth, or the end of the block."""
    opens, closes = ("([{", ")]}") if step < 0 else (")]}", "([{")
    depth, k = 0, at
    while 0 <= k < len(masked):
        c = masked[k]
        if c in closes:
            depth += 1
        elif c in opens:
            if depth == 0:
                return k + 1 if step < 0 else k
            depth -= 1
        elif c == "," and depth == 0:
            return k + 1 if step < 0 else k
        k += step
    return 0 if step < 0 else len(masked)


def _inline_guards(block: str, masked: str) -> list[tuple[int, int, set]]:
    """`A if TEST else B`, or `A if TEST` (Jinja's else is optional): the span of `A` (from the start of
    its group to the `if`) and the subjects TEST guards. Not in an `{% if %}` / `{% elif %}` statement,
    whose test is a branch, handled by the path."""
    out = []
    if re.match(r"-?\s*(?:el)?if\b", block):
        return out
    for m in re.finditer(r"\bif\b", masked):
        end = _group_edge(masked, m.end(), 1)
        tail = masked[m.end() : end]
        word_else = re.search(r"\belse\b", _flat(tail)) if tail else None
        test_end = m.end() + (word_else.start() if word_else else len(tail))
        subjects = _test_guards(block[m.end() : test_end])
        if subjects:
            left = _group_edge(masked, m.start() - 1, -1)
            # `A if G1 else B if G2 else C` is `A if G1 else (B if G2 else C)`: G2 guards B only.
            prior = [left + k.end() for k in re.finditer(r"\b(?:if|else)\b", _flat(masked[left : m.start()]))]
            out.append((prior[-1] if prior else left, m.start(), subjects))
    return out


def _inline_subjects(spans, at) -> set[str]:
    out = set()
    for lo, hi, subjects in spans:
        if lo <= at < hi:
            out |= subjects
    return out


def scan_jinja(text: str, rel: str, outer: frozenset = frozenset()) -> tuple[list[Ref], list[Conversion]]:
    """`outer`: subjects guarded before the template renders at all (a template entity's availability)."""
    refs, conversions = [], []
    starts = [0] + [m.end() for m in re.finditer("\n", text)]

    def pos(offset):
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1, offset - starts[lo] + 1

    blocks, scope, scopes, outer_scopes = list(_blocks(text)), 0, [], []  # outer_scopes: the macros we are inside of
    # Each block's branch path: the enclosing if/for blocks, as (offset, branch number), and whether
    # an enclosing `if` test guards it.
    # stack: (offset, branch, kind, subjects the branch's test guards, subjects the earlier tests guard by being false)
    stack, paths, guarded, last_set = [], [], [], {}
    # marks[i] belongs to stack[i]: `dead` the names assigned since its test ran, so its guards on them no longer
    # hold (reset when an elif/else starts, for the earlier branch did not run); `accum` the names assigned in any of
    # its branches; `snap` what the frames outside it had when it opened; `scope` the macro it opened in.
    marks, blocks_open = [], []  # blocks_open: what the frames held when a call/with/filter block opened

    def revoke(names):  # a guard on a variable stops covering reads once the variable is assigned again
        for mk in marks:
            if mk["scope"] == scope:  # a macro's body is its own scope: Jinja does not leak a set out of it
                mk["dead"] |= names
                mk["accum"] |= names
                if "extra" in mk:
                    mk["xdead"] |= names

    def live(i):
        if marks[i]["scope"] != scope:  # a macro body runs wherever the macro is called: a guard outside it says nothing
            return set()
        return ({x for x in stack[i][3] if _guard_name(x) not in marks[i]["dead"]}
                | {x for x in marks[i].get("extra", ()) if _guard_name(x) not in marks[i]["xdead"]})

    for a, b in blocks:  # each block's scope: the macro it sits in, or 0 outside any
        inner = text[a:b].strip().lstrip("-+").strip()
        tag = text.startswith("{%", a - 2)  # a statement, not an expression or a name that is called `macro`
        if tag and _MACRO_OPEN.match(inner):
            outer_scopes.append(scope)
            scope = a
        word = inner.split(None, 1)[0] if inner else ""
        if stack and "jump" in marks[-1]:  # `{% if T %}{% continue %}{% endif %}`: is the body only a jump?
            jump = marks[-1]["jump"]
            if text[jump["pos"] : a - 2].strip() or not (tag and word in ("continue", "break", "endif")):
                jump["only"] = False
            jump["jumps"] |= tag and word in ("continue", "break")
            jump["pos"] = b + 2
        if (word in ("endif", "endfor") or (tag and word == "endwith")) and stack:
            stack.pop()
            mk = marks.pop()
            jump = mk.get("jump")
            if word == "endif" and jump and jump["only"] and jump["jumps"]:
                # the rest of the loop body runs only when the test was false: `{% if not is_number(s.state) %}{% continue %}`
                loops = [len(stack) - 1] if stack and stack[-1][2] == "for" and stack[-1][1] == 0 else []  # directly in the loop body
                if loops:  # (a loop variable's own guards are kept apart: entering the loop revokes guards on its names)
                    marks[loops[-1]].setdefault("xdead", set())
                    marks[loops[-1]]["extra"] = marks[loops[-1]].get("extra", set()) | _false_guards(jump["test"])
            for o, (dead, accum) in zip(marks, mk["snap"], strict=True):
                if word != "endif":  # a set or a loop variable does not leave the loop or `with` (Jinja scoping)
                    o["dead"], o["accum"] = set(dead), set(accum)
                elif o["scope"] == mk["scope"]:  # a set in any branch may have run; not out of a macro body
                    o["dead"] |= mk["accum"]
        if tag and re.match(r"end(?:call|with|filter)\b", inner) and blocks_open:
            # these blocks scope what is set inside them, as a loop does
            for o, (dead, accum) in zip(marks, blocks_open.pop(), strict=False):
                o["dead"], o["accum"] = set(dead), set(accum)
        elif tag and re.match(r"(?:call|with|filter)\b", inner):
            blocks_open.append([(set(mk["dead"]), set(mk["accum"])) for mk in marks])
        own = None
        if word in ("elif", "else") and stack:
            off, branch, kind, _g, false = stack[-1]
            marks[-1].pop("extra", None)  # a loop's `else` runs when the body never did: no skip came before it
            # the earlier branch did not run: what it assigned does not reach this one
            for o, (dead, _accum) in zip(marks[:-1], marks[-1]["snap"], strict=True):
                o["dead"] = set(dead)
            marks[-1]["dead"] = set()
            # the elif's own test runs while only the earlier tests are known false
            own = set().union(*(live(i) for i in range(len(stack) - 1))) | set(false)
            test = inner[4:].rstrip("- ") if word == "elif" else ""
            # A later branch runs only when every earlier test was false: `{% if not is_number(x) %}...
            # {% else %}{{ x | float }}` is guarded.
            stack[-1] = (off, branch + 1, kind, _test_guards(test) | false if test else set(false),
                         false | _false_guards(test) if test else false)
        scopes.append(scope)
        paths.append(tuple((off, br, kind) for off, br, kind, _g, _f in stack))
        guarded.append(own if own is not None else set().union(*(live(i) for i in range(len(stack)))))
        assign = _SET.fullmatch(_mask_strings(text[a:b]))
        if assign:  # a set after the guard: the guard covers the old value, unless the new one is the same
            name, raw = assign.group(1), text[a + assign.start(2) : a + assign.end(2)]
            old = last_set.get((scope, name))
            if not (old and paths[-1][: len(old[1])] == old[1] and _same_value(old[0], raw)):
                revoke({name})
            last_set[scope, name] = (raw, paths[-1])
        if word == "with":  # a binding: a later set of the name is not a set to the value it had before
            for name in re.findall(r"(?:^|,)\s*([A-Za-z_]\w*)\s*=(?!=)", _flat(_mask_strings(inner[4:]))):
                last_set[scope, name] = ("", paths[-1])
        if word in ("if", "for") or (tag and word == "with"):
            test = inner[2:].rstrip("- ") if word == "if" else ""
            marks.append({"dead": set(), "accum": set(), "scope": scope,
                          "snap": [(set(mk["dead"]), set(mk["accum"])) for mk in marks]})
            if word == "if" and tag:
                marks[-1]["jump"] = {"test": test, "pos": b + 2, "only": True, "jumps": False}
            stack.append((a, 0, word, _test_guards(test) if test else set(), _false_guards(test) if test else set()))
            if word == "for":  # the loop's variables hide a guard on the same name, inside the loop
                names = set(re.findall(r"[A-Za-z_]\w*", inner[3:].split(" in ", 1)[0]))
                revoke(names)
                for name in names:
                    last_set[scope, name] = ("", paths[-1])
            elif word == "with":  # the same for a name `with` binds
                revoke({name for name, _lo, _hi in _with_bindings(_mask_strings(text[a:b]))})
        if tag and _MACRO_CLOSE.match(inner):
            scope = outer_scopes.pop() if outer_scopes else 0
    block_at = [a for a, _b in blocks]

    class Sets(list):
        """The `{% set %}` lines of one scope, indexed by name so a lookup is a bisect, not a scan."""

        memo: dict

        def __init__(self):
            super().__init__()
            self.memo = {}

        def paths_at(self, at):
            k = bisect.bisect_right(block_at, at) - 1
            return paths[k] if k >= 0 else ()

        def before(self, name, at):
            if not hasattr(self, "_by"):
                self._by = {}
                for entry in self:
                    self._by.setdefault(entry[0], []).append(entry)
            found = self._by.get(name, [])
            end = _bisect_offsets(found, at)
            # At most 200 earlier sets of one name: past that the origin counts as unknown (skipped).
            return (found[k] for k in range(end - 1, max(end - 201, -1), -1))

    sets: dict[int, Sets] = {}
    for (a, b), sc, path in zip(blocks, scopes, paths, strict=True):
        masked = _mask_strings(text[a:b])
        m = _SET.fullmatch(masked)
        if m:
            raw = text[a + m.start(2) : a + m.end(2)]
            sets.setdefault(sc, Sets()).append((m.group(1), m.group(2), a, path, raw))
        elif text.startswith("{%", a - 2) and _WITH.match(masked):  # `{% with s = x %}`: s is x inside the block
            for name, lo, hi in _with_bindings(masked):
                sets.setdefault(sc, Sets()).append((name, masked[lo:hi], a + lo, (*path, (a, 0, "with")), text[a + lo : a + hi]))
        elif text.startswith("{%", a - 2) and (loop := _FOR.fullmatch(masked)):
            # `{% for s in x %}`: s is one element of x inside the loop. Every loop variable is recorded, so it hides an
            # earlier variable of the same name; it holds a state object only when x is a sequence of them.
            names = list(re.finditer(r"[A-Za-z_]\w*", loop.group(1)))
            element = _state_sequence(loop.group(2), text[a + loop.start(2) : a + loop.end(2)]) if len(names) == 1 else ""
            for name in names:
                sets.setdefault(sc, Sets()).append((name.group(0), element, a + loop.start(1) + name.start(),
                                                    (*path, (a, 0, "for")), element))

    def convert(name, form, operand, operand_raw, at, line_at, guards):
        key = _STATE_KEY.fullmatch(operand_raw.strip())  # `s['state']` is `s.state`; the key is blanked in `operand`
        kind, read, via, raws = _classify(key.group(1) + ".state" if key else operand, sets.get(sc, Sets()), at)
        if kind != STATE:
            return
        tail = _chain_tail(operand_raw, raws)
        # `states('sensor.a') if c else states('sensor.b')` may be either read; state objects are handled below
        origin = raws[-1] if raws else operand_raw
        choices = [] if raws and _is_state_object(raws[-1]) else _value_branches(origin)
        # read as a state only by looking at the branches: the whole looks like a comparison
        by_branch = any(c[3] for c in choices) and _reads_as_number(_unwrap(origin.strip()))
        available = bool(outer and avail_keys(raws[-1] + tail if tail else " ".join([operand_raw, *raws])) & outer)
        if available and len(choices) < 2:
            return  # the entity's availability template tested this very state or attribute
        keys = _value_keys(operand_raw, via, raws)
        # An inline `a if c else b` of state objects holds either: a guard on one entity covers only its own branch, so
        # the entities are not read keys, and the guards must cover every branch (or the variable's own state).
        branches = _object_branches(raws[-1]) if raws and _is_state_object(raws[-1]) and _tail_of(operand_raw) == ".state" else []
        branch_keys = [_keys(br + ".state") for br in branches] if len(branches) > 1 else []
        if branch_keys:
            keys = _value_keys(operand_raw, via, (*raws[:-1], ""))
        guards = _name_guards(guards, keys, sets.get(sc, Sets()), at)

        # the variables' own keys: a guard on the value itself covers whichever read it holds
        own = {k for k in keys if k.startswith(("n:", "nx:")) and k.split(":")[1] in via}

        def choice_covered(choice, tested, ruled_out):
            # `A if has_value(a) else B` read behind `has_value(a)` never takes B
            if any(test and test <= guards for test in ruled_out):
                return True
            kind, _read, c_via, c_raws = _classify(choice, sets.get(sc, Sets()), at)
            if kind != STATE:
                return True  # a literal or a number needs no guard
            ck = _value_keys(choice, c_via, c_raws)
            held = sets.get(sc, Sets())
            ck |= {k for key in ck for k in _literal_id(key, held, at)} | {
                "e:" + eid for key in ck if key.startswith("n:") and (eid := _id_held(key[2:], held, at))}
            if ck & (guards | _name_guards(tested, ck, held, at)):
                return True
            return bool(outer and avail_keys(c_raws[-1] if c_raws else choice) & outer)

        def condition_reads_it(choice, tests):
            # A condition that reads what the branch reads may be what protects it (`float(0) > 0`, `in ['1']`)
            _kind, _read, c_via, c_raws = _classify(choice, sets.get(sc, Sets()), at)
            read = _subjects(_value_keys(choice, c_via, c_raws))
            if not read:
                return True  # `states('sensor.' ~ n)`: cannot tell what it reads
            read |= {_id_held(name, sets.get(sc, Sets()), at) for name in read} - {""}  # `states(x)` with x an id
            return any(read & _behind(test, sets.get(sc, Sets()), at) for test in tests)

        def covered():
            if by_branch:
                return bool(own & guards) or all(condition_reads_it(c[0], c[3]) or choice_covered(*c[:3]) for c in choices)
            if len(choices) > 1:  # a guard on one entity does not cover a value that may be the other's (#28)
                return bool(own & guards) or (bool(available or keys & guards) and all(choice_covered(*c[:3]) for c in choices))
            return bool(keys & guards) or (bool(branch_keys) and all(bk & guards for bk in branch_keys))

        if not covered():
            # The other way round: a read through an id held in a variable (`state_attr(x, 'a')`, `states(x)`) is also
            # a read of the literal id, which a guard written with the literal covers.
            held = sets.get(sc, Sets())
            keys = keys | {k for key in keys for k in _literal_id(key, held, at)} | {
                "e:" + eid for key in keys if key.startswith("n:") and (eid := _id_held(key[2:], held, at))}
            # An alias: `{% set v = states('sensor.a') %}{% if is_number(v) %}` guards sensor.a too, and
            # `is_number(f['t'])` guards the same sub-item of the attribute `f` holds.
            guards = guards | {k for g in guards for k in _literal_id(g, sets.get(sc, Sets()), at)}
            for g in [g for g in guards if g.startswith(("n:", "nx:"))]:
                var, _, sub = g.split(":", 1)[1].partition(":")
                _k, _r, g_via, g_raws = _classify(var + sub, sets.get(sc, Sets()), at)
                guards = guards | _value_keys(var + sub, g_via, g_raws)
        if covered():
            return  # a guard on this entity or variable runs first
        line, col = pos(line_at)
        conversions.append(Conversion(name, form, rel, line, col, read, via))

    for (a, b), sc, guard_if in zip(blocks, scopes, guarded, strict=True):
        block = text[a:b]
        masked = _mask_strings(block)
        inline = _inline_guards(block, masked)
        for m in _FN_REF.finditer(block):
            if masked[m.start()] == " ":
                continue  # inside a string literal
            line, col = pos(a + m.start(2))
            refs.append(Ref(m.group(2).lower(), rel, line, col, "macro file", raw=m.group(2)))
        for m in _DOT_REF.finditer(masked):
            eid = f"{m.group(1)}.{m.group(2)}"
            line, col = pos(a + m.start(1))
            refs.append(Ref(eid.lower(), rel, line, col, "macro file", raw=eid))
        for m in _FILTER.finditer(masked):
            if _NUMERIC_BEFORE.search(masked[max(0, m.start() - 300) : m.start()]):
                continue
            paren = _OPEN_PAREN.match(masked, m.end())  # no slicing: it must stay linear in the block
            if paren:
                args = _args(masked, paren.end() - 1)
                if args is None or _has_default(args, _FILTER_DEFAULT_AT.get(m.group(1), 0)):
                    continue
            start = _operand_before(masked, m.start())
            guards = guard_if | _inline_subjects(inline, m.start()) | _and_guard(block, masked, start)
            convert(m.group(1), "filter", masked[start : m.start()], block[start : m.start()], a + m.start(),
                    a + m.start(1), guards)
        for m in _FUNCTION.finditer(masked):
            if masked[max(0, m.start() - 300) : m.start()].rstrip().endswith("|"):
                continue  # `x | float(0)`: the filter, read above
            args = _args(masked, m.end() - 1)
            if args is None or _has_default(args, _FUNCTION_DEFAULT_AT.get(m.group(1), 1)):
                continue
            guards = guard_if | _inline_subjects(inline, m.start()) | _and_guard(block, masked, m.start())
            spans = _arg_spans(masked, m.end() - 1)
            first = spans[0] if spans else (m.end(), m.end())
            convert(m.group(1), "function", masked[first[0] : first[1]], block[first[0] : first[1]], a + m.start(),
                    a + m.start(1), guards)
    return refs, conversions


def macro_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.rglob("*.jinja") if p.is_file())


# --- dashboards ----------------------------------------------------------------------


def is_storage_dashboard(path: Path) -> bool:
    """`.storage/lovelace` or `.storage/lovelace.<url_path>`; never any other storage file."""
    return path.parent.name.lower() == ".storage" and (path.name == "lovelace" or path.name.startswith("lovelace."))


def dashboard_refs(data, rel: str, pos) -> list[Ref]:
    """Literal entity ids under the card keys HA documents. `pos(node)` gives (file, line, col)."""
    out = []

    def add(value, fallback):
        for item in _as_list(value):
            if not isinstance(item, str) or "{" in item or "[[" in item or "$" in item:
                continue
            f, line, col = pos(item, fallback)
            for part in item.split(","):
                part = part.strip()
                if part.lower() not in ("all", "none", "") and ENTITY_ID.match(part):
                    out.append(Ref(part.lower(), f, line, col, "dashboard", raw=part))

    def visit(node, fallback):
        if isinstance(node, dict):
            here = pos(node, fallback)
            for key, value in node.items():
                if key in SKIP_KEYS:
                    continue
                if key in DASHBOARD_KEYS:
                    add(value, here)
                if isinstance(value, (dict, list)):
                    visit(value, here)
        elif isinstance(node, list):
            for item in node:
                visit(item, fallback)

    visit(data, (rel, 0, 0))
    return out


# --- T103 states-dot-state, T104 template-mutation ---------------------------------------
# Both come from HA's "Troubleshooting template errors" page and apply to every template: macro files
# and the templates inside YAML.

_DOT_STATE = re.compile(r"(?<![\w.])states\.([a-z0-9_]+)\.([a-z0-9_]+)\.state\b", re.IGNORECASE)
# The methods Jinja's ImmutableSandboxedEnvironment refuses on a list, dict or set (jinja2/sandbox.py,
# `_mutable_spec`), which HA's TemplateEnvironment extends (core helpers/template/__init__.py).
MUTATORS = ("append", "extend", "insert", "remove", "pop", "popitem", "clear", "update", "setdefault", "sort",
            "reverse", "add", "discard", "difference_update", "symmetric_difference_update")
_MUTATE = re.compile(r"(?<=[\w)\]])\s*\.\s*(" + "|".join(sorted(MUTATORS, key=len, reverse=True)) + r")\s*\(")


@dataclass
class Usage:
    """A T103 or T104 finding in a template: the offset is into the scanned text."""

    code: str
    offset: int
    detail: str


def scan_usages(text: str) -> list[Usage]:
    out = []
    for a, b in _blocks(text):
        masked = _mask_strings(text[a:b])
        for m in _DOT_STATE.finditer(masked):
            out.append(Usage("T103", a + m.start(), f"{m.group(1)}.{m.group(2)}"))
        for m in _MUTATE.finditer(masked):
            out.append(Usage("T104", a + m.start(1), m.group(1)))
    return out


def line_col(text: str):
    """offset -> (1-based line, 1-based column) in `text`."""
    starts = [0] + [m.end() for m in re.finditer("\n", text)]

    def pos(offset):
        k = bisect.bisect_right(starts, offset) - 1
        return k + 1, offset - starts[k] + 1

    return pos
