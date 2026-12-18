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
and the file does not bind at its top level (its macros, top-level `set`s and imports), unless an
`is defined` test guards the read (see `_guarded`). T106 reports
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
    """What each macro of one file reads that it does not bind, and which of the file's macros it calls.
    No macro's full closure is stored: `reads` follows the calls per import, keeping only the names that
    importer has, so memory stays small for a typical importer. An importer with a variable for every name a long
    chain reads still grows with the square of the chain (README, Known limits)."""

    own: dict = field(default_factory=dict)  # macro -> names it reads itself
    calls: dict = field(default_factory=dict)  # macro -> the file's macros it calls
    top: set = field(default_factory=set)  # names the file's top level reads

    def reads(self, start, wanted=None) -> dict:
        """For each macro in `start`, the names in `wanted` (every name when None) that it reads, itself or
        through the macros it calls. Visits only the macros `start` reaches, in depth-first post-order
        without recursion, so a chain is one pass; a cycle (macros that call each other) settles in a few
        more."""
        order, seen = [], set()
        for first in start:
            if first not in self.own or first in seen:
                continue
            seen.add(first)
            stack = [(first, iter(self.calls[first]))]
            while stack:
                node, it = stack[-1]
                nxt = next((c for c in it if c not in seen), None)
                if nxt is None:
                    order.append(node)
                    stack.pop()
                else:
                    seen.add(nxt)
                    stack.append((nxt, iter(self.calls[nxt])))
        free = {n: set(self.own[n]) if wanted is None else self.own[n] & wanted for n in order}
        changed = True
        while changed:
            changed = False
            for n in order:
                for c in self.calls[n]:
                    if not free[c] <= free[n]:
                        free[n] |= free[c]
                        changed = True
        return {m: free[m] for m in start if m in free}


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
    if aliases:
        uses = _alias_uses(text, blocks, {k: imp.clause for k, imp in aliases})
        for n, (k, imp) in enumerate(aliases):
            # Up to the next import that binds the same alias: later uses are that import's.
            end = next((j for j, other in aliases[n + 1 :] if other.clause == imp.clause), len(blocks))
            later = [member for j, member in uses.get(imp.clause, []) if k < j < end]
            imp.macros = tuple(dict.fromkeys(m for m in later if m))
            imp.every = any(m is None for m in later)
    return out


