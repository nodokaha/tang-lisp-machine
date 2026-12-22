#!/usr/bin/env python3
"""R2 narrow-down: reader-only probe with the trivial-define input.

Same stage-R program as probe_chain.py, but INPUT is the T2 input:
(define (fib n) (+ n 1)) + (fib 10) + eof.
If RTL reader output == sim here, the reader is exonerated for this
input too and the loss of the `define` head sits inside transform;
if it differs, the reader itself drops the head on this input.
"""
import sys
sys.path.insert(0, '/home/hatch/workspace/tang/secd')
sys.path.insert(0, '/home/hatch/workspace/tang')
import probe_chain as pc

pc.INPUT = "(define (fib n)\n  (+ n 1))\n(fib 10)\n *eof*\n"
pc.STAGES = {'R2': pc.STAGES['R']}
sys.argv = ['probe_r2.py', 'R2']
pc.main()
