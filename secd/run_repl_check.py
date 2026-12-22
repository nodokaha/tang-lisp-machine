#!/usr/bin/env python3
"""C3b-3: run scripted sessions through the SECD-language REPL
(reader + evaluator) on the simulator and compare the printed
values against expectations.

Each case is an input script (forms separated by whitespace;
the simulator's getchar returns -1 at the end, which the
reader turns into the *eof* symbol and the REPL stops).
Expected prints are in machine PRINT form: numbers as digits,
symbols as char-code lists, t as (116), false as ().

Run from the tang/ directory:  python3 secd/run_repl_check.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import eval as ev_mod
import golden
import prog

CASES = [
    ("arith", "(+ 1 2)", ["3"]),
    ("define-var", "(define x 10) (* x 2)", ["(120)", "20"]),
    ("lambda-app", "((lambda (x) (* x x)) 7)", ["49"]),
    ("let", "(let ((a 3) (b 4)) (+ a b))", ["7"]),
    ("set!", "(define c 0) (set! c 5) c", ["(99)", "5", "5"]),
    ("quote-car", "(car (quote (1 2 3)))", ["1"]),
    ("quote-cdr", "(cdr (quote (1 2 3)))", ["(2 3)"]),
    ("if-false", "(if (quote ()) 1 2)", ["2"]),
    ("if-zero-true", "(if 0 1 2)", ["1"]),
    ("begin", "(begin 1 2 3)", ["3"]),
    ("fib", "(define (fib n) (if (= n 0) 0 (if (= n 1) 1 "
            "(+ (fib (- n 1)) (fib (- n 2)))))) (fib 10)",
     ["(102 105 98)", "55"]),
    ("mutual", "(define (ev? n) (if (= n 0) t (od? (- n 1)))) "
               "(define (od? n) (if (= n 0) (quote ()) (ev? (- n 1)))) "
               "(ev? 10)",
     ["(101 118 63)", "(111 100 63)", "(116)"]),
    ("closure-count", "(define (mk) (let ((c 0)) "
                      "(lambda () (begin (set! c (+ c 1)) c)))) "
                      "(define f (mk)) (f) (f)",
     ["(109 107)", "(102)", "1", "2"]),
    ("io", "(putchar 65)", ["65"]),
    ("shadow", "(define x 1) (let ((x 2)) x) x", ["(120)", "2", "1"]),
    ("div", "(/ 7 2) (/ 7 0)", ["3", "0"]),
    ("eq-sym", "(eq? (quote a) (quote a)) (eq? (quote a) (quote b))",
     ["(116)", "()"]),
    ("quit", "(+ 1 1) quit (+ 9 9)", ["2"]),
]


def main():
    code, _ = prog.compile_program_text(ev_mod.program_text(),
                                        [('STOP',)])
    ok = True
    for name, script, want in CASES:
        m = golden.PrintSECD(code)
        m.input = list(script.encode())
        m.run(limit=20000000)
        got = m.printed
        want_nl = b'\n' * len(want)
        if name == 'io':
            want_nl = b'A\n'
        good = got == want and bytes(m.out_chars) == want_nl
        ok = ok and good
        print(f"{'OK ' if good else 'FAIL'} {name}: "
              f"got={got} out={bytes(m.out_chars)!r} want={want}")
    print('ALL PASS' if ok else 'FAILURES PRESENT')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
