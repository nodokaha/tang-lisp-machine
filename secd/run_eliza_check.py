#!/usr/bin/env python3
"""PAIP Eliza (ch.5 eliza1.lisp) の SECD 言語移植検証。

eliza.lsp はモニタの (save eliza) で入れる単体
プログラム（define 列＋本体、*eof* はホスト側）。
sim では機上 reader と同じ表現に合わせるため、
quote 内のシンボルを文字コードのリストへ変換して
から prog.transform でコンパイルし、secd_sim で
実行する（run_gps1_check.py と同じ作法）。対話
入力は m.input へバイト列で与える（run_io_check.py
の作法）。応答選択は乱数でなく決定的ローテー
ションなので、出力は毎回同じになる。

確認: 括弧バランス、let 本体が1式であること、
(1) hello / i want / i feel / i am / mother /
未知入力フォールバック / bye の通常対話、
(2) 大文字・視点変換（you->i, me->you）・no /
sorry / dream / my name is ?y（単一変数）/ quit、
(3) 空行の読み飛ばしと EOF での終了。
遷移数とイメージサイズも出す。実機反映はしない
（新モニタのカード反映後に (save eliza) ->
(run eliza) で確認する）。

Run from the tang/ directory:  python3 secd/run_eliza_check.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import secd_sim  # noqa: E402
import prog  # noqa: E402
import export_image  # noqa: E402
from run_gps1_check import (  # noqa: E402
    check_balance, check_let_bodies, convert_quotes)

# (name, input, expected output, expected exchanges)
SESSIONS = [
    (
        'dialogue',
        b'hello\n'
        b'i want a pony\n'
        b'i feel sad\n'
        b'i am tired\n'
        b'my mother is kind\n'
        b'the weather is nice today\n'
        b'bye\n',
        'eliza> how do you do. please state your problem.\n'
        'eliza> why do you want a pony\n'
        'eliza> do you often feel sad ?\n'
        'eliza> why do you say you are tired\n'
        'eliza> tell me more about your family\n'
        'eliza> tell me more about that\n'
        'eliza> goodbye\n',
        6,
    ),
    (
        'viewpoint',
        b'I WAS wondering if you remember me\n'
        b'no\n'
        b'sorry\n'
        b'i dream about computers\n'
        b'my name is seiryo\n'
        b'quit\n',
        'eliza> do you really think its likely that '
        'i remember you\n'
        'eliza> you are being a bit negative\n'
        'eliza> please do not apologize\n'
        'eliza> do you dream often\n'
        'eliza> nice to meet you seiryo\n'
        'eliza> goodbye\n',
        5,
    ),
    (
        'empty-line+eof',
        b'\nhello\n',
        'eliza> eliza> how do you do. please state '
        'your problem.\n'
        'eliza> goodbye\n',
        1,
    ),
]


def main():
    ok = True

    def check(name, cond, detail=''):
        nonlocal ok
        print(('PASS ' if cond else 'FAIL ') + name +
              (f'  {detail}' if detail and not cond else ''))
        ok = ok and cond

    text = open(os.path.join(HERE, 'eliza.lsp')).read()
    check('paren balance', check_balance(text))
    forms = prog.parse_all(text)
    check('let bodies are single-expression',
          all(check_let_bodies(f) for f in forms))
    forms = [convert_quotes(f) for f in forms]
    expr = prog.transform(forms)
    code = secd_sim.compile_expr(expr, [], [('STOP',)])
    total_transitions = 0
    for name, inp, want_out, want_n in SESSIONS:
        m = secd_sim.SECD(code)
        m.input = list(inp)
        result = m.run(limit=10000000)
        out = bytes(m.out_chars).decode('ascii')
        total_transitions += sum(m.counts.values())
        print(f'--- eliza session {name} ---')
        for line in inp.decode('ascii').splitlines():
            print(f'input: {line}')
        print(out, end='')
        print('------------------------------')
        check(f'{name} exchanges', result == want_n,
              f'{result!r}')
        check(f'{name} output matches expected',
              out == want_out, f'{out!r}')
    heap, _regs = export_image.build(expr, [('STOP',)])
    print(f'transitions: {total_transitions}')
    cells = len(heap.cells) - 1
    print(f'image cells: {cells}  bytes: {512 + cells * 8}')
    print(f'program text: {len(text)} chars')
    print('ALL PASS' if ok else 'FAILURES PRESENT')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
