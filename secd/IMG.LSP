; IMG.LSP - TLHS image builder written in Lisp (C2).
; Load after COMP.LSP.  (emit code) lays out the symbolic code
; list from (compile ...) into heap cells exactly as
; export_image.py does (same allocation order, same symbol
; interning) and writes the TLHS image through putatv: the
; default sink is imgbuf (call (img-init) once first to
; allocate it); IMGSD.LSP swaps putatv for an SD sink.
; Payload
; cells are stored directly at 512 + index*8 as they are
; allocated (no Lisp-side cell list - the heap is too small),
; the header is filled in last, once the checksum is known.
; Images are capped by imgbuf (2024 bytes = 189 cells); the
; SD-streaming variant for bigger images is C2b work.
; Encoded words are plain integers (u32 values); constants in
; quoted data must stay below 2^29 for fixv to fit a fixnum.
; Definition order matters (closures see only earlier names):
; leaves first, the enc-code/enc-instr mutual pair via stubs.

(define OPC
  (quote ((LD 0) (LDC 1) (LDF 2) (AP 3) (TAP 4) (RTN 5)
          (SEL 6) (SELT 7) (JOIN 8) (DUM 9) (RAP 10)
          (TRAP 11) (CONS 12) (CAR 13) (CDR 14) (PRIM 15)
          (PRINT 16) (STOP 17) (CC 18))))
(define PRM
  (quote ((ADD 0) (SUB 1) (MUL 2) (DIV 3) (EQ 4) (LT 5)
          (ATOM 6) (NULL? 7) (SETCAR 8) (GETCHAR 9) (PUTCHAR 10)
          (SDCS 11) (SDFAST 12) (SDBYTE 13))))
(define (num? v) (eq? v (+ v 0)))
(define (sym? v)
  (if (pair? v) ()
  (if (num? v) ()
  (if (null? v) ()
  (if (bytes? v) () t)))))
(define (a2 e) (car (cdr e)))
(define (a3 e) (car (cdr (cdr e))))
(define (aval k al)
  (if (null? al) ()
  (if (eq? k (car (car al))) (a2 (car al)) (aval k (cdr al)))))
(define (opnum op) (aval op OPC))
(define (prmnum op) (aval op PRM))
(define (fixv n) (+ (* n 2) 1))

(define ncell 1)
(define symt ())
(define imgbuf ())
(define putatv 0)
(set! putatv (lambda (pos b) (bytes-set! imgbuf pos b)))
(define (putat pos b) (putatv pos b))
(define (img-init) (set! imgbuf (make-bytes 2024)))
(define (putwat pos w)
  (begin (putat pos (logand w 255))
         (putat (+ pos 1) (logand (ash w -8) 255))
         (putat (+ pos 2) (logand (ash w -16) 255))
         (putat (+ pos 3) (logand (ash w -24) 255)) 0))

(define (alloc a d)
  (begin (putwat (+ 512 (* ncell 8)) a)
         (putwat (+ 516 (* ncell 8)) d)
         (set! ncell (+ ncell 1)) (* (- ncell 1) 8)))
(define (app1 l x)
  (if (null? l) (list x) (cons (car l) (app1 (cdr l) x))))
(define (symix2 s l i)
  (if (null? l)
      (begin (set! symt (app1 symt s)) (+ (* i 8) 2))
  (if (eq? s (car l)) (+ (* i 8) 2)
  (symix2 s (cdr l) (+ i 1)))))
(define (symix s) (symix2 s symt 0))

(define (enc-val v)
  (if (null? v) 0
  (if (num? v) (fixv v)
  (if (sym? v) (symix v)
  (alloc (enc-val (car v)) (enc-val (cdr v)))))))

(define enc-code 0)
(define enc-instr 0)
(define enc-instr2 0)
(define enc-instr3 0)
(define esel 0)
(define esel2 0)
(define einsts 0)
(define espine 0)
(set! enc-instr
  (lambda (ins)
    (if (sym? ins) (fixv (opnum ins))
    (enc-instr2 ins (fixv (opnum (car ins)))))))
(set! enc-instr2
  (lambda (ins opfix)
    (if (eq? (car ins) (quote LD))
        (alloc opfix (alloc (fixv (a2 ins)) (fixv (a3 ins))))
    (if (eq? (car ins) (quote LDC))
        (alloc opfix (enc-val (a2 ins)))
    (if (eq? (car ins) (quote PRIM))
        (alloc opfix
               (alloc (fixv (prmnum (a2 ins))) (fixv (a3 ins))))
    (enc-instr3 ins opfix))))))
(set! enc-instr3
  (lambda (ins opfix)
    (if (eq? (car ins) (quote LDF))
        (alloc opfix (enc-code (a2 ins)))
    (if (eq? (car ins) (quote CC))
        (alloc opfix (enc-code (a2 ins)))
    (esel ins opfix)))))
(set! esel
  (lambda (ins opfix) (esel2 opfix (enc-code (a2 ins)) ins)))
(set! esel2
  (lambda (opfix tc ins)
    (alloc opfix (alloc tc (enc-code (a3 ins))))))
(set! enc-code
  (lambda (code) (espine (einsts code ()) 0)))
(set! einsts
  (lambda (code acc)
    (if (null? code) acc
    (einsts (cdr code) (cons (enc-instr (car code)) acc)))))
(set! espine
  (lambda (els ptr)
    (if (null? els) ptr
    (espine (cdr els) (alloc (car els) ptr)))))

(define (ckb2 i end acc)
  (if (= i end) acc
  (ckb2 (+ i 1) end (+ acc (bytes-ref imgbuf i)))))
(define (zloop i end)
  (if (= i end) 0
  (begin (putat i 0) (zloop (+ i 1) end))))
(define (emit2 cptr total)
  (begin
    (putat 0 84) (putat 1 76) (putat 2 72) (putat 3 83)
    (putwat 4 1) (putwat 8 ncell) (putwat 12 0) (putwat 16 0)
    (putwat 20 cptr) (putwat 24 0)
    (putwat 28 (ckb2 512 total 0))
    (zloop 32 512)
    total))
(define (emit1 cptr) (emit2 cptr (+ 512 (* ncell 8))))
(define (enc-prep code)
  (begin (set! ncell 1)
         (set! symt (list (quote t) (quote f)))
         (putwat 512 0) (putwat 516 0)
         (enc-code code)))
(define (emit code) (emit1 (enc-prep code)))

(define (erev2 l acc)
  (if (null? l) acc (erev2 (cdr l) (cons (car l) acc))))
(define (erev l) (erev2 l ()))
(define (imgb2 i n acc)
  (if (= n 0) (erev acc)
  (imgb2 (+ i 1) (- n 1) (cons (bytes-ref imgbuf i) acc))))
(define (imgbytes i n) (imgb2 i n ()))
