#!/usr/bin/env python3
"""SECD interpreter in the SECD language (OS stage O2).

INTERP_TEXT executes compiled code (the code-list shape the
compiler emits and TLHS images carry) with S/E/C/D held as
Lisp values, so a resident monitor can run a loaded program
and return, without touching the RTL.  It is meant to be
concatenated after sdstack.SD_TEXT (the loader needs that)
but has no dependencies of its own; all names carry the iv-
prefix so they cannot collide with the existing modules
(reader / sdstack / compsecd / imgsecd / transform).

Value representation (tagged proper lists; the tag is a
fixnum so kind checks are one = comparison):

  fixnum       itself
  nil          ()
  pair         (1 id car cdr)      id: unique identity
  symbol       (2 index)           index as in the image
                                   (0 = t, 1 = f; names are
                                   not in the image)
  prim         (3 index)
  closure      (4 id code env)
  continuation (5 id S E C D)

The id makes EQ match the hardware (raw word equality =
pointer identity) even when the host simulator's structural
= would call two distinct-but-equal pairs equal.  ids come
from one counter box shared with the loader (iv-newpair and
friends draw from it), so identity is unique across loads.

Machine state shapes (interpreter-internal, never handed to
the program as values):
  S: proper list of values, head = top
  E: proper list of frame boxes; a frame box is (values...)
     in a cons cell so RAP can fill a DUM dummy in place and
     closures capturing the env see the filled frame
  C: code list = chain of pair values (instr . next);
     instr is a fixnum opcode (no-arg) or pair (opcode . arg)
  D: proper list of entries, head = top:
       (0 S E C)  call frame (AP/RAP)
       (1 C)      join frame (SEL)

Entry points:
  (iv-exec state)  state = (S E C D) proper list, as the
                   loader returns; runs to STOP and returns
                   the top of S (() if empty)
  (iv-run code)    iv-exec with empty S/E/D

Semantics follow secd_cpu.v where sim and hardware differ:
  - SEL/SELT: false is nil or the f symbol (is_true in RTL;
    secd_sim agrees).  EQ/LT/ATOM/NULL? return t/f symbols.
  - DIV by zero returns 0 (RTL; sim raises).  The quotient
    itself is delegated to the host / prim, so negative
    operands follow the host (RTL truncates toward zero,
    sim floors -- inherited divergence, not added here).
  - EQ is identity for pairs/closures/continuations (id),
    index equality for symbols/prims, numeric for fixnums.
  - PRINT writes via putchar in the RTL format: numbers in
    decimal, t/f, () for nil, s<index> for other symbols,
    #p<index> for prims, lists with dotted tails and the
    depth-16 "..." cap.  Closures/continuations print as
    #<closure> / #<continuation> (the golden.py format);
    the RTL would print their underlying cons structure.
  - CAR/CDR of a closure give its code / env-as-value, of a
    continuation the MARK prim (255) / snapshot chain, as
    on hardware.  CAR/CDR of nil give ().  CAR/CDR of other
    atoms give 0 (hardware reads a garbage heap cell;
    well-typed programs never do this).  Applying a
    non-function returns () (hardware behaviour is garbage).
    SETCAR acts on pairs (and a closure's code slot);
    on anything else it is a no-op returning its argument.
"""