def _alias_uses(text: str, blocks: list, binds: dict) -> dict:
    """{alias: [(block index, `m.<name>` member or None for a bare use)]}, in one pass over the blocks, for
    the aliases `binds` ({block index of the import: alias}). A use while the alias names something else is
    not one: a `{% for %}` target until its `endfor` (its `else` and its iterable still see the import, its
    `if` filter does not),
    a `{% set %}` target or a macro parameter until the end of the enclosing loop or macro, or the template
    (an `{% if %}` is no scope), as in Jinja (probed 15 Dec 2026)."""
    wanted = set(binds.values())
    frames: list[tuple[str, set]] = [("top", set())]  # open scopes and ifs, innermost last: (kind, rebound)
    rebound: dict[str, int] = {}  # alias -> how many open scopes rebind it
    uses: dict[str, list] = {}

    def use(k, expr):
        for m in _USE.finditer(expr):
            if m.group(1) in wanted and not rebound.get(m.group(1)):
                uses.setdefault(m.group(1), []).append((k, m.group(2)))

    def rebind(names, frame):
        for n in names & wanted - frame:
            frame.add(n)
            rebound[n] = rebound.get(n, 0) + 1

    def scope():  # where a `{% set %}` lands: the innermost loop, macro or the template
        return next(f for kind, f in reversed(frames) if kind != "if")

    def close(kind):
        if len(frames) > 1 and frames[-1][0] == kind:
            for n in frames.pop()[1]:
                rebound[n] -= 1

    for k, (a, b) in enumerate(blocks):
        masked = _mask_strings(text[a:b])
        if text[a - 2 : a] == "{{":
            use(k, masked)
            continue
        _lead, inner = _inner(masked)
        head = _HEAD.match(inner)
        word = head.group(1) if head else ""
        body = inner[head.end():] if head else ""
        if k in binds:  # the import binds the alias again: every earlier rebinding ends here
            for _kind, f in frames:
                f.discard(binds[k])
            rebound[binds[k]] = 0
        elif word == "for":  # the iterable is read before the targets bind, an `if` filter after
            m = re.match(r"(.*?)\bin\b(.*)$", body, re.DOTALL)
            iterable, test_ = _loop_filter(m.group(2)) if m else (body, "")
            use(k, iterable)
            frames.append(("for", set()))
            if m:
                rebind(_targets(m.group(1)), frames[-1][1])
            use(k, test_)
        elif word == "macro":
            m = re.match(r"\s*[A-Za-z_]\w*\s*\((.*)\)\s*$", body, re.DOTALL)
            params = [p.partition("=") for p in _depth0_split(m.group(1))] if m else []
            for _name, _eq, default in params:
                use(k, default)
            frames.append(("macro", set()))
            rebind({name.strip() for name, _eq, _d in params if name.strip()}, frames[-1][1])
        elif word == "if":
            use(k, body)
            frames.append(("if", set()))
        elif word in ("endfor", "endmacro", "endif"):
            close(word[3:])
        elif word == "else" and frames[-1][0] == "for":  # a loop's `else` runs without the loop's names
            for n in frames[-1][1]:
                rebound[n] -= 1
            frames[-1][1].clear()
        elif word == "set":
            target, eq, expr = body.partition("=")
            if eq and not expr.startswith("=") and "." not in target:
                use(k, expr)
                rebind(_targets(target), scope())
            elif not eq:  # `{% set x %}...{% endset %}`
                rebind(_targets(body.split("|")[0]), scope())
            else:
                use(k, body)
        elif word == "from":
            m = _FROM.match(inner)
            if m:
                rebind(_from_bound(m.group(3)), scope())
        else:
            use(k, inner)
    return uses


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

    values: set = field(default_factory=set)  # read as values, outside any `is defined` guard on them
    calls: set = field(default_factory=set)  # only called: `now()` is HA's function, not a variable
    tested: set = field(default_factory=set)  # tested with `is defined`: not a read on its own


def _flat(expr: str, out: Names, guard=frozenset()) -> None:
    """Add the names `expr` uses to `out`: not attributes, filter or test names, keyword-argument names
    or keywords. A value read of a name in `guard` is skipped. Linear in the expression: each name looks
    back only over the spaces and word before it."""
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
        elif name not in guard:
            out.values.add(name)


# Where an expression splits at its top level (brackets are not looked inside): Jinja's inline `if`/`else`,
# `and` and `or`. A leading `not` stays on its operand.
_SPLIT = re.compile(r"[()\[\]{}]|(?<![\w.])(?:if|else|and|or)(?!\w)")
# One operand that is a definedness test of a bare name: `x is defined`, `not x is undefined`, ...
_GUARD = re.compile(r"\s*((?:not\s+)*)([A-Za-z_]\w*)\s+is\s+(not\s+)?(defined|undefined)\s*$")
_NONE: frozenset = frozenset()


def _loop_filter(text: str) -> tuple[str, str]:
    """(iterable, `if` filter) of a `{% for %}` after its `in`, split at the first top-level `if`."""
    depth = 0
    for m in _SPLIT.finditer(text):
        c = m.group()
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth = max(depth - 1, 0)
        elif depth == 0 and c == "if":
            return text[: m.start()], text[m.end() :]
    return text, ""


def _atom(text: str) -> tuple:
    """(names defined when `text` is true, names defined when it is false), for one operand."""
    m = _GUARD.match(text)
    if not m or m.group(2) in _KEYWORDS:
        return _NONE, _NONE
    positive = (m.group(4) == "defined") != bool(m.group(3))
    if len(m.group(1).split()) % 2:
        positive = not positive
    return (frozenset({m.group(2)}), _NONE) if positive else (_NONE, frozenset({m.group(2)}))


