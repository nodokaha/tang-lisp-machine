#!/usr/bin/env python3
"""Probe (b): inspect t-form's judgments inside the stage-T program.

Same text as stage T (reader + sd + compsecd + transform) but the
main prints, in order:
  1. the forms from (read-all)          -- is the define head intact?
  2. (sym=? (car (car fs)) S-DEFINE)    -- the define check itself
  3. (car DEFS) after (t-form (car fs)) -- did def-add register?
  4. (car TBODY) after t-form           -- or did it fall to body?
  5. (transform fs)                     -- the known-bad output

Input is the T2 minimal define. Run: python3 secd/probe_tform.py
"""
import sys

sys.path.insert(0, '/home/hatch/workspace/tang/secd')
sys.path.insert(0, '/home/hatch/workspace/tang')
import probe_chain as pc
import reader
import sdstack
import compsecd
import transform as transform_mod

PROBE_MAIN = """
(define (probe)
  (let ((fs (read-all)))
  (let ((u1 (print fs)))
  (let ((u2 (print (sym=? (car (car fs)) S-DEFINE))))
  (let ((u3 (t-form (car fs))))
  (let ((u4 (print (car DEFS))))
  (let ((u5 (print (car TBODY))))
  (print (transform fs)))))))))
(probe)
"""

pc.INPUT = "(define (fib n)\n  (+ n 1))\n(fib 10)\n *eof*\n"
pc.STAGES = {'TF': (reader.READER_TEXT + sdstack.SD_TEXT
                    + compsecd.COMPS_TEXT + transform_mod.TRAN_TEXT
                    + PROBE_MAIN)}
sys.argv = ['probe_tform.py', 'TF']
pc.main()