INTERP_TEXT = r"""
(define IV-ID (cons 1 (quote ())))
(define IV-T (quote (2 0)))
(define IV-F (quote (2 1)))
(define IV-MARK (quote (3 255)))
(define (iv-newid)
  (let ((n (car IV-ID)))
  (let ((u (set-car! IV-ID (+ n 1)))) n)))
(define (iv-kind v)
  (if (null? v) -1 (if (atom? v) 0 (car v))))
(define (iv-2nd e) (car (cdr e)))
(define (iv-3rd e) (car (cdr (cdr e))))
(define (iv-4th e) (car (cdr (cdr (cdr e)))))
(define (iv-5th e) (car (cdr (cdr (cdr (cdr e))))))
(define (iv-6th e) (car (cdr (cdr (cdr (cdr (cdr e)))))))
(define (iv-newpair a d)
  (let ((id (iv-newid)))
  (cons 1 (cons id (cons a (cons d (quote ())))))))
(define (iv-mksym i) (cons 2 (cons i (quote ()))))
(define (iv-mkprim i) (cons 3 (cons i (quote ()))))
(define (iv-pcar p) (iv-3rd p))
(define (iv-pcdr p) (iv-4th p))
(define (iv-set-pcar p v) (set-car! (cdr (cdr p)) v))
(define (iv-set-pcdr p v) (set-car! (cdr (cdr (cdr p))) v))
(define (iv-nth l i)
  (if (= i 0) (car l) (iv-nth (cdr l) (- i 1))))
(define (iv-truthy v)
  (if (null? v) 0
  (if (= (iv-kind v) 2) (if (= (iv-2nd v) 1) 0 1) 1)))
(define (iv-eq a b)
  (let ((ka (iv-kind a)))
  (if (= ka (iv-kind b)) (iv-eq2 ka a b) IV-F)))
(define (iv-eq2 ka a b)
  (if (= ka -1) IV-T
  (if (= ka 0) (if (= a b) IV-T IV-F)
  (if (= (iv-2nd a) (iv-2nd b)) IV-T IV-F))))
(define (iv-atomv v)
  (let ((k (iv-kind v)))
  (if (= k 1) IV-F
  (if (= k 4) IV-F
  (if (= k 5) IV-F IV-T)))))
(define (iv-args-list args)
  (if (= (iv-kind args) 1)
      (cons (iv-pcar args) (iv-args-list (iv-pcdr args)))
      (quote ())))
(define (iv-list-val l)
  (if (null? l) (quote ())
  (let ((rest (iv-list-val (cdr l))))
  (iv-newpair (car l) rest))))
(define (iv-env-val e)
  (if (null? e) (quote ())
  (let ((fr (iv-list-val (car (car e)))))
  (let ((rest (iv-env-val (cdr e))))
  (iv-newpair fr rest)))))
(define (iv-carv v)
  (let ((k (iv-kind v)))
  (if (= k 1) (iv-pcar v)
  (if (= k 4) (iv-3rd v)
  (if (= k 5) IV-MARK
  (if (= k -1) (quote ()) 0))))))
(define (iv-cdrv v)
  (let ((k (iv-kind v)))
  (if (= k 1) (iv-pcdr v)
  (if (= k 4) (iv-env-val (iv-4th v))
  (if (= k 5) (iv-cont-cdr v)
  (if (= k -1) (quote ()) 0))))))
(define (iv-dump-val d)
  (if (null? d) (quote ())
  (let ((fr (car d)))
  (let ((rest (iv-dump-val (cdr d))))
  (if (= (car fr) 1)
      (let ((cell (iv-newpair (iv-2nd fr) (quote ()))))
      (iv-newpair cell rest))
  (let ((sv (iv-list-val (iv-2nd fr))))
  (let ((ev (iv-env-val (iv-3rd fr))))
  (let ((c3 (iv-newpair (iv-4th fr) (quote ()))))
  (let ((c2 (iv-newpair ev c3)))
  (let ((c1 (iv-newpair sv c2)))
  (iv-newpair c1 rest)))))))))))
(define (iv-cont-cdr v)
  (let ((sv (iv-list-val (iv-3rd v))))
  (let ((ev (iv-env-val (iv-4th v))))
  (let ((dv (iv-dump-val (iv-6th v))))
  (let ((ccell (iv-newpair (iv-5th v) dv)))
  (let ((ecell (iv-newpair ev ccell)))
  (iv-newpair sv ecell)))))))
(define (iv-setcarv p v)
  (let ((k (iv-kind p)))
  (if (= k 1) (let ((u (iv-set-pcar p v))) p)
  (if (= k 4) (let ((u (set-car! (cdr (cdr p)) v))) p)
      p))))
(define (iv-puts l)
  (if (null? l) 0
  (let ((u (putchar (car l)))) (iv-puts (cdr l)))))
(define (iv-putnum n)
  (if (< n 0)
      (let ((u (putchar 45))) (iv-putnum (- 0 n)))
  (if (< n 10) (putchar (+ 48 n))
  (let ((u (iv-putnum (/ n 10))))
  (putchar (+ 48 (- n (* (/ n 10) 10))))))))
(define (iv-print v depth)
  (let ((k (iv-kind v)))
  (if (= k -1) (iv-puts (quote (40 41)))
  (if (= k 0) (iv-putnum v)
  (if (= k 2) (iv-print-sym (iv-2nd v))
  (if (= k 3)
      (let ((u (iv-puts (quote (35 112))))) (iv-putnum (iv-2nd v)))
  (if (= k 4) (iv-puts (quote (35 60 99 108 111 115 117 114 101 62)))
  (if (= k 5)
      (iv-puts (quote (35 60 99 111 110 116 105 110 117 97 116 105 111 110 62)))
  (iv-print-pair v depth)))))))))
(define (iv-print-sym i)
  (if (= i 0) (putchar 116)
  (if (= i 1) (putchar 102)
  (let ((u (putchar 115))) (iv-putnum i)))))
(define (iv-print-pair v depth)
  (if (= depth 16) (iv-puts (quote (46 46 46)))
  (let ((u (putchar 40))) (iv-print-list v depth))))
(define (iv-print-list v depth)
  (let ((u (iv-print (iv-pcar v) (+ depth 1))))
  (let ((tl (iv-pcdr v)))
  (if (null? tl) (putchar 41)
  (if (= (iv-kind tl) 1)
      (let ((u2 (putchar 32))) (iv-print-list tl depth))
  (let ((u2 (iv-puts (quote (32 46 32)))))
  (let ((u3 (iv-print tl (+ depth 1)))) (putchar 41))))))))
(define (iv-popn s n)
  (if (= n 0) (cons (quote ()) s)
  (let ((r (iv-popn (cdr s) (- n 1))))
  (cons (cons (car s) (car r)) (cdr r)))))
(define (iv-prim pid vals)
  (if (= pid 0) (+ (car vals) (iv-2nd vals))
  (if (= pid 1) (- (car vals) (iv-2nd vals))
  (if (= pid 2) (* (car vals) (iv-2nd vals))
  (if (= pid 3)
      (if (= (iv-2nd vals) 0) 0 (/ (car vals) (iv-2nd vals)))
  (if (= pid 4) (iv-eq (car vals) (iv-2nd vals))
  (if (= pid 5) (if (< (car vals) (iv-2nd vals)) IV-T IV-F)
  (if (= pid 6) (iv-atomv (car vals))
  (if (= pid 7) (if (null? (car vals)) IV-T IV-F)
  (if (= pid 8) (iv-setcarv (car vals) (iv-2nd vals))
  (if (= pid 9) (getchar)
  (if (= pid 10) (putchar (car vals))
  (if (= pid 11) (sdcs (car vals))
  (if (= pid 12) (sdfast (car vals))
  (if (= pid 13) (sdbyte (car vals))
      0)))))))))))))))
(define (iv-apply fn args s e c d tail)
  (let ((k (iv-kind fn)))
  (if (= k 4) (iv-apply-clo fn args s e c d tail)
  (if (= k 5)
      (iv-loop (cons (if (= (iv-kind args) 1) (iv-pcar args) (quote ()))
                     (iv-3rd fn))
               (iv-4th fn) (iv-5th fn) (iv-6th fn))
      (quote ())))))
(define (iv-apply-clo fn args s e c d tail)
  (let ((fr (cons (iv-args-list args) (quote ()))))
  (let ((e2 (cons fr (iv-4th fn))))
  (if (= tail 1)
      (iv-loop (quote ()) e2 (iv-3rd fn) d)
      (iv-loop (quote ()) e2 (iv-3rd fn)
               (cons (cons 0 (cons s (cons e (cons c (quote ()))))) d))))))
(define (iv-rap fn args s e c d tail)
  (let ((env (iv-4th fn)))
  (let ((u (set-car! (car env) (iv-args-list args))))
  (if (= tail 1)
      (iv-loop (quote ()) env (iv-3rd fn) d)
      (iv-loop (quote ()) env (iv-3rd fn)
               (cons (cons 0 (cons s (cons e (cons c (quote ()))))) d))))))
(define (iv-loop s e c d)
  (if (null? c) (if (null? s) (quote ()) (car s))
  (let ((instr (iv-pcar c)))
  (let ((rest (iv-pcdr c)))
  (if (atom? instr)
      (iv-step instr (quote ()) s e rest d)
      (iv-step (iv-pcar instr) (iv-pcdr instr) s e rest d))))))
(define (iv-step op arg s e c d)
  (if (= op 0)
      (iv-loop (cons (iv-nth (car (iv-nth e (iv-pcar arg)))
                             (iv-pcdr arg)) s) e c d)
  (if (= op 1) (iv-loop (cons arg s) e c d)
  (if (= op 2)
      (let ((id (iv-newid)))
      (iv-loop (cons (cons 4 (cons id (cons arg (cons e (quote ()))))) s)
               e c d))
  (if (= op 3)
      (iv-apply (car s) (iv-2nd s) (cdr (cdr s)) e c d 0)
  (if (= op 4)
      (iv-apply (car s) (iv-2nd s) (cdr (cdr s)) e c d 1)
  (if (= op 5)
      (let ((fr (car d)))
      (iv-loop (cons (car s) (iv-2nd fr)) (iv-3rd fr) (iv-4th fr)
               (cdr d)))
  (if (= op 6)
      (iv-loop (cdr s) e
               (if (= (iv-truthy (car s)) 1) (iv-pcar arg) (iv-pcdr arg))
               (cons (cons 1 (cons c (quote ()))) d))
  (if (= op 7)
      (iv-loop (cdr s) e
               (if (= (iv-truthy (car s)) 1) (iv-pcar arg) (iv-pcdr arg))
               d)
  (if (= op 8)
      (iv-loop s e (iv-2nd (car d)) (cdr d))
  (if (= op 9)
      (iv-loop s (cons (cons (quote ()) (quote ())) e) c d)
  (if (= op 10)
      (iv-rap (car s) (iv-2nd s) (cdr (cdr s)) e c d 0)
  (if (= op 11)
      (iv-rap (car s) (iv-2nd s) (cdr (cdr s)) e c d 1)
  (if (= op 12)
      (let ((p (iv-newpair (car s) (iv-2nd s))))
      (iv-loop (cons p (cdr (cdr s))) e c d))
  (if (= op 13)
      (iv-loop (cons (iv-carv (car s)) (cdr s)) e c d)
  (if (= op 14)
      (iv-loop (cons (iv-cdrv (car s)) (cdr s)) e c d)
  (if (= op 15)
      (let ((r (iv-popn s (iv-pcdr arg))))
      (let ((v (iv-prim (iv-pcar arg) (car r))))
      (iv-loop (cons v (cdr r)) e c d)))
  (if (= op 16)
      (let ((u (iv-print (car s) 0))) (iv-loop s e c d))
  (if (= op 17) (if (null? s) (quote ()) (car s))
  (if (= op 18)
      (let ((id (iv-newid)))
      (iv-loop (cons (cons 5 (cons id (cons (cdr s)
                             (cons e (cons arg (cons d (quote ()))))))) s)
               e c d))
      (quote ())))))))))))))))))))))
(define (iv-exec state)
  (iv-loop (car state) (iv-2nd state) (iv-3rd state) (iv-4th state)))
(define (iv-run code)
  (iv-loop (quote ()) (quote ()) code (quote ())))
"""