def _guarded(expr: str, out: Names, guard) -> tuple:
    """Add the names `expr` uses to `out`, each value read skipped when an `is defined` test guards it:
    `A if C else B` reads A where C is true and B where it is false; `C and B` reads B where C is true;
    `C or B` reads B where C is false. `x is defined` is true only when x is defined, `x is not defined`
    (`x is undefined`, `not x is defined`) false only then. Returns (names defined when `expr` is true,
    when it is false): `or` is true-guarded only by what every side guards, `and` false-guarded likewise.
    Brackets are not split: a guard inside `( )` guards nothing (README, Known limits)."""
    parts, depth, last = [], 0, 0
    for m in _SPLIT.finditer(expr):
        c = m.group()
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth = max(depth - 1, 0)
        elif depth == 0:
            parts += [expr[last : m.start()], c]
            last = m.end()
    parts.append(expr[last:])
    # [or-list of and-lists of operands], one per run between `if`/`else`, and the keywords between them.
    runs, between, cur = [], [], [[parts[0]]]
    for kw, text in zip(parts[1::2], parts[2::2]):
        if kw == "and":
            cur[-1].append(text)
        elif kw == "or":
            cur.append([text])
        else:
            runs.append(cur)
            between.append(kw)
            cur = [[text]]
    runs.append(cur)
    if not between:
        return _either(runs[0], out, guard)
    # `A if C1 else B if C2 else D`: Jinja reads it as `A if C1 else (B if C2 else D)`.
    rest, pending = set(guard), runs[0]  # what guards the `else` side so far; the value waiting for its test
    for kw, run in zip(between, runs[1:]):
        if kw == "if":
            true, false = _either(run, out, rest)
            if pending is not None:
                _either(pending, out, rest | true if true else rest)
            pending = None
            rest |= false
        else:
            if pending is not None:  # not valid Jinja; read it unguarded by the test that is missing
                _either(pending, out, rest)
            pending = run
    if pending is not None:
        _either(pending, out, rest)
    return _NONE, _NONE


def _either(ors: list, out: Names, guard) -> tuple:
    """An `or` of `and` chains: each side read where the ones before it were false."""
    true_all, false_all, cur, own = None, set(), guard, False
    for k, ands in enumerate(ors):
        true, false = _both(ands, out, cur)
        true_all = set(true) if true_all is None else true_all & true
        false_all |= false
        if false and k < len(ors) - 1:
            if not own:  # copied once, then grown in place: a long chain stays linear
                cur, own = set(cur), True
            cur |= false
    return frozenset(true_all or ()), frozenset(false_all)


def _both(ands: list, out: Names, guard) -> tuple:
    """An `and` chain: each operand read where the ones before it were true."""
    true_all, false_all, cur, own = set(), None, guard, False
    for k, text in enumerate(ands):
        _flat(text, out, cur)
        true, false = _atom(text)
        true_all |= true
        false_all = set(false) if false_all is None else false_all & false
        if true and k < len(ands) - 1:
            if not own:
                cur, own = set(cur), True
            cur |= true
    return frozenset(true_all), frozenset(false_all or ())


def scan(expr: str, guard=frozenset(), split: bool = True) -> Names:
    """Names an expression uses (string contents already masked). A value read guarded by an `is defined`
    test, in the expression itself or in `guard`, is left out. `split=False` reads it whole: a `for`
    loop's `... if test` filter is not an inline `if`."""
    out = Names()
    if split:
        _guarded(expr, out, guard)
    else:
        _flat(expr, out, guard)
    return out


