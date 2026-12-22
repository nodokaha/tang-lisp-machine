#!/usr/bin/env python3
"""C3b-2: a reader written in the SECD language itself.

READER_TEXT is a program (in the prog.py sense: top-level
defines plus, when run standalone, a main expression) that
reads one s-expression from getchar and builds it as data:

  number  -> fixnum
  symbol  -> list of character codes, e.g. fib = (102 105 98)
  list    -> a proper list of the element values
  'x      -> (quote x) with quote as the char-code list
  EOF     -> the char-code list of *eof*

There is no symbol interning on the machine (symbols in an
image are just table indices), so the reader uses char-code
lists as its symbol representation; the evaluator of C3b-3
will compare them with a list-equality helper. This mirrors
prog.py's reader rules: an atom is a maximal run of
non-delimiter characters; it is a number iff int() would
accept it -- restricted here to an optional '-' plus digits
(so "+5" reads as a symbol here, a symbol in this corpus
never starts a number that way).
"""

READER_TEXT = """
(define PEND (cons -2 (quote ())))
(define ECHO (cons 0 (quote ())))
(define (rd-echo c)
  (if (= (car ECHO) 1) (putchar c) 0) c)
(define QUOTE-SYM (quote (113 117 111 116 101)))
(define EOF-SYM (quote (42 101 111 102 42)))

(define (ws? c)
  (if (= c 32) 1
  (if (= c 9) 1
  (if (= c 10) 1
  (if (= c 13) 1 0)))))

(define (delim? c)
  (if (= c -1) 1
  (if (= (ws? c) 1) 1
  (if (= c 40) 1
  (if (= c 41) 1
  (if (= c 39) 1
  (if (= c 59) 1
  (if (= c 34) 1 0))))))))

(define (rd-get)
  (let ((p (car PEND)))
    (if (= p -2) (rd-echo (getchar))
        (let ((u (set-car! PEND -2))) p))))

(define (rd-peek)
  (let ((p (car PEND)))
    (if (= p -2)
        (let ((c (rd-echo (getchar))))
          (let ((u (set-car! PEND c))) c))
        p)))

(define (skip-comment)
  (let ((c (rd-get)))
    (if (= c -1) 0
    (if (= c 10) 0
        (skip-comment)))))

(define (skip-ws)
  (let ((c (rd-peek)))
    (if (= c -1) 0
    (if (= (ws? c) 1) (let ((u (rd-get))) (skip-ws))
    (if (= c 59) (let ((u (skip-comment))) (skip-ws))
        0)))))

(define (rev-acc xs acc)
  (if (null? xs) acc
      (rev-acc (cdr xs) (cons (car xs) acc))))

(define (token-acc rev)
  (let ((c (rd-peek)))
    (if (= (delim? c) 1) (rev-acc rev (quote ()))
        (let ((u (rd-get))) (token-acc (cons c rev))))))

(define (digit? c)
  (if (< c 48) 0
  (if (< 57 c) 0 1)))

(define (all-digits? xs)
  (if (null? xs) 1
  (if (= (digit? (car xs)) 1) (all-digits? (cdr xs)) 0)))

(define (num-token? tok)
  (if (null? tok) 0
  (if (= (car tok) 45)
      (if (null? (cdr tok)) 0 (all-digits? (cdr tok)))
      (all-digits? tok))))

(define (digits-val xs acc)
  (if (null? xs) acc
      (digits-val (cdr xs) (+ (* acc 10) (- (car xs) 48)))))

(define (token-num tok)
  (if (= (car tok) 45)
      (- 0 (digits-val (cdr tok) 0))
      (digits-val tok 0)))

(define (classify tok)
  (if (= (num-token? tok) 1) (token-num tok) tok))

(define (read-expr)
  (let ((u (skip-ws)))
    (let ((c (rd-peek)))
      (if (= c -1) EOF-SYM
      (if (= c 40) (let ((v (rd-get))) (read-list))
      (if (= c 39) (let ((v (rd-get)))
                     (cons QUOTE-SYM (cons (read-expr) (quote ()))))
          (classify (token-acc (quote ())))))))))

(define (read-list)
  (let ((u (skip-ws)))
    (let ((c (rd-peek)))
      (if (= c 41) (let ((v (rd-get))) (quote ()))
      (if (= c -1) (quote ())
          (let ((h (read-expr)))
            (let ((t (read-list)))
              (cons h t))))))))
"""

MAIN_PRINT = "\n(print (read-expr))\n"
