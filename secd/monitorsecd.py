#!/usr/bin/env python3
"""Resident monitor in the SECD language (OS stage O3).

MON_TEXT is the command loop that turns the standard-boot
compiler environment into a small OS: SD-boot it, then type
commands on the UART and run / save / delete / list programs
on the card without rebooting.  Composition order for the
resident image (see full_text()):

  reader + sdstack + compsecd + imgsecd + transform
  + fsops + interpsecd + loadsecd + MON_TEXT

Running this file as a script builds build/monitor_hw.bin
through the same export path that produced boot_hw.bin
(prog.transform + export_image.build, STOP continuation).

Protocol: the monitor prints the prompt "mon> " and reads
one s-expression per command with the C3b-2 reader.

  (ls)         list root files, "NAME.EXT SIZE" per line
               (directories get a trailing '/'; an empty
               listing and a mount failure both print
               nothing -- fs-list cannot tell them apart)
  (run NAME)   ld-load + iv-exec; prints the value the
               program returns, then a newline.  Missing
               or corrupt image: ERR, loop continues.
  (save NAME)  reads program text (define sequence + body)
               up to *eof*, compiles it with a STOP-only
               continuation (the monitor prints the run
               result, so no PRINT opcode is baked in),
               and stores it as NAME.  Prints the image
               size.  An existing file of the same name is
               overwritten (deleted, then re-created; if
               creation then fails, e.g. disk full, the old
               file is already gone).
  (rm NAME)    fs-delete; prints OK or ERR.
  (free)       free cluster count.
  (eval FORM...) transform + comp, convert the symbolic
               code to an iv code chain, iv-run it, print
               the value.  Same semantics as save/run,
               no SD access; defines live only within
               the one command.  Unbound variable or
               empty form list: ERR.
  (swap)       legacy: swap SECDIMG.BIN/PROG.BIN names,
               print 777, and HALT (terminal, exactly the
               old restore flow).
  (define ...) legacy bare program: forms are collected
               up to *eof*, compiled PRINT+STOP, written
               to PROG.BIN, names swapped, size and 777
               printed, then HALT -- byte-for-byte the old
               standard-boot behaviour, so existing host
               scripts keep working.
  *eof* / EOF  exit the loop and halt (sim sessions; on
               hardware getchar simply waits, so this is
               only reached by typing *eof*).

Anything else -- unknown command word, malformed argument,
a bare atom/symbol/number -- prints ERR and continues.
Note the disambiguation this implies: a bare program must
start with (define ...) (the documented program format);
a lone expression like (fib 10) is an unknown command,
not a program.  Command words ls/run/save/rm/free/swap
are reserved as first form.

NAME conversion: NAME is a symbol, e.g. fib, FIB, fib.bin,
bar-2.  Letters are upper-cased; the part before an
optional dot is the base (1-8 chars), after it the
extension (1-3 chars); no dot means extension BIN.
Allowed characters: letters, digits, '-' and '_'.
Anything else (too long, empty base/ext, second dot,
other characters, non-symbol argument) is ERR.  For
(save NAME) the program text is read and consumed even
when the name turns out invalid or guarded, so the input
stream stays in sync; but (save) with a missing or
non-symbol argument is ERR immediately, without reading.

SECDIMG.BIN and PROG.BIN are guarded: (save)/(rm) on
them is ERR, so the boot slot and the swap partner cannot
be clobbered from the monitor.  (run secdimg) is allowed
(it would interpret the monitor image itself -- slow and
pointless, but harmless).

All output except the legacy size/777 (PRINT opcode, as
before) goes through putchar.  The prompt is printed
before every command read, including the final *eof*
read, so a host script can sync on "mon> ".  A host
script must still settle briefly after seeing the prompt
before sending: the prompt is printed before the reader
has consumed the previous line's trailing newline, and
the UART holds only one byte, so an immediate first
character would be dropped (the C3b-3 lesson).  A stray
')' (e.g. left over from such a dropped '(') reads as
the empty form with the ')' still peeked; the loop
consumes it and prints ERR instead of spinning on it.

SD-booting this image needed sd_boot.v's strm_cnt
widened from 17 to 32 bits (at 17 bits it wrapped at
131072 streamed bytes and re-armed the magic check).
Widened 2026-12-14 and verified on RTL: the 214,808B
monitor SD-boots to the mon> prompt and (run fib)
answers 55.  Re-synthesis (seed sweep) still pending,
so the flashed SoC cannot SD-boot it yet.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

MON_TEXT = r"""
(define MON-LS (quote (108 115)))
(define MON-RUN (quote (114 117 110)))
(define MON-SAVE (quote (115 97 118 101)))
(define MON-RM (quote (114 109)))
(define MON-FREE (quote (102 114 101 101)))
(define MON-SWAP (quote (115 119 97 112)))
(define MON-DEFINE (quote (100 101 102 105 110 101)))
(define MON-CAT (quote (99 97 116)))
(define MON-CP (quote (99 112)))
(define MON-MV (quote (109 118)))
(define MON-HELP (quote (104 101 108 112)))
(define MON-EVAL (quote (101 118 97 108)))
(define MON-BIN (quote (66 73 78)))
(define (mon-puts l)
  (if (null? l) 0
  (let ((u (putchar (car l)))) (mon-puts (cdr l)))))
