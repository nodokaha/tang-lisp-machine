#!/usr/bin/env python3
"""T2 narrow-down: same stage-T program, trivial define input.

Input: (define (fib n) (+ n 1)) + (fib 10) + eof.
Expected (sim): (letrec ((fib (lambda (n) (+ n 1)))) (fib 10))
If RTL still gives (let ((%seq ...))) the define->letrec path is
broken in general; if RTL gives letrec, the fib body's if/recursion
(or input size / GC pressure) triggers it.
"""
import sys
sys.path.insert(0, '/home/hatch/workspace/tang/secd')
sys.path.insert(0, '/home/hatch/workspace/tang')
import probe_chain as pc

pc.INPUT = "(define (fib n)\n  (+ n 1))\n(fib 10)\n *eof*\n"
pc.STAGES = {'T2': pc.STAGES['T']}
sys.argv = ['probe_t2.py', 'T2']
pc.main()
