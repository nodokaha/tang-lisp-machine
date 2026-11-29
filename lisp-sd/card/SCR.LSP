; SCR.LSP - screen API for TangLisp, F2 work.  A 40x15
; character grid lives in Lisp and backends do the real
; drawing: mock prints the grid as text, app emits the
; frame format of SCREEN-PROTOCOL.md.  Design is in
; FIRMWARE.md, the F2 screen API subsection.  Requires
; SYS.LSP resident, for rev2.
;
; Storage: this Lisp has no set-car! and the bytes arena
; holds a single 512-byte block per session, so the grid
; is a plain list of 600 packed ints.  The car of each
; spine cell is char code + 256 * attr, attr bit0 being
; reverse.  A write rebuilds the spine up to the patched
; run and shares the untouched tail; the old spine turns
; into GC garbage.  Live cost is 600 cells for the grid
; plus the closures of this file.
;
; Input design, for the future read-key prim: an event
; is a list whose car is a kind symbol, one of
;   next - app NEXT button, byte 110, the letter n
;   ok - app OK button, byte 13, carriage return
;   back - app BACK button, byte 98, the letter b
;   char - any other byte, with its code: char 65
; Dock buttons normalize to next, ok and back in the
; same way, so screen apps wait on events and never on
; raw sources.  The prim itself is firmware work and
; stays out of this file; apps here are driven by
; scripted calls, as in SCRDEMO.LSP.
(define(pc c)(if(=(logand(peek 33554436)2)0)(poke 33554432 c)(pc c)))
(define(scs l)(if(null? l)t(begin(pc(car l))(scs(cdr l)))))
(define(scmk n acc)(if(= n 0)acc(scmk(- n 1)(cons 32 acc))))
(define scr-g (scmk 600()))
(define scr-be (quote mock))
(define(scr-backend b)(begin(set! scr-be b)t))
(define(scdrop g n)(if(= n 0)g(scdrop(cdr g)(- n 1))))
(define(sctk l n)(if(= n 0)()(if(null? l)()(cons(car l)(sctk(cdr l)(- n 1))))))
(define(scsan c)(if(< c 32)32(if(> c 126)32 c)))
(define(scwq g l a acc)(if(null? l)(rev2 acc g)(if(null? g)(rev2 acc ())(scwq(cdr g)(cdr l)a(cons(+(scsan(car l))(* a 256))acc)))))
(define(scwp g i l a acc)(if(> i 0)(scwp(cdr g)(- i 1)l a(cons(car g)acc))(scwq g l a acc)))
(define(scput x y l a)(if(< y 15)(if(< x 40)(begin(set! scr-g(scwp scr-g(+(* y 40)x)(sctk l(- 40 x))a()))t)t)t))
(define(scr-puta x y l a)(scput x y l(logand a 1)))
(define(scr-put x y l)(scput x y l 0))
(define(scr-clear)(begin(set! scr-g(scmk 600()))t))
(define(schd d)(pc(if(< d 10)(+ 48 d)(+ 87 d))))
(define(schx v)(begin(schd(ash v -4))(schd(logand v 15))))
(define(sceh g n)(if(= n 0)t(begin(schx(logand(car g)255))(sceh(cdr g)(- n 1)))))
(define(seah g n)(if(= n 0)t(begin(schx(ash(car g)-8))(seah(cdr g)(- n 1)))))
(define(scra g)(begin(sceh g 40)(pc 10)(seah g 40)(pc 10)))
(define(scfa2 g r)(if(= r 0)t(begin(scra g)(scfa2(scdrop g 40)(- r 1)))))
(define(scfa)(begin(scs(quote(35 83 67 82 35 32 52 48 32 49 53 10)))(scfa2 scr-g 15)(scs(quote(35 69 78 68 35 10)))t))
(define(scem g n)(if(= n 0)t(begin(pc(logand(car g)255))(scem(cdr g)(- n 1)))))
(define(scfm2 g r)(if(= r 0)t(begin(scem g 40)(pc 10)(scfm2(scdrop g 40)(- r 1)))))
(define(scfm)(begin(scfm2 scr-g 15)t))
(define(scr-flush)(if(eq? scr-be(quote app))(scfa)(scfm)))
