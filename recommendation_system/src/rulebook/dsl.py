"""The rule language of data/ug_rules.json: tokenizer, parser (AST with source spans) and a bounded,
deterministic evaluator that returns counterexample witnesses.

Grammar (lowest precedence first)::

    expr     := or ('->' expr)?                         implication, right-associative
    or       := and ('or' and)*
    and      := not ('and' not)*
    not      := 'not' not | quant | cmp
    quant    := ('forall' | 'exists') binds ('where' expr)? ':' expr
    binds    := NAME 'in' add (',' NAME 'in' add)*
    cmp      := add (('=='|'!='|'<'|'<='|'>'|'>='|'in'|'not' 'in') add)?
    add      := mul (('+'|'-') mul)*
    mul      := unary ('*' unary)*
    unary    := '-' unary | postfix
    postfix  := primary ('.' NAME | '[' expr ']')*
    primary  := NUMBER | STRING | 'true' | 'false' | '(' expr ')' | '{' expr (',' expr)* '}'
              | ('sum' | 'count') '(' binds ('where' expr)? ':' expr ')'
              | NAME '(' args ')' | NAME

Booleans count as 0/1 in arithmetic (``c.credits * at(c, s)``). Missing data raises MissingData, so a rule that
needs data the model does not have is reported NOT_EVALUATED, never silently passed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional

TOKEN = re.compile(r"""
    (?P<ws>\s+) | (?P<num>\d+(?:\.\d+)?) | (?P<str>"[^"]*") |
    (?P<op>->|==|!=|<=|>=|<|>|\+|-|\*|\(|\)|\[|\]|\{|\}|,|:|\.) |
    (?P<name>[A-Za-z_][A-Za-z_0-9]*)
