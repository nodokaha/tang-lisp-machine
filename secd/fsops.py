#!/usr/bin/env python3
"""Filesystem operations in the SECD language (OS stage O1).

FSOPS_TEXT adds what sdstack.py lacks -- cluster allocation,
file creation, deletion, and listing -- on top of sdstack's
mount / sector / FAT-read parts, for the resident monitor
(O3) commands (ls) / (save NAME) / (rm NAME).
Concatenation order: sdstack.SD_TEXT + FSOPS_TEXT.  All
names carry the fs- prefix; no collisions with reader /
sdstack / compsecd / imgsecd / transform / interpsecd /
loadsecd.

Public API (nm is an 11-byte 8.3 name list, as in emit-to
and ld-load; every operation re-mounts, like emit-to):

  (fs-list)          -> ((name11 size attr) ...) for the
                        root directory, files and dirs,
                        LFN and volume-label entries
                        skipped; () when empty or on
                        mount failure
  (fs-create nm sz)  -> first cluster (0 when sz = 0), or
                        () on failure: name exists (file,
                        dir, or label), bad name, negative
                        size, not enough free clusters,
                        mount / SD failure.  The file is
                        created empty (size field = sz,
                        chain allocated); fill it with
                        emit-to.  If the root directory
                        has no free slot its chain is
                        extended by one zeroed cluster.
  (fs-delete nm)     -> t, or () when not found, not a
                        plain file, chain corrupt, or on
                        mount / SD failure
  (fs-free)          -> number of free clusters, or ()
                        (FSInfo cached count when valid;
                        otherwise a full FAT scan, whose
                        result is written back to FSInfo)

FAT32 only, like the rest of the stack: sdstack's mnt
reads FATSz32 / root cluster and fg reads 4-byte entries.
fs-mnt additionally derives the maximum cluster number
from the BPB total-sectors field and refuses FAT16
(FATSz32 = 0).  All FAT writes go to every FAT copy
(NF from the BPB; the real card has 2), through a
one-sector cache so a chain linking mostly costs one
read + NF writes per FAT sector touched.  The reserved
high nibble of each FAT32 entry is preserved.

Failure atomicity: allocation first collects the free
cluster list without writing anything, so "disk full"
and "name exists" leave the card untouched.  Creation
writes FAT links before the directory entry, deletion
marks the entry 0xE5 before freeing the chain, so an
interruption leaks orphan clusters rather than leaving
a directory entry pointing at free clusters.  An SD
write error mid-sequence can still leak clusters (and,
in root extension, leave the root chain pointing at a
cluster whose FAT entry was not yet marked EOC if the
second write fails); there is no journal.

The FSInfo sector (BPB offset 48, validated to lie in
the reserved area) caches the free-cluster count at
offset 488.  fs-free trusts it only when both signatures
and the 0xAA55 trail check out and the count is in range;
0xFFFFFFFF (unknown) or any mismatch falls back to the
streaming FAT scan and writes the scanned count back.
fs-create / fs-delete adjust a valid cached count by the
clusters they allocate / free, so the cache stays usable
after the monitor's own (save) / (rm); an unknown cache
is left unknown.  On the real card the scan alone did
not finish in 900 s (2026-12-22), hence the cache path.

Free-cluster search starts at a hint cluster kept across
calls (lowered to the first freed cluster on delete) and
wraps once, scanning FAT sectors through the sector
buffer with a sequential entry walk -- never a byte-wise
crawl of the whole FAT.  Directory scan is likewise
sector-buffered; it records the first free slot (0xE5
preferred by scan order, else the 0x00 terminator, whose
following entry is re-zeroed when in the same sector).

Limits: file sizes and total sectors must fit the 31-bit
fixnum range (g32 fields); subdirectory contents are not
listed or entered; timestamps are written as zero.
"""

