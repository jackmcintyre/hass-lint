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

    for a, b in _blocks(text):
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
            line, col = pos(a + m.start(1))
            conversions.append(Conversion(m.group(1), "filter", rel, line, col))
        for m in _FUNCTION.finditer(masked):
            if masked[: m.start()].rstrip().endswith("|"):
                continue  # `x | float(0)`: the filter, read above
            args = _args(masked, m.end() - 1)
            if args is None or _has_default(args, 1):
                continue
            line, col = pos(a + m.start(1))
            conversions.append(Conversion(m.group(1), "function", rel, line, col))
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
