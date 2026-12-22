#!/usr/bin/env python3
"""C3c-1: the SECD compiler written in the SECD language itself.

COMPS_TEXT is a port of secd_sim.compile_expr (via COMP.LSP, the
TangLisp port) to the SECD language, working on the C3b-2 reader's
representation: symbols are char-code lists, so the symbolic code
layer uses char-code lists for opcode / prim names too:

  no-arg instr  = bare name list, e.g. (65 80) for AP
  arg instr     = (OP arg...)    e.g. ((76 68 67) 5) for (LDC 5)
                                 ((76 68) 0 1)      for (LD 0 1)
                                 ((80 82 73 77) (65 68 68) 2)
                                                     for (PRIM ADD 2)

(compile e) compiles one reader-representation expression with a
STOP continuation, exactly like compile_expr(expr, [], [('STOP',)]).

Differences from COMP.LSP, forced by the language:
  - no set!: program-level defines become one letrec (prog.py), so
    mutual recursion needs no stub+set! dance.
  - no `list` prim: multi-element values are built with cons chains.
  - symbol equality is list equality (sym=?), not eq?.
  - the 0-arg getchar special case is handled in cprim (Python
    compiles (getchar) to (PRIM GETCHAR 0); COMP.LSP's cprim sent
    every 0-arg prim call to the general path -- a divergence the
    C1 corpus never covered).

program_text() = reader + compiler + a main that reads one
expression from the input and prints its compiled code.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reader  # noqa: E402


def _chars(s):
    return '(' + ' '.join(str(ord(c)) for c in s) + ')'


_CONSTS = {
    'S-QUOTE': 'quote', 'S-IF': 'if', 'S-LAMBDA': 'lambda',
    'S-LET': 'let', 'S-LETREC': 'letrec', 'S-CALLCC': 'call/cc',
    'S-PRINT': 'print', 'S-CAR': 'car', 'S-CDR': 'cdr',
    'S-CONS': 'cons', 'S-GETCHAR': 'getchar',
    'O-LD': 'LD', 'O-LDC': 'LDC', 'O-LDF': 'LDF', 'O-SEL': 'SEL',
    'O-SELT': 'SELT', 'O-JOIN': 'JOIN', 'O-RTN': 'RTN',
    'O-DUM': 'DUM', 'O-RAP': 'RAP', 'O-TRAP': 'TRAP',
    'O-CONS': 'CONS', 'O-CAR': 'CAR', 'O-CDR': 'CDR', 'O-AP': 'AP',
    'O-TAP': 'TAP', 'O-PRIM': 'PRIM', 'O-PRINT': 'PRINT',
    'O-STOP': 'STOP', 'O-CC': 'CC',
}

_PRIMS = [('+', 'ADD'), ('-', 'SUB'), ('*', 'MUL'), ('/', 'DIV'),
          ('=', 'EQ'), ('<', 'LT'), ('atom?', 'ATOM'),
          ('null?', 'NULL?'), ('set-car!', 'SETCAR'),
          ('getchar', 'GETCHAR'), ('putchar', 'PUTCHAR'),
          ('sdcs', 'SDCS'), ('sdfast', 'SDFAST'),
          ('sdbyte', 'SDBYTE')]


def _const_block():
    lines = []
    for name, s in _CONSTS.items():
        lines.append(f"(define {name} (quote {_chars(s)}))")
    primt = ' '.join(
        f"({_chars(a)} {_chars(b)})" for a, b in _PRIMS)
    lines.append(f"(define PRIMT (quote ({primt})))")
    return '\n'.join(lines)


_BODY = """
(define (sym=? a b)
  (if (null? a) (if (null? b) 1 0)
  (if (null? b) 0
  (if (= (car a) (car b)) (sym=? (cdr a) (cdr b)) 0))))
(define (symv? e)
  (if (null? e) 0 (if (atom? e) 0 (if (atom? (car e)) 1 0))))
(define (a2 e) (car (cdr e)))
(define (a3 e) (car (cdr (cdr e))))
(define (a4 e) (car (cdr (cdr (cdr e)))))
(define (clen l) (if (null? l) 0 (+ 1 (clen (cdr l)))))
(define (lkpos2 n f j)
  (if (null? f) -1
  (if (= (sym=? n (car f)) 1) j (lkpos2 n (cdr f) (+ j 1)))))
(define (lkpos n f) (lkpos2 n f 0))
(define (lkup2 n env i)
  (if (null? env) ()
  (if (< (lkpos n (car env)) 0) (lkup2 n (cdr env) (+ i 1))
  (cons i (cons (lkpos n (car env)) ())))))
(define (lkup n env) (lkup2 n env 0))
(define (pname2 f t)
  (if (null? t) ()
  (if (= (sym=? f (car (car t))) 1) (a2 (car t))
      (pname2 f (cdr t)))))
(define (pname f) (pname2 f PRIMT))
(define (lnames bs)
  (if (null? bs) () (cons (car (car bs)) (lnames (cdr bs)))))
(define (lvals bs)
  (if (null? bs) () (cons (a2 (car bs)) (lvals (cdr bs)))))
(define (compile e) (comp e () (cons O-STOP ()) 0))
(define (comp e env code tail)
  (if (atom? e) (cons (cons O-LDC (cons e ())) code)
  (if (= (symv? e) 1) (cons (cons O-LD (lkup e env)) code)
  (cform e env code tail))))
(define (cform e env code tail)
  (if (= (sym=? (car e) S-QUOTE) 1)
      (cons (cons O-LDC (cons (a2 e) ())) code)
  (if (= (sym=? (car e) S-IF) 1) (cif e env code tail)
  (if (= (sym=? (car e) S-LAMBDA) 1) (clam e env code)
  (if (= (sym=? (car e) S-LET) 1) (clet e env code tail)
  (cform2 e env code tail))))))
