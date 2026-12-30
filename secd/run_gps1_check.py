#!/usr/bin/env python3
"""PAIP GPS1 (ch.4 gps1.lisp) の SECD 言語移植検証。

gps1.lsp はモニタの (save gps) で入れる単体プログラム
（define 列＋本体、*eof* はホスト側）。sim では機上
reader と同じ表現に合わせるため、quote 内のシンボルを
文字コードのリストへ変換してから prog.transform で
コンパイルし、secd_sim で実行する。

確認: 括弧バランス、let 本体が1式であること、学校へ
行く例（son-at-home → son-at-school）の実行順・solved・
最終状態、遷移数とイメージサイズ。

Run from the tang/ directory:  python3 secd/run_gps1_check.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import secd_sim  # noqa: E402
import prog  # noqa: E402
import export_image  # noqa: E402

EXPECTED_OUT = (
    "executing look-up-number\n"
    "executing telephone-shop\n"
    "executing tell-shop-problem\n"
    "executing give-shop-money\n"
    "executing shop-installs-battery\n"
    "executing drive-son-to-school\n"
    "solved\n"
    "state son-at-school car-works shop-has-money "
    "shop-knows-problem in-communication-with-shop "
    "know-phone-number car-needs-battery have-phone-book \n"
)


def check_balance(text):
    depth = 0
    for line in text.splitlines():
        code = line.split(';', 1)[0]
        for ch in code:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth < 0:
                    return False
    return depth == 0


def check_let_bodies(form):
    """let の本体がちょうど1式であることを再帰確認する。"""
    if not isinstance(form, list) or not form:
        return True
    if form[0] == 'let' and len(form) != 3:
        return False
    return all(check_let_bodies(e) for e in form)


def machine_quote(v):
    """quote の中身を機上表現へ: シンボル→文字コード列、
    リスト→[car, cdr] 対ツリー（prog._quote_convert と同形）。"""
    if isinstance(v, str):
        out = None
        for code in reversed([ord(c) for c in v]):
            out = [code, out]
        return out
    if isinstance(v, list):
        # 既に _quote_convert 済みの対ツリー [car, cdr]
        return [machine_quote(v[0]), machine_quote(v[1])]
    return v


def convert_quotes(form):
    if isinstance(form, list) and form:
        if form[0] == 'quote' and len(form) == 2:
            return ['quote', machine_quote(form[1])]
        return [convert_quotes(e) for e in form]
    return form


def main():
    ok = True

    def check(name, cond, detail=''):
        nonlocal ok
        print(('PASS ' if cond else 'FAIL ') + name +
              (f'  {detail}' if detail and not cond else ''))
        ok = ok and cond

    text = open(os.path.join(HERE, 'gps1.lsp')).read()
    check('paren balance', check_balance(text))
    forms = prog.parse_all(text)
    check('let bodies are single-expression',
          all(check_let_bodies(f) for f in forms))
    forms = [convert_quotes(f) for f in forms]
    expr = prog.transform(forms)
    code = secd_sim.compile_expr(expr, [], [('STOP',)])
    m = secd_sim.SECD(code)
    result = m.run(limit=10000000)
    out = bytes(m.out_chars).decode('ascii')
    transitions = sum(m.counts.values())
    print('--- gps1 output ---')
    print(out, end='')
    print('-------------------')
    check('result is solved (1)', result == 1, f'{result!r}')
    check('output matches expected plan + final state',
          out == EXPECTED_OUT, f'{out!r}')
    heap, _regs = export_image.build(expr, [('STOP',)])
    print(f'transitions: {transitions}')
    cells = len(heap.cells) - 1
    print(f'image cells: {cells}  bytes: {512 + cells * 8}')
    print(f'program text: {len(text)} chars')
    print('ALL PASS' if ok else 'FAILURES PRESENT')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
