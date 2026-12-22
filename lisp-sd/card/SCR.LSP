; SCR.LSP - screen API for TangLisp, F2 work.  A 40x15
; character grid lives in the byte arena and backends do
; the real drawing: mock prints the grid as text, app
; emits the frame format of SCREEN-PROTOCOL.md, lcd
; (LCD.LSP) renders it on the PMOD-TFTLCD.  Design is
; in FIRMWARE.md, the F2 screen API subsection.
;
; Storage: the grid is a 600-byte array in the bytes
; arena, one byte per cell: char code (32..126) plus
; 128 * attr, attr bit0 being reverse.  Writes are
; single bytes-set! calls, so puts and clears cost no
; heap at all.  The first version kept the grid as a
; list of 600 packed ints and rebuilt the spine on
; every write; next to a big library the rebuild
; transient could exhaust the heap, which is why the
; grid moved to the arena once the arena grew.  The
; arena is not part of a world image: after a
; (restore), run (scr-clear) once to refill the grid
; (the array object itself stays valid), the same
; repair as the SD driver's buf.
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
(define scr-gb (make-bytes 600))
(define(scfill i)(if(= i 600)t(begin(bytes-set! scr-gb i 32)(scfill(+ i 1)))))
(scfill 0)
(define scr-be (quote mock))
(define(scr-backend b)(begin(set! scr-be b)t))
(define(scsan c)(if(< c 32)32(if(> c 126)32 c)))
(define(scpw i l n a)(if(= n 0)t(if(null? l)t(begin(bytes-set! scr-gb i(+(scsan(car l))(* a 128)))(scpw(+ i 1)(cdr l)(- n 1)a)))))
(define(scput x y l a)(if(< y 15)(if(< x 40)(begin(scpw(+(* y 40)x)l(- 40 x)a)t)t)t))
(define(scr-puta x y l a)(scput x y l(logand a 1)))
(define(scr-put x y l)(scput x y l 0))
(define(scr-clear)(begin(scfill 0)t))
(define(schd d)(pc(if(< d 10)(+ 48 d)(+ 87 d))))
(define(schx v)(begin(schd(ash v -4))(schd(logand v 15))))
(define(sceh i n)(if(= n 0)t(begin(schx(logand(bytes-ref scr-gb i)127))(sceh(+ i 1)(- n 1)))))
(define(seah i n)(if(= n 0)t(begin(schx(ash(bytes-ref scr-gb i)-7))(seah(+ i 1)(- n 1)))))
(define(scra b)(begin(sceh b 40)(pc 10)(seah b 40)(pc 10)))
(define(scfa2 r)(if(= r 15)t(begin(scra(* r 40))(scfa2(+ r 1)))))
(define(scfa)(begin(scs(quote(35 83 67 82 35 32 52 48 32 49 53 10)))(scfa2 0)(scs(quote(35 69 78 68 35 10)))t))
(define(scem i n)(if(= n 0)t(begin(pc(logand(bytes-ref scr-gb i)127))(scem(+ i 1)(- n 1)))))
(define(scfm2 r)(if(= r 15)t(begin(scem(* r 40)40)(pc 10)(scfm2(+ r 1)))))
(define(scfm)(begin(scfm2 0)t))
(define sclf (lambda()(print(quote lcd-not-loaded))))
(define(scr-flush)(if(eq? scr-be(quote app))(scfa)(if(eq? scr-be(quote lcd))(sclf)(scfm))))
