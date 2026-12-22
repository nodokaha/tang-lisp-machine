#!/usr/bin/env python3
"""C3c-1 differential check: the compiler written in the SECD
language (compsecd.py) vs secd_sim.compile_expr.

For every corpus expression, both sides start from the same TEXT:
the Python side parses it with prog.parse_all (which normalizes
quoted constants to pair trees, matching the reader's shapes) and
compiles with compile_expr; the machine side runs the reader +
SECD-language compiler on PrintSECD and prints the symbolic code.
The printed code is parsed back with parse_all and compared
structurally against the Python code converted to the reader
representation (names -> char-code lists).

Run: python3 run_comp_check.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TANG = os.path.dirname(HERE)
sys.path.insert(0, TANG)
sys.path.insert(0, HERE)
import secd_sim  # noqa: E402
import golden  # noqa: E402
import prelude  # noqa: E402
import prog  # noqa: E402
import compsecd  # noqa: E402
import comp_diff  # noqa: E402


def plist(items):
    out = None
    for x in reversed(items):
        out = [x, out]
    return out


def chars_rep(s):
    return plist([ord(c) for c in s])


def val_rep(v):
    """An LDC constant in pair-tree form -> reader representation."""
    if v is None:
        return None
    if v is True:
        return chars_rep('t')
    if v is False:
        return chars_rep('f')
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        return chars_rep(v)
    return [val_rep(v[0]), val_rep(v[1])]


def instr_rep(ins):
    op = ins[0]
    if len(ins) == 1:
        return chars_rep(op)
    if op == 'LD':
        return plist([chars_rep('LD'), ins[1][0], ins[1][1]])
    if op == 'LDC':
        return plist([chars_rep('LDC'), val_rep(ins[1])])
    if op == 'LDF':
        return plist([chars_rep('LDF'), code_rep(ins[1])])
    if op in ('SEL', 'SELT'):
        return plist([chars_rep(op), code_rep(ins[1]),
                      code_rep(ins[2])])
    if op == 'PRIM':
        return plist([chars_rep('PRIM'), chars_rep(ins[1]), ins[2]])
    if op == 'CC':
        return plist([chars_rep('CC'), code_rep(ins[1])])
    raise ValueError(op)


def code_rep(code):
    return plist([instr_rep(i) for i in code])


def normalize(e):
    """parse_all reads () as None; a zero-param lambda's params
    must be [] for compile_expr (the machine-side compiler treats
    a None frame as an empty frame, so indices agree)."""
    if isinstance(e, list):
        e = [normalize(x) for x in e]
        if len(e) >= 2 and e[0] == 'lambda' and e[1] is None:
            e[1] = []
    return e


def to_nary(v):
    """Pair tree -> the n-ary list shape prog.parse_all produces."""
    if not isinstance(v, list):
        return v
    out = [to_nary(v[0])]
    if v[1] is not None:
        out += to_nary(v[1])
    return out


def main():
    exprs = [t[1] for t in secd_sim.TESTS]
    exprs += comp_diff.EXTRA
    exprs += [t[1] for t in golden.CC_TESTS]
    exprs += [prelude.wrap(t[1]) for t in golden.WIND_TESTS]
    exprs += [['getchar'],
              ['putchar', 65],
              ['let', [['x', ['getchar']]], ['putchar', 'x']]]

    code, _ = prog.compile_program_text(compsecd.program_text(),
                                        [('STOP',)])
    ok = 0
    for i, e in enumerate(exprs):
        text = prog.render(e)
        sexpr = normalize(prog.parse_all(text)[0])
        expected = code_rep(secd_sim.compile_expr(sexpr, [],
                                                  [('STOP',)]))
        m = golden.PrintSECD(code)
        m.input = [b for b in (text + ' ').encode()]
        m.run(limit=100_000_000)
        out = bytes(m.out_chars).decode()
        if not out.strip():
            print(f'case {i}: no output; text={text[:60]}')
            continue
        got = prog.parse_all(out)[0]
        if got == to_nary(expected):
            ok += 1
        else:
            print(f'case {i}: MISMATCH text={text[:80]}')
            print(f'  got      {out[:200]}')
            print(f'  expected {golden.format_value(expected)[:200]}')
    print(f'{ok}/{len(exprs)} cases match')
    print('ALL PASS' if ok == len(exprs) else 'FAIL')
    return 0 if ok == len(exprs) else 1


if __name__ == '__main__':
    sys.exit(main())