FSOPS_TEXT = r"""
(define FS-MAXC (cons 0 (quote ())))
(define FS-HINT (cons 2 (quote ())))
(define FS-FSEC (cons -1 (quote ())))
(define FS-ZERO (cons (quote ()) (quote ())))
(define FS-HIT (cons (quote ()) (quote ())))
(define FS-SLOT (cons (quote ()) (quote ())))
(define FS-LAST (cons 0 (quote ())))
(define FS-ACC (cons (quote ()) (quote ())))
(define FS-NEED (cons 0 (quote ())))
(define FS-GOT (cons (quote ()) (quote ())))
(define FS-GOTN (cons 0 (quote ())))
(define FS-CNT (cons 0 (quote ())))
(define FS-INFO (cons -1 (quote ())))
(define FS-GUARD (cons 0 (quote ())))
(define (fs-2nd e) (car (cdr e)))
(define (fs-3rd e) (car (cdr (cdr e))))
(define (fs-4th e) (car (cdr (cdr (cdr e)))))
(define (fs-5th e) (car (cdr (cdr (cdr (cdr e))))))
(define (fs-take l n)
  (if (= n 0) (quote ()) (cons (car l) (fs-take (cdr l) (- n 1)))))
(define (fs-drop l n)
  (if (= n 0) l (fs-drop (cdr l) (- n 1))))
(define (fs-len l) (if (null? l) 0 (+ 1 (fs-len (cdr l)))))
(define (fs-last l) (if (null? (cdr l)) (car l) (fs-last (cdr l))))
(define (fs-name-ok nm)
  (if (= (fs-len nm) 11)
      (if (= (car nm) 0) 0
      (if (= (car nm) 229) 0
      (if (= (car nm) 32) 0 1)))
      0))
(define (fs-mnt)
  (if (null? (mnt)) (quote ())
  (if (= (car SPF) 0) (quote ())
  (if (= (car SPC) 0) (quote ())
  (let ((tot (g32 32)))
  (if (= tot 0) (quote ())
  (let ((info (g16 48)))
  (let ((nc (/ (- tot (- (car DB) (car PB))) (car SPC))))
  (let ((mx (+ nc 1)))
  (let ((fm (- (* (car SPF) 128) 1)))
  (let ((u (set-car! FS-MAXC (if (< mx fm) mx fm))))
  (let ((u2 (set-car! FS-FSEC -1)))
  (let ((u3 (set-car! FS-INFO
              (if (< 0 info)
                  (if (< info (- (car FB) (car PB))) info -1)
                  -1))))
  (quote t))))))))))))))
(define (fs-name-eq a b)
  (if (null? a) 1
  (if (= (car a) (car b)) (fs-name-eq (cdr a) (cdr b)) 0)))
(define (fs-rec-slot l o kind)
  (if (null? (car FS-SLOT))
      (set-car! FS-SLOT (cons l (cons o (cons kind (quote ())))))
      (quote ())))
(define (fs-dirsec l nm i)
  (if (= i 16) 0 (fs-dirent l nm i (* i 32))))
(define (fs-dirent l nm i o)
  (let ((b0 (bref o)))
  (if (= b0 0)
      (let ((u (fs-rec-slot l o 2))) 1)
  (if (= b0 229)
      (let ((u (fs-rec-slot l o 1))) (fs-dirsec l nm (+ i 1)))
  (let ((attr (bref (+ o 11))))
  (if (= (land attr 15) 15)
      (fs-dirsec l nm (+ i 1))
      (fs-dirent2 l nm i o attr)))))))
(define (fs-dirent2 l nm i o attr)
  (let ((name (fs-take (fs-drop (car BUF) o) 11)))
  (let ((clu (lor (ash (g16 (+ o 20)) 16) (g16 (+ o 26)))))
  (let ((size (g32 (+ o 28))))
  (let ((u (if (null? nm)
               (if (= (land attr 8) 0)
                   (set-car! FS-ACC
                     (cons (cons name (cons size (cons attr (quote ()))))
                           (car FS-ACC)))
                   (quote ()))
               (if (= (fs-name-eq name nm) 1)
                   (set-car! FS-HIT
                     (cons l (cons o (cons clu
                       (cons size (cons attr (quote ())))))))
                   (quote ())))))
  (fs-dirsec l nm (+ i 1)))))))
(define (fs-dirclu c nm s)
  (if (< s (car SPC))
      (if (null? (rd (+ (clba c) s))) -1
      (let ((r (fs-dirsec (+ (clba c) s) nm 0)))
      (if (= r 1) 1 (fs-dirclu c nm (+ s 1)))))
      (let ((u (set-car! FS-LAST c)))
      (let ((nx (fg c)))
      (if (null? nx) -1
      (if (< nx 268435448)
          (if (< nx 2) -1
          (if (= (car FS-GUARD) 0) -1
          (let ((u2 (set-car! FS-GUARD (- (car FS-GUARD) 1))))
          (fs-dirclu nx nm 0))))
          0))))))
(define (fs-dirscan nm)
  (let ((u (set-car! FS-HIT (quote ()))))
  (let ((u2 (set-car! FS-SLOT (quote ()))))
  (let ((u3 (set-car! FS-ACC (quote ()))))
  (let ((u4 (set-car! FS-LAST (car RCL))))
  (let ((u5 (set-car! FS-GUARD (car FS-MAXC))))
  (fs-dirclu (car RCL) nm 0)))))))
(define (fs-fatsecs) (/ (+ (car FS-MAXC) 128) 128))
(define (fs-entry-free l)
  (if (= (car l) 0)
      (if (= (fs-2nd l) 0)
          (if (= (fs-3rd l) 0)
              (if (= (fs-4th l) 0) 1 0)
              0)
          0)
      0))
(define (fs-fatwalk l idx sec)
  (if (= (car FS-GOTN) (car FS-NEED)) 1
  (if (null? l) 0
  (let ((c (+ (* sec 128) idx)))
  (let ((u (if (= (fs-entry-free l) 1)
               (if (< c 2) (quote ())
               (if (< (car FS-MAXC) c) (quote ())
                   (let ((u2 (set-car! FS-GOT (cons c (car FS-GOT)))))
                   (set-car! FS-GOTN (+ (car FS-GOTN) 1)))))
               (quote ()))))
  (fs-fatwalk (fs-drop l 4) (+ idx 1) sec))))))
(define (fs-collect-sec sec left)
  (if (= (car FS-GOTN) (car FS-NEED)) 1
  (if (= left 0) 0
  (if (null? (rd (+ (car FB) sec))) -1
  (let ((r (fs-fatwalk (car BUF) 0 sec)))
  (if (= r 1) 1
      (fs-collect-sec (if (= (+ sec 1) (fs-fatsecs)) 0 (+ sec 1))
                      (- left 1))))))))
(define (fs-collect n)
  (let ((u (set-car! FS-NEED n)))
  (let ((u2 (set-car! FS-GOT (quote ()))))
  (let ((u3 (set-car! FS-GOTN 0)))
  (let ((hint (if (< (car FS-HINT) 2) 2
              (if (< (car FS-MAXC) (car FS-HINT)) 2 (car FS-HINT)))))
  (let ((r (fs-collect-sec (/ hint 128) (fs-fatsecs))))
  (if (= r 1)
      (let ((got (rev (car FS-GOT))))
      (let ((u4 (if (null? got) 0
                    (set-car! FS-HINT (+ (fs-last got) 1)))))
      got))
      (quote ()))))))))
(define (fs-fat-flush2 k)
  (if (= k (car NF)) (quote t)
  (if (null? (wr (+ (car FB) (+ (* k (car SPF)) (car FS-FSEC)))))
      (quote ())
      (fs-fat-flush2 (+ k 1)))))
(define (fs-fat-flush)
  (if (< (car FS-FSEC) 0) (quote t)
  (let ((r (fs-fat-flush2 0)))
  (let ((u (set-car! FS-FSEC -1))) r))))
(define (fs-fat-put c v sec)
  (let ((o (* (- c (* sec 128)) 4)))
  (let ((u (bset o (land v 255))))
  (let ((u2 (bset (+ o 1) (land (ash v -8) 255))))
  (let ((u3 (bset (+ o 2) (land (ash v -16) 255))))
  (let ((u4 (bset (+ o 3)
              (lor (land (bref (+ o 3)) 240)
                   (land (ash v -24) 15)))))
  (quote t)))))))
(define (fs-fat-set c v)
  (let ((sec (/ c 128)))
  (if (= sec (car FS-FSEC)) (fs-fat-put c v sec)
  (if (null? (fs-fat-flush)) (quote ())
  (if (null? (rd (+ (car FB) sec))) (quote ())
  (let ((u (set-car! FS-FSEC sec))) (fs-fat-put c v sec)))))))
(define (fs-link chain)
  (if (null? chain) (quote t)
  (if (null? (cdr chain))
      (fs-fat-set (car chain) 268435455)
  (if (null? (fs-fat-set (car chain) (fs-2nd chain))) (quote ())
      (fs-link (cdr chain))))))
(define (fs-zeros n)
  (if (= n 0) (quote ()) (cons 0 (fs-zeros (- n 1)))))
(define (fs-zero-clu c s)
  (if (= s (car SPC)) (quote t)
  (let ((u (if (null? (car FS-ZERO))
               (set-car! FS-ZERO (fs-zeros 512)) (quote ()))))
  (let ((u2 (set-car! BUF (car FS-ZERO))))
  (if (null? (wr (+ (clba c) s))) (quote ())
      (fs-zero-clu c (+ s 1)))))))
(define (fs-ew-zero o i)
  (if (= i 32) (quote t)
  (let ((u (bset (+ o i) 0))) (fs-ew-zero o (+ i 1)))))
(define (fs-ew l o kind nm clu size)
  (if (null? (rd l)) (quote ())
  (let ((u (fs-ew-zero o 0)))
  (let ((u2 (ewb o nm 0)))
  (let ((u3 (bset (+ o 11) 32)))
  (let ((u4 (bset (+ o 20) (land (ash clu -16) 255))))
  (let ((u5 (bset (+ o 21) (land (ash clu -24) 255))))
  (let ((u6 (bset (+ o 26) (land clu 255))))
  (let ((u7 (bset (+ o 27) (land (ash clu -8) 255))))
  (let ((u8 (p32 (+ o 28) size)))
  (let ((u9 (if (= kind 2)
                (if (< o 480) (bset (+ o 32) 0) 0)
                0)))
  (wr l))))))))))))
(define (fs-create nm size)
  (if (= (fs-name-ok nm) 0) (quote ())
  (if (< size 0) (quote ())
  (if (null? (fs-mnt)) (quote ())
  (let ((r (fs-dirscan nm)))
  (if (< r 0) (quote ())
  (if (null? (car FS-HIT)) (fs-create2 nm size) (quote ()))))))))
(define (fs-create2 nm size)
  (let ((need (nclu size)))
  (let ((ext (if (null? (car FS-SLOT)) 1 0)))
  (let ((got (fs-collect (+ need ext))))
  (if (= (car FS-GOTN) (+ need ext))
      (let ((r (fs-create3 nm size need ext got)))
      (if (null? r) (quote ())
      (let ((u (fs-info-adjust (- 0 (+ need ext))))) r)))
      (quote ()))))))
(define (fs-create3 nm size need ext got)
  (if (= ext 1)
      (fs-create-ext nm size need got)
      (fs-create4 nm size need got (car FS-SLOT))))
(define (fs-create-ext nm size need got)
  (let ((xc (car got)))
  (if (null? (fs-zero-clu xc 0)) (quote ())
  (if (null? (fs-fat-set xc 268435455)) (quote ())
  (if (null? (fs-fat-set (car FS-LAST) xc)) (quote ())
  (if (null? (fs-fat-flush)) (quote ())
  (fs-create4 nm size need (cdr got)
              (cons (clba xc) (cons 0 (cons 1 (quote ())))))))))))
(define (fs-create4 nm size need chain slot)
  (if (null? (fs-link chain)) (quote ())
  (if (null? (fs-fat-flush)) (quote ())
  (let ((clu (if (= need 0) 0 (car chain))))
  (if (null? (fs-ew (car slot) (fs-2nd slot) (fs-3rd slot)
                    nm clu size))
      (quote ())
      clu)))))
(define (fs-chain2 c acc n)
  (if (< c 2) (quote ())
  (if (< (car FS-MAXC) c) (quote ())
  (if (= n 0) (quote ())
  (let ((nx (fg c)))
  (if (null? nx) (quote ())
  (let ((acc2 (cons c acc)))
  (if (< 268435447 nx) (rev acc2)
      (fs-chain2 nx acc2 (- n 1))))))))))
(define (fs-free-chain chain)
  (if (null? chain) (quote t)
  (if (null? (fs-fat-set (car chain) 0)) (quote ())
      (fs-free-chain (cdr chain)))))
(define (fs-delete nm)
  (if (= (fs-name-ok nm) 0) (quote ())
  (if (null? (fs-mnt)) (quote ())
  (let ((r (fs-dirscan nm)))
  (if (< r 0) (quote ())
  (if (null? (car FS-HIT)) (quote ())
  (fs-delete2 (car FS-HIT))))))))
(define (fs-delete2 hit)
  (if (= (land (fs-5th hit) 24) 0)
      (fs-delete3 hit)
      (quote ())))
(define (fs-delete3 hit)
  (let ((clu (fs-3rd hit)))
  (let ((chain (if (= clu 0) (quote ())
                   (fs-chain2 clu (quote ()) (car FS-MAXC)))))
  (if (= clu 0) (fs-delete4 hit chain)
  (if (null? chain) (quote ()) (fs-delete4 hit chain))))))
(define (fs-delete4 hit chain)
  (if (null? (rd (car hit))) (quote ())
  (let ((u (bset (fs-2nd hit) 229)))
  (if (null? (wr (car hit))) (quote ())
  (if (null? (fs-free-chain chain)) (quote ())
  (if (null? (fs-fat-flush)) (quote ())
  (let ((u2 (if (null? chain) 0
             (if (< (car chain) (car FS-HINT))
                 (set-car! FS-HINT (car chain)) 0))))
  (let ((u3 (fs-info-adjust (fs-len chain))))
  (quote t)))))))))
(define (fs-list)
  (if (null? (fs-mnt)) (quote ())
  (let ((r (fs-dirscan (quote ()))))
  (if (< r 0) (quote ()) (rev (car FS-ACC))))))
(define (fs-freecnt4)
  (let ((a (sdbyte 255)))
  (let ((b (sdbyte 255)))
  (let ((d (sdbyte 255)))
  (let ((e (sdbyte 255)))
  (if (= (+ (+ a b) (+ d e)) 0) 1 0))))))
(define (fs-freecnt-sec sec idx)
  (if (= idx 128) 0
  (let ((z (fs-freecnt4)))
  (let ((clu (+ (* sec 128) idx)))
  (let ((u (if (= z 1)
               (if (< clu 2) 0
               (if (< (car FS-MAXC) clu) 0
                   (set-car! FS-CNT (+ (car FS-CNT) 1))))
               0)))
  (fs-freecnt-sec sec (+ idx 1)))))))
(define (fs-freesec-stream sec)
  (let ((u (sdcs 1)))
  (if (= (cl 17 (+ (car FB) sec)) 0)
      (if (null? (wt 10000))
          (let ((u2 (sdcs 0))) (quote ()))
          (let ((u3 (fs-freecnt-sec sec 0)))
          (let ((u4 (sdbyte 255)))
          (let ((u5 (sdbyte 255)))
          (let ((u6 (sdcs 0)))
          (let ((u7 (sdbyte 255))) (quote t)))))))
      (let ((u2 (sdcs 0))) (quote ())))))
(define (fs-freesec sec)
  (if (= sec (fs-fatsecs)) (car FS-CNT)
  (if (null? (fs-freesec-stream sec)) (quote ())
  (fs-freesec (+ sec 1)))))
(define (fs-info-ok)
  (if (= (g32 0) 1096897106)
      (if (= (g32 484) 1631678066)
          (if (= (g16 508) 0)
              (if (= (g16 510) 43605) 1 0) 0) 0) 0))
(define (fs-info-cnt)
  (if (< (car FS-INFO) 0) -1
  (if (null? (rd (+ (car PB) (car FS-INFO)))) -1
  (if (= (fs-info-ok) 0) -1
  (let ((n (g32 488)))
  (if (< n 0) -1
  (if (< (- (car FS-MAXC) 1) n) -1 n)))))))
(define (fs-info-adjust d)
  (let ((n (fs-info-cnt)))
  (if (< n 0) (quote ())
  (let ((m (+ n d)))
  (let ((u (p32 488 (if (< m 0) 0 m))))
  (wr (+ (car PB) (car FS-INFO))))))))
(define (fs-info-set n)
  (if (< (car FS-INFO) 0) (quote ())
  (if (null? (rd (+ (car PB) (car FS-INFO)))) (quote ())
  (let ((u (p32 0 1096897106)))
  (let ((u2 (p32 484 1631678066)))
  (let ((u3 (p32 488 n)))
  (let ((u4 (bset 508 0)))
  (let ((u5 (bset 509 0)))
  (let ((u6 (bset 510 85)))
  (let ((u7 (bset 511 170)))
  (wr (+ (car PB) (car FS-INFO)))))))))))))
(define (fs-free)
  (if (null? (fs-mnt)) (quote ())
  (let ((n (fs-info-cnt)))
  (if (< n 0)
      (let ((u (set-car! FS-CNT 0)))
      (let ((r (fs-freesec 0)))
      (if (null? r) (quote ())
      (let ((u2 (fs-info-set r))) r))))
      n))))

(define (fs-stat nm)
  (if (= (fs-name-ok nm) 0) (quote ())
  (if (null? (fs-mnt)) (quote ())
  (let ((r (fs-dirscan nm)))
  (if (< r 0) (quote ()) (car FS-HIT))))))
(define (fs-stream-sec lba left f)
  (let ((u (sdcs 1)))
  (if (= (cl 17 lba) 0)
      (if (null? (wt 10000))
          (let ((u2 (sdcs 0))) (quote ()))
          (let ((r (fs-stream-bytes 0 left f)))
          (let ((u2 (sdbyte 255)))
          (let ((u3 (sdbyte 255)))
          (let ((u4 (sdcs 0)))
          (let ((u5 (sdbyte 255))) r))))))
      (let ((u2 (sdcs 0))) (quote ())))))
(define (fs-stream-bytes i left f)
  (if (= i 512) (quote t)
  (let ((b (sdbyte 255)))
  (let ((u (if (< 0 left) (f b) 0)))
  (fs-stream-bytes (+ i 1) (- left 1) f)))))
(define (fs-stream-clu chain left f)
  (if (null? chain) (quote t)
  (if (< left 1) (quote t)
  (let ((r (fs-stream-clu-sec (clba (car chain)) 0 left f)))
  (if (null? r) (quote ())
      (fs-stream-clu (cdr chain)
                     (- left (* (car SPC) 512)) f))))))
(define (fs-stream-clu-sec lba s left f)
  (if (= s (car SPC)) (quote t)
  (let ((r (fs-stream-sec (+ lba s) (- left (* s 512)) f)))
  (if (null? r) (quote ())
      (fs-stream-clu-sec lba (+ s 1) left f)))))
(define (fs-each-byte nm f)
  (let ((hit (fs-stat nm)))
  (if (null? hit) (quote ())
  (let ((clu (fs-3rd hit)))
  (let ((chain (if (= clu 0) (quote ())
                   (fs-chain2 clu (quote ()) (car FS-MAXC)))))
  (fs-stream-clu chain (fs-4th hit) f))))))
(define (fs-copy-sec slba dlba s)
  (if (= s (car SPC)) (quote t)
  (if (null? (rd (+ slba s))) (quote ())
  (if (null? (wr (+ dlba s))) (quote ())
      (fs-copy-sec slba dlba (+ s 1))))))
(define (fs-copy-chain sc dc)
  (if (null? sc) (quote t)
  (if (null? dc) (quote ())
  (let ((r (fs-copy-sec (clba (car sc)) (clba (car dc)) 0)))
  (if (null? r) (quote ())
      (fs-copy-chain (cdr sc) (cdr dc)))))))
(define (fs-copy src dst)
  (let ((hit (fs-stat src)))
  (if (null? hit) (quote ())
  (let ((size (fs-4th hit)))
  (let ((sclu (fs-3rd hit)))
  (let ((schain (if (= sclu 0) (quote ())
                    (fs-chain2 sclu (quote ()) (car FS-MAXC)))))
  (let ((dclu (fs-create dst size)))
  (if (null? dclu)
      (if (= size 0) (quote t) (quote ()))
  (let ((dchain (fs-chain2 dclu (quote ()) (car FS-MAXC))))
  (fs-copy-chain schain dchain))))))))))
"""
