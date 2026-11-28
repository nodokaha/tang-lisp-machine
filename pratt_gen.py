#!/usr/bin/env python3
"""Pratt 証明書の生成器（ホスト側＝証明する側）。

使い方: python3 pratt_gen.py 97 257 541 ...
各素数について (p g ((q e subcert) ...)) 形式の証明書を
Lisp のリストとして印字する。検査は TangLisp 側
(lisp-sd/pratt.lsp) がやる。証明は大きく、検査は小さく。
"""

import sys


def factorize(n):
    fs = {}
    d = 2
    while d * d <= n:
        while n % d == 0:
            fs[d] = fs.get(d, 0) + 1
            n //= d
        d += 1
    if n > 1:
        fs[n] = fs.get(n, 0) + 1
    return fs


def is_prime_small(n):
    if n < 2:
        return False
    d = 2
    while d * d <= n:
        if n % d == 0:
            return False
        d += 1
    return True


def primitive_root(p, facs):
    for g in range(2, p):
        if all(pow(g, (p - 1) // q, p) != 1 for q in facs):
            return g
    raise ValueError('no primitive root')


def cert(p):
    if p == 2:
        return '(2)'
    facs = factorize(p - 1)
    g = primitive_root(p, facs)
    parts = []
    for q in sorted(facs):
        parts.append(f'({q} {facs[q]} {cert(q)})')
    return f'({p} {g} ({" ".join(parts)}))'


def main():
    for arg in sys.argv[1:]:
        p = int(arg)
        if not is_prime_small(p):
            print(f'; {p} is not prime')
            continue
        print(cert(p))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
