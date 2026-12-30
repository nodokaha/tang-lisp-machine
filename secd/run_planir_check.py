#!/usr/bin/env python3
"""Plan IR 検査器（planir.lsp）の SECD 言語検証。

planir.lsp はモニタの (save planir) で入れる単体
プログラム（define 列＋本体、*eof* はホスト側）。
sim では機上 reader と同じ表現に合わせるため、
quote 内のシンボルを文字コードのリストへ変換して
から prog.transform でコンパイルし、secd_sim で
実行する（run_gps1_check.py と同じ作法）。

確認: 括弧バランス、let 本体が1式であること、
(1) read-only 下で write を含む計画が実行前に
弾かれ、read だけの計画は通ること、(2) staged で
write が patch 化され write が残らないこと、
(3) 重複 read が畳まれること、(4) 独立 read 3件が
par にまとまり（seq 平坦化で裸の par になる）、
同一対象 read->write->read は持ち上がらず、
書き換え前後で検査結論（read-only/staged/patch数）が
同じこと、(5) ネスト seq が平坦化されること、
(6) 独立 write 2件と write+独立 read の混在が
par 化し、同一対象 write 同士は par 化しないこと。
注: par-b（read GPS1 / write OUT / read ELIZA）は
独立 write 持ち上げの追加で全体が par 化するよう
期待値を更新した（対象が互いに交わらないため正しい）。
遷移数とイメージサイズも出す。実機反映はしない
（カード交換待ち）。

Run from the tang/ directory:  python3 secd/run_planir_check.py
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

EXPECTED_OUT = (
    "row write-fs read-fs \n"
    "read-only reject\n"
    "read-only-read accept\n"
    "staged (seq (par (read GPS1) (read ELIZA)) "
    "(patch OUT RESULT))\n"
    "patches 1 writes 0\n"
    "staged-check accept\n"
    "before (seq (read GPS1) (read GPS1) "
    "(read ELIZA) (print DONE))\n"
    "after (seq (read GPS1) (read ELIZA) (print DONE))\n"
    "reads 3->2\n"
    "staged-eval reject\n"
    "staged-unknown reject\n"
    "par-a (par (read GPS1) (read ELIZA) "
    "(read STUDENT))\n"
    "par-b (par (read GPS1) (write OUT RESULT) "
    "(read ELIZA))\n"
    "par-c (seq (read OUT) (write OUT RESULT) "
    "(read OUT))\n"
    "par-dedup (seq (par (read GPS1) (read ELIZA)) "
    "(print DONE))\n"
    "flat-a (seq (read GPS1) (read ELIZA) "
    "(print DONE))\n"
    "par-w (par (write OUT RESULT) "
    "(write LOG DONE))\n"
    "par-ww (seq (write OUT A) (write OUT B))\n"
    "par-mix (seq (par (write OUT RESULT) "
    "(read GPS1)) (print DONE))\n"
    "par-check same\n"
)


def main():
    ok = True

    def check(name, cond, detail=''):
        nonlocal ok
        print(('PASS ' if cond else 'FAIL ') + name +
              (f'  {detail}' if detail and not cond else ''))
        ok = ok and cond

    text = open(os.path.join(HERE, 'planir.lsp')).read()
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
    print('--- planir output ---')
    print(out, end='')
    print('---------------------')
    check('result is all-checks-pass (1)', result == 1,
          f'{result!r}')
    check('output matches expected checker trace',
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