(define (cform2 e env code tail)
  (if (= (sym=? (car e) S-LETREC) 1) (crec e env code tail)
  (if (= (sym=? (car e) S-CALLCC) 1) (ccc e env code tail)
  (if (= (sym=? (car e) S-PRINT) 1)
      (comp (a2 e) env (cons O-PRINT code) 0)
  (capp e env code tail)))))
(define (cif e env code tail)
  (if (= tail 1) (cift e env code) (cifn e env code)))
(define (cift e env code)
  (comp (a2 e) env
    (cons (cons O-SELT
            (cons (comp (a3 e) env code 1)
                  (cons (comp (a4 e) env code 1) ()))) ()) 0))
(define (cifn e env code)
  (comp (a2 e) env
    (cons (cons O-SEL
            (cons (comp (a3 e) env (cons O-JOIN ()) 0)
                  (cons (comp (a4 e) env (cons O-JOIN ()) 0) ())))
          code) 0))
(define (clam e env code)
  (cons (cons O-LDF
          (cons (comp (a3 e) (cons (a2 e) env) (cons O-RTN ()) 1)
                ()))
        code))
(define (clet e env code tail)
  (comp (cons (cons S-LAMBDA
                    (cons (lnames (a2 e)) (cons (a3 e) ())))
              (lvals (a2 e)))
        env code tail))
(define (crec e env code tail)
  (crec2 (lnames (a2 e)) (lvals (a2 e)) (a3 e) env code tail))
(define (crec2 ns vs body env code tail)
  (cons O-DUM
    (cons (cons O-LDC (cons () ()))
      (cargs vs (cons ns env)
        (cons (cons O-LDF
                (cons (comp body (cons ns env) (cons O-RTN ()) 1)
                      ()))
              (cons (if (= tail 1) O-TRAP O-RAP) code))))))
(define (ccc e env code tail)
  (cons (cons O-LDC (cons () ()))
    (cons (cons O-CC (cons code ()))
      (cons O-CONS
        (comp (a2 e) env
              (cons (if (= tail 1) O-TAP O-AP) code) 0)))))
(define (cargs args env c)
  (if (null? args) c
  (cargs (cdr args) env (comp (car args) env (cons O-CONS c) 0))))
(define (pargs args env c)
  (if (null? args) c
  (pargs (cdr args) env (comp (car args) env c 0))))
(define (capp e env code tail)
  (if (= (symv? (car e)) 1) (capp3 e env code tail)
  (cgen e env code tail)))
(define (cgen e env code tail)
  (cons (cons O-LDC (cons () ()))
    (cargs (cdr e) env
      (comp (car e) env (cons (if (= tail 1) O-TAP O-AP) code) 0))))
(define (capp3 e env code tail)
  (capp4 e env code tail (clen (cdr e)) (pname (car e))))
(define (capp4 e env code tail n pn)
  (if (= (sym=? (car e) S-CAR) 1) (cu1 e env code tail n O-CAR)
  (if (= (sym=? (car e) S-CDR) 1) (cu1 e env code tail n O-CDR)
  (if (= (sym=? (car e) S-CONS) 1) (cu2 e env code tail n)
  (cprim e env code tail n pn)))))
(define (cu1 e env code tail n op)
  (if (= n 1) (comp (a2 e) env (cons op code) 0)
  (cgen e env code tail)))
(define (cu2 e env code tail n)
  (if (= n 2) (pargs (cdr e) env (cons O-CONS code))
  (cgen e env code tail)))
(define (pdig n)
  (if (< n 10) (putchar (+ 48 n))
  (let ((u (pdig (/ n 10))))
    (putchar (+ 48 (- n (* (/ n 10) 10)))))))
(define (pnum n)
  (if (< n 0) (let ((u (putchar 45))) (pdig (- 0 n)))
  (pdig n)))
(define (prv v)
  (if (null? v) (let ((u (putchar 40))) (putchar 41))
  (if (atom? v) (pnum v)
  (let ((u (putchar 40)))
    (let ((u2 (prv (car v)))) (prs (cdr v)))))))
(define (prs v)
  (if (null? v) (putchar 41)
  (if (atom? v)
      (let ((u (putchar 46)))
        (let ((u2 (putchar 32)))
          (let ((u3 (prv v))) (putchar 41))))
  (let ((u (putchar 32)))
    (let ((u2 (prv (car v)))) (prs (cdr v)))))))
(define (cprim e env code tail n pn)
  (if (null? pn) (cgen e env code tail)
  (if (= n 0)
      (if (= (sym=? (car e) S-GETCHAR) 1)
          (cons (cons O-PRIM (cons pn (cons 0 ()))) code)
          (cgen e env code tail))
  (if (< 2 n) (cgen e env code tail)
  (pargs (cdr e) env
         (cons (cons O-PRIM (cons pn (cons n ()))) code))))))
"""

# In the SECD language a bare () in expression position is not a
# value (the parser reads it as nil and compile_expr rejects it);
# every () in the body above is a value, so write it (quote ()).
_BODY = _BODY.replace('()', '(quote ())')

COMPS_TEXT = _const_block() + '\n' + _BODY

# The code is printed with the prv printer (putchar based, no
# depth cap) because the machine PRINT caps nesting at 16 and the
# dynamic-wind cases nest deeper.  prv renders exactly the
# golden format: proper lists, () for nil, ". x" for dotted tails.
MAIN = "\n(prv (compile (read-expr)))\n(putchar 10)\n"


def program_text():
    return reader.READER_TEXT + COMPS_TEXT + MAIN


if __name__ == '__main__':
    print(program_text())
