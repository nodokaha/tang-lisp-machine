"""Standard-boot chain check (sim): the compiler environment
as the resident SD boot image.

BOOT_TEXT = the C3c-2 chain with a new main:
- input "(swap)" alone  -> swap the directory names of
  SECDIMG.BIN and PROG.BIN, print 777.
- any other input       -> compile it, write the image into
  PROG.BIN (emit-to), swap names (so the next SD boot runs
  the compiled program), print the size, then 777.

The card image has both files pre-created with cluster
chains (the on-machine writer never allocates):
SECDIMG.BIN = pattern A (1111 bytes, clusters 3->4),
PROG.BIN    = pattern B (2222 bytes, clusters 5->6).
After a compile run the names must be exchanged with the
contents/sizes staying with their clusters, and a "(swap)"
run must exchange them back.
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import compsecd
import export_image
import golden
import imgsecd
import prog
import reader
import run_chain_check as rcc
import run_sd_check
import sd_model
import sdstack
import transform as transform_mod

BOOT_MAIN = r"""
(define (swp1 f)
  (if (null? f) 0
  (if (sym=? (car f) (quote (115 119 97 112)))
      (if (null? (cdr f)) 1 0) 0)))
(define (swp forms)
  (if (null? forms) 0
  (if (null? (cdr forms)) (swp1 (car forms)) 0)))
(define (cflow forms)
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
  (let ((u3 (print n))) (print 777)))))))))
(define (boot)
  (let ((forms (read-all)))
  (if (= (swp forms) 1)
      (let ((u (swap-names))) (print 777))
      (cflow forms))))
(boot)
"""

BOOT_TEXT = (reader.READER_TEXT + sdstack.SD_TEXT
             + compsecd.COMPS_TEXT + imgsecd.IMG_TEXT
             + transform_mod.TRAN_TEXT + BOOT_MAIN)

PAT_A = bytes((i * 7 + 3) % 256 for i in range(1111))
PAT_B = bytes((i * 13 + 5) % 256 for i in range(2222))


def build_image2():
    img = run_sd_check.build_image()
    spc = run_sd_check.SPC
    datab = run_sd_check.DATAB
    fatb = run_sd_check.FATB
    fatsz = run_sd_check.FATSZ
    nfats = run_sd_check.NFATS

    def coff(c):
        return (datab + (c - 2) * spc) * 512

    img[coff(3):coff(3) + len(PAT_A)] = PAT_A
    d0 = datab * 512
    struct.pack_into('<I', img, d0 + 28, len(PAT_A))
    img[coff(5):coff(5) + len(PAT_B)] = PAT_B
    for f in range(nfats):
        base = (fatb + f * fatsz) * 512
        struct.pack_into('<I', img, base + 20, 6)
        struct.pack_into('<I', img, base + 24, 0x0FFFFFFF)
    d = datab * 512 + 32
    img[d:d + 11] = b'PROG    BIN'
    img[d + 11] = 0x20
    struct.pack_into('<H', img, d + 26, 5)
    struct.pack_into('<I', img, d + 28, len(PAT_B))
    return img


def file_by_name(img, name):
    """(size, content) of the root file with this 8.3 name."""
    spc = run_sd_check.SPC
    datab = run_sd_check.DATAB
    fatb = run_sd_check.FATB
    d = datab * 512
    for i in range(16 * spc):
        off = d + i * 32
        if img[off] == 0:
            break
        if bytes(img[off:off + 11]) == name:
            cl = struct.unpack_from('<H', img, off + 26)[0]
            cl |= struct.unpack_from('<H', img, off + 20)[0] << 16
            size = struct.unpack_from('<I', img, off + 28)[0]
            out = bytearray()
            c = cl
            while 2 <= c < 0x0FFFFFF8:
                s = (datab + (c - 2) * spc) * 512
                out += img[s:s + spc * 512]
                c = struct.unpack_from('<I', img,
                                       fatb * 512 + c * 4)[0]
            return size, bytes(out[:size])
    return None, None


def ref_image():
    expr = prog.transform(prog.parse_all(rcc.FIB_PROG))
    heap, regs = export_image.build(expr, [('PRINT',), ('STOP',)])
    tmp = os.path.join(HERE, 'build', 'boot_ref.bin')
    export_image.write_bin(heap, regs, tmp)
    return open(tmp, 'rb').read()


def run_boot(img_bytes, text):
    card = sd_model.SDCard(bytearray(img_bytes))
    code, _ = prog.compile_program_text(BOOT_TEXT, [('STOP',)])
    m = golden.PrintSECD(code)
    m.input = [ord(c) for c in text]
    m.sd_hook = card.exchange
    m.run(limit=2_000_000_000)
    return m, bytes(card.img)


def main():
    want = ref_image()
    img = build_image2()

    m1, after1 = run_boot(img, rcc.FIB_PROG + ' *eof*\n')
    s_sz, s_ct = file_by_name(after1, b'SECDIMG BIN')
    p_sz, p_ct = file_by_name(after1, b'PROG    BIN')
    ok1 = (m1.printed == [str(len(want)), '777']
           and s_sz == len(want) and s_ct == want
           and p_sz == len(PAT_A) and p_ct == PAT_A)
    print('compile+swap printed:', m1.printed,
          'SECDIMG now:', s_sz, 'bytes match:', s_ct == want,
          'PROG now:', p_sz, 'pattern A kept:', p_ct == PAT_A)

    m2, after2 = run_boot(after1, '(swap) *eof*\n')
    s2_sz, s2_ct = file_by_name(after2, b'SECDIMG BIN')
    p2_sz, p2_ct = file_by_name(after2, b'PROG    BIN')
    ok2 = (m2.printed == ['777']
           and s2_sz == len(PAT_A) and s2_ct == PAT_A
           and p2_sz == len(want) and p2_ct == want)
    print('swap-back printed:', m2.printed,
          'SECDIMG restored:', s2_sz, s2_ct == PAT_A,
          'PROG holds program:', p2_sz, p2_ct == want)

    code2, _ = prog.compile_program(prog.parse_all(rcc.FIB_PROG),
                                    [('PRINT',), ('STOP',)])
    m3 = golden.PrintSECD(code2)
    m3.run(limit=100_000_000)
    ok3 = m3.printed == ['55']
    print('written image prints:', m3.printed)

    ok = ok1 and ok2 and ok3
    print('BOOT CHAIN:', 'ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
