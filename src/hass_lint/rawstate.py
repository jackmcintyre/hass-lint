"""T107: a raw state used as a number, in a template.

A state is text, so `states('sensor.x') > 20` raises TypeError and `states('sensor.x') == 5` is never true. Finding that needs
Jinja's operator precedence (`states(x) + 5 | float` converts the 5, not the state), so each expression is parsed the way
Jinja parses it (jinja2/parser.py, 3.1) and each part is given a kind. Only two certain kinds meet in a finding: a raw state,
and a number. Everything else is unknown, and an expression this cannot parse is left alone.

Only a state used where it is read counts: a name the template sets (`{% set %}`, `{% with %}`, a loop variable, a macro
argument) is unknown, and one called `states`, `this`, `trigger`, `float` or `int` is not HA's from there on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from . import beyond

_TOKEN = re.compile(
    r"\s*(?:(?P<str>'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")"
    r"|(?P<num>0[box][\da-f_]+|(?<!\.)\d+(?:_\d+)*(?:\.\d+(?:_\d+)*)?(?:e[+-]?\d+)?|\d+(?:_\d+)*)"
    r"|(?P<name>[^\W\d]\w*)"
    r"|(?P<op>\*\*|//|==|!=|<=|>=|[-+*/%~<>=.,:|()\[\]{}]))",
    re.IGNORECASE | re.DOTALL,
)
_ORDER = ("<", "<=", ">", ">=", "==", "!=")
_NUMBER_TESTS = ("number", "float", "integer")
# `input_text` and `text` states can hold a `%s` format or a character to repeat, so `%` and `*` on one may be meant.
_TEXT_ENTITY = re.compile(r"['\".](?:input_)?text\.")


class _Bail(Exception):
    pass


@dataclass(frozen=True)
class _Val:
    kind: str = "unknown"  # raw, number, numbers (a list of them), literal, states, domain, object (a state), trigger
    start: int = 0
    end: int = 0
    literal: str = ""  # a number as written, without a minus
    num: str = ""  # a number: int or float, when that is known


_UNKNOWN = _Val()
_BUILTINS = {"states": _Val("states"), "this": _Val("object"), "trigger": _Val("trigger")}
# The names above and the two conversion functions: a template that binds one has its own.
_HA_NAMES = frozenset((*_BUILTINS, "float", "int"))


class _Parser:
    def __init__(self, text: str, start: int, end: int, shadowed: set, hits: list, tested: set):
        self.text, self.shadowed, self.hits, self.tested = text, shadowed, hits, tested
        self.toks, at = [], start
        while at < end:
            m = _TOKEN.match(text, at, end)
            if not m:
                if text[at:end].isspace():
                    break
                raise _Bail
            self.toks.append((m.lastgroup, m.group(m.lastgroup), m.start(m.lastgroup), m.end()))
            at = m.end()
        self.i = 0

    # --- tokens ---

    def peek(self, ahead: int = 0) -> str:
        """The next token as text; a string token is never an operator or a keyword."""
        if self.i + ahead >= len(self.toks):
            return ""
        kind, value = self.toks[self.i + ahead][:2]
        return "'" if kind == "str" else value

    def kind(self) -> str:
        return self.toks[self.i][0] if self.i < len(self.toks) else ""

    def take(self, value: str | None = None) -> str:
        if self.i >= len(self.toks) or (value is not None and self.peek() != value):
            raise _Bail
        self.i += 1
        return self.toks[self.i - 1][1]

    def skip(self, value: str) -> bool:
        if self.peek() != value:
            return False
        self.i += 1
        return True

    def name(self) -> str:
        if self.kind() != "name":
            raise _Bail
        return self.take()

    def done(self):
        if self.i < len(self.toks):
            raise _Bail

    def span(self, value: _Val, start: int) -> _Val:
        return replace(value, start=start, end=self.toks[self.i - 1][3])

    def here(self) -> int:
        if self.i >= len(self.toks):
            raise _Bail
        return self.toks[self.i][2]

    def src(self, value: _Val) -> str:
        return re.sub(r"\s+", "", self.text[value.start : value.end])

    # --- expressions, loosest binding first ---

    def expr(self) -> _Val:
        start = self.here()
        value = self.or_()
        while self.skip("if"):
            self.or_()
            other = self.expr() if self.skip("else") else _UNKNOWN
            same = value.kind == other.kind
            value = self.span(replace(value, literal="", num=value.num if value.num == other.num else "")
                              if same else _UNKNOWN, start)
        return value

    def tuple_(self) -> _Val:
        start = self.here()
        value = self.expr()
        if self.peek() != ",":
            return value
        kinds = {value.kind}
        while self.skip(",") and self.peek() not in ("", ")"):
            kinds.add(self.expr().kind)
        return self.span(_Val("numbers") if kinds == {"number"} else _UNKNOWN, start)

    def or_(self) -> _Val:
        start = self.here()
        value = self.and_()
        while self.skip("or"):
            self.and_()
            value = self.span(_UNKNOWN, start)
        return value

    def and_(self) -> _Val:
        start = self.here()
        value = self.not_()
        while self.skip("and"):
            self.not_()
            value = self.span(_UNKNOWN, start)
        return value

    def not_(self) -> _Val:
        start = self.here()
        if self.skip("not"):
            self.not_()
            return self.span(_UNKNOWN, start)
        return self.compare()

    def compare(self) -> _Val:
        start = self.here()
        left = first = self.math1()
        compared = False
        while True:
            if self.peek() in (*_ORDER, "in"):
                op = self.take()
            elif self.peek() == "not" and self.peek(1) == "in":
                self.i += 2
                op = "not in"
            else:
                return self.span(_UNKNOWN, start) if compared else first
            right, compared = self.math1(), True
            if op in _ORDER:
                self.meet(op, left, right)
            elif left.kind == "raw" and right.kind == "numbers":
                self.hit(op, left, right)
            left = right

    def math(self, ops: tuple, operand) -> _Val:
        start = self.here()
        value = operand()
        while self.peek() in ops:
            op = self.take()
            right = operand()
            self.meet(op, value, right)
            if value.kind == right.kind == "number":
                num = "float" if op == "/" or "float" in (value.num, right.num) else \
                    "int" if value.num == right.num == "int" and op != "**" else ""
                value = self.span(_Val("number", num=num), start)
            else:
                value = self.span(_UNKNOWN, start)
        return value

    def math1(self) -> _Val:
        return self.math(("+", "-"), self.concat)

    def concat(self) -> _Val:
        start = self.here()
        value = self.math2()
        while self.skip("~"):
            self.math2()
            value = self.span(_UNKNOWN, start)
        return value

    def math2(self) -> _Val:
        return self.math(("*", "/", "//", "%"), self.pow_)

    def pow_(self) -> _Val:
        return self.math(("**",), self.unary)

    def unary(self, with_filter: bool = True) -> _Val:
        start = self.here()
        if self.peek() in ("-", "+"):
            minus = self.take() == "-"
            inner = self.unary(False)
            if inner.kind != "number":
                inner = _UNKNOWN
            elif minus:
                inner = replace(inner, literal="")  # `x * -1` is not `x * 1`
            value = self.span(inner, start)
        else:
            value = self.primary()
        value = self.postfix(value, start)
        return self.filters(value, start) if with_filter else value

    def primary(self) -> _Val:
        start, kind = self.here(), self.kind()
        if kind == "str":
            while self.kind() == "str":
                self.take()
            return self.span(_UNKNOWN, start)
        if kind == "num":
            text = self.take().lower()
            num = "float" if not text.startswith("0x") and ("." in text or "e" in text) else "int"
            return self.span(_Val("number", num=num, literal=text), start)
        if kind == "name":
            name = self.take()
            if name in ("true", "false", "True", "False", "none", "None"):
                return self.span(_Val("literal"), start)
            if name in self.shadowed:
                return self.span(_UNKNOWN, start)
            value = _Val(name) if name in ("float", "int") else _BUILTINS.get(name, _UNKNOWN)  # the functions
            return self.span(value, start)
        if self.skip("("):
            if self.skip(")"):
                return self.span(_UNKNOWN, start)
            value = self.tuple_()
            self.take(")")
            return self.span(value, start)
        if self.skip("["):
            kinds = []
            while not self.skip("]"):
                kinds.append(self.expr().kind)
                if not self.skip(","):
                    self.take("]")
                    break
            numbers = kinds and all(k == "number" for k in kinds)
            return self.span(_Val("numbers") if numbers else _UNKNOWN, start)
        if self.skip("{"):
            while not self.skip("}"):
                self.expr()
                self.take(":")
                self.expr()
                if not self.skip(","):
                    self.take("}")
                    break
            return self.span(_UNKNOWN, start)
        raise _Bail

    def postfix(self, value: _Val, start: int) -> _Val:
        while True:
            if self.skip("."):
                if self.kind() not in ("name", "num"):
                    raise _Bail
                value = self.span(self.member(value, self.take()), start)
            elif self.skip("["):
                value = self.subscript(value, start)
            elif self.peek() == "(":
                value = self.call(value, start)
            else:
                return value

    def member(self, value: _Val, name: str | None) -> _Val:
        """`value.name` or `value['name']`; `name` is None for a key that is not written out."""
        if value.kind == "states" and name:
            return _Val("object" if "." in name else "domain")
        if value.kind == "domain":
            return _Val("object")
        if value.kind == "trigger" and name in ("to_state", "from_state"):
            return _Val("object")
        if value.kind == "object" and name == "state":
            return _Val("raw")
        return _UNKNOWN

    def subscript(self, value: _Val, start: int) -> _Val:
        key, parts = None, 0
        while not self.skip("]"):
            if self.skip(":") or self.skip(","):
                parts += 2  # a slice or a tuple of keys
                continue
            first = self.i
            self.expr()
            parts += 1
            if parts == 1 and self.i == first + 1 and self.toks[first][0] == "str":
                key = self.toks[first][1][1:-1]
        found = self.member(value, key) if parts == 1 else _UNKNOWN
        return self.span(found, start)

    def args(self) -> tuple[list, dict]:
        self.take("(")
        positional, named = [], {}
        while not self.skip(")"):
            if self.peek() in ("*", "**"):
                self.take()
                self.expr()
            elif self.kind() == "name" and self.peek(1) == "=":
                name = self.take()
                self.take("=")
                named[name] = self.expr()
            else:
                positional.append(self.expr())
            if not self.skip(","):
                self.take(")")
                break
        return positional, named

    def call(self, value: _Val, start: int) -> _Val:
        positional, named = self.args()
        if value.kind == "states" and (positional or named):
            return self.raw(start)
        if value.kind in ("float", "int"):
            return self.span(self.converted(value.kind, positional[1:2], named), start)
        return self.span(_UNKNOWN, start)

    def raw(self, start: int) -> _Val:
        return self.span(_Val("raw"), start)

    def converted(self, name: str, default: list, named: dict) -> _Val:
        """`float` or `int` hands on a number, or its default: a default that may be text makes it unknown."""
        default = [named["default"]] if "default" in named else default
        if default and default[0].kind not in ("number", "literal"):
            return _UNKNOWN
        return _Val("number", num=name)

    def filters(self, value: _Val, start: int) -> _Val:
        while True:
            if self.skip("|"):
                name = self.name()
                while self.skip("."):
                    name += "." + self.name()
                positional, named = self.args() if self.peek() == "(" else ([], {})
                if name in ("float", "int"):
                    value = self.span(self.converted(name, positional[:1], named), start)
                elif name == "states":
                    value = self.raw(start)
                else:
                    value = self.span(_UNKNOWN, start)
            elif self.peek() == "is":
                value = self.test(value, start)
            elif self.peek() == "(":
                value = self.call(value, start)
            else:
                return value

    def test(self, value: _Val, start: int) -> _Val:
        self.take("is")
        self.skip("not")
        name = self.name()
        while self.skip("."):
            name += "." + self.name()
        if name in _NUMBER_TESTS:
            self.tested.add(self.src(value))
        if self.peek() == "(":
            self.args()
        elif (self.kind() in ("name", "str", "num") or self.peek() in ("[", "{")) and self.peek() not in ("else", "or", "and"):
            if self.peek() == "is":
                raise _Bail
            at = self.here()
            self.postfix(self.primary(), at)
        return self.span(_UNKNOWN, start)

    # --- findings ---

    def meet(self, op: str, left: _Val, right: _Val):
        if left.kind == "raw" and right.kind == "number":
            self.hit(op, left, right)
        elif right.kind == "raw" and left.kind == "number":
            self.hit(op, right, left)

    def hit(self, op: str, raw: _Val, other: _Val):
        read = re.sub(r"\s+", " ", self.text[raw.start : raw.end])
        if op == "*" and other.literal == "1":
            return  # `x * 1` is the same text
        if op in ("*", "%") and _TEXT_ENTITY.search(read):
            return
        self.hits.append((raw.start, self.src(raw), (op, read, other.num)))


def _bound(tokens: list) -> set:
    """The names of `_HA_NAMES` a `set`, `with`, `for`, `macro`, `call` or `import` tag may bind."""
    words = [t[1] for t in tokens]
    word, end = words[0], len(words)
    if word == "set" and "=" in words:
        end = words.index("=")
    elif word == "for" and "in" in words:
        end = words.index("in")
    found = set(words[1:2]) if word == "macro" else set()
    for k in range(1, end):
        # `this.x`, `states('a')` and `x | float` read the name; they do not bind it
        if words[k - 1] not in (".", "|") and words[k + 1 : k + 2] not in (["."], ["("], ["["]):
            found.add(words[k])
    return found & _HA_NAMES


def usages(text: str) -> list[beyond.Usage]:
    hits, tested, shadowed = [], set(), set()
    for a, b in beyond._blocks(text):
        statement = text[a - 1] == "%"
        if text[b : b + 2] != ("%}" if statement else "}}"):
            continue  # never closed: HA does not load it
        if a < b and text[a] in "-+":  # whitespace control
            a += 1
        if a < b and text[b - 1] in "-+":
            b -= 1
        mark = len(hits)
        try:
            p = _Parser(text, a, b, shadowed, hits, tested)
            if not statement:
                p.tuple_()
                p.done()
                continue
            word = p.name()
            if word in ("set", "with", "for", "macro", "call", "from", "import"):
                shadowed |= _bound(p.toks)
            if word in ("if", "elif", "do"):
                p.tuple_()
                p.done()
            elif word == "set":
                while p.kind() == "name" or p.peek() in (",", "(", ")", "."):
                    p.i += 1
                if p.skip("="):  # not `{% set x %}...{% endset %}`
                    p.tuple_()
                    p.done()
            elif word == "with":
                while p.i < len(p.toks):
                    while p.kind() == "name" or p.peek() in (",", "(", ")"):
                        p.i += 1
                    p.take("=")
                    p.expr()
                    p.skip(",")
            elif word == "for":
                while p.peek() not in ("in", ""):
                    p.i += 1
                p.take("in")
                p.or_()
                while p.skip(",") and p.i < len(p.toks):
                    p.or_()
                if p.skip("if"):
                    p.expr()
                p.skip("recursive")
                p.done()
        except (_Bail, RecursionError):
            del hits[mark:]  # not read to the end, so how its parts bind is not known
    return [beyond.Usage("T107", offset, detail) for offset, source, detail in sorted(set(hits)) if source not in tested]
