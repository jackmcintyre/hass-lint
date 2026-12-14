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

import re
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


def _blocks(text: str):
    """(start, end) of each `{{ }}` and `{% %}` block's inside; `{# #}` comments are skipped.
    Quotes are respected, so a `}}` inside a string does not end the block."""
    i, n = 0, len(text)
    while i < n:
        if text.startswith("{#", i):
            end = text.find("#}", i + 2)
            i = n if end < 0 else end + 2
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
_FILTER = re.compile(r"\|\s*(float|int)\b")
# A filter that always hands on a number: a conversion chained straight after it cannot fail.
_NUMERIC_BEFORE = re.compile(r"\|\s*(?:float|int|round|length|count|abs|sum|max|min)\s*(?:\([^()]*\))?\s*$")
_FUNCTION = re.compile(r"(?<![\w.|])(float|int)\s*\(")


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
_STATE_READ = re.compile(r"(?<![\w.])(?:states\s*\(|states\.\w+\.\w+|state_attr\s*\()|\.(?:state|attributes)\b")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_NUMERIC_END = re.compile(
    r"\|\s*(?:float|int)\s*\((?!\s*\))[^()]*\)\s*$|\|\s*(?:round|length|count|abs|sum|max|min)\s*(?:\([^()]*\))?\s*$"
)
_NAME = re.compile(r"[A-Za-z_]\w*")
_SET = re.compile(r"-?\s*set\s+([A-Za-z_]\w*)\s*=\s*(.*?)\s*-?\s*$", re.DOTALL)
_MACRO_OPEN = re.compile(r"-?\s*macro\b")
_MACRO_CLOSE = re.compile(r"-?\s*endmacro\b")
STATE, NUMERIC, UNKNOWN = "state", "numeric", "unknown"


def _operand_before(s: str, bar: int) -> str:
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
        return s[i + 1 : bar].strip()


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


def _classify(e: str, sets: list, at: int, depth: int = 0) -> tuple[str, str, tuple]:
    """(STATE / NUMERIC / UNKNOWN, the state read, the set names passed through)."""
    e = _unwrap(e.strip())
    if depth > 10 or not e:
        return UNKNOWN, "", ()
    if _NUMBER.fullmatch(e) or _NUMERIC_END.search(e) or _top_level_arithmetic(e):
        return NUMERIC, "", ()
    call = re.fullmatch(r"(float|int|as_timestamp)\s*\((.*)\)", e, re.DOTALL)
    if call and _has_default(_args(e, e.index("(")) or [], 1):
        return NUMERIC, "", ()
    m = _STATE_READ.search(e)
    if m:
        return STATE, m.group(0).rstrip("( ") + ("(...)" if m.group(0).rstrip().endswith("(") else ""), ()
    if _NAME.fullmatch(e):
        for name, expr, offset in reversed(sets):
            if name == e and offset < at:
                kind, read, via = _classify(expr, sets, offset, depth + 1)
                return kind, read, (e, *via)
    return UNKNOWN, "", ()


def scan_jinja(text: str, rel: str) -> tuple[list[Ref], list[Conversion]]:
    refs, conversions = [], []
    starts = [0]
    for k, c in enumerate(text):
        if c == "\n":
            starts.append(k + 1)

    def pos(offset):
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1, offset - starts[lo] + 1

    blocks, scope, scopes = list(_blocks(text)), 0, []
    for a, b in blocks:  # each block's scope: the macro it sits in, or 0 outside any
        inner = text[a:b]
        if _MACRO_OPEN.match(inner):
            scope = a
        scopes.append(scope)
        if _MACRO_CLOSE.match(inner):
            scope = 0
    sets: dict[int, list] = {}
    for (a, b), sc in zip(blocks, scopes, strict=True):
        m = _SET.fullmatch(_mask_strings(text[a:b]))
        if m:
            sets.setdefault(sc, []).append((m.group(1), m.group(2), a))

    def convert(name, form, operand, at, line_at):
        kind, read, via = _classify(operand, sets.get(sc, []), at)
        if kind == STATE:
            line, col = pos(line_at)
            conversions.append(Conversion(name, form, rel, line, col, read, via))

    for (a, b), sc in zip(blocks, scopes, strict=True):
        block = text[a:b]
        masked = _mask_strings(block)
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
            if _NUMERIC_BEFORE.search(masked[: m.start()]):
                continue
            rest = masked[m.end():]
            gap = len(rest) - len(rest.lstrip())
            if rest.lstrip().startswith("("):
                args = _args(masked, m.end() + gap)
                if args is None or _has_default(args, 0):
                    continue
            convert(m.group(1), "filter", _operand_before(masked, m.start()), a + m.start(), a + m.start(1))
        for m in _FUNCTION.finditer(masked):
            if masked[: m.start()].rstrip().endswith("|"):
                continue  # `x | float(0)`: the filter, read above
            args = _args(masked, m.end() - 1)
            if args is None or _has_default(args, 1):
                continue
            convert(m.group(1), "function", args[0] if args else "", a + m.start(), a + m.start(1))
    return refs, conversions


def macro_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.rglob("*.jinja") if p.is_file())


# --- dashboards ----------------------------------------------------------------------


def is_storage_dashboard(path: Path) -> bool:
    """`.storage/lovelace` or `.storage/lovelace.<url_path>`; never any other storage file."""
    return path.parent.name == ".storage" and (path.name == "lovelace" or path.name.startswith("lovelace."))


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
