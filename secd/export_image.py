#!/usr/bin/env python3
"""SECD ヒープイメージの書き出し。

../secd_sim.py のコンパイラを再利用し、式をコンパイルして
TLHS イメージ（IMAGE.md 参照）を作る。.bin（UART 転送用）と
.hex（Verilator テストベンチ用）を出す。
"""
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..'))
import secd_sim  # noqa: E402

OPCODES = {'LD': 0, 'LDC': 1, 'LDF': 2, 'AP': 3, 'TAP': 4, 'RTN': 5,
           'SEL': 6, 'SELT': 7, 'JOIN': 8, 'DUM': 9, 'RAP': 10,
           'TRAP': 11, 'CONS': 12, 'CAR': 13, 'CDR': 14, 'PRIM': 15,
           'PRINT': 16, 'STOP': 17, 'CC': 18}
PRIMIDS = {'ADD': 0, 'SUB': 1, 'MUL': 2, 'DIV': 3, 'EQ': 4, 'LT': 5,
           'ATOM': 6, 'NULL?': 7, 'SETCAR': 8, 'GETCHAR': 9,
           'PUTCHAR': 10, 'SDCS': 11, 'SDFAST': 12, 'SDBYTE': 13}
NOARG = {'AP', 'TAP', 'RTN', 'JOIN', 'DUM', 'RAP', 'TRAP', 'CONS',
         'CAR', 'CDR', 'STOP', 'PRINT'}


def fix(n):
    return ((n << 1) | 1) & 0xFFFFFFFF


class Heap:
    """イメージ用のヒープ。セル 0 は nil と紛れるので予約。"""

    def __init__(self):
        self.cells = [[0, 0]]
        self.symbols = ['t', 'f']

    def alloc(self, car, cdr):
        self.cells.append([car, cdr])
        return (len(self.cells) - 1) << 3

    def encode_value(self, v):
        if v is True:
            return 2            # シンボル 0 = t
        if v is False:
            return 10           # シンボル 1 = f
        if isinstance(v, int):
            return fix(v)
        if v is None:
            return 0
        if isinstance(v, str):
            if v not in self.symbols:
                self.symbols.append(v)
            return (self.symbols.index(v) << 3) | 2
        if isinstance(v, list):
            # sim の cons セル表現 [car, cdr]
            car = self.encode_value(v[0])
            cdr = self.encode_value(v[1])
            return self.alloc(car, cdr)
        raise TypeError(f"cannot encode value: {v!r}")

    def encode_code(self, code):
        elems = [self.encode_instr(ins) for ins in code]
        ptr = 0
        for el in reversed(elems):
            ptr = self.alloc(el, ptr)
        return ptr

    def encode_instr(self, ins):
        op = ins[0]
        opfix = fix(OPCODES[op])
        if op in NOARG:
            return opfix
        if op == 'LD':
            i, j = ins[1]
            arg = self.alloc(fix(i), fix(j))
            return self.alloc(opfix, arg)
        if op == 'LDC':
            arg = self.encode_value(ins[1])
            return self.alloc(opfix, arg)
        if op in ('LDF', 'CC'):
            # LDF はラムダ本体、CC は継続コード（フォームの後ろの
            # コード列そのもの）へのポインタを引数に取る。
            arg = self.encode_code(ins[1])
            return self.alloc(opfix, arg)
        if op in ('SEL', 'SELT'):
            arg = self.alloc(self.encode_code(ins[1]),
                             self.encode_code(ins[2]))
            return self.alloc(opfix, arg)
        if op == 'PRIM':
            arg = self.alloc(fix(PRIMIDS[ins[1]]), fix(ins[2]))
            return self.alloc(opfix, arg)
        raise ValueError(f"unknown instruction: {ins!r}")


def build(expr, continuation):
    """式をコンパイルし、(heap, 初期レジスタ) を返す。"""
    code = secd_sim.compile_expr(expr, [], continuation)
    heap = Heap()
    c_ptr = heap.encode_code(code)
    regs = {'S': 0, 'E': 0, 'C': c_ptr, 'D': 0,
            'HP': len(heap.cells)}
    return heap, regs


def write_bin(heap, regs, path):
    payload = bytearray()
    for car, cdr in heap.cells:
        payload += struct.pack('<II', car, cdr)
    cksum = sum(payload) & 0xFFFFFFFF
    hdr = bytearray(512)
    hdr[0:4] = b'TLHS'
    struct.pack_into('<IIIIIII', hdr, 4, 1, len(heap.cells),
                     regs['S'], regs['E'], regs['C'], regs['D'], cksum)
    with open(path, 'wb') as f:
        f.write(hdr)
        f.write(payload)


def write_hex(heap, regs, path):
    with open(path, 'w') as f:
        f.write("%08x %08x %08x %08x %08x %08x\n" %
                (regs['S'], regs['E'], regs['C'], regs['D'],
                 regs['HP'], len(heap.cells)))
        for car, cdr in heap.cells:
            f.write("%08x %08x\n" % (car, cdr))


def export(expr, continuation, outbase):
    heap, regs = build(expr, continuation)
    write_bin(heap, regs, outbase + '.bin')
    write_hex(heap, regs, outbase + '.hex')
    return regs


if __name__ == '__main__':
    # 単体確認：fib 10 (letrec) を出す
    expr = secd_sim.TESTS[7][1]
    regs = export(expr, [('STOP',)], '/tmp/fib10')
    print("fib10 image:", regs)
