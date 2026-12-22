"""TLHS image encoder in the SECD language (C3c-2).

A port of IMG.LSP (the C2 encoder) to the compiled SECD
dialect. Input is the symbolic code layer from the on-machine
compiler (instruction names and prim names are char-code
lists); output is the image as a byte list, ready for the SD
stack's SRC box.

Representation rules (the reader's, applied consistently):
- a symbol value is a list of char codes; enc-val interns a
  non-empty list of printable fixnums [32,126] as a symbol.
  Any other list is a pair tree. (A quoted list of printable
  fixnums is therefore indistinguishable from a symbol --
  the same ambiguity the reader itself has.)
- symbol table starts with t (116) at 0 and f (102) at 1,
  matching export_image.py.

State: NCELL box (next cell index, cell 0 pre-emitted),
SYMT box (interned symbols in order), OUT box (payload bytes
in REVERSE order; appb appends one byte).
"""

IMG_TEXT = r"""
(define EOPC
  (quote (((76 68) 0) ((76 68 67) 1) ((76 68 70) 2)
          ((65 80) 3) ((84 65 80) 4) ((82 84 78) 5)
          ((83 69 76) 6) ((83 69 76 84) 7) ((74 79 73 78) 8)
          ((68 85 77) 9) ((82 65 80) 10) ((84 82 65 80) 11)
          ((67 79 78 83) 12) ((67 65 82) 13) ((67 68 82) 14)
          ((80 82 73 77) 15) ((80 82 73 78 84) 16)
          ((83 84 79 80) 17) ((67 67) 18))))
(define EPRM
  (quote (((65 68 68) 0) ((83 85 66) 1) ((77 85 76) 2)
          ((68 73 86) 3) ((69 81) 4) ((76 84) 5)
          ((65 84 79 77) 6) ((78 85 76 76 63) 7)
          ((83 69 84 67 65 82) 8) ((71 69 84 67 72 65 82) 9)
          ((80 85 84 67 72 65 82) 10) ((83 68 67 83) 11)
          ((83 68 70 65 83 84) 12) ((83 68 66 89 84 69) 13))))
(define (ea2 e) (car (cdr e)))
(define (ea3 e) (car (cdr (cdr e))))
(define (eaval k al)
  (if (null? al) (quote ())
  (if (= (sym=? k (car (car al))) 1) (ea2 (car al))
      (eaval k (cdr al)))))
(define (eopnum op) (eaval op EOPC))
(define (eprmnum op) (eaval op EPRM))
(define (efixv n) (+ (* n 2) 1))
(define NCELL (cons 1 (quote ())))
(define SYMT (cons (quote ()) (quote ())))
(define OUT (cons (quote ()) (quote ())))
(define (appb b) (set-car! OUT (cons b (car OUT))))
(define (putw w)
  (appb (land w 255))
  (appb (land (ash w -8) 255))
  (appb (land (ash w -16) 255))
  (appb (land (ash w -24) 255)) 0)
(define (ealloc a d)
  (putw a) (putw d)
  (let ((u (set-car! NCELL (+ (car NCELL) 1))))
  (* (- (car NCELL) 1) 8)))
(define (eapp1 l x)
  (if (null? l) (cons x (quote ()))
  (cons (car l) (eapp1 (cdr l) x))))
(define (esymix2 s l i)
  (if (null? l)
      (let ((u (set-car! SYMT (eapp1 (car SYMT) s))))
      (+ (* i 8) 2))
  (if (= (sym=? s (car l)) 1) (+ (* i 8) 2)
  (esymix2 s (cdr l) (+ i 1)))))
(define (esymix s) (esymix2 s (car SYMT) 0))
(define (esymv v)
  (if (null? v) 0
  (if (atom? v) 0
  (esymv1 v))))
(define (esymv1 v)
  (if (null? v) 1
  (if (atom? v) 0
  (if (atom? (car v))
      (if (< (car v) 32) 0
      (if (< 126 (car v)) 0 (esymv1 (cdr v))))
      0))))
(define (enc-val v)
  (if (null? v) 0
  (if (atom? v) (efixv v)
  (if (= (esymv v) 1) (esymix v)
  (let ((a (enc-val (car v))))
  (let ((d (enc-val (cdr v))))
  (ealloc a d)))))))
(define (enc-instr ins)
  (if (= (esymv ins) 1) (efixv (eopnum ins))
  (enc-instr2 ins (efixv (eopnum (car ins))))))
(define (enc-instr2 ins opfix)
  (if (= (sym=? (car ins) (quote (76 68))) 1)
      (ealloc opfix (ealloc (efixv (ea2 ins)) (efixv (ea3 ins))))
  (if (= (sym=? (car ins) (quote (76 68 67))) 1)
      (ealloc opfix (enc-val (ea2 ins)))
  (if (= (sym=? (car ins) (quote (80 82 73 77))) 1)
      (ealloc opfix
              (ealloc (efixv (eprmnum (ea2 ins))) (efixv (ea3 ins))))
  (enc-instr3 ins opfix)))))
(define (enc-instr3 ins opfix)
  (if (= (sym=? (car ins) (quote (76 68 70))) 1)
      (ealloc opfix (enc-code (ea2 ins)))
  (if (= (sym=? (car ins) (quote (67 67))) 1)
      (ealloc opfix (enc-code (ea2 ins)))
  (esel ins opfix))))
(define (esel ins opfix) (esel2 opfix (enc-code (ea2 ins)) ins))
(define (esel2 opfix tc ins)
  (ealloc opfix (ealloc tc (enc-code (ea3 ins)))))
(define (enc-code code) (espine (einsts code (quote ())) 0))
(define (einsts code acc)
  (if (null? code) acc
  (einsts (cdr code) (cons (enc-instr (car code)) acc))))
(define (espine els ptr)
  (if (null? els) ptr
  (espine (cdr els) (ealloc (car els) ptr))))
(define (cksum l acc)
  (if (null? l) acc (cksum (cdr l) (+ acc (car l)))))
(define (zeros n acc)
  (if (= n 0) acc (zeros (- n 1) (cons 0 acc))))
(define (wbytes w acc)
  (cons (land w 255)
  (cons (land (ash w -8) 255)
  (cons (land (ash w -16) 255)
  (cons (land (ash w -24) 255) acc)))))
(define (hdr ck cp)
  (cons 84 (cons 76 (cons 72 (cons 83
  (wbytes 1
  (wbytes (car NCELL)
  (wbytes 0
  (wbytes 0
  (wbytes cp
  (wbytes 0
  (wbytes ck (quote ())))))))))))))
(define (app2 a b)
  (if (null? a) b (cons (car a) (app2 (cdr a) b))))
(define (emit-img code)
  (let ((u (set-car! NCELL 1)))
  (let ((u2 (set-car! SYMT
              (cons (quote (116))
              (cons (quote (102)) (quote ()))))))
  (let ((u3 (set-car! OUT (quote ()))))
  (let ((u4 (putw 0)))
  (let ((u5 (putw 0)))
  (let ((cp (enc-code code)))
  (let ((payload (rev (car OUT))))
  (let ((total (+ 512 (* (car NCELL) 8))))
  (let ((img (app2 (hdr (cksum payload 0) cp)
                   (app2 (zeros 480 (quote ())) payload))))
  (cons total img)))))))))))
"""
