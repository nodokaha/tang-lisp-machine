#!/usr/bin/env python3
"""C1 differential check: COMP.LSP (TangLisp) vs secd_sim.py compiler.

For every test expression, the Python compiler's output is rendered
in the same text shape TangLisp's (print ...) produces, and the two
are compared exactly.  Run: python3 comp_diff.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TANG = os.path.dirname(HERE)
sys.path.insert(0, TANG)
import secd_sim  # noqa: E402
sys.path.insert(0, HERE)
import golden  # noqa: E402
import prelude  # noqa: E402

HOST = '/tmp/lisp_host'
RENAME = {'fact': 'f', 'fib': 'g', 'even?': 'e?', 'odd?': 'o?',
          'sum': 's'}

EXTRA = [
    ['quote', [1, 2, 3]],
    ['quote', 'hello'],
    ['print', ['+', 1, 2]],
    ['call/cc', ['lambda', ['k'], ['k', 42]]],
    [['lambda', ['k'], 7],
     ['call/cc', ['lambda', ['c'], 'c']]],
    ['letrec', [['a', 1], ['b', 2]], ['+', 'a', 'b']],
    ['if', ['<', 1, 2], ['quote', [9, 9]], 0],
    ['set-car!', ['quote', [1, 2]], 9],
    ['atom?', ['quote', [1]]],
    ['null?', ['quote', []]],
]


def val_text(v):
    if v is None:
        return '()'
    if isinstance(v, bool):
        return 't' if v else 'f'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return v
    return '(' + ' '.join(val_text(x) for x in v) + ')'


def instr_text(ins):
    op = ins[0]
    if len(ins) == 1:
        return op
    if op == 'LD':
        return f"(LD {ins[1][0]} {ins[1][1]})"
    if op == 'LDC':
        return f"(LDC {val_text(ins[1])})"
    if op == 'LDF':
        return f"(LDF {code_text(ins[1])})"
    if op in ('SEL', 'SELT'):
        return f"({op} {code_text(ins[1])} {code_text(ins[2])})"
    if op == 'PRIM':
        return f"(PRIM {ins[1]} {ins[2]})"
    if op == 'CC':
        return f"(CC {code_text(ins[1])})"
    raise ValueError(op)


def code_text(code):
    return '(' + ' '.join(instr_text(i) for i in code) + ')'


def expr_text(e):
    if isinstance(e, list):
        return '(' + ' '.join(expr_text(x) for x in e) + ')'
    if e is None:
        return '()'
    return str(e)


def renamed(e):
    if isinstance(e, str):
        return RENAME.get(e, e)
    if isinstance(e, list):
        return [renamed(x) for x in e]
    return e


def has_quote(e):
    return isinstance(e, list) and bool(e) and (
        e[0] == 'quote' or any(has_quote(x) for x in e))


def wrap(form, width=110):
    """Split a one-line form across lines at spaces (REPL continuation)."""
    out, cur = [], ''
    for tok in form.split(' '):
        if cur and len(cur) + 1 + len(tok) > width:
            out.append(cur)
            cur = tok
        else:
            cur = cur + ' ' + tok if cur else tok
    if cur:
        out.append(cur)
    return '\n'.join(out) + '\n'


def main():
    if not os.path.exists(HOST):
        subprocess.run(['bash', 'build_host.sh'],
                       cwd=os.path.join(TANG, 'lisp-sd', 'hosttest'),
                       check=True)
    exprs = [t[1] for t in secd_sim.TESTS] + EXTRA
    exprs += [t[1] for t in golden.CC_TESTS]
    skipped = 0
    for t in golden.WIND_TESTS:
        e = prelude.wrap(t[1])
        if len(f"(compile (quote {expr_text(e)}))") <= 370:
            exprs.append(e)
        else:
            skipped += 1  # too big for one REPL form; C2 territory
    if skipped:
        print(f'note: {skipped} wind tests skipped (form > 370 chars)')
    cases = []          # (expr_for_python, form_text)
    for e in exprs:
        form = f"(compile (quote {expr_text(e)}))"
        pe = e
        if len(form) > 370:
            assert not has_quote(e), 'oversized quoted expr'
            pe = renamed(e)
            form = f"(compile (quote {expr_text(pe)}))"
            assert len(form) <= 370, f'still oversized: {len(form)}'
        cases.append((pe, form))
    expected = [code_text(secd_sim.compile_expr(pe, [], [('STOP',)]))
                for pe, _ in cases]

    raw = open(os.path.join(HERE, 'COMP.LSP')).read()
    # Comment-only lines make the REPL print a harmless
    # "unexpected end of input"; drop them for a clean run.
    src = '\n'.join(l for l in raw.split('\n')
                    if l.strip() and not l.lstrip().startswith(';'))
    driver = '\n' + src + '\n' + ''.join(wrap(f) for _, f in cases)
    inp = '/tmp/comp_diff_in.lsp'
    with open(inp, 'w') as fh:
        fh.write(driver)
    with open(inp) as fh:
        out = subprocess.run([HOST], stdin=fh, capture_output=True,
                             text=True, timeout=120).stdout
    errs = [l for l in out.split('\n')
            if 'ERR:' in l and 'unexpected end of input' not in l]
    if errs:
        print('host reported errors:')
        print('\n'.join(errs))
        return 1
    got = [l.strip() for l in out.split('\n')
           if (l.startswith('((') or l.startswith('(DUM'))
           and not l.startswith('((+')]  # drop the PRIMT value line
    ok = True
    if len(got) != len(expected):
        print(f'line count: got {len(got)}, expected {len(expected)}')
        ok = False
    for i, (g, e) in enumerate(zip(got, expected)):
        if g != e:
            ok = False
            print(f'case {i}: MISMATCH')
            for j, (a, b) in enumerate(zip(g, e)):
                if a != b:
                    print(f'  first diff at char {j}:')
                    print(f'  got      ...{g[max(0, j-40):j+40]}')
                    print(f'  expected ...{e[max(0, j-40):j+40]}')
                    break
            else:
                print(f'  length differs: got {len(g)}, exp {len(e)}')
    print(f'{sum(1 for g, e in zip(got, expected) if g == e)}'
          f'/{len(expected)} cases match')
    print('ALL PASS' if ok and len(got) == len(expected) else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
