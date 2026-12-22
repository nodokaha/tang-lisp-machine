#!/usr/bin/env python3
"""C3a シミュレータ検証：prog.py のプログラム変換。

- WIND 4本：prelude の束縛を define 列のプログラムテキスト
  として書き、変換結果が prelude.wrap と構造一致すること、
  結果・出力・遷移数がゴールデンと一致すること。
- プログラム事例 p1..p7：相互再帰（距離あり）、値 define、
  スタブ＋set! マージ、糖衣＋複数ボディ、本体の直列評価、
  COMP.LSP 型の alist 参照、プログラム版 fib。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import secd_sim  # noqa: E402
import golden  # noqa: E402
import prelude  # noqa: E402
import prog  # noqa: E402

STOP = [('STOP',)]
PRINT_STOP = [('PRINT',), ('STOP',)]

CASES = [
    # name, program text, expected result, expected prints
    ('p1 mutual recursion across defines',
     """
     (define (even? n) (if (= n 0) 1 (odd? (- n 1))))
     (define (odd? n) (if (= n 0) 0 (even? (- n 1))))
     (even? 10)
     """, '1', []),
    ('p2 value define used at call time',
     """
     (define primes (quote (2 3 5 7)))
     (define (sum xs) (if (null? xs) 0 (+ (car xs) (sum (cdr xs)))))
     (sum primes)
     """, '17', []),
    ('p3 stub + set! merge, forward reference',
     """
     (define f 0)
     (define (g n) (f n))
     (set! f (lambda (n) (if (= n 0) 1 (* n (f (- n 1))))))
     (g 5)
     """, '120', []),
    ('p4 sugar define with multi-body lambda',
     """
     (define (f x) (print x) (+ x 1))
     (f 41)
     """, '42', ['41']),
    ('p5 body sequence with effects',
     """
     (define x 10)
     (print x)
     (+ x 5)
     """, '15', ['10']),
    ('p6 alist lookup (COMP.LSP shape)',
     """
     (define tbl (quote ((ADD 0) (SUB 1) (MUL 2))))
     (define (lk n t)
       (if (null? t) 0
       (if (= n (car (car t))) (car (cdr (car t)))
           (lk n (cdr t)))))
     (lk (quote MUL) tbl)
     """, '2', []),
    ('p7 program fib',
     """
     (define (fib n)
       (if (= n 0) 0
       (if (= n 1) 1
       (+ (fib (- n 1)) (fib (- n 2))))))
     (fib 10)
     """, '55', []),
]


def main():
    ok = True

    def check(name, cond, detail=''):
        nonlocal ok
        print(('PASS ' if cond else 'FAIL ') + name +
              (f'  {detail}' if detail and not cond else ''))
        ok = ok and cond

    # ---- WIND: program text round trip + golden agreement
    prog_text = '\n'.join(
        f'(define {name} {prog.render(value)})'
        for name, value in prelude.BINDINGS)
    base_forms = prog.parse_all(prog_text)
    for i, (name, uexpr, expected, trace) in \
            enumerate(golden.WIND_TESTS):
        expr = prog.transform(base_forms + [uexpr])
        wrapped = prelude.wrap(uexpr)
        check(f'wind{i} transform == prelude.wrap', expr == wrapped)
        g = golden.golden_cc_for(expr, STOP)
        gw = golden.golden_cc_for(wrapped, STOP)
        check(f'wind{i} {name}: result',
              g['result'] == gw['result'] == expected,
              f"{g['result']} vs {expected}")
        check(f'wind{i} {name}: trace',
              g['print'] == gw['print'] == trace,
              f"{g['print']} vs {trace}")
        check(f'wind{i} {name}: transitions',
              g['transitions'] == gw['transitions'],
              f"{g['transitions']} vs {gw['transitions']}")

    # ---- program cases
    for name, text, want_result, want_prints in CASES:
        forms = prog.parse_all(text)
        expr = prog.transform(forms)
        g = golden.golden_for(expr, STOP)
        check(f'{name}: result', g['result'] == int(want_result),
              f"{g['result']} vs {want_result}")
        check(f'{name}: prints', g['print'] == ''.join(want_prints),
              f"{g['print']} vs {want_prints}")
        if name.startswith('p7'):
            gp = golden.golden_for(expr, PRINT_STOP)
            check('p7 with PRINT continuation',
                  gp['print'] == '55',
                  f"{gp['print']}")
            print(f"  p7 transitions (PRINT cont): "
                  f"{gp['transitions']}")

    print('ALL PASS' if ok else 'FAILURES PRESENT')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
