#!/usr/bin/env python3
"""OS stage O1: fsops.py (allocation / create / delete /
list) against the SPI card model, in the simulator.

Five FAT32 geometries:
  A  small (SPC=4, NF=2) with volume label, LFN entry,
     deleted entry, two live files: list, create+emit-to
     +readback, duplicate/existing/huge/bad-name failures,
     delete, empty file, free counts
  B  fill the disk exactly, one more fails, delete,
     recreate reusing the freed clusters
  C  SPC=1, root directory cluster completely full:
     create extends the root chain
  D  larger geometry (SPC=64, NF=2): 100000-byte file
     across 4 clusters, both FAT copies, delete
  E  NF=1: create/delete with a single FAT
  F  valid FSInfo cache: fs-free reads it, create/delete
     adjust it
  G  FSInfo count unknown (0xFFFFFFFF): fs-free scans
     and writes the count back

After each run the host parses the card image itself:
BPB, both FAT copies byte-identical, root entries walked
along the chain, file chains followed to EOC, contents
compared, free-cluster count, untouched files intact.

Run from the tang/ directory:  python3 secd/run_fs_check.py
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fsops
import golden
import prog
import sd_model
import sdstack

EOC = 0x0FFFFFFF


def nm(s):
    """'NEWFILE.BIN' -> 11-byte list literal text."""
    base, _, ext = s.partition('.')
    raw = base.encode().ljust(8, b' ') + ext.encode().ljust(3, b' ')
    assert len(raw) == 11, s
    return "(quote (%s))" % ' '.join(str(b) for b in raw)


def pattern(n):
    return bytes((i * 7 + 3) & 0xFF for i in range(n))


class Image:
    def __init__(self, spc, nfats, fatsz, nclust, part=2048, res=32):
        self.spc, self.nfats, self.fatsz = spc, nfats, fatsz
        self.part, self.res, self.nclust = part, res, nclust
        self.fatb = part + res
        self.datab = self.fatb + nfats * fatsz
        self.total = self.datab + nclust * spc
        img = bytearray(self.total * 512)
        img[446] = 0x80
        img[446 + 4] = 0x0C
        struct.pack_into('<I', img, 446 + 8, part)
        struct.pack_into('<I', img, 446 + 12, self.total - part)
        img[510] = 0x55
        img[511] = 0xAA
        b = part * 512
        struct.pack_into('<H', img, b + 11, 512)
        img[b + 13] = spc
        struct.pack_into('<H', img, b + 14, res)
        img[b + 16] = nfats
        struct.pack_into('<I', img, b + 32, self.total - part)
        struct.pack_into('<I', img, b + 36, fatsz)
        struct.pack_into('<I', img, b + 44, 2)
        self.img = img
        self.fat_set(0, 0x0FFFFFF8)
        self.fat_set(1, EOC)
        self.fat_set(2, EOC)          # root directory

    @property
    def maxc(self):
        return self.nclust + 1

    def fat_set(self, c, v):
        for f in range(self.nfats):
            base = (self.fatb + f * self.fatsz) * 512
            struct.pack_into('<I', self.img, base + c * 4, v)

    def fat_get(self, img, c, copy=0):
        base = (self.fatb + copy * self.fatsz) * 512
        return struct.unpack_from('<I', img, base + c * 4)[0]

    def clu_off(self, c):
        return (self.datab + (c - 2) * self.spc) * 512

    def entry(self, idx, name11, attr, clu, size):
        assert len(name11) == 11, name11
        d = self.clu_off(2) + idx * 32
        self.img[d:d + 11] = name11
        self.img[d + 11] = attr
        struct.pack_into('<H', self.img, d + 20, (clu >> 16) & 0xFFFF)
        struct.pack_into('<H', self.img, d + 26, clu & 0xFFFF)
        struct.pack_into('<I', self.img, d + 28, size)

    def set_fsinfo(self, free):
        b = self.part * 512
        struct.pack_into('<H', self.img, b + 48, 1)
        i = (self.part + 1) * 512
        struct.pack_into('<I', self.img, i + 0, 0x41615252)
        struct.pack_into('<I', self.img, i + 484, 0x61417272)
        struct.pack_into('<I', self.img, i + 488, free)
        struct.pack_into('<I', self.img, i + 492, 3)
        struct.pack_into('<I', self.img, i + 508, 0xAA550000)

    def put(self, clu, data):
        o = self.clu_off(clu)
        self.img[o:o + len(data)] = data


class Parsed:
    """Host-side parse of a card image after a run."""

    def __init__(self, geo, img):
        self.g, self.img = geo, img

    def fat_copies_equal(self):
        g = self.g
        if g.nfats < 2:
            return True
        a = bytes(self.img[g.fatb * 512:(g.fatb + g.fatsz) * 512])
        for f in range(1, g.nfats):
            b = bytes(self.img[(g.fatb + f * g.fatsz) * 512:
                               (g.fatb + (f + 1) * g.fatsz) * 512])
            if a != b:
                return False
        return True

    def chain(self, start):
        out, c, guard = [], start, self.g.maxc + 2
        while True:
            if c >= 0x0FFFFFF8:
                return out
            if c < 2 or c > self.g.maxc or guard == 0:
                return None
            out.append(c)
            guard -= 1
            c = self.g.fat_get(self.img, c)

    def root_entries(self):
        """[(name11 bytes, attr, cluster, size, deleted)]"""
        out = []
        for c in self.chain(2) or []:
            base = self.g.clu_off(c)
            for i in range(self.g.spc * 16):
                d = base + i * 32
                b0 = self.img[d]
                if b0 == 0x00:
                    return out
                name = bytes(self.img[d:d + 11])
                attr = self.img[d + 11]
                clu = (struct.unpack_from('<H', self.img, d + 20)[0] << 16
                       | struct.unpack_from('<H', self.img, d + 26)[0])
                size = struct.unpack_from('<I', self.img, d + 28)[0]
                out.append((name, attr, clu, size, b0 == 0xE5))
        return out

    def find(self, name11):
        for e in self.root_entries():
            if e[0] == name11 and not e[4]:
                return e
        return None

    def content(self, name11):
        e = self.find(name11)
        if e is None:
            return None
        data = bytearray()
        for c in self.chain(e[2]) or []:
            o = self.g.clu_off(c)
            data += self.img[o:o + self.g.spc * 512]
        return bytes(data[:e[3]])

    def free_count(self):
        return sum(1 for c in range(2, self.g.maxc + 1)
                   if self.g.fat_get(self.img, c) == 0)


def parse_sexp(s):
    toks = s.replace('(', ' ( ').replace(')', ' ) ').split()
    pos = [0]

    def one():
        t = toks[pos[0]]
        pos[0] += 1
        if t == '(':
            out = []
            while toks[pos[0]] != ')':
                out.append(one())
            pos[0] += 1
            return out
        if t == 't':
            return True
        if t == 'f':
            return False
        return int(t)

    return one()


MKPATH = """
(define (mkpat2 n v acc)
  (if (= n 0) (rev acc)
      (mkpat2 (- n 1) (land (+ v 7) 255) (cons v acc))))
