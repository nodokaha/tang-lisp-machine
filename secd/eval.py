#!/usr/bin/env python3
"""C3b-3: a meta-circular evaluator + REPL in the SECD language.

EVAL_TEXT is appended after reader.READER_TEXT; together with
the main forms in MAIN_TEXT they form a program whose running
is a read-eval-print loop over the UART.

Representation contract (from C3b-2): expressions and values
use the reader's shapes -- numbers are fixnums, symbols are
char-code lists. On top of that the evaluator adds:

  primitive : (PRIMTAG n)      PRIMTAG = the list for "*prim*"
  closure   : (CLOTAG params body env)
  env entry : (name value)     value replaced via set-car!
                               on the entry's cdr cell
  false     : ()               only () is false; 0 is true
  t         : bound to (116), the char list of "t" itself

Special forms: quote if lambda define set! let begin.
define returns the defined name. Unbound variables read as 0
(v1). Lookup falls back to the current global env when the
local chain misses, so top-level (mutual) recursion works
even though closures capture the env spine at creation.

There is no interpreted call/cc in v1 (the machine has CC;
wiring it through the meta-evaluator is a later step).
"""

EVAL_TEXT = """
(define PRIMTAG (quote (42 112 114 105 109 42)))
(define CLOTAG (quote (42 99 108 111 115 117 114 101 42)))
(define GENV (cons (quote ()) (quote ())))
(define S-QUOTE (quote (113 117 111 116 101)))
(define S-IF (quote (105 102)))
(define S-LAMBDA (quote (108 97 109 98 100 97)))
(define S-DEFINE (quote (100 101 102 105 110 101)))
(define S-SET (quote (115 101 116 33)))
(define S-LET (quote (108 101 116)))
(define S-BEGIN (quote (98 101 103 105 110)))
(define PRIMLIST (quote (((43) 0) ((45) 1) ((42) 2) ((47) 3)
                         ((61) 4) ((60) 5) ((99 111 110 115) 6)
                         ((99 97 114) 7) ((99 100 114) 8)
                         ((110 117 108 108 63) 9)
                         ((97 116 111 109 63) 10) ((101 113 63) 11)
                         ((103 101 116 99 104 97 114) 12)
                         ((112 117 116 99 104 97 114) 13)
                         ((112 114 105 110 116) 14))))

(define (sym=? a b)
  (if (null? a) (if (null? b) 1 0)
  (if (null? b) 0
  (if (= (car a) (car b)) (sym=? (cdr a) (cdr b)) 0))))

(define (lookup nm env)
  (if (null? env) (quote ())
  (if (= (sym=? (car (car env)) nm) 1) (car env)
      (lookup nm (cdr env)))))

(define (make-entry nm v) (cons nm (cons v (quote ()))))

(define (def-into entry)
  (set-car! GENV (cons entry (car GENV))))

(define (def-prim nm n)
  (def-into (make-entry nm (cons PRIMTAG (cons n (quote ()))))))

(define (install-all xs)
  (if (null? xs) 0
      (let ((u (def-prim (car (car xs)) (car (cdr (car xs))))))
        (install-all (cdr xs)))))

(define (install-prims)
  (let ((u (install-all PRIMLIST)))
    (def-into (make-entry (quote (116)) (quote (116))))))

(define (ev e env)
  (if (null? e) (quote ())
  (if (atom? e) e
  (if (atom? (car e)) (ev-sym e env)
      (ev-form e env)))))

(define (ev-sym nm env)
  (let ((en (lookup nm env)))
    (if (null? en)
        (let ((g (lookup nm (car GENV))))
          (if (null? g) 0 (car (cdr g))))
        (car (cdr en)))))

(define (ev-form e env)
  (let ((h (car e)))
    (if (= (sym=? h S-QUOTE) 1) (car (cdr e))
    (if (= (sym=? h S-IF) 1) (ev-if e env)
    (if (= (sym=? h S-LAMBDA) 1) (make-closure e env)
    (if (= (sym=? h S-DEFINE) 1) (ev-define e env)
    (if (= (sym=? h S-SET) 1) (ev-set e env)
    (if (= (sym=? h S-LET) 1) (ev-let e env)
    (if (= (sym=? h S-BEGIN) 1) (ev-seq (cdr e) env)
        (ev-apply e env))))))))))

(define (ev-if e env)
  (let ((c (ev (car (cdr e)) env)))
    (if (null? c)
        (if (null? (cdr (cdr (cdr e)))) (quote ())
            (ev (car (cdr (cdr (cdr e)))) env))
        (ev (car (cdr (cdr e))) env))))

(define (make-closure e env)
  (cons CLOTAG (cons (car (cdr e))
                     (cons (cdr (cdr e)) (cons env (quote ()))))))

(define (ev-define e env)
  (let ((t (car (cdr e))))
    (if (atom? (car t))
        (def-name t (car (cdr (cdr e))) env)
        (def-name (car t)
                  (cons S-LAMBDA (cons (cdr t) (cdr (cdr e))))
                  env))))

(define (def-name nm x env)
  (let ((v (ev x env)))
    (let ((u (def-into (make-entry nm v))))
      nm)))

(define (ev-set e env)
  (let ((en (lookup (car (cdr e)) env)))
    (if (null? en)
        (ev-set-g (car (cdr e)) (car (cdr (cdr e))) env)
        (let ((v (ev (car (cdr (cdr e))) env)))
          (let ((u (set-car! (cdr en) v))) v)))))

(define (ev-set-g nm x env)
  (let ((g (lookup nm (car GENV))))
    (if (null? g) 0
        (let ((v (ev x env)))
          (let ((u (set-car! (cdr g) v))) v)))))

(define (ev-let e env)
  (ev-seq (cdr (cdr e)) (bind-all (car (cdr e)) env env)))

(define (bind-all bs outer env)
  (if (null? bs) env
      (let ((b (car bs)))
        (let ((v (ev (car (cdr b)) outer)))
          (bind-all (cdr bs) outer
                    (cons (make-entry (car b) v) env))))))

(define (ev-seq xs env)
  (if (null? xs) (quote ())
  (if (null? (cdr xs)) (ev (car xs) env)
      (let ((u (ev (car xs) env)))
        (ev-seq (cdr xs) env)))))

(define (ev-apply e env)
  (let ((f (ev (car e) env)))
    (let ((args (ev-args (cdr e) env)))
      (apply-val f args))))

(define (ev-args xs env)
  (if (null? xs) (quote ())
      (let ((a (ev (car xs) env)))
        (let ((rest (ev-args (cdr xs) env)))
          (cons a rest)))))

(define (apply-val f args)
  (if (atom? f) 0
  (if (= (sym=? (car f) PRIMTAG) 1) (apply-prim (car (cdr f)) args)
  (if (= (sym=? (car f) CLOTAG) 1) (apply-closure f args)
      0))))

(define (apply-closure f args)
  (ev-seq (car (cdr (cdr f)))
          (bind-params (car (cdr f)) args
                       (car (cdr (cdr (cdr f)))))))

(define (bind-params ps args env)
  (if (null? ps) env
      (bind-params (cdr ps) (cdr args)
                   (cons (make-entry (car ps) (car args)) env))))

(define (pbool b) (if b (quote (116)) (quote ())))

(define (pdiv args)
  (if (= (car (cdr args)) 0) 0
      (/ (car args) (car (cdr args)))))

(define (val=? a b)
  (if (atom? a) (pbool (= a b))
  (if (atom? b) (quote ())
      (pbool (= (sym=? a b) 1)))))

(define (apply-prim n args)
  (if (= n 0) (+ (car args) (car (cdr args)))
  (if (= n 1) (- (car args) (car (cdr args)))
  (if (= n 2) (* (car args) (car (cdr args)))
  (if (= n 3) (pdiv args)
  (if (= n 4) (pbool (= (car args) (car (cdr args))))
  (if (= n 5) (pbool (< (car args) (car (cdr args))))
  (if (= n 6) (cons (car args) (car (cdr args)))
  (if (= n 7) (car (car args))
  (if (= n 8) (cdr (car args))
  (if (= n 9) (pbool (null? (car args)))
  (if (= n 10) (pbool (atom? (car args)))
  (if (= n 11) (val=? (car args) (car (cdr args)))
  (if (= n 12) (getchar)
  (if (= n 13) (putchar (car args))
  (if (= n 14) (print (car args))
      0))))))))))))))))

(define (eof-expr? e)
  (if (atom? e) 0 (sym=? e EOF-SYM)))

(define (quit-expr? e)
  (if (atom? e) 0 (sym=? e (quote (113 117 105 116)))))

(define (repl)
  (let ((e (read-expr)))
    (if (= (eof-expr? e) 1) 0
    (if (= (quit-expr? e) 1) 0
        (let ((v (ev e (car GENV))))
          (let ((u (print v)))
            (let ((w (putchar 10)))
              (repl))))))))
"""

MAIN_TEXT = "\n(install-prims)\n(repl)\n"

PROGRAM_TEXT = None  # built by run_repl_check / run_io_tests


def program_text():
    import reader
    return reader.READER_TEXT + EVAL_TEXT + MAIN_TEXT
