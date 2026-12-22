#!/usr/bin/env python3
"""Pack a symbolic SECD code list into TangLisp defines whose
forms each fit the 384-char REPL limit.

The compiled code list can be far longer than one readable form,
so it is transported as chunk defines plus assembly expressions:

    (define K0 (quote (<instr> ...)))            ; plain chunk
    (define K1 (list (list (quote LDF) K2)))     ; big element
    (define CODE (append K0 (append K1 K3)))     ; assembly

Chunk boundaries fall between instructions.  An instruction
whose own text is too long (an LDF/CC body or SEL/SELT branch)
is rebuilt from chunk defines of its sub-code.  A chunk mixing
plain instructions with rebuilt elements is assembled with
append over (quote ...) segments and element names.  Constants
inside LDC must be small (true for the whole test corpus).
The consumer must define a binary (append a b) first.
"""


def parse(text):
    toks = text.replace('(', ' ( ').replace(')', ' ) ').split()
    pos = 0

    def one():
        nonlocal pos
        t = toks[pos]
        pos += 1
        if t == '(':
            out = []
            while toks[pos] != ')':
                out.append(one())
            pos += 1
            return out
        try:
            return int(t)
        except ValueError:
            return t

    return one()


def render(v):
    if isinstance(v, list):
        return '(' + ' '.join(render(x) for x in v) + ')'
    return str(v)


class _Ref:
    """A define name whose value is a one-element code list."""

    def __init__(self, name):
        self.name = name


class Packer:
    LIMIT = 260

    def __init__(self):
        self.defs = []
        self.n = 0

    def define(self, expr_text):
        name = f'K{self.n}'
        self.n += 1
        form = f'(define {name} {expr_text})'
        assert len(form) <= 370, f'form too long: {form[:60]}...'
        self.defs.append(form)
        return name

    def chunk_expr(self, items):
        """Expression evaluating to the list of items, where an
        item is plain data or a _Ref to a one-element list."""
        segs = []   # ('q', [plain...]) or ('r', name)
        for it in items:
            if isinstance(it, _Ref):
                segs.append(('r', it.name))
            elif segs and segs[-1][0] == 'q':
                segs[-1][1].append(it)
            else:
                segs.append(('q', [it]))
        parts = [f'(quote {render(seg)})' if kind == 'q' else seg
                 for kind, seg in segs]
        expr = parts[-1]
        for part in reversed(parts[:-1]):
            expr = f'(append {part} {expr})'
        return expr

    def code_value(self, code):
        """A define name whose value is the code list."""
        def cost(items):
            return sum(12 if isinstance(x, _Ref) else len(render(x))
                       for x in items)

        chunks, chunk = [], []
        for el in code:
            piece = el if len(render(el)) <= self.LIMIT \
                else self.element_ref(el)
            if chunk and cost(chunk + [piece]) > 300:
                chunks.append(chunk)
                chunk = [piece]
            else:
                chunk = chunk + [piece]
        if chunk or not chunks:
            chunks.append(chunk)
        names = [self.define(self.chunk_expr(c)) for c in chunks]
        if len(names) == 1:
            return names[0]
        expr = names[-1]
        for nm in reversed(names[:-1]):
            expr = f'(append {nm} {expr})'
        return self.define(expr)

    def element_ref(self, el):
        op = el[0]
        if op in ('LDF', 'CC'):
            body = self.code_value(el[1])
            expr = f'(list (list (quote {op}) {body}))'
        elif op in ('SEL', 'SELT'):
            t = self.code_value(el[1])
            f = self.code_value(el[2])
            expr = f'(list (list (quote {op}) {t} {f}))'
        else:
            raise ValueError(f'oversized element: {op}')
        return _Ref(self.define(expr))


def pack(code):
    """code: parsed symbolic code list -> Lisp source text."""
    p = Packer()
    top = p.code_value(code)
    p.defs.append(f'(define CODE {top})')
    return '\n'.join(p.defs) + '\n'