""", re.X)
KEYWORDS = {"forall", "exists", "in", "where", "and", "or", "not", "true", "false", "sum", "count"}
FUNCTIONS = {"at", "taken", "before", "by", "size"}


class ParseError(ValueError):
    pass


class MissingData(LookupError):
    """The plan model has no value for a name or attribute the rule needs."""


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Tok:
    kind: str
    text: str
    pos: int


def tokenize(src: str) -> list[Tok]:
    out, i = [], 0
    while i < len(src):
        m = TOKEN.match(src, i)
        if not m:
            raise ParseError(f"unexpected character {src[i]!r} at {i}")
        kind = m.lastgroup
        if kind != "ws":
            text = m.group(kind)
            if kind == "name" and text in KEYWORDS:
                kind = "kw"
            out.append(Tok(kind, text, i))
        i = m.end()
    out.append(Tok("eof", "", len(src)))
    return out


# --------------------------------------------------------------------------- AST
@dataclass
class Node:
    span: tuple[int, int] = field(default=(0, 0), kw_only=True)


@dataclass
class Num(Node):
    value: float


@dataclass
class Str(Node):
    value: str


@dataclass
class Bool(Node):
    value: bool


@dataclass
class Name(Node):
    name: str


@dataclass
class Attr(Node):
    obj: Node
    attr: str


@dataclass
class Index(Node):
    obj: Node
    key: Node


@dataclass
class SetLit(Node):
    items: list[Node]


@dataclass
class Call(Node):
    fn: str
    args: list[Node]


@dataclass
class Unary(Node):
    op: str
    arg: Node


@dataclass
class Bin(Node):
    op: str
    left: Node
    right: Node


@dataclass
class Binding:
    var: str
    domain: Node


@dataclass
class Quant(Node):
    kind: str            # forall | exists | sum | count
    binds: list[Binding]
    where: Optional[Node]
    body: Node


class Parser:
    def __init__(self, src: str):
        self.src = src
        self.toks = tokenize(src)
        self.i = 0

    def peek(self, k: int = 0) -> Tok:
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def take(self, text: Optional[str] = None, kind: Optional[str] = None) -> Tok:
        t = self.peek()
        if (text is not None and t.text != text) or (kind is not None and t.kind != kind):
            raise ParseError(f"expected {text or kind} at {t.pos}, got {t.text!r}")
        self.i += 1
        return t

    def at(self, text: str) -> bool:
        return self.peek().text == text and self.peek().kind in ("kw", "op")

    def done(self) -> Node:
        n = self.expr()
        if self.peek().kind != "eof":
            raise ParseError(f"unexpected {self.peek().text!r} at {self.peek().pos}")
        return n

    def _span(self, start: int, n: Node) -> Node:
        n.span = (start, self.toks[self.i - 1].pos + len(self.toks[self.i - 1].text))
        return n

    def expr(self) -> Node:
        s = self.peek().pos
        left = self.or_()
        if self.at("->"):
            self.take("->")
            return self._span(s, Bin("->", left, self.expr()))
        return left

    def or_(self) -> Node:
        s = self.peek().pos
        n = self.and_()
        while self.at("or"):
            self.take("or")
            n = self._span(s, Bin("or", n, self.and_()))
        return n

    def and_(self) -> Node:
        s = self.peek().pos
        n = self.not_()
        while self.at("and"):
            self.take("and")
            n = self._span(s, Bin("and", n, self.not_()))
        return n

    def not_(self) -> Node:
        s = self.peek().pos
        if self.at("not"):
            self.take("not")
            return self._span(s, Unary("not", self.not_()))
        if self.at("forall") or self.at("exists"):
            kind = self.take().text
            binds, where = self.binds_where()
            self.take(":")
            return self._span(s, Quant(kind, binds, where, self.expr()))
        return self.cmp()

    def binds_where(self) -> tuple[list[Binding], Optional[Node]]:
        binds = []
        while True:
            var = self.take(kind="name").text
            self.take("in")
            binds.append(Binding(var, self.add()))
            if self.at(","):
                self.take(",")
                continue
            break
        where = None
        if self.at("where"):
            self.take("where")
            where = self.expr()
        return binds, where

    def cmp(self) -> Node:
        s = self.peek().pos
        left = self.add()
        t = self.peek()
        if t.kind == "op" and t.text in ("==", "!=", "<", "<=", ">", ">="):
            self.take()
            return self._span(s, Bin(t.text, left, self.add()))
        if self.at("in"):
            self.take("in")
            return self._span(s, Bin("in", left, self.add()))
        if self.at("not") and self.peek(1).text == "in":
            self.take("not")
            self.take("in")
            return self._span(s, Bin("not in", left, self.add()))
        return left

    def add(self) -> Node:
        s = self.peek().pos
        n = self.mul()
        while self.peek().kind == "op" and self.peek().text in ("+", "-"):
            op = self.take().text
            n = self._span(s, Bin(op, n, self.mul()))
        return n

    def mul(self) -> Node:
        s = self.peek().pos
        n = self.unary()
        while self.at("*"):
            self.take("*")
            n = self._span(s, Bin("*", n, self.unary()))
        return n

    def unary(self) -> Node:
        s = self.peek().pos
        if self.at("-"):
            self.take("-")
            return self._span(s, Unary("-", self.unary()))
        return self.postfix()

    def postfix(self) -> Node:
        s = self.peek().pos
        n = self.primary()
        while True:
            if self.at("."):
                self.take(".")
                n = self._span(s, Attr(n, self.take(kind="name").text))
            elif self.at("["):
                self.take("[")
                k = self.expr()
                self.take("]")
                n = self._span(s, Index(n, k))
            else:
                return n

    def primary(self) -> Node:
        s = self.peek().pos
        t = self.peek()
        if t.kind == "num":
            self.take()
            return self._span(s, Num(float(t.text)))
        if t.kind == "str":
            self.take()
            return self._span(s, Str(t.text[1:-1]))
        if t.text in ("true", "false") and t.kind == "kw":
            self.take()
            return self._span(s, Bool(t.text == "true"))
        if self.at("("):
            self.take("(")
            n = self.expr()
            self.take(")")
            return n
        if self.at("{"):
            self.take("{")
            items = [self.expr()]
            while self.at(","):
                self.take(",")
                items.append(self.expr())
            self.take("}")
            return self._span(s, SetLit(items))
        if t.kind == "kw" and t.text in ("sum", "count"):
            self.take()
            self.take("(")
            binds, where = self.binds_where()
            self.take(":")
            body = self.expr()
            self.take(")")
            return self._span(s, Quant(t.text, binds, where, body))
        if t.kind == "name":
            self.take()
            if self.at("("):
                self.take("(")
                args = [] if self.at(")") else [self.expr()]
                while self.at(","):
                    self.take(",")
                    args.append(self.expr())
                self.take(")")
                return self._span(s, Call(t.text, args))
            return self._span(s, Name(t.text))
        raise ParseError(f"unexpected {t.text!r} at {t.pos}")


def parse(src: str) -> Node:
    return Parser(src).done()


def walk(n: Any) -> Iterator[Any]:
    yield n
    if isinstance(n, Node):
        for v in n.__dict__.values():
            if isinstance(v, Node):
                yield from walk(v)
            elif isinstance(v, list):
                for x in v:
                    if isinstance(x, (Node, Binding)):
                        yield from walk(x)
    elif isinstance(n, Binding):
        yield from walk(n.domain)


def free_names(n: Node) -> tuple[set[str], set[str], set[str]]:
    """(names read from the model, attributes accessed, functions called), excluding bound variables."""
    names, attrs, fns = set(), set(), set()

    def go(x: Any, bound: frozenset[str]) -> None:
        if isinstance(x, Name):
            if x.name not in bound:
                names.add(x.name)
        elif isinstance(x, Attr):
            attrs.add(x.attr)
            go(x.obj, bound)
        elif isinstance(x, Call):
            fns.add(x.fn)
            for a in x.args:
                go(a, bound)
        elif isinstance(x, Quant):
            b = set(bound)
            for bd in x.binds:
                go(bd.domain, frozenset(b))
                b.add(bd.var)
            if x.where is not None:
                go(x.where, frozenset(b))
            go(x.body, frozenset(b))
        elif isinstance(x, Node):
            for v in x.__dict__.values():
                if isinstance(v, Node):
                    go(v, bound)
                elif isinstance(v, list):
                    for y in v:
                        if isinstance(y, Node):
                            go(y, bound)
    go(n, frozenset())
    return names, attrs, fns


# --------------------------------------------------------------------------- evaluation
class Evaluator:
    """Evaluates against a model exposing ``lookup(name)``, ``attr(obj, name)`` and the predicates
    ``at(c, s)``, ``taken(c)``, ``before(c, s)``, ``by(c, s)``. Every node visit is counted against a budget,
    so evaluation is bounded and a runaway formula is an ERROR, not a hang."""

    def __init__(self, model: Any, src: str, budget: int = 2_000_000):
        self.m = model
        self.src = src
        self.budget = budget
        self.steps = 0

    def _tick(self) -> None:
        self.steps += 1
        if self.steps > self.budget:
            raise BudgetExceeded(f"evaluation exceeded {self.budget} steps")

    def text(self, n: Node) -> str:
        return self.src[n.span[0]:n.span[1]]

    # -- bindings
    def bindings(self, q: Quant, env: dict[str, Any]) -> Iterator[dict[str, Any]]:
        def rec(k: int, e: dict[str, Any]) -> Iterator[dict[str, Any]]:
            if k == len(q.binds):
                if q.where is None or truthy(self.ev(q.where, e)):
                    yield e
                return
            b = q.binds[k]
            dom = self.ev(b.domain, e)
            for v in (dom.values() if isinstance(dom, dict) else dom):
                self._tick()
                yield from rec(k + 1, {**e, b.var: v})
        yield from rec(0, env)

    def ev(self, n: Node, env: dict[str, Any]) -> Any:
        self._tick()
        if isinstance(n, Num):
            return int(n.value) if n.value.is_integer() else n.value
        if isinstance(n, (Str, Bool)):
            return n.value
        if isinstance(n, Name):
            if n.name in env:
                return env[n.name]
            return self.m.lookup(n.name)
        if isinstance(n, Attr):
            return self.m.attr(self.ev(n.obj, env), n.attr)
        if isinstance(n, Index):
            obj, key = self.ev(n.obj, env), self.ev(n.key, env)
            try:
                return obj[key]
            except (KeyError, IndexError, TypeError):
                raise MissingData(f"{self.text(n.obj)}[{key!r}]") from None
        if isinstance(n, SetLit):
            return {self.ev(x, env) for x in n.items}
        if isinstance(n, Call):
            args = [self.ev(a, env) for a in n.args]
            if n.fn == "size":
                return len(args[0])
            if n.fn in ("at", "taken", "before", "by"):
                return getattr(self.m, n.fn)(*args)
            raise MissingData(f"function {n.fn}()")
        if isinstance(n, Unary):
            if n.op == "not":
                return not truthy(self.ev(n.arg, env))
            return -num(self.ev(n.arg, env))
        if isinstance(n, Bin):
            op = n.op
            if op == "->":
                return (not truthy(self.ev(n.left, env))) or truthy(self.ev(n.right, env))
            if op == "and":
                return truthy(self.ev(n.left, env)) and truthy(self.ev(n.right, env))
            if op == "or":
                return truthy(self.ev(n.left, env)) or truthy(self.ev(n.right, env))
            a, b = self.ev(n.left, env), self.ev(n.right, env)
            if op in ("in", "not in"):
                hit = member(a, b)
                return hit if op == "in" else not hit
            if op in ("+", "-", "*"):
                a, b = num(a), num(b)
                return a + b if op == "+" else a - b if op == "-" else a * b
            return compare(op, a, b)
        if isinstance(n, Quant):
            if n.kind == "forall":
                return all(truthy(self.ev(n.body, e)) for e in self.bindings(n, env))
            if n.kind == "exists":
                return any(truthy(self.ev(n.body, e)) for e in self.bindings(n, env))
            if n.kind == "sum":
                return sum(num(self.ev(n.body, e)) for e in self.bindings(n, env))
            return sum(1 for e in self.bindings(n, env) if truthy(self.ev(n.body, e)))
        raise ParseError(f"cannot evaluate {type(n).__name__}")

    # -- counterexamples
    def violations(self, n: Node, env: dict[str, Any], limit: int = 50) -> list[dict[str, Any]]:
        """The bindings under which the formula fails, found by descending through the parts that must hold:
        an implication whose premise holds, both sides of 'and', every binding of a 'forall'."""
        self._tick()
        if isinstance(n, Bin) and n.op == "->":
            if not truthy(self.ev(n.left, env)):
                return []
            return self.violations(n.right, env, limit)
        if isinstance(n, Bin) and n.op == "and":
            v = self.violations(n.left, env, limit)
            return v + self.violations(n.right, env, max(0, limit - len(v)))
        if isinstance(n, Quant) and n.kind == "forall":
            out: list[dict[str, Any]] = []
            for e in self.bindings(n, env):
                if len(out) >= limit:
                    break
                if not truthy(self.ev(n.body, e)):
                    out.append({"binding": {b.var: e[b.var] for b in n.binds}, "measures": self.measures(n.body, e),
                                "failed": self.text(n.body)})
            return out
        if not truthy(self.ev(n, env)):
            return [{"binding": {}, "measures": self.measures(n, env), "failed": self.text(n)}]
        return []

    def measures(self, n: Node, env: dict[str, Any], depth: int = 3) -> dict[str, Any]:
        """Values of the aggregates and model quantities a failing condition compares, for the explanation."""
        out: dict[str, Any] = {}

        def go(x: Node, d: int) -> None:
            if d < 0 or len(out) >= 6:
                return
            if isinstance(x, Quant) and x.kind in ("sum", "count"):
                try:
                    out[self.text(x)] = self.ev(x, env)
                except Exception:
                    pass
                return
            if isinstance(x, (Name, Attr, Index)) and not (isinstance(x, Name) and x.name in env):
                try:
                    v = self.ev(x, env)
                    if isinstance(v, (int, float, str, bool)):
                        out[self.text(x)] = v
                except Exception:
                    pass
                return
            if isinstance(x, (Bin, Unary)):
                for c in ((x.left, x.right) if isinstance(x, Bin) else (x.arg,)):
                    go(c, d - 1)
        go(n, depth)
        return out


def truthy(v: Any) -> bool:
    return bool(v)


def num(v: Any) -> float:
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return v
    raise MissingData(f"expected a number, got {v!r}")


def member(a: Any, b: Any) -> bool:
    if isinstance(a, (list, tuple)):  # an OR-group of alternatives: any member counts
        return any(member(x, b) for x in a)
    if isinstance(b, dict):
        return a in b
    if isinstance(b, (list, tuple, set, frozenset, str)):
        return a in b
    raise MissingData(f"cannot test membership in {type(b).__name__}")


def compare(op: str, a: Any, b: Any) -> bool:
    if op == "==":
        return a == b
    if op == "!=":
        return a != b
    if isinstance(a, bool) or isinstance(b, bool) or isinstance(a, (int, float)) or isinstance(b, (int, float)):
        a, b = num(a), num(b)
    try:
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    except TypeError:
        raise MissingData(f"cannot compare {a!r} {op} {b!r}") from None
