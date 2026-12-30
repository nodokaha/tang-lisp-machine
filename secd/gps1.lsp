; GPS1 (Norvig PAIP ch.4, gps1.lisp) rewritten for the
; SECD language: monitor (save gps) then (run gps).
; Standalone program (define sequence + body); the host
; appends *eof*.  Symbols are character-code lists on
; this machine, so symbol equality is sym=? (list
; equality), not =.  defstruct op becomes a plain list
; (action preconds add-list del-list); *state*/*ops*
; become boxes (car holds the value).  No macros,
; strings, multiple values, loop or format: output is
; putchar of the symbol codes themselves.
(define (sym=? a b)
  (if (null? a) (if (null? b) 1 0)
  (if (null? b) 0
  (if (= (car a) (car b)) (sym=? (cdr a) (cdr b)) 0))))
(define (member? x xs)
  (if (null? xs) 0
  (if (= (sym=? x (car xs)) 1) 1 (member? x (cdr xs)))))
(define (remove-all x xs)
  (if (null? xs) (quote ())
  (if (= (sym=? x (car xs)) 1) (remove-all x (cdr xs))
      (cons (car xs) (remove-all x (cdr xs))))))
(define (set-difference xs ys)
  (if (null? ys) xs
      (set-difference (remove-all (car ys) xs) (cdr ys))))
(define (union-add xs ys)
  (if (null? ys) xs
  (if (= (member? (car ys) xs) 1) (union-add xs (cdr ys))
      (union-add (cons (car ys) xs) (cdr ys)))))
(define (putsym s)
  (if (null? s) 0
  (let ((u (putchar (car s)))) (putsym (cdr s)))))
(define (putsyms xs)
  (if (null? xs) 0
  (let ((u (putsym (car xs))))
  (let ((u2 (putchar 32))) (putsyms (cdr xs))))))
(define STATE (cons (quote ()) (quote ())))
(define OPS (cons (quote ()) (quote ())))
(define (op-action op) (car op))
(define (op-preconds op) (car (cdr op)))
(define (op-add-list op) (car (cdr (cdr op))))
(define (op-del-list op) (car (cdr (cdr (cdr op)))))
(define (appropriate? goal op)
  (member? goal (op-add-list op)))
(define (find-appropriate goal ops)
  (if (null? ops) (quote ())
  (if (= (appropriate? goal (car ops)) 1)
      (cons (car ops) (find-appropriate goal (cdr ops)))
      (find-appropriate goal (cdr ops)))))
(define (every-achieve goals)
  (if (null? goals) 1
  (if (= (achieve (car goals)) 1)
      (every-achieve (cdr goals)) 0)))
(define (some-apply ops)
  (if (null? ops) 0
  (if (= (apply-op (car ops)) 1) 1 (some-apply (cdr ops)))))
(define (achieve goal)
  (if (= (member? goal (car STATE)) 1) 1
      (some-apply (find-appropriate goal (car OPS)))))
(define (apply-op op)
  (if (= (every-achieve (op-preconds op)) 1)
      (let ((u (putsym (quote executing))))
      (let ((u2 (putchar 32)))
      (let ((u3 (putsym (op-action op))))
      (let ((u4 (putchar 10)))
      (let ((u5 (set-car! STATE
                  (set-difference (car STATE) (op-del-list op)))))
      (let ((u6 (set-car! STATE
                  (union-add (car STATE) (op-add-list op)))))
      1))))))
      0))
(define (gps state goals ops)
  (let ((u (set-car! STATE state)))
  (let ((u2 (set-car! OPS ops)))
  (every-achieve goals))))
(define school-ops
  (quote ((drive-son-to-school
            (son-at-home car-works)
            (son-at-school)
            (son-at-home))
           (shop-installs-battery
            (car-needs-battery shop-knows-problem shop-has-money)
            (car-works)
            ())
           (tell-shop-problem
            (in-communication-with-shop)
            (shop-knows-problem)
            ())
           (telephone-shop
            (know-phone-number)
            (in-communication-with-shop)
            ())
           (look-up-number
            (have-phone-book)
            (know-phone-number)
            ())
           (give-shop-money
            (have-money)
            (shop-has-money)
            (have-money)))))
(let ((solved (gps (quote (son-at-home car-needs-battery
                            have-money have-phone-book))
                   (quote (son-at-school))
                   school-ops)))
(let ((u (putsym (if (= solved 1) (quote solved) (quote failed)))))
(let ((u2 (putchar 10)))
(let ((u3 (putsym (quote state))))
(let ((u4 (putchar 32)))
(let ((u5 (putsyms (car STATE))))
(let ((u6 (putchar 10)))
solved)))))))