(define (mon-nl) (putchar 10))
(define (mon-err)
  (let ((u (mon-puts (quote (69 82 82))))) (mon-nl)))
(define (mon-ok)
  (let ((u (mon-puts (quote (79 75))))) (mon-nl)))
(define (mon-prompt) (mon-puts (quote (109 111 110 62 32))))
(define (mon-eof? f)
  (if (= (symv? f) 1) (sym=? f EOF-SYM) 0))
(define (mon-up c)
  (if (< c 97) c (if (< 122 c) c (- c 32))))
(define (mon-okchar c)
  (let ((u (mon-up c)))
  (if (= u 45) 1
  (if (= u 95) 1
  (if (< u 48) 0
  (if (< u 58) 1
  (if (< u 65) 0
  (if (< 90 u) 0 1))))))))
(define (mon-split cs base ext mode)
  (if (null? cs)
      (cons (rev base) (cons (rev ext) (cons mode (quote ()))))
  (let ((c (car cs)))
  (if (= c 46)
      (if (= mode 1) (quote ()) (mon-split (cdr cs) base ext 1))
  (if (= (mon-okchar c) 0) (quote ())
  (if (= mode 0)
      (mon-split (cdr cs) (cons (mon-up c) base) ext 0)
      (mon-split (cdr cs) base (cons (mon-up c) ext) 1)))))))
(define (mon-len l) (if (null? l) 0 (+ 1 (mon-len (cdr l)))))
(define (mon-pad l n)
  (if (= n 0) (quote ())
  (if (null? l) (cons 32 (mon-pad (quote ()) (- n 1)))
      (cons (car l) (mon-pad (cdr l) (- n 1))))))
(define (mon-app a b)
  (if (null? a) b (cons (car a) (mon-app (cdr a) b))))
(define (mon-name2 base ext mode)
  (let ((bl (mon-len base)))
  (if (= bl 0) (quote ())
  (if (< 8 bl) (quote ())
  (if (= mode 0)
      (mon-app (mon-pad base 8) (mon-pad MON-BIN 3))
  (let ((el (mon-len ext)))
  (if (= el 0) (quote ())
  (if (< 3 el) (quote ())
      (mon-app (mon-pad base 8) (mon-pad ext 3))))))))))
(define (mon-name sym)
  (if (= (symv? sym) 0) (quote ())
  (let ((parts (mon-split sym (quote ()) (quote ()) 0)))
  (if (null? parts) (quote ())
  (mon-name2 (car parts) (car (cdr parts))
             (car (cdr (cdr parts))))))))
(define (mon-guarded nm)
  (if (= (sym=? nm SDNAME) 1) 1
  (if (= (sym=? nm PROGNAME) 1) 1 0)))
