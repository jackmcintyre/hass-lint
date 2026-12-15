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
_KWARG = re.compile(r"\s*=(?!=)")
_CALL = re.compile(r"\s*\(")
_DEFINED = re.compile(r"\s+is\s+(?:not\s+)?(?:un)?defined\b")
# Each tag is stripped of its whitespace control (`-`, `+`) and outer spaces before it is matched, so the
# patterns need no trailing `\s*` (which backtracks on a long run of spaces).
_HEAD = re.compile(r"([a-z_]+)\b")
# A literal name has no quote inside, so a name built at run time (`'sub/' ~ x ~ '.jinja'`) never matches.
_FROM = re.compile(r"from\s+(['\"])([^'\"]*)\1\s+import\s+(.*)$", re.DOTALL)
_IMPORT = re.compile(r"import\s+(['\"])([^'\"]*)\1\s+as\s+([A-Za-z_]\w*)(.*)$", re.DOTALL)
_INCLUDE = re.compile(r"include\s+(.*)$", re.DOTALL)
_CONTEXT = re.compile(r"\b(with|without)\s+context$")


def _inner(block: str) -> tuple[int, str]:
    """(offset in `block`, text) of a tag's inside without whitespace control or outer spaces."""
    body = block.strip()
    lead = len(block) - len(block.lstrip())
    if body[:1] in "-+":
        stripped = body[1:].lstrip()
        lead += len(body) - len(stripped)
        body = stripped
    if body[-1:] in "-+":
        body = body[:-1].rstrip()
    return lead, body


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
    # Those already set when the import runs: `with context` passes only these, because Jinja binds the
    # context at the import (a later `{% set %}`, or a loop the import is not inside, is not seen).
    at_import: frozenset = frozenset()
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


_USE = re.compile(r"(?<![\w.])([A-Za-z_]\w*)(?:\s*\.\s*([A-Za-z_]\w*))?")


def imports(text: str) -> list[Import]:
    """Every import of a literal name in `text`. A name built at run time is not read."""
    blocks = list(_blocks(text))
    out, aliases = [], []
    for k, (a, b) in enumerate(blocks):
        lead, body = _inner(text[a:b])
        at = a + lead
        head = _HEAD.match(body)
        word = head.group(1) if head else ""
        if word == "from":
            m = _FROM.match(body)
            if not m:
                continue
            rest, ctx = _context(m.group(3).rstrip(), False)
            names = [part.split()[0] for part in rest.strip("() ").split(",") if part.split()]
            out.append(Import("from", m.group(2), at + m.start(2), tuple(names), ctx, clause=rest.strip()))
        elif word == "import":
            m = _IMPORT.match(body)
            if not m:
                continue
            _rest, ctx = _context(m.group(4).strip(), False)
            out.append(Import("import", m.group(2), at + m.start(2), (), ctx, clause=m.group(3)))
            aliases.append((k, out[-1]))
        elif word == "include":
            m = _INCLUDE.match(body)
            if not m:
                continue
            rest, ctx = _context(m.group(1).rstrip(), True)
            missing = bool(re.search(r"\bignore\s+missing$", rest))
            rest = re.sub(r"\bignore\s+missing$", "", rest).strip()
            single = re.fullmatch(r"(['\"])([^'\"]*)\1", rest)
            if single:  # a list (`include ['a.jinja', 'b.jinja']`) falls back to the next name: not read
                out.append(Import("include", single.group(2), at + m.start(1) + 1, (), ctx, missing))
    if aliases:  # one pass over the later blocks for every alias: `m.<name>` uses, and bare uses
        wanted = {imp.clause for _k, imp in aliases}
        uses: dict[str, list] = {}
        for k, (a, b) in enumerate(blocks):
            for m in _USE.finditer(_mask_strings(text[a:b])):
                if m.group(1) in wanted:
                    uses.setdefault(m.group(1), []).append((k, m.group(2)))
        for k, imp in aliases:
            later = [member for j, member in uses.get(imp.clause, []) if j > k]
            imp.macros = tuple(dict.fromkeys(m for m in later if m))
            imp.every = any(m is None for m in later)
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


