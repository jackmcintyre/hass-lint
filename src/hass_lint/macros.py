"""Imports of macro files, and what an imported macro reads (T105, T106).

HA's docs, Templating, "Custom templates and macros" (home-assistant.io
source/_docs/templating/custom-templates.markdown,
`current` branch read 15 Dec 2026; line numbers as of that read):
- "To import a file, use its full file name, including `.jinja`" (:21); "To import a file from a
  subfolder, include the subfolder in the name, such as `formatting/entities.jinja`" (:33).
- "A file can be up to 5 MiB. Home Assistant skips larger files, so importing them fails" (:35).
- "An imported macro doesn't see the variables of the template that imports it, such as `trigger`,
  `this`, or variables you set with `{% set %}` ... add `with context` to the import ... An included
  file sees these variables without `with context`" (:81).

HA core, helpers/template/__init__.py: `_load_custom_templates` keys each `*.jinja` file of at most
MAX_CUSTOM_TEMPLATE_SIZE (5 MiB) under custom_templates/ by `str(file.relative_to(jinja_path))`, and
`HassLoader.get_source` raises `TemplateNotFound` for any other name. So a name must match a file's
path under custom_templates/ exactly. A name read from undefined inside a macro is jinja's Undefined:
printing it gives empty text with a warning, and reading an attribute of it (`trigger.to_state`)
fails the template (core `make_logging_undefined`).

No Jinja parser is used (PyYAML is the only dependency): blocks are read with the same scanner as
the other template rules (beyond._blocks, beyond._mask_strings). What a macro reads is every name in
an expression position that it does not bind (parameters, `set`, `for`, `call` arguments, imports)
and the file does not bind at its top level (its macros, top-level `set`s and imports). T106 reports
only names the importing template has, so Jinja's and HA's globals (`states`, `now`, `range`) never
count.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .beyond import _blocks, _mask_strings

_KEYWORDS = frozenset({
    "and", "or", "not", "in", "is", "if", "else", "elif", "true", "false", "none", "True", "False", "None",
    "with", "without", "context", "as", "import", "from", "recursive", "ignore", "missing",
})
# Bound inside every macro by Jinja itself.
_MACRO_SPECIAL = frozenset({"loop", "caller", "varargs", "kwargs"})

_NAME = re.compile(r"(?<![\w.])([A-Za-z_]\w*)")
_HEAD = re.compile(r"\s*-?\s*([a-z_]+)\b")
# A literal name has no quote inside, so a name built at run time (`'sub/' ~ x ~ '.jinja'`) never matches.
_FROM = re.compile(r"\s*-?\s*from\s+(['\"])([^'\"]*)\1\s+import\s+(.*?)\s*-?\s*$", re.DOTALL)
_IMPORT = re.compile(r"\s*-?\s*import\s+(['\"])([^'\"]*)\1\s+as\s+([A-Za-z_]\w*)(.*?)\s*-?\s*$", re.DOTALL)
_INCLUDE = re.compile(r"\s*-?\s*include\s+(.*?)\s*-?\s*$", re.DOTALL)
_CONTEXT = re.compile(r"\b(with|without)\s+context\s*$")


@dataclass
class Import:
    """One `{% from %}`, `{% import %}` or `{% include %}` of a literal file name."""

    kind: str  # "from", "import" or "include"
    name: str  # the file name as written
    offset: int  # of the name in the scanned text
    macros: tuple = ()  # `from`: the macros imported; `import ... as m`: the `m.<name>` used later
    context: bool = False  # `with context` (an include has it unless `without context`)
    ignore_missing: bool = False  # `include ... ignore missing`
    file: str = ""
    line: int = 0
    col: int = 0
    names: frozenset | None = None  # the importing template's variables (YAML); None in a macro file
    clause: str = ""  # `from`: what follows `import`, as written (`a, b as c`); `import`: the alias
    every: bool = False  # `import ... as m` with `m` used whole (`m['x']`, passed on): every macro counts


@dataclass
class MacroFile:
    """What each macro of one file reads that it does not bind."""

    free: dict = field(default_factory=dict)  # macro -> names it reads (with the macros it calls)
    top: set = field(default_factory=set)  # names the file's top level reads


def _context(rest: str, default: bool) -> tuple[str, bool]:
    m = _CONTEXT.search(rest)
    if not m:
        return rest, default
    return rest[: m.start()].rstrip(), m.group(1) == "with"


def imports(text: str) -> list[Import]:
    """Every import of a literal name in `text`. A name built at run time is not read."""
    out = []
    for a, b in _blocks(text):
        block = text[a:b]
        head = _HEAD.match(block)
        word = head.group(1) if head else ""
        if word == "from":
            m = _FROM.match(block)
            if not m:
                continue
            rest, ctx = _context(m.group(3), False)
            names = [part.split()[0] for part in rest.strip("() ").split(",") if part.split()]
            out.append(Import("from", m.group(2), a + m.start(2), tuple(names), ctx, clause=rest.strip()))
        elif word == "import":
            m = _IMPORT.match(block)
            if not m:
                continue
            _rest, ctx = _context(m.group(4), False)
            alias = m.group(3)
            later = _mask_strings(text[b:])
            used = tuple(dict.fromkeys(re.findall(r"(?<![\w.])" + alias + r"\s*\.\s*([A-Za-z_]\w*)", later)))
            bare = re.search(r"(?<![\w.])" + alias + r"\b(?!\s*\.\s*[A-Za-z_])", later)
            out.append(Import("import", m.group(2), a + m.start(2), used, ctx, clause=alias, every=bool(bare)))
        elif word == "include":
            m = _INCLUDE.match(block)
            if not m:
                continue
            rest, ctx = _context(m.group(1), True)
            missing = bool(re.search(r"\bignore\s+missing\s*$", rest))
            rest = re.sub(r"\bignore\s+missing\s*$", "", rest).strip()
            single = re.fullmatch(r"(['\"])([^'\"]*)\1", rest)
            if single:  # a list (`include ['a.jinja', 'b.jinja']`) falls back to the next name: not read
                out.append(Import("include", single.group(2), a + m.start(1) + 1, (), ctx, missing))
    return out


def _from_bound(rest: str) -> set[str]:
    """The names `from ... import a, b as c` binds: a and c."""
    out = set()
    for part in _context(rest, False)[0].strip("() ").split(","):
        bits = part.split()
        if bits:
            out.add(bits[2] if len(bits) == 3 and bits[1] == "as" else bits[0])
    return out


def _depth0_split(s: str, sep: str = ",") -> list[str]:
    out, depth, cur = [], 0, []
    for c in s:
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    out.append("".join(cur))
    return out


def reads(expr: str) -> set[str]:
    """Names an expression reads (string contents already masked): not attributes, filter or test
    names, keyword-argument names or keywords."""
    out = set()
    for m in _NAME.finditer(expr):
        name = m.group(1)
        if name in _KEYWORDS:
            continue
        before = expr[: m.start()].rstrip()
        if before.endswith(("|", ".")):
            continue  # a filter, or an attribute after `. `
        if re.search(r"\bis(?:\s+not)?$", before):
            continue  # a test
        after = expr[m.end():]
        if re.match(r"\s*=(?!=)", after):
            continue  # a keyword argument
        out.add(name)
    return out


def _targets(s: str) -> set[str]:
    return set(re.findall(r"[A-Za-z_]\w*", s.replace("(", " ").replace(")", " ")))


def _statement(word: str, body: str) -> tuple[set, set]:
    """(names bound, names read) by one `{% %}` statement; `body` is masked, without its keyword."""
    if word == "set":
        if "=" in body and not re.match(r"\s*[\w.\s,()]*==", body):
            target, expr = body.split("=", 1)
            target = target.strip()
            if "." in target:  # `set ns.total = ...`: assigns into a namespace, reads it
                return set(), reads(expr) | {target.split(".")[0].strip()}
            return _targets(target), reads(expr)
        return _targets(body.split("|")[0]), set()  # `{% set x %}...{% endset %}`
    if word == "for":
        m = re.match(r"(.*?)\bin\b(.*)$", body, re.DOTALL)
        if m:
            return _targets(m.group(1)), reads(re.sub(r"\brecursive\b", "", m.group(2)))
        return set(), set()
    if word == "call":
        m = re.match(r"\s*\((.*?)\)(.*)$", body, re.DOTALL)
        if m:
            return {_depth0_split(p, "=")[0].strip() for p in _depth0_split(m.group(1)) if p.strip()}, reads(m.group(2))
        return set(), reads(body)
    if word == "with":
        bound, read = set(), set()
        for part in _depth0_split(body):
            if "=" in part:
                k, v = part.split("=", 1)
                bound.add(k.strip())
                read |= reads(v)
        return bound, read
    if word in ("if", "elif", "do"):
        return set(), reads(body)
    if word == "filter":
        return set(), reads(re.sub(r"^\s*[A-Za-z_]\w*", "", body))  # the filter's own arguments
    return set(), set()


def macro_file(text: str) -> MacroFile:
    """For each macro of a macro file, the names it reads that neither it nor the file binds,
    including those of the file's macros it calls. Order inside a macro is not followed: a name the
    macro sets anywhere counts as its own (README, Known limits)."""
    top_bound, top_read = set(), set()
    visible = set()  # what the file's top level binds that its macros see: sets, imports, macro names
    macros: dict[str, tuple[set, set]] = {}  # name -> (bound, read)
    stack: list[str] = []  # the macro being read, innermost last (a macro can define another)
    for a, b in _blocks(text):
        raw = text[a:b]
        masked = _mask_strings(raw)
        expression = text[a - 2 : a] == "{{"
        bound, read = (set(), reads(masked)) if expression else (set(), set())
        word = ""
        if not expression:
            head = _HEAD.match(masked)
            word = head.group(1) if head else ""
            body = masked[head.end():].rstrip().rstrip("-") if head else ""
            if word == "macro":
                m = re.match(r"\s*([A-Za-z_]\w*)\s*\((.*)\)\s*$", body, re.DOTALL)
                if m:
                    params, defaults = set(), set()
                    for p in _depth0_split(m.group(2)):
                        name, _eq, default = p.partition("=")
                        if name.strip():
                            params.add(name.strip())
                        defaults |= reads(default)
                    if stack:
                        outer_bound, outer_read = macros[stack[-1]]
                        macros[stack[-1]] = (outer_bound | {m.group(1)}, outer_read)
                    else:
                        top_bound.add(m.group(1))
                        visible.add(m.group(1))
                    stack.append(m.group(1))
                    macros[m.group(1)] = (params | _MACRO_SPECIAL, defaults)
                continue
            if word == "endmacro":
                if stack:
                    stack.pop()
                continue
            if word == "import":
                m = _IMPORT.match(raw)
                bound = {m.group(3)} if m else set()
            elif word == "from":
                m = _FROM.match(raw)
                bound = _from_bound(m.group(3)) if m else set()
            else:
                bound, read = _statement(word, body)
        if not stack:
            top_bound |= bound
            top_read |= read
            if word != "for":  # a top-level loop's names end with the loop: macros do not see them
                visible |= bound
        else:
            mb, mr = macros[stack[-1]]
            macros[stack[-1]] = (mb | bound, mr | read)
    own = {name: read - bound - visible for name, (bound, read) in macros.items()}
    # A call to another macro of the file, unless the macro binds that name itself (a parameter shadows it).
    calls = {name: {m for m in macros if m != name and m in read - bound} for name, (bound, read) in macros.items()}
    free = {}
    for name in macros:
        seen, todo, names = {name}, [name], set()
        while todo:
            m = todo.pop()
            names |= own[m] - set(macros)
            for c in calls[m] - seen:
                seen.add(c)
                todo.append(c)
        free[name] = names
    return MacroFile(free, top_read - top_bound)


def template_names(text: str) -> set[str]:
    """The variables a YAML template sets itself: its `{% set %}` and `{% for %}` names."""
    out = set()
    for a, b in _blocks(text):
        if text[a - 2 : a] == "{{":
            continue
        masked = _mask_strings(text[a:b])
        head = _HEAD.match(masked)
        if head and head.group(1) in ("set", "for"):
            out |= _statement(head.group(1), masked[head.end():].rstrip().rstrip("-"))[0]
    return out