(define (mon-arg f)
  (if (null? (cdr f)) (quote ())
  (if (null? (cdr (cdr f))) (car (cdr f)) (quote ()))))
(define (mon-print-part cs n)
  (if (= n 0) 0
  (if (= (car cs) 32) 0
  (let ((u (putchar (car cs))))
  (mon-print-part (cdr cs) (- n 1))))))
(define (mon-drop l n)
  (if (= n 0) l (mon-drop (cdr l) (- n 1))))
(define (mon-print-name nm)
  (let ((u (mon-print-part nm 8)))
  (let ((ext (mon-drop nm 8)))
  (if (= (car ext) 32) 0
  (let ((u2 (putchar 46))) (mon-print-part ext 3))))))
(define (mon-ls1 e)
  (let ((u (mon-print-name (car e))))
  (let ((u2 (if (= (land (car (cdr (cdr e))) 16) 0) 0
                (putchar 47))))
  (let ((u3 (putchar 32)))
  (let ((u4 (iv-putnum (car (cdr e))))) (mon-nl))))))
(define (mon-ls2 es)
  (if (null? es) 0
  (let ((u (mon-ls1 (car es)))) (mon-ls2 (cdr es)))))
(define (mon-ls) (mon-ls2 (fs-list)))
(define (mon-run f)
  (let ((nm (mon-name (mon-arg f))))
  (if (null? nm) (mon-err)
  (let ((st (ld-load nm)))
  (if (null? st) (mon-err)
  (let ((r (iv-exec st)))
  (let ((u (iv-print r 0))) (mon-nl))))))))
(define (mon-rm f)
  (let ((nm (mon-name (mon-arg f))))
  (if (null? nm) (mon-err)
  (if (= (mon-guarded nm) 1) (mon-err)
  (if (null? (fs-delete nm)) (mon-err) (mon-ok))))))
(define (mon-free)
  (let ((n (fs-free)))
  (if (null? n) (mon-err)
  (let ((u (iv-putnum n))) (mon-nl)))))
(define (mon-cat f)
  (let ((nm (mon-name (mon-arg f))))
  (if (null? nm) (mon-err)
  (let ((r (fs-each-byte nm (lambda (b) (putchar b)))))
  (if (null? r) (mon-err) (mon-nl))))))
(define (mon-arg1 f)
  (if (null? (cdr f)) (quote ()) (car (cdr f))))
(define (mon-arg2 f)
  (if (null? (cdr f)) (quote ())
  (if (null? (cdr (cdr f))) (quote ())
      (car (cdr (cdr f))))))
(define (mon-cp f)
  (let ((src (mon-name (mon-arg1 f))))
  (let ((dst (mon-name (mon-arg2 f))))
  (if (null? src) (mon-err)
  (if (null? dst) (mon-err)
  (if (= (mon-guarded dst) 1) (mon-err)
  (if (null? (fs-copy src dst)) (mon-err) (mon-ok))))))))
(define (mon-mv f)
  (let ((src (mon-name (mon-arg1 f))))
  (let ((dst (mon-name (mon-arg2 f))))
  (if (null? src) (mon-err)
  (if (null? dst) (mon-err)
  (if (= (mon-guarded src) 1) (mon-err)
  (if (= (mon-guarded dst) 1) (mon-err)
  (if (null? (fs-copy src dst)) (mon-err)
  (if (null? (fs-delete src)) (mon-err) (mon-ok))))))))))
(define (mon-help)
  (mon-puts (quote (108 115 32 114 117 110 32 115 97 118 101 32
    114 109 32 99 97 116 32 99 112 32 109 118 32 102 114 101 101
    32 101 118 97 108 32 104 101 108 112 10))))

(define EV-ERR (cons 0 (quote ())))
(define (ev-fail) (let ((u (set-car! EV-ERR 1))) (quote ())))
(define (ev-val v)
  (if (null? v) (quote ())
  (if (atom? v) v
  (if (= (esymv v) 1) (iv-mksym (/ (- (esymix v) 2) 8))
  (let ((a (ev-val (car v))))
  (let ((d (ev-val (cdr v)))) (iv-newpair a d)))))))
