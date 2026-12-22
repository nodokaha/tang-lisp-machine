#!/usr/bin/env python3
"""TLHS image loader in the SECD language (OS stage O2).

LOADER_TEXT reads a named TLHS file from the SD card (via
sdstack's mnt/dscan/sk/rd parts), verifies it, relocates its
payload cells into live pair values (interpsecd's tagged
representation), and returns the initial machine state
(S E C D) as a proper list ready for iv-exec -- or () on any
failure (not found, bad magic/version, truncated file,
checksum mismatch, bad tag, pointer out of range, non-nil
initial D).  Concatenation order: sdstack.SD_TEXT +
interpsecd.INTERP_TEXT + LOADER_TEXT.  All names carry the
ld- prefix.

Relocation: the image's pointers are byte addresses
(cell index * 8, tag 0).  Pass 1 allocates one placeholder
pair per payload cell, held in a chunked table (list of
64-cell chunk lists, so lookup is O(used/64 + 64) instead of
O(used) -- a flat list would make loading the 12,694-cell
compiler image quadratic).  Pass 2 re-reads the payload
blocks from the card (cheaper than storing raw words) and
fills each placeholder's car/cdr slots with the decoded
values: pointers resolve through the table (so sharing and
cycles in the image are preserved exactly), fixnums /
symbols / prims decode from their tags, nil is ().

Word decoding works from the 4 raw bytes, never forming a
full u32, so every intermediate stays inside the 31-bit
fixnum range on hardware:
  tag 0 pointer: index = b0/8 + b1*32 + b2*8192 (+ b3 term,
                 rejected when b3 /= 0 or b2 >= 32, i.e.
                 index >= 262144 = heap capacity)
  odd = fixnum:  (b0/2) + b1*128 + b2*32768
                 + (b3 mod 128)*8388608 - (sign ? 2^30 : 0)
                 (positive terms sum to at most 2^30-1)
  tag 2 symbol / tag 6 prim: index as for pointers
                 (prim index must be <= 255, the MARK value)
  other tags: load failure

The payload checksum (byte sum mod 2^32) is accumulated in
4 byte lanes with carry propagation, again avoiding u32
arithmetic, and compared against the header bytes.

Initial registers: S and E are converted from image chains
to the interpreter's internal shapes (S: proper list of
values; E: list of frame boxes holding proper value lists).
C is handed over as the relocated code chain itself.  A
non-nil initial D is rejected: the dump's heap format is
an RTL internal, and every image the encoders produce has
S = E = D = nil; supporting a saved dump would need that
format pinned down first.

The file is read through sdstack's sk block walker (FCLU /
WBLK state), sequentially: block 0 = header, blocks 1.. =
payload, 64 cells per block, cells never span blocks
(512 = 64 * 8).  Slack bytes past used*8 in the last block
are ignored (not checksummed, not decoded).  The directory
size must cover 512 + used*8; the cluster chain itself is
trusted to be that long, as with emit-bytes.
"""

