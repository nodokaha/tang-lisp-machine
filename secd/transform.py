"""Program transform in the SECD language (C3c-2).

A port of prog.transform: a list of top-level forms (reader
representation) becomes one expression -- a letrec of all the
defines with the sequenced body. Mirrors the Python rules:
- (define (f a...) b1 b2...) sugar expands to a lambda define
- multi-body lambdas are resequenced via (let ((%seq ..)) ..)
- a top-level (set! name (lambda...)) merges into an existing
  define of the same name (the stub+set! pattern); any other
  top-level set! is treated as a body form (the Python side
  raises; chain inputs do not produce it)
- redefinition: last define wins, order is first-definition

DEFS is a box holding (name value) entries in order; a
redefinition replaces the value in place via set-car!.
"""

TRAN_TEXT = r"""
(define S-DEFINE (quote (100 101 102 105 110 101)))
(define S-SETB (quote (115 101 116 33)))
(define SEQSYM (quote (37 115 101 113)))
(define DEFS (cons (quote ()) (quote ())))
(define TBODY (cons (quote ()) (quote ())))
(define (tapp1 l x)
  (if (null? l) (cons x (quote ()))
  (cons (car l) (tapp1 (cdr l) x))))
(define (def-find n ds)
  (if (null? ds) (quote ())
  (if (= (sym=? n (car (car ds))) 1) (car ds)
      (def-find n (cdr ds)))))
(define (tlen l) (if (null? l) 0 (+ 1 (tlen (cdr l)))))
(define (is-lam v)
  (if (atom? v) 0
  (if (= (sym=? (car v) S-LAMBDA) 1) 1 0)))
(define (seq-of fs)
  (if (null? fs) (cons S-QUOTE (cons (quote ()) (quote ())))
  (if (null? (cdr fs)) (car fs)
  (cons S-LET
        (cons (cons (cons SEQSYM (cons (car fs) (quote ())))
                    (quote ()))
              (cons (seq-of (cdr fs)) (quote ())))))))
(define (fix-lambda v)
  (if (= (is-lam v) 0) v
  (if (< (tlen v) 4) v
  (cons S-LAMBDA
        (cons (car (cdr v))
              (cons (seq-of (cdr (cdr v))) (quote ())))))))
(define (def-add n v)
  (let ((e (def-find n (car DEFS))))
  (if (null? e)
      (let ((u (set-car! DEFS
                 (tapp1 (car DEFS)
                        (cons n (cons (fix-lambda v) (quote ())))))))
      0)
      (let ((u (set-car! (cdr e) (fix-lambda v))))
      0))))
(define (t-define form)
  (let ((tgt (car (cdr form))))
  (if (= (symv? tgt) 1)
      (def-add tgt (car (cdr (cdr form))))
      (def-add (car tgt)
               (cons S-LAMBDA
                     (cons (cdr tgt) (cdr (cdr form))))))))
(define (t-form form)
  (if (atom? form)
      (let ((u (set-car! TBODY (cons form (car TBODY))))) 0)
  (if (= (symv? form) 1)
      (let ((u (set-car! TBODY (cons form (car TBODY))))) 0)
  (if (= (sym=? (car form) S-DEFINE) 1)
      (t-define form)
  (if (= (sym=? (car form) S-SETB) 1)
      (t-set form)
  (let ((u (set-car! TBODY (cons form (car TBODY))))) 0))))))
(define (t-set form)
  (let ((e (def-find (car (cdr form)) (car DEFS))))
  (if (null? e)
      (let ((u (set-car! TBODY (cons form (car TBODY))))) 0)
  (if (= (is-lam (car (cdr (cdr form)))) 1)
      (let ((u (set-car! (cdr e)
                 (fix-lambda (car (cdr (cdr form)))))))
      0)
      (let ((u (set-car! TBODY (cons form (car TBODY))))) 0)))))
(define (t-all fs)
  (if (null? fs) 0
  (let ((u (t-form (car fs)))) (t-all (cdr fs)))))
(define (transform fs)
  (let ((u (set-car! DEFS (quote ()))))
  (let ((u2 (set-car! TBODY (quote ()))))
  (let ((u3 (t-all fs)))
  (if (null? (car DEFS)) (seq-of (rev (car TBODY)))
  (cons S-LETREC
        (cons (car DEFS)
              (cons (seq-of (rev (car TBODY))) (quote ())))))))))
(define (read-all)
  (let ((e (read-expr)))
  (if (= (sym=? e EOF-SYM) 1) (quote ())
  (cons e (read-all)))))
"""