def _word_before(expr: str, end: int) -> tuple[str, int]:
    """The word ending just before `end` (after spaces), and where it starts."""
    j = end
    while j > 0 and expr[j - 1].isspace():
        j -= 1
    k = j
    while k > 0 and (expr[k - 1].isalnum() or expr[k - 1] == "_"):
        k -= 1
    return expr[k:j], k


@dataclass
class Names:
    """What one expression does with names (string contents already masked)."""

    values: set = field(default_factory=set)  # read as values
    calls: set = field(default_factory=set)  # only called: `now()` is HA's function, not a variable
    tested: set = field(default_factory=set)  # tested with `is defined`: the macro handles it missing


def scan(expr: str) -> Names:
    """Names an expression uses: not attributes, filter or test names, keyword-argument names or
    keywords. Linear in the expression: each name looks back only over the spaces and word before it."""
    out = Names()
    for m in _NAME.finditer(expr):
        name = m.group(1)
        if name in _KEYWORDS:
            continue
        j = m.start()
        while j > 0 and expr[j - 1].isspace():
            j -= 1
        if j > 0 and expr[j - 1] in "|.":
            continue  # a filter, or an attribute after `. `
        word, k = _word_before(expr, m.start())
        if word == "not":
            word, _k = _word_before(expr, k)
        if word == "is":
            continue  # a test
        if _KWARG.match(expr, m.end()):
            continue  # a keyword argument
        if _DEFINED.match(expr, m.end()):
            out.tested.add(name)
        elif _CALL.match(expr, m.end()):
            out.calls.add(name)
        else:
            out.values.add(name)
    return out


def reads(expr: str) -> set[str]:
    """Names an expression reads as values (string contents already masked)."""
    return scan(expr).values


def _targets(s: str) -> set[str]:
    return set(re.findall(r"[A-Za-z_]\w*", s.replace("(", " ").replace(")", " ")))


def _statement(word: str, body: str) -> tuple[set, Names]:
    """(names bound, names used) by one `{% %}` statement; `body` is masked, without its keyword."""
    if word == "set":
        if "=" in body and not re.match(r"\s*[\w.\s,()]*==", body):
            target, expr = body.split("=", 1)
            target = target.strip()
            if "." in target:  # `set ns.total = ...`: assigns into a namespace, reads it
                used = scan(expr)
                used.values.add(target.split(".")[0].strip())
                return set(), used
            return _targets(target), scan(expr)
        return _targets(body.split("|")[0]), Names()  # `{% set x %}...{% endset %}`
    if word == "for":
        m = re.match(r"(.*?)\bin\b(.*)$", body, re.DOTALL)
        if m:
            return _targets(m.group(1)), scan(re.sub(r"\brecursive\b", "", m.group(2)))
        return set(), Names()
    if word == "call":
        m = re.match(r"\s*\((.*?)\)(.*)$", body, re.DOTALL)
        if m:
            return {_depth0_split(p, "=")[0].strip() for p in _depth0_split(m.group(1)) if p.strip()}, scan(m.group(2))
        return set(), scan(body)
    if word == "with":
        bound, used = set(), Names()
        for part in _depth0_split(body):
            if "=" in part:
                k, v = part.split("=", 1)
                bound.add(k.strip())
                n = scan(v)
                used.values |= n.values
                used.calls |= n.calls
                used.tested |= n.tested
        return bound, used
    if word in ("if", "elif", "do"):
        return set(), scan(body)
    if word == "filter":
        return set(), scan(re.sub(r"^\s*[A-Za-z_]\w*", "", body))  # the filter's own arguments
    return set(), Names()


@dataclass
class _Scope:
    bound: set = field(default_factory=set)
    values: set = field(default_factory=set)
    calls: set = field(default_factory=set)
    tested: set = field(default_factory=set)

    def add(self, bound: set, used: Names):
        self.bound |= bound
        self.values |= used.values
        self.calls |= used.calls
        self.tested |= used.tested