def condition(expr: str, guard=frozenset()) -> tuple[Names, frozenset, frozenset]:
    """(names used, names defined where it is true, where it is false) for an `{% if %}` test."""
    out = Names()
    true, false = _guarded(expr, out, guard)
    return out, true, false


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
            iterable, test_ = _loop_filter(re.sub(r"\brecursive\b", "", m.group(2)))
            used = scan(iterable, split=False)  # not an inline `if`: Jinja reads it with no conditional
            _guarded(test_, used, _NONE)  # the filter is a test like any other
            return _targets(m.group(1)), used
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

    def add(self, bound: set, used: Names):
        self.bound |= bound
        self.values |= used.values
        self.calls |= used.calls


@dataclass
class _Branch:
    """An open `{% if %}` or `{% for %}`: what is defined in its current branch (`active`) and, for an `if`,
    what the tests so far being false defines (`failed`), for the next `elif`/`else`."""

    kind: str
    base: frozenset | set
    active: frozenset | set
    failed: set = field(default_factory=set)


def macro_file(text: str) -> MacroFile:
    """For each macro of a macro file, the names it reads as values that neither it nor the file binds, and
    the file's macros it calls. A name only called (`now()`) is a function, and a read guarded by an
    `is defined` test (inside its `{% if %}`/`{% elif %}` branch, the value side of an inline `if`, later in
    an `and` chain; the `else` side for `is not defined`) is handled when missing: neither counts. Order
    inside a macro is not followed: a name the macro sets anywhere counts as its own (README, Known
    limits)."""
    top = _Scope()
    visible = set()  # what the file's top level binds that its macros see: sets, imports, macro names
    macros: dict[str, _Scope] = {}
    stack: list[str] = []  # the macro being read, innermost last (a macro can define another)
    branches: list[list[_Branch]] = [[]]  # open ifs and fors, per scope: the top level, then each macro
    for a, b in _blocks(text):
        expression = text[a - 2 : a] == "{{"
        _lead, inner = _inner(text[a:b])
        masked = _mask_strings(inner)
        open_ = branches[-1]
        guard = open_[-1].active if open_ else _NONE
        bound, used, word = set(), Names(), ""
        if expression:
            used = scan(masked, guard)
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
                    branches.append([])
                    macros[m.group(1)] = scope
                continue
            if word == "endmacro":
                if stack:
                    stack.pop()
                    branches.pop()
                continue
            if word in ("if", "elif"):
                if word == "elif":
                    if not (open_ and open_[-1].kind == "if"):
                        continue
                    branch = open_[-1]
                    guard = branch.base | branch.failed if branch.failed else branch.base
                used, true, false = condition(body, guard)
                if word == "if":
                    open_.append(_Branch("if", guard, guard | true if true else guard, set(false)))
                else:
                    branch.active = guard | true if true else guard
                    branch.failed |= false
            elif word == "else":
                if open_ and open_[-1].kind == "if":
                    branch = open_[-1]
                    branch.active = branch.base | branch.failed if branch.failed else branch.base
                continue
            elif word in ("endif", "endfor"):
                if open_ and open_[-1].kind == word[3:]:
                    open_.pop()
                continue
            elif word == "import":
                m = _IMPORT.match(inner)
                bound = {m.group(3)} if m else set()
            elif word == "from":
                m = _FROM.match(inner)
                bound = _from_bound(m.group(3)) if m else set()
            else:
                bound, used = _statement(word, body)
                if guard:
                    used.values -= guard
                if word == "for":
                    open_.append(_Branch("for", guard, guard))
        if stack:
            macros[stack[-1]].add(bound, used)
        else:
            top.add(bound, used)
            if word != "for":  # a top-level loop's names end with the loop: macros do not see them
                visible |= bound
    names = set(macros)
    own = {n: sc.values - sc.bound - visible - names for n, sc in macros.items()}
    # A call to another macro of the file, unless the macro binds that name itself (a parameter shadows it).
    calls = {n: ((sc.values | sc.calls) & names) - sc.bound - {n} for n, sc in macros.items()}
    return MacroFile(own, calls, top.values - top.bound)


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