(define (ev-ld ins op)
  (if (null? (cdr ins)) (ev-fail)
  (if (null? (cdr (cdr ins))) (ev-fail)
  (if (atom? (ea2 ins))
      (if (atom? (ea3 ins))
          (iv-newpair op (iv-newpair (ea2 ins) (ea3 ins)))
          (ev-fail))
      (ev-fail)))))
(define (ev-prim ins op)
  (let ((pid (eprmnum (ea2 ins))))
  (if (null? pid) (ev-fail)
  (if (atom? (ea3 ins))
      (iv-newpair op (iv-newpair pid (ea3 ins)))
      (ev-fail)))))
(define (ev-sub ins op)
  (let ((c (ev-code (ea2 ins))))
  (if (= (car EV-ERR) 1) (quote ()) (iv-newpair op c))))
(define (ev-sel ins op)
  (let ((tc (ev-code (ea2 ins))))
  (if (= (car EV-ERR) 1) (quote ())
  (let ((ec (ev-code (ea3 ins))))
  (if (= (car EV-ERR) 1) (quote ())
      (iv-newpair op (iv-newpair tc ec)))))))
(define (ev-instr2 ins op)
  (if (= op 0) (ev-ld ins op)
  (if (= op 1) (iv-newpair op (ev-val (ea2 ins)))
  (if (= op 15) (ev-prim ins op)
  (if (= op 2) (ev-sub ins op)
  (if (= op 18) (ev-sub ins op)
  (if (= op 6) (ev-sel ins op)
  (if (= op 7) (ev-sel ins op)
      (ev-fail)))))))))
(define (ev-instr ins)
  (if (= (esymv ins) 1)
      (let ((op (eopnum ins)))
      (if (null? op) (ev-fail) op))
  (let ((op (eopnum (car ins))))
  (if (null? op) (ev-fail) (ev-instr2 ins op)))))
(define (ev-code code)
  (if (null? code) (quote ())
  (let ((i (ev-instr (car code))))
  (if (= (car EV-ERR) 1) (quote ())
  (let ((r (ev-code (cdr code))))
  (if (= (car EV-ERR) 1) (quote ()) (iv-newpair i r)))))))
(define (mon-eval2 forms)
  (let ((u (set-car! EV-ERR 0)))
  (let ((u2 (set-car! SYMT
              (cons (quote (116))
              (cons (quote (102)) (quote ()))))))
  (let ((e (transform forms)))
  (let ((code (comp e (quote ()) (cons O-STOP (quote ())) 0)))
  (let ((ivc (ev-code code)))
  (if (= (car EV-ERR) 1) (mon-err)
  (let ((r (iv-run ivc)))
  (let ((u3 (iv-print r 0))) (mon-nl))))))))))
(define (mon-eval f)
  (if (null? (cdr f)) (mon-err) (mon-eval2 (cdr f))))
(define (mon-collect2 acc)
  (let ((f (read-expr)))
  (if (= (mon-eof? f) 1) (rev acc)
      (mon-collect2 (cons f acc)))))
(define (mon-collect acc)
  (let ((u (set-car! ECHO 1)))
  (let ((r (mon-collect2 acc)))
  (let ((u2 (set-car! ECHO 0))) r))))
(define (mon-save2 nm forms)
  (if (null? nm) (mon-err)
  (if (= (mon-guarded nm) 1) (mon-err)
  (let ((e (transform forms)))
  (let ((code (comp e (quote ()) (cons O-STOP (quote ())) 0)))
  (let ((r (emit-img code)))
  (let ((u (set-car! SRC (cdr r))))
  (let ((u2 (fs-delete nm)))
  (if (null? (fs-create nm (car r))) (mon-err)
  (if (null? (emit-to (car r) nm)) (mon-err)
  (let ((u3 (iv-putnum (car r)))) (mon-nl))))))))))))
