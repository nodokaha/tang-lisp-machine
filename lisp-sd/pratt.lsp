; pratt.lsp - Pratt primality certificate checker for TangLisp.
; A certificate is a list: (p g ((q e sub) ...)) where g is a
; primitive root mod p, the (q e) are the prime factorisation
; of p-1, and sub is the certificate for q.  Cert for 2: (2).
; The checker verifies: prod q^e = p-1, g^(p-1) = 1 (mod p),
; g^((p-1)/q) /= 1 (mod p) for each q, and every sub.
; TangLisp has no / or % prim: mod/div are subtraction loops,
; modpow is a tail loop so eval depth stays flat.
; Fixnum limit: needs p^2 < 2^30, so p < 32768.
; ORDER MATTERS in TangLisp: define always prepends a new
; binding and a closure captures the genv spine of its own
; define moment, so a body only sees names defined BEFORE
; it (plus itself, for the (define (f ...) ...) form).
; Define bottom-up; the one mutual recursion (pratt? calls
; down to factor-ok, which must call pratt? on subcerts) is
; done by passing pratt? itself as the argument "self".

(define (mod a b) (if (< a b) a (mod (- a b) b)))
(define (div-loop a b q) (if (< a b) q (div-loop (- a b) b (+ q 1))))
(define (div a b) (div-loop a b 0))
(define (pow a e) (if (= e 0) 1 (* a (pow a (- e 1)))))
(define (mp-loop acc e a m) (if (= e 0) acc (mp-loop (mod (* acc a) m) (- e 1) a m)))
(define (modpow a e m) (mp-loop 1 e a m))
(define (cadr x) (car (cdr x)))
(define (caddr x) (car (cdr (cdr x))))
(define (prod-fs fs) (if (null? fs) 1 (* (pow (car (car fs)) (cadr (car fs))) (prod-fs (cdr fs)))))
(define (factor-ok self p g f) (if (= (car (caddr f)) (car f)) (if (self (caddr f)) (if (= (modpow g (div (- p 1) (car f)) p) 1) (quote ()) t) (quote ())) (quote ())))
(define (factors-ok self p g fs) (if (null? fs) t (if (factor-ok self p g (car fs)) (factors-ok self p g (cdr fs)) (quote ()))))
(define (pratt-main self p g fs) (if (= (prod-fs fs) (- p 1)) (if (= (modpow g (- p 1) p) 1) (factors-ok self p g fs) (quote ())) (quote ())))
(define (pratt? c) (if (= (car c) 2) t (pratt-main pratt? (car c) (cadr c) (caddr c))))
