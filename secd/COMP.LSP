; COMP.LSP - SECD compiler written in Lisp (C1).
; A port of secd_sim.py's compile_expr to the TangLisp subset.
; (compile e) -> symbolic code list with a STOP continuation,
; same shape as the Python compiler's output:
;   no-arg instr  = bare symbol (AP RTN CONS ...)
;   arg instr     = (OP arg...)  e.g. (LDC 5) (LD 0 1)
;   (PRIM ADD 2) (SEL tcode fcode) (LDF code) (CC code)
; Source forms: number | symbol | (quote v) | (if c t e)
;   | (lambda (x...) body) | (let ((x v)...) body)
;   | (letrec ((x v)...) body) | (call/cc f) | (print x)
;   | (f a...) with car/cdr/cons and prims + - * / = <
;   atom? null? set-car! compiled to dedicated forms.
; TangLisp closures see only names defined before them, so the
; mutually recursive compiler functions are stubbed first and
; installed with set! (the SCR.LSP sclf pattern).  Every form
; stays under the 384-char form limit.

(define (num? v) (eq? v (+ v 0)))
(define (sym? v)
  (if (pair? v) ()
  (if (num? v) ()
  (if (null? v) ()
  (if (bytes? v) () t)))))
(define (a2 e) (car (cdr e)))
(define (a3 e) (car (cdr (cdr e))))
(define (a4 e) (car (cdr (cdr (cdr e)))))
(define (clen l) (if (null? l) 0 (+ 1 (clen (cdr l)))))

(define (lkpos2 n f j)
  (if (null? f) -1
  (if (eq? n (car f)) j (lkpos2 n (cdr f) (+ j 1)))))
(define (lkpos n f) (lkpos2 n f 0))
(define (lkup2 n env i)
  (if (null? env) ()
  (if (< (lkpos n (car env)) 0) (lkup2 n (cdr env) (+ i 1))
  (list i (lkpos n (car env))))))
(define (lkup n env) (lkup2 n env 0))

(define PRIMT
  (quote ((+ ADD) (- SUB) (* MUL) (/ DIV) (= EQ) (< LT)
          (atom? ATOM) (null? NULL?) (set-car! SETCAR)
          (getchar GETCHAR) (putchar PUTCHAR)
          (sdcs SDCS) (sdfast SDFAST) (sdbyte SDBYTE))))
(define (pname2 f t)
  (if (null? t) ()
  (if (eq? f (car (car t))) (a2 (car t)) (pname2 f (cdr t)))))
(define (pname f) (pname2 f PRIMT))

(define (lnames bs)
  (if (null? bs) () (cons (car (car bs)) (lnames (cdr bs)))))
(define (lvals bs)
  (if (null? bs) () (cons (a2 (car bs)) (lvals (cdr bs)))))

(define compile 0)
(define comp 0)
(define cform 0)
(define cform2 0)
(define cif 0)
(define cift 0)
(define cifn 0)
(define clam 0)
(define clet 0)
(define crec 0)
(define crec2 0)
(define ccc 0)
(define cargs 0)
(define pargs 0)
(define capp 0)
(define cgen 0)
(define capp3 0)
(define capp4 0)
(define cu1 0)
(define cu2 0)
(define cprim 0)

(set! compile
  (lambda (e) (comp e () (list (quote STOP)) 0)))
(set! comp
  (lambda (e env code tail)
    (if (num? e) (cons (list (quote LDC) e) code)
    (if (pair? e) (cform e env code tail)
    (cons (cons (quote LD) (lkup e env)) code)))))
(set! cform
  (lambda (e env code tail)
    (if (eq? (car e) (quote quote))
        (cons (list (quote LDC) (a2 e)) code)
    (if (eq? (car e) (quote if)) (cif e env code tail)
    (if (eq? (car e) (quote lambda)) (clam e env code)
    (if (eq? (car e) (quote let)) (clet e env code tail)
    (cform2 e env code tail)))))))