(define (mkpat n) (mkpat2 n 3 (quote ())))
"""


def run_program(img, steps):
    """steps: list of Lisp expressions; each is printed.
    Returns (printed values parsed, card image bytes)."""
    card = sd_model.SDCard(img)
    text = (sdstack.SD_TEXT + fsops.FSOPS_TEXT + MKPATH +
            ''.join('\n(print %s)\n' % s for s in steps))
    code, _ = prog.compile_program_text(text, [('STOP',)])
    m = golden.PrintSECD(code)
    m.sd_hook = card.exchange
    m.run(limit=2_000_000_000)
    return [parse_sexp(p) for p in m.printed], bytes(card.img), m


FAILS = []


def check(label, cond):
    print(('  ok  ' if cond else '  FAIL'), label)
    if not cond:
        FAILS.append(label)


def name_list(s):
    base, _, ext = s.partition('.')
    return list(base.encode().ljust(8, b' ') + ext.encode().ljust(3, b' '))


def name_bytes(s):
    return bytes(name_list(s))


def scenario_a():
    print('A: small FAT32, list/create/emit/delete/failures')
    g = Image(spc=4, nfats=2, fatsz=100, nclust=64)
    g.fat_set(3, 4)
    g.fat_set(4, EOC)
    g.fat_set(5, EOC)
    secd_data = bytes((i * 3 + 1) & 0xFF for i in range(1184))
    g.put(3, secd_data)
    keep_data = bytes((i * 5 + 2) & 0xFF for i in range(100))
    g.put(5, keep_data)
    g.entry(0, b'NO NAME    ', 0x08, 0, 0)              # volume label
    g.entry(1, b'\x41\x00l\x00o\x00n\x00g\x00\x00', 0x0F, 0, 0)  # LFN
    g.entry(2, b'SECDIMG BIN', 0x20, 3, 1184)
    g.entry(3, b'\xe5LD     BIN', 0x20, 6, 500)          # deleted
    g.entry(4, b'KEEP    BIN', 0x20, 5, 100)
    steps = [
        '(fs-list)',
        '(fs-free)',
        '(fs-create %s 5000)' % nm('NEWFILE.BIN'),
        '(let ((u (set-car! SRC (mkpat 5000))))'
        ' (emit-to 5000 %s))' % nm('NEWFILE.BIN'),
        '(fs-create %s 100)' % nm('NEWFILE.BIN'),
        '(fs-create %s 100)' % nm('SECDIMG.BIN'),
        '(fs-create (quote (65 66 67)) 100)',
        '(fs-create %s -1)' % nm('NEG.BIN'),
        '(fs-delete %s)' % nm('KEEP.BIN'),
        '(fs-delete %s)' % nm('KEEP.BIN'),
        '(fs-delete %s)' % nm('NOPE.BIN'),
        '(fs-create %s 1000000)' % nm('HUGE.BIN'),
        '(fs-free)',
        '(fs-list)',
        '(fs-create %s 0)' % nm('EMPTY.BIN'),
        '(fs-delete %s)' % nm('EMPTY.BIN'),
        '(fs-free)',
    ]
    got, img, m = run_program(g.img, steps)
    print('  printed:', got)
    print('  transitions:', sum(m.counts.values()))
    exp_list1 = [[name_list('SECDIMG.BIN'), 1184, 32],
                 [name_list('KEEP.BIN'), 100, 32]]
    exp_list2 = [[name_list('SECDIMG.BIN'), 1184, 32],
                 [name_list('NEWFILE.BIN'), 5000, 32]]
    check('A list1', got[0] == exp_list1)
    check('A free1=60', got[1] == 60)
    check('A create cluster 6', got[2] == 6)
    check('A emit 5000', got[3] == 5000)
    check('A dup create ()', got[4] == [])
    check('A existing create ()', got[5] == [])
    check('A bad name ()', got[6] == [])
    check('A negative size ()', got[7] == [])
    check('A delete KEEP t', got[8] is True)
    check('A re-delete ()', got[9] == [])
    check('A delete nope ()', got[10] == [])
    check('A huge create ()', got[11] == [])
    check('A free2=58', got[12] == 58)
    check('A list2', got[13] == exp_list2)
    check('A empty create 0', got[14] == 0)
    check('A empty delete t', got[15] is True)
    check('A free3=58', got[16] == 58)
    p = Parsed(g, img)
    check('A FAT copies equal', p.fat_copies_equal())
    check('A NEWFILE content', p.content(name_bytes('NEWFILE.BIN'))
          == pattern(5000))
    e = p.find(name_bytes('NEWFILE.BIN'))
    check('A NEWFILE chain 6,7,8', e is not None
          and p.chain(e[2]) == [6, 7, 8])
    check('A SECDIMG intact', p.content(name_bytes('SECDIMG.BIN'))
          == secd_data)
    check('A KEEP gone', p.find(name_bytes('KEEP.BIN')) is None)
    check('A cluster5 freed', g.fat_get(img, 5) == 0
          and g.fat_get(img, 5, copy=1) == 0)
    check('A host free=58', p.free_count() == 58)
    ents = p.root_entries()
    check('A label+LFN untouched',
          ents[0][1] == 0x08 and ents[1][1] == 0x0F
          and not ents[0][4] and not ents[1][4])


def scenario_b():
    print('B: fill disk, fail, delete, reuse')
    g = Image(spc=4, nfats=2, fatsz=20, nclust=16)
    g.fat_set(3, EOC)
    g.entry(0, b'A       BIN', 0x20, 3, 10)
    g.put(3, b'0123456789')
    steps = [
        '(fs-create %s 28672)' % nm('FILL.BIN'),     # 14 clusters
        '(fs-create %s 1)' % nm('ONE.BIN'),
        '(fs-free)',
        '(fs-delete %s)' % nm('FILL.BIN'),
        '(fs-free)',
        '(fs-create %s 28672)' % nm('FILL2.BIN'),
        '(fs-free)',
    ]
    got, img, m = run_program(g.img, steps)
    print('  printed:', got)
    check('B fill cluster 4', got[0] == 4)
    check('B one more ()', got[1] == [])
    check('B free 0', got[2] == 0)
    check('B delete t', got[3] is True)
    check('B free 14', got[4] == 14)
    check('B refill ok', isinstance(got[5], int) and got[5] >= 4)
    check('B free 0 again', got[6] == 0)
    p = Parsed(g, img)
    check('B FAT copies equal', p.fat_copies_equal())
    e = p.find(name_bytes('FILL2.BIN'))
    check('B FILL2 chain is freed set',
          e is not None and sorted(p.chain(e[2])) == list(range(4, 18)))
    check('B A intact', p.content(name_bytes('A.BIN')) == b'0123456789')
    check('B ONE absent', p.find(name_bytes('ONE.BIN')) is None)


def scenario_c():
    print('C: root directory extension (SPC=1, full root)')
    g = Image(spc=1, nfats=2, fatsz=20, nclust=32)
    for i in range(16):
        g.entry(i, ('F%02d     BIN' % i).encode(), 0x20, 0, 0)
    steps = [
        '(fs-list)',
        '(fs-create %s 100)' % nm('NEW.BIN'),
        '(let ((u (set-car! SRC (mkpat 100))))'
        ' (emit-to 100 %s))' % nm('NEW.BIN'),
        '(fs-list)',
    ]
    got, img, m = run_program(g.img, steps)
    print('  list sizes:', len(got[0]), len(got[3]),
          'create:', got[1], 'emit:', got[2])
    check('C list1 16', len(got[0]) == 16)
    check('C create cluster 4', got[1] == 4)
    check('C emit 100', got[2] == 100)
    check('C list2 17', len(got[3]) == 17)
    check('C NEW in list2',
          [name_list('NEW.BIN'), 100, 32] in got[3])
    p = Parsed(g, img)
    check('C FAT copies equal', p.fat_copies_equal())
    check('C root chain extended', p.chain(2) == [2, 3])
    check('C NEW content', p.content(name_bytes('NEW.BIN'))
          == pattern(100))
    # second root cluster: entry 0 is NEW, rest zero
    base = g.clu_off(3)
    check('C extension cluster zeroed past entry',
          img[base + 32:base + 512] == bytes(480))
    check('C F00..F15 intact',
          all(p.find(name_bytes('F%02d.BIN' % i)) is not None
              for i in range(16)))


def scenario_d():
    print('D: larger geometry SPC=64 NF=2, 100000-byte file')
    g = Image(spc=64, nfats=2, fatsz=200, nclust=300)
    steps = [
        '(fs-create %s 100000)' % nm('BIG.BIN'),
        '(let ((u (set-car! SRC (mkpat 100000))))'
        ' (emit-to 100000 %s))' % nm('BIG.BIN'),
        '(fs-free)',
        '(fs-delete %s)' % nm('BIG.BIN'),
        '(fs-free)',
    ]
    got, img, m = run_program(g.img, steps)
    print('  printed:', got, 'transitions:', sum(m.counts.values()))
    check('D create cluster 3', got[0] == 3)
    check('D emit 100000', got[1] == 100000)
    check('D free 295', got[2] == 295)
    check('D delete t', got[3] is True)
    check('D free 299', got[4] == 299)
    p = Parsed(g, img)
    check('D FAT copies equal', p.fat_copies_equal())
    check('D clusters 3-6 freed',
          all(g.fat_get(img, c) == 0 for c in (3, 4, 5, 6)))
    check('D entry deleted', p.find(name_bytes('BIG.BIN')) is None)
    # data not wiped by delete: bytes still in clusters 3..6
    data = b''.join(img[g.clu_off(c):g.clu_off(c) + 64 * 512]
                    for c in (3, 4, 5, 6))[:100000]
    check('D content was pattern', data == pattern(100000))
    check('D host free=299', p.free_count() == 299)


def scenario_e():
    print('E: single FAT (NF=1)')
    g = Image(spc=4, nfats=1, fatsz=50, nclust=32)
    g.fat_set(3, EOC)
    g.entry(0, b'SECDIMG BIN', 0x20, 3, 10)
    steps = [
        '(fs-create %s 3000)' % nm('X.BIN'),
        '(fs-delete %s)' % nm('X.BIN'),
        '(fs-free)',
    ]
    got, img, m = run_program(g.img, steps)
    print('  printed:', got)
    check('E create cluster 4', got[0] == 4)
    check('E delete t', got[1] is True)
    check('E free 30', got[2] == 30)
    p = Parsed(g, img)
    check('E clusters freed', g.fat_get(img, 4) == 0
          and g.fat_get(img, 5) == 0)
    check('E host free=30', p.free_count() == 30)


def fsinfo_free(img, part=2048):
    i = (part + 1) * 512
    return struct.unpack_from('<I', img, i + 488)[0]


def scenario_f():
    print('F: FSInfo cache read + create/delete adjust')
    g = Image(spc=4, nfats=2, fatsz=20, nclust=64)
    g.set_fsinfo(63)            # root cluster only used
    steps = [
        '(fs-free)',
        '(fs-create %s 5000)' % nm('X.BIN'),   # 3 clusters
        '(fs-free)',
        '(fs-delete %s)' % nm('X.BIN'),
        '(fs-free)',
    ]
    got, img, m = run_program(g.img, steps)
    print('  printed:', got, 'transitions:', sum(m.counts.values()))
    check('F free from FSInfo 63', got[0] == 63)
    check('F create cluster 3', got[1] == 3)
    check('F free after create 60', got[2] == 60)
    check('F delete t', got[3] is True)
    check('F free after delete 63', got[4] == 63)
    check('F FSInfo on card 63', fsinfo_free(img) == 63)
    p = Parsed(g, img)
    check('F host free=63', p.free_count() == 63)


def scenario_g():
    print('G: FSInfo unknown -> scan + write back')
    g = Image(spc=4, nfats=2, fatsz=20, nclust=64)
    g.set_fsinfo(0xFFFFFFFF)
    got, img, m = run_program(g.img, ['(fs-free)', '(fs-free)'])
    print('  printed:', got)
    check('G scanned free 63', got[0] == 63)
    check('G second free 63', got[1] == 63)
    check('G FSInfo written back 63', fsinfo_free(img) == 63)


def main():
    scenario_a()
    scenario_b()
    scenario_c()
    scenario_d()
    scenario_e()
    scenario_f()
    scenario_g()
    ok = not FAILS
    print('FS OPS:', 'ALL PASS' if ok else 'FAIL %s' % FAILS)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