def macro_file(text: str) -> MacroFile:
    """For each macro of a macro file, the names it reads as values that neither it nor the file binds,
    including those of the file's macros it calls. A name only called (`now()`) is a function, and one
    tested with `is defined` is handled when missing: neither counts. Order inside a macro is not
    followed: a name the macro sets anywhere counts as its own (README, Known limits)."""
    top = _Scope()
    visible = set()  # what the file's top level binds that its macros see: sets, imports, macro names
    macros: dict[str, _Scope] = {}
    stack: list[str] = []  # the macro being read, innermost last (a macro can define another)
    for a, b in _blocks(text):
        expression = text[a - 2 : a] == "{{"
        _lead, inner = _inner(text[a:b])
        masked = _mask_strings(inner)
        bound, used, word = set(), Names(), ""
        if expression:
            used = scan(masked)
        else:
            head = _HEAD.match(masked)
            word = head.group(1) if head else ""
            body = masked[head.end():] if head else ""
            if word == "macro":
                m = re.match(r"\s*([A-Za-z_]\w*)\s*\((.*)\)\s*$", body, re.DOTALL)
                if m:
                    scope = _Scope(set(_MACRO_SPECIAL))
                    for p in _depth0_split(m.group(2)):
                        name, _eq, default = p.partition("=")
                        if name.strip():
                            scope.bound.add(name.strip())
                        scope.add(set(), scan(default))
                    (macros[stack[-1]].bound if stack else top.bound).add(m.group(1))
                    if not stack:
                        visible.add(m.group(1))
                    stack.append(m.group(1))
                    macros[m.group(1)] = scope
                continue
            if word == "endmacro":
                if stack:
                    stack.pop()
                continue
            if word == "import":
                m = _IMPORT.match(inner)
                bound = {m.group(3)} if m else set()
            elif word == "from":
                m = _FROM.match(inner)
                bound = _from_bound(m.group(3)) if m else set()
            else:
                bound, used = _statement(word, body)
        if stack:
            macros[stack[-1]].add(bound, used)
        else:
            top.add(bound, used)
            if word != "for":  # a top-level loop's names end with the loop: macros do not see them
                visible |= bound
    names = set(macros)
    own = {n: sc.values - sc.bound - sc.tested - visible - names for n, sc in macros.items()}
    # A call to another macro of the file, unless the macro binds that name itself (a parameter shadows it).
    calls = {n: ((sc.values | sc.calls) & names) - sc.bound - {n} for n, sc in macros.items()}
    return MacroFile(_closure(own, calls), top.values - top.bound - top.tested)


def _closure(own: dict, calls: dict) -> dict:
    """Each macro's names with those of every macro it reaches. Visits in depth-first post-order without
    recursion, so a chain is one pass; a cycle (macros that call each other) settles in a few more."""
    order, seen = [], set()
    for start in own:
        if start in seen:
            continue
        seen.add(start)
        stack = [(start, iter(calls[start]))]
        while stack:
            node, it = stack[-1]
            nxt = next((c for c in it if c not in seen), None)
            if nxt is None:
                order.append(node)
                stack.pop()
            else:
                seen.add(nxt)
                stack.append((nxt, iter(calls[nxt])))
    free = {n: set(own[n]) for n in own}
    changed = True
    while changed:
        changed = False
        for n in order:
            for c in calls[n]:
                if not free[c] <= free[n]:
                    free[n] |= free[c]
                    changed = True
    return free


def template_names(text: str) -> list[tuple[str, int, int]]:
    """The variables a YAML template sets itself, each with where it is set: (name, from, to). A
    `{% set %}` holds from its tag to the end; a `{% for %}` name from its tag to its `endfor`."""
    out, loops = [], []
    for a, b in _blocks(text):
        if text[a - 2 : a] == "{{":
            continue
        _lead, inner = _inner(text[a:b])
        masked = _mask_strings(inner)
        head = _HEAD.match(masked)
        word = head.group(1) if head else ""
        if word == "set":
            out += [(n, a, len(text)) for n in _statement("set", masked[head.end():])[0]]
        elif word == "for":
            loops.append((a, _statement("for", masked[head.end():])[0]))
        elif word == "endfor" and loops:
            start, bound = loops.pop()
            out += [(n, start, a) for n in bound]
    out += [(n, start, len(text)) for start, bound in loops for n in bound]
    return out