LOADER_TEXT = r"""
(define LD-TAB (cons (quote ()) (quote ())))
(define LD-USED (cons 0 (quote ())))
(define LD-ERR (cons 0 (quote ())))
(define LD-CK (cons (cons 0 (cons 0 (cons 0 (cons 0 (quote ())))))
                    (quote ())))
(define (ld-2nd e) (car (cdr e)))
(define (ld-3rd e) (car (cdr (cdr e))))
(define (ld-4th e) (car (cdr (cdr (cdr e)))))
(define (ld-5th e) (car (cdr (cdr (cdr (cdr e))))))
(define (ld-take l n acc)
  (if (= n 0) (rev acc) (ld-take (cdr l) (- n 1) (cons (car l) acc))))
(define (ld-drop l n)
  (if (= n 0) l (ld-drop (cdr l) (- n 1))))
(define (ld-u32 bs)
  (+ (car bs)
     (+ (* (ld-2nd bs) 256)
        (+ (* (ld-3rd bs) 65536) (* (ld-4th bs) 16777216)))))
(define (ld-ck-add2 lanes b)
  (if (null? lanes) 0
  (let ((sum (+ (car lanes) b)))
  (let ((u (set-car! lanes (land sum 255))))
  (if (< sum 256) 0 (ld-ck-add2 (cdr lanes) (/ sum 256)))))))
(define (ld-ck-add b) (ld-ck-add2 (car LD-CK) b))
(define (ld-ck-eq lanes bs)
  (if (null? lanes) 1
  (if (= (car lanes) (car bs)) (ld-ck-eq (cdr lanes) (cdr bs)) 0)))
(define (ld-cell idx)
  (lat (lat (car LD-TAB) (/ idx 64)) (- idx (* (/ idx 64) 64))))
(define (ld-index bs)
  (if (= (ld-4th bs) 0)
      (if (< (ld-3rd bs) 32)
          (+ (/ (car bs) 8)
             (+ (* (ld-2nd bs) 32) (* (ld-3rd bs) 8192)))
          -1)
      -1))
(define (ld-fail) (let ((u (set-car! LD-ERR 1))) 0))
(define (ld-decode bs)
  (if (= (m2 (car bs)) 1) (ld-dec-fix bs)
  (let ((tag (land (car bs) 7)))
  (if (= tag 0) (ld-dec-ptr bs)
  (if (= tag 2) (ld-dec-sym bs)
  (if (= tag 6) (ld-dec-prim bs)
      (ld-fail)))))))
(define (ld-dec-ptr bs)
  (let ((idx (ld-index bs)))
  (if (< idx 0) (ld-fail)
  (if (= idx 0) (quote ())
  (if (< idx (car LD-USED)) (ld-cell idx) (ld-fail))))))
(define (ld-dec-fix bs)
  (let ((mag (+ (/ (car bs) 2)
                (+ (* (ld-2nd bs) 128)
                   (+ (* (ld-3rd bs) 32768)
                      (* (land (ld-4th bs) 127) 8388608))))))
  (if (< (ld-4th bs) 128) mag (- mag 1073741824))))
(define (ld-dec-sym bs)
  (let ((idx (ld-index bs)))
  (if (< idx 0) (ld-fail) (iv-mksym idx))))
(define (ld-dec-prim bs)
  (let ((idx (ld-index bs)))
  (if (< idx 0) (ld-fail)
  (if (< 255 idx) (ld-fail) (iv-mkprim idx)))))
(define (ld-mkchunk start n)
  (if (= n 0) (quote ())
  (let ((rest (ld-mkchunk (+ start 1) (- n 1))))
  (cons (if (= start 0) (quote ()) (iv-newpair 0 0)) rest))))
(define (ld-mktable start)
  (if (< start (car LD-USED))
      (let ((n (if (< (- (car LD-USED) start) 64)
                   (- (car LD-USED) start) 64)))
      (let ((chunk (ld-mkchunk start n)))
      (cons chunk (ld-mktable (+ start 64)))))
      (quote ())))
(define (ld-fill-cell idx bs)
  (let ((cv (ld-decode (ld-take bs 4 (quote ())))))
  (let ((dv (ld-decode (ld-drop bs 4))))
  (if (= idx 0) 0
  (let ((ph (ld-cell idx)))
  (let ((u (iv-set-pcar ph cv))) (iv-set-pcdr ph dv)))))))
(define (ld-fill-bytes bs idx acc n)
  (if (null? bs) idx
  (if (= idx (car LD-USED)) idx
  (let ((u (ld-ck-add (car bs))))
  (if (= n 7)
      (let ((u2 (ld-fill-cell idx (rev (cons (car bs) acc)))))
      (ld-fill-bytes (cdr bs) (+ idx 1) (quote ()) 0))
      (ld-fill-bytes (cdr bs) idx (cons (car bs) acc) (+ n 1)))))))
(define (ld-fill-blocks k idx)
  (if (= idx (car LD-USED)) idx
  (let ((lba (sk k)))
  (if (null? (rd lba)) (ld-fail)
  (ld-fill-blocks (+ k 1)
                  (ld-fill-bytes (car BUF) idx (quote ()) 0))))))
(define (ld-chain-list v)
  (if (= (iv-kind v) 1)
      (cons (iv-pcar v) (ld-chain-list (iv-pcdr v)))
      (quote ())))
(define (ld-env-list v)
  (if (= (iv-kind v) 1)
      (cons (cons (ld-chain-list (iv-pcar v)) (quote ()))
            (ld-env-list (iv-pcdr v)))
      (quote ())))
(define (ld-finish hdr)
  (if (= (car LD-ERR) 1) (quote ())
  (if (= (ld-ck-eq (car LD-CK) (ld-take (ld-drop hdr 28) 4 (quote ()))) 1)
      (ld-regs hdr)
      (quote ()))))
(define (ld-regs hdr)
  (let ((sv (ld-decode (ld-take (ld-drop hdr 12) 4 (quote ())))))
  (let ((ev (ld-decode (ld-take (ld-drop hdr 16) 4 (quote ())))))
  (let ((cv (ld-decode (ld-take (ld-drop hdr 20) 4 (quote ())))))
  (let ((dv (ld-decode (ld-take (ld-drop hdr 24) 4 (quote ())))))
  (if (= (car LD-ERR) 1) (quote ())
  (if (null? dv)
      (cons (ld-chain-list sv)
            (cons (ld-env-list ev)
                  (cons cv (cons (quote ()) (quote ())))))
      (quote ()))))))))
(define (ld-load2 nm hit)
  (let ((u (set-car! FCLU (ld-4th hit))))
  (let ((u2 (set-car! WCLU (ld-4th hit))))
  (let ((u3 (set-car! WSEC 0)))
  (let ((u4 (set-car! WBLK 0)))
  (let ((lba (sk 0)))
  (if (null? (rd lba)) (quote ())
  (ld-header (ld-take (car BUF) 32 (quote ())) (ld-5th hit)))))))))
(define (ld-header hdr size)
  (if (= (car hdr) 84)
  (if (= (ld-2nd hdr) 76)
  (if (= (ld-3rd hdr) 72)
  (if (= (ld-4th hdr) 83)
  (if (= (ld-u32 (ld-take (ld-drop hdr 4) 4 (quote ()))) 1)
      (ld-header2 hdr size)
      (quote ()))
      (quote ())) (quote ())) (quote ())) (quote ())))
(define (ld-header2 hdr size)
  (let ((used (ld-u32 (ld-take (ld-drop hdr 8) 4 (quote ())))))
  (if (< used 1) (quote ())
  (if (< 262144 used) (quote ())
  (if (< size (+ 512 (* used 8))) (quote ())
  (let ((u (set-car! LD-USED used)))
  (let ((u2 (set-car! LD-ERR 0)))
  (let ((u3 (set-car! LD-CK
              (cons 0 (cons 0 (cons 0 (cons 0 (quote ()))))))))
  (let ((u4 (set-car! LD-TAB (ld-mktable 0))))
  (let ((idx (ld-fill-blocks 1 0)))
  (ld-finish hdr)))))))))))
(define (ld-load nm)
  (if (null? (mnt)) (quote ())
  (let ((hit (dscan nm)))
  (if (null? hit) (quote ())
  (if (= (car hit) 1) (ld-load2 nm hit) (quote ()))))))
"""