(set! cform2
  (lambda (e env code tail)
    (if (eq? (car e) (quote letrec)) (crec e env code tail)
    (if (eq? (car e) (quote call/cc)) (ccc e env code tail)
    (if (eq? (car e) (quote print))
        (comp (a2 e) env (cons (quote PRINT) code) 0)
    (capp e env code tail))))))
(set! cif
  (lambda (e env code tail)
    (if (= tail 1) (cift e env code) (cifn e env code))))
(set! cift
  (lambda (e env code)
    (comp (a2 e) env
      (list (list (quote SELT)
              (comp (a3 e) env code 1)
              (comp (a4 e) env code 1))) 0)))
(set! cifn
  (lambda (e env code)
    (comp (a2 e) env
      (cons (list (quote SEL)
              (comp (a3 e) env (list (quote JOIN)) 0)
              (comp (a4 e) env (list (quote JOIN)) 0))
            code) 0)))
(set! clam
  (lambda (e env code)
    (cons (list (quote LDF)
            (comp (a3 e) (cons (a2 e) env) (list (quote RTN)) 1))
          code)))
(set! clet
  (lambda (e env code tail)
    (comp (cons (list (quote lambda) (lnames (a2 e)) (a3 e))
                (lvals (a2 e))) env code tail)))
(set! crec
  (lambda (e env code tail)
    (crec2 (lnames (a2 e)) (lvals (a2 e)) (a3 e) env code tail)))
(set! crec2
  (lambda (ns vs body env code tail)
    (cons (quote DUM)
      (cons (list (quote LDC) ())
        (cargs vs (cons ns env)
          (cons (list (quote LDF)
                  (comp body (cons ns env) (list (quote RTN)) 1))
            (cons (if (= tail 1) (quote TRAP) (quote RAP))
                  code)))))))
(set! ccc
  (lambda (e env code tail)
    (cons (list (quote LDC) ())
      (cons (list (quote CC) code)
        (cons (quote CONS)
          (comp (a2 e) env
            (cons (if (= tail 1) (quote TAP) (quote AP))
                  code) 0))))))
(set! cargs
  (lambda (args env c)
    (if (null? args) c
    (cargs (cdr args) env
           (comp (car args) env (cons (quote CONS) c) 0)))))
(set! pargs
  (lambda (args env c)
    (if (null? args) c
    (pargs (cdr args) env (comp (car args) env c 0)))))
(set! capp
  (lambda (e env code tail)
    (if (sym? (car e)) (capp3 e env code tail)
    (cgen e env code tail))))
(set! cgen
  (lambda (e env code tail)
    (cons (list (quote LDC) ())
      (cargs (cdr e) env
        (comp (car e) env
          (cons (if (= tail 1) (quote TAP) (quote AP))
                code) 0)))))
(set! capp3
  (lambda (e env code tail)
    (capp4 e env code tail (clen (cdr e)) (pname (car e)))))
(set! capp4
  (lambda (e env code tail n pn)
    (if (eq? (car e) (quote car))
        (cu1 e env code tail n (quote CAR))
    (if (eq? (car e) (quote cdr))
        (cu1 e env code tail n (quote CDR))
    (if (eq? (car e) (quote cons)) (cu2 e env code tail n)
    (cprim e env code tail n pn))))))
(set! cu1
  (lambda (e env code tail n op)
    (if (= n 1) (comp (a2 e) env (cons op code) 0)
    (cgen e env code tail))))
(set! cu2
  (lambda (e env code tail n)
    (if (= n 2) (pargs (cdr e) env (cons (quote CONS) code))
    (cgen e env code tail))))
(set! cprim
  (lambda (e env code tail n pn)
    (if (null? pn) (cgen e env code tail)
    (if (< n 1) (cgen e env code tail)
    (if (< 2 n) (cgen e env code tail)
    (pargs (cdr e) env
           (cons (list (quote PRIM) pn n) code)))))))
