#!/usr/bin/env python3
"""C2a differential check: IMG.LSP (TangLisp) vs export_image.py.

For every test program, the TLHS image bytes built by the Lisp
pipeline (COMP.LSP compile -> IMG.LSP emit, arena sink) are
compared byte-for-byte with export_image.py's output.

Two session shapes are tried per case:
  one-session : COMP + IMG resident together (the on-board ideal;
                heap is tight, big programs overflow)
  two-session : compile in a COMP-only session, transport the
                code via codepack.py chunk defines into an
                IMG-only session (the fallback that always fits)
A case passes if either shape reproduces the Python image.
Run: python3 img_diff.py
"""
import os
import re
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TANG = os.path.dirname(HERE)
sys.path.insert(0, TANG)
sys.path.insert(0, HERE)
import secd_sim      # noqa: E402
import export_image  # noqa: E402
import golden        # noqa: E402
import codepack      # noqa: E402
from comp_diff import renamed, has_quote, wrap  # noqa: E402

HOST = '/tmp/lisp_host'
EXTRA = [
    ['quote', [1, [2, None]]],          # the list (1 2)
    ['quote', 'sym'],
    [['lambda', ['x'], ['quote', [7, None]]], 5],
]
DUMP_DEFS = (
    '(define (chunkn i n) (if (< (- n i) 48) (- n i) 48))\n'
    '(define (dumpfrom i n)\n'
    '  (if (< i n)\n'
    '      (begin (print (cons i (imgbytes i (chunkn i n))))\n'
    '             (dumpfrom (+ i 48) n)) 0))\n'
    '(define (dumpall n) (dumpfrom 0 n))\n')
APPEND_DEF = (
    '(define (append a b)\n'
    '  (if (null? a) b (cons (car a) (append (cdr a) b))))\n')
PAT = re.compile(r'^\((\d+)((?: \d+)*)\)$')


def conv_value(v):
    """Sim value (pair tree) -> Lisp text (nil-terminated chains)."""
    if v is None:
        return '()'
    if isinstance(v, bool):
        return 't' if v else 'f'
    if isinstance(v, (int, str)):
        return str(v)
    elems, cur = [], v
    while isinstance(cur, list) and len(cur) == 2:
        elems.append(conv_value(cur[0]))
        cur = cur[1]
    assert cur is None, f'dotted constant not supported: {v!r}'
    return '(' + ' '.join(elems) + ')'


def conv_expr(e):
    if isinstance(e, list):
        if e and e[0] == 'quote':
            return f"(quote {conv_value(e[1])})"
        return '(' + ' '.join(conv_expr(x) for x in e) + ')'
    if e is None:
        return '()'
    return str(e)


def python_image(expr):
    heap, regs = export_image.build(expr, [('STOP',)])
    payload = bytearray()
    for car, cdr in heap.cells:
        payload += struct.pack('<II', car, cdr)
    hdr = bytearray(512)
    hdr[0:4] = b'TLHS'
    struct.pack_into('<IIIIIII', hdr, 4, 1, len(heap.cells),
                     regs['S'], regs['E'], regs['C'], regs['D'],
                     sum(payload) & 0xFFFFFFFF)
    return bytes(hdr) + bytes(payload)


def clean(path):
    raw = open(path).read()
    return '\n'.join(l for l in raw.split('\n')
                     if l.strip() and not l.lstrip().startswith(';'))


def run_host(driver):
    inp = '/tmp/img_diff_in.lsp'
    with open(inp, 'w') as fh:
        fh.write(driver)
    with open(inp) as fh:
        out = subprocess.run([HOST], stdin=fh, capture_output=True,
                             text=True, timeout=120).stdout
    errs = [l for l in out.split('\n')
            if 'ERR:' in l and 'unexpected end of input' not in l]
    return out, errs


def parse_chunks(out):
    lines, prev = [], None
    for l in out.split('\n'):
        l = l.strip()
        if l != prev:
            lines.append(l)
        prev = l
    case_chunks = []
    for l in lines:
        m = PAT.match(l)
        if m:
            off = int(m.group(1))
            bs = [int(x) for x in m.group(2).split()] \
                if m.group(2).strip() else []
            case_chunks.append((off, bs))
    case_chunks.sort()
    buf = bytearray()
    for off, bs in case_chunks:
        if off != len(buf):
            return None
        buf += bytes(bs)
    return bytes(buf)


def main():
    if not os.path.exists(HOST):
        subprocess.run(['bash', 'build_host.sh'],
                       cwd=os.path.join(TANG, 'lisp-sd', 'hosttest'),
                       check=True)
    comp_src = clean(os.path.join(HERE, 'COMP.LSP'))
    img_src = clean(os.path.join(HERE, 'IMG.LSP')) + '\n(img-init)\n'
    exprs = [t[1] for t in secd_sim.TESTS] + EXTRA
    exprs += [t[1] for t in golden.CC_TESTS]
    exprs += [t[1] for t in golden.GC_TESTS]
    n_ok = n_one = n_skip = n_fail = 0
    for ci, e in enumerate(exprs):
        img = python_image(e)
        if len(img) > 2024:
            n_skip += 1
            continue  # arena sink limit; C2b streams these
        form = f"(compile (quote {conv_expr(e)}))"
        if len(form) > 370:
            if has_quote(e):
                n_skip += 1
                continue  # oversized with quotes; C2b territory
            e = renamed(e)
            form = f"(compile (quote {conv_expr(e)}))"
            if len(form) > 370:
                n_skip += 1
                continue
            img = python_image(e)
        # shape 1: one session, compile + emit together
        driver = ('\n' + comp_src + '\n' + img_src + '\n' + DUMP_DEFS
                  + wrap(f'(dumpall (emit {form}))'))
        out, errs = run_host(driver)
        got = None if errs else parse_chunks(out)
        mode = 'one-session'
        if got != img:
            # shape 2: compile alone, pack the code, emit alone
            out_a, errs_a = run_host('\n' + comp_src + '\n'
                                     + wrap(form))
            code_lines = [
                l.strip() for l in out_a.split('\n')
                if (l.startswith('((') or l.startswith('(DUM'))
                and not l.startswith('((+')]
            if errs_a or len(code_lines) != 1:
                print(f'case {ci}: compile session failed {errs_a[:2]}')
                n_fail += 1
                continue
            packed = codepack.pack(codepack.parse(code_lines[0]))
            packed = ''.join(wrap(l + '\n')
                               for l in packed.split('\n') if l)
            driver_b = ('\n' + img_src + '\n' + APPEND_DEF + packed
                        + DUMP_DEFS + '(dumpall (emit CODE))\n')
            out_b, errs_b = run_host(driver_b)
            got = None if errs_b else parse_chunks(out_b)
            mode = 'two-session'
        if got == img:
            n_ok += 1
            n_one += mode == 'one-session'
        else:
            n_fail += 1
            print(f'case {ci}: MISMATCH via {mode} '
                  f'(got {None if got is None else len(got)}, '
                  f'expected {len(img)})')
            if got is not None:
                for j, (a, b) in enumerate(zip(got, img)):
                    if a != b:
                        print(f'  first byte diff at {j}: '
                              f'got {a} exp {b}')
                        break
    print(f'{n_ok} images identical ({n_one} one-session, '
          f'{n_ok - n_one} two-session), {n_skip} skipped '
          f'(arena/form limits, C2b territory), {n_fail} failed')
    ok = n_fail == 0 and n_ok > 0
    print('ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
