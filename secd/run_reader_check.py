#!/usr/bin/env python3
"""C3b-2: differential check of the SECD-language reader
against prog.py's parser.

Both sides are rendered in the machine's PRINT form with
symbols converted to char-code lists:

  prog side : parse_all -> conv (str -> pair tree of ords)
              -> golden.format_value
  board side: READER_TEXT + (print (read-expr)) run on the
              simulator with the case text as getchar input
              -> PrintSECD's captured PRINT string

Run from the tang/ directory:  python3 secd/run_reader_check.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import golden
import prog
import reader


def conv(v):
    """parse_all value -> sim value with symbols as char lists.

    parse_all returns expression lists for code, but quoted
    constants are already converted to pair trees; handle the
    quote head specially and convert its argument as a pair
    tree (conv_pair)."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        out = None
        for ch in reversed(v):
            out = [ord(ch), out]
        return out
    if v is None:
        return None
    if isinstance(v, list):
        if not v:
            return None
        if len(v) == 2 and v[0] == 'quote':
            return [conv('quote'), [conv_pair(v[1]), None]]
        return [conv(v[0]), conv_list(v[1:])]
    raise ValueError(repr(v))


def conv_pair(w):
    """A parse_all pair-tree value (inside quote) -> sim value."""
    if isinstance(w, bool) or isinstance(w, int) or w is None \
            or isinstance(w, str):
        return conv(w)
    if isinstance(w, list) and len(w) == 2:
        return [conv_pair(w[0]), conv_pair(w[1])]
    raise ValueError(repr(w))


def conv_list(vs):
    if not vs:
        return None
    return [conv(vs[0]), conv_list(vs[1:])]


CASES = [
    "42",
    "-7",
    "0",
    "fib",
    "+",
    "set-car!",
    "(+ 1 2)",
    "(define (f x) (* x x))",
    "'(1 2 3)",
    "(quote hello)",
    "; a comment\n(+ 3 4)",
    "((a b) (c (d e)))",
    "(1 (2 (3 (4))))",
    "(let ((x 5)) (+ x 1))",
    "(a . b)",
    "  \n\t ( x   y )  ",
    "(f 10) (g 20)",
    "",
]


def main():
    code, _ = prog.compile_program_text(
        reader.READER_TEXT + reader.MAIN_PRINT, [('STOP',)])
    ok = True
    for text in CASES:
        forms = prog.parse_all(text)
        want_v = conv(forms[0]) if forms else conv(
            '*eof*')
        want = golden.format_value(want_v)
        m = golden.PrintSECD(code)
        m.input = list(text.encode())
        m.run(limit=1000000)
        got = m.printed[0] if m.printed else '<no print>'
        good = got == want
        ok = ok and good
        print(f"{'OK ' if good else 'FAIL'} {text!r}: "
              f"got={got} want={want}")
    print('ALL PASS' if ok else 'FAILURES PRESENT')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