(define (mon-save f)
  (let ((arg (mon-arg f)))
  (if (= (symv? arg) 0) (mon-err)
  (let ((forms (mon-collect (quote ()))))
  (mon-save2 (mon-name arg) forms)))))
(define (mon-bare f)
  (let ((forms (mon-collect (cons f (quote ())))))
  (let ((e (transform forms)))
  (let ((code (comp e (quote ())
                     (cons (quote (80 82 73 78 84))
                           (cons (quote (83 84 79 80))
                                 (quote ())))
                     0)))
  (let ((r (emit-img code)))
  (let ((u (set-car! SRC (cdr r))))
  (let ((n (emit-to (car r) PROGNAME)))
  (let ((u2 (swap-names)))
  (let ((u3 (print n))) (print 777))))))))))
(define (mon-swap)
  (let ((u (swap-names))) (print 777)))
(define (mon-cmd? f)
  (if (null? f) 0
  (if (atom? f) 0
  (if (= (symv? f) 1) 0
  (if (= (symv? (car f)) 1) 1 0)))))
(define (mon-dispatch f)
  (if (= (mon-cmd? f) 0) (let ((u (mon-err))) (mon-loop))
  (let ((c (car f)))
  (if (= (sym=? c MON-LS) 1) (let ((u (mon-ls))) (mon-loop))
  (if (= (sym=? c MON-RUN) 1) (let ((u (mon-run f))) (mon-loop))
  (if (= (sym=? c MON-SAVE) 1)
      (let ((u (mon-save f))) (mon-loop))
  (if (= (sym=? c MON-RM) 1) (let ((u (mon-rm f))) (mon-loop))
  (if (= (sym=? c MON-CAT) 1)
      (let ((u (mon-cat f))) (mon-loop))
  (if (= (sym=? c MON-CP) 1)
      (let ((u (mon-cp f))) (mon-loop))
  (if (= (sym=? c MON-MV) 1)
      (let ((u (mon-mv f))) (mon-loop))
  (if (= (sym=? c MON-HELP) 1)
      (let ((u (mon-help))) (mon-loop))
  (if (= (sym=? c MON-EVAL) 1)
      (let ((u (mon-eval f))) (mon-loop))
  (if (= (sym=? c MON-FREE) 1)
      (let ((u (mon-free))) (mon-loop))
  (if (= (sym=? c MON-SWAP) 1) (mon-swap)
  (if (= (sym=? c MON-DEFINE) 1) (mon-bare f)
  (let ((u (mon-err))) (mon-loop)))))))))))))))))
(define (mon-loop)
  (let ((u (mon-prompt)))
  (let ((f (read-expr)))
  (if (= (mon-eof? f) 1) 0
  (if (null? f)
      (let ((u2 (if (= (rd-peek) 41) (rd-get) 0)))
        (let ((u3 (mon-err))) (mon-loop)))
      (mon-dispatch f))))))
(mon-loop)
"""


def full_text():
    import compsecd
    import fsops
    import imgsecd
    import interpsecd
    import loadsecd
    import reader
    import sdstack
    import transform as transform_mod
    return (reader.READER_TEXT + sdstack.SD_TEXT
            + compsecd.COMPS_TEXT + imgsecd.IMG_TEXT
            + transform_mod.TRAN_TEXT + fsops.FSOPS_TEXT
            + interpsecd.INTERP_TEXT + loadsecd.LOADER_TEXT
            + MON_TEXT)


def build_image(path):
    """Write the resident monitor image; return (bytes, cells)."""
    import export_image
    import prog
    expr = prog.transform(prog.parse_all(full_text()))
    heap, regs = export_image.build(expr, [('STOP',)])
    export_image.write_bin(heap, regs, path)
    return os.path.getsize(path), len(heap.cells)


if __name__ == '__main__':
    out = os.path.join(HERE, 'build', 'monitor_hw.bin')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    size, cells = build_image(out)
    print(f'monitor_hw.bin: {size} bytes, {cells} cells '
          f'(boot_hw.bin was 102064 bytes, 12694 cells)')
