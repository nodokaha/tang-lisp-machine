#!/usr/bin/env python3
"""SECD マシンの局所性計測：ヒープを実セル列で再実装し、
セルアクセスの番地トレースからページ統計を取る。

位置づけ: LISP-CPU-PAGING.md の「決めること・測ること」への
回答を作る計測。ページサイズ（512B=64セル / 1KB=128セル）、
変換キャッシュ（TLB）の件数、キャッシュ枠数を決める材料。

方法: secd_sim.py のコンパイラをそのまま使い、実行部だけを
「セル＝番地」のヒープモデルで書き直す。遷移回数が secd_sim と
全テストで一致することをモデルの正しさの検算にする（結果と
遷移数が両方合えば、同じ機械を別の表現で回したことになる）。

値の表現（ヒープモデル）:
  None        = nil
  ('n', int)  = 数値
  ('b', bool) = 真偽
  int >= 0    = セル番地（car/cdr は heap[番地] の [car, cdr]）
  ('closure',) を car に持つセル = クロージャ（cdr は (code . env) セル）
コードもヒープ上のリストとして置く（命令列＝セルの連鎖、
各セルの car が命令タプル）。LD の引数・LDC の定数も値として持つ。

使い方: python3 secd_locality.py
"""

from secd_sim import compile_expr, TESTS

# ------------------------------------------------------------ ヒープ
heap = []          # heap[i] = [car, cdr]
trace = []         # 触ったセル番地の列（読み書きとも）


def alloc(car, cdr):
    heap.append([car, cdr])
    trace.append(len(heap) - 1)
    return len(heap) - 1


def rd(idx):
    trace.append(idx)
    return heap[idx]


def wr_car(idx, v):
    trace.append(idx)
    heap[idx][0] = v


CLO = ('closure',)
JOIN_MARK = ('joinmark',)
EMPTY_FRAME = ('emptyframe',)


def is_true(v):
    return v is not None and v != ('b', False)


# ------------------------------------------------- コンパイル結果の配置
def value_to_heap(v):
    """LDC の定数をヒープ表現へ（リストは cons 連鎖に展開）。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return ('b', v)
    if isinstance(v, int):
        return ('n', v)
    if isinstance(v, list):
        # シミュレータの cons 表現 [car, cdr] のペアとして置く
        return alloc(value_to_heap(v[0]), value_to_heap(v[1]))
    raise ValueError(f"bad constant: {v!r}")


def code_to_heap(code):
    """命令列（タプルのリスト）をヒープ上の連鎖にする。"""
    head = None
    for instr in reversed(code):
        op = instr[0]
        if op == 'LDC':
            iv = ('op', 'LDC', value_to_heap(instr[1]))
        elif op == 'LD':
            iv = ('op', 'LD', instr[1])          # (i, j)
        elif op == 'LDF':
            iv = ('op', 'LDF', code_to_heap(instr[1]))
        elif op in ('SEL', 'SELT'):
            iv = ('op', op, code_to_heap(instr[1]), code_to_heap(instr[2]))
        elif op == 'PRIM':
            iv = ('op', 'PRIM', instr[1], instr[2])
        else:
            iv = ('op', op)
        head = alloc(iv, head)
    return head


# ------------------------------------------------------------ マシン
class HeapSECD:
    def __init__(self, code_heap):
        self.s = None
        self.e = None
        self.c = code_heap
        self.d = None
        self.counts = {}
        self.max_d = 0
        self.d_depth = 0

    def push(self, v):
        self.s = alloc(v, self.s)

    def pop(self):
        cell = rd(self.s)
        self.s = cell[1]
        return cell[0]

    def step(self):
        node = rd(self.c)
        instr = node[0]
        self.c = node[1]
        op = instr[1]
        self.counts[op] = self.counts.get(op, 0) + 1
        if op == 'LDC':
            self.push(instr[2])
        elif op == 'LD':
            i, j = instr[2]
            e = self.e
            for _ in range(i):
                e = rd(e)[1]
            frame = rd(e)[0]
            for _ in range(j):
                frame = rd(frame)[1]
            self.push(rd(frame)[0])
        elif op == 'LDF':
            body = alloc(instr[2], self.e)
            self.push(alloc(CLO, body))
        elif op == 'DUM':
            self.e = alloc(EMPTY_FRAME, self.e)
        elif op in ('RAP', 'TRAP'):
            closure = self.pop()
            args = self.pop()
            clo = rd(rd(closure)[1])
            code, env = clo[0], clo[1]
            # DUM が置いた空フレームセルの car を引数連鎖で書き換える
            wr_car(env, args)
            if op == 'RAP':
                self._save()
            self.s = None
            self.e = env
            self.c = code
        elif op in ('AP', 'TAP'):
            closure = self.pop()
            args = self.pop()
            clo = rd(rd(closure)[1])
            code, env = clo[0], clo[1]
            if op == 'AP':
                self._save()
            self.s = None
            self.e = alloc(args, env)
            self.c = code
        elif op == 'RTN':
            result = self.pop()
            node = rd(self.d)
            self.d = node[1]
            self.d_depth -= 1
            entry = rd(node[0])
            inner = rd(entry[0])
            self.s = inner[0]
            self.e = inner[1]
            self.c = entry[1]
            self.push(result)
        elif op == 'SEL':
            cond = self.pop()
            saved = alloc(JOIN_MARK, self.c)
            self.d = alloc(saved, self.d)
            self.d_depth += 1
            self.c = instr[2] if is_true(cond) else instr[3]
        elif op == 'SELT':
            cond = self.pop()
            self.c = instr[2] if is_true(cond) else instr[3]
        elif op == 'JOIN':
            entry = rd(self.d)
            self.d = entry[1]
            self.d_depth -= 1
            saved = rd(entry[0])
            self.c = saved[1]
        elif op == 'CONS':
            a = self.pop()
            b = self.pop()
            self.push(alloc(a, b))
        elif op == 'CAR':
            self.push(rd(self.pop())[0])
        elif op == 'CDR':
            self.push(rd(self.pop())[1])
        elif op == 'PRIM':
            name, n = instr[2], instr[3]
            vals = [self.pop() for _ in range(n)]
            self.push(apply_prim(name, vals))
        elif op == 'STOP':
            return False
        else:
            raise ValueError(f"unknown op: {op!r}")
        return True

    def _save(self):
        # 退避レコードは (S . E) セルと C の組（entry）、D は
        # entry を car に持つ連鎖ノード。JOIN の退避と同じ形。
        inner = alloc(self.s, self.e)
        entry = alloc(inner, self.c)
        self.d = alloc(entry, self.d)
        self.d_depth += 1
        self.max_d = max(self.max_d, self.d_depth)

    def run(self, limit=2000000):
        n = 0
        while self.c is not None and n < limit:
            if not self.step():
                break
            n += 1
            # RTN で戻った直後の深さ追跡は _save/JOIN 側で管理
        if n >= limit:
            raise RuntimeError("step limit exceeded")
        return rd(self.s)[0] if self.s is not None else None


def apply_prim(name, vals):
    if name == 'ADD':
        return ('n', vals[0][1] + vals[1][1])
    if name == 'SUB':
        return ('n', vals[0][1] - vals[1][1])
    if name == 'MUL':
        return ('n', vals[0][1] * vals[1][1])
    if name == 'DIV':
        return ('n', vals[0][1] // vals[1][1])
    if name == 'EQ':
        return ('b', vals[0] == vals[1])
    if name == 'LT':
        return ('b', vals[0][1] < vals[1][1])
    if name == 'ATOM':
        return ('b', not isinstance(vals[0], int))
    if name == 'NULL?':
        return ('b', vals[0] is None)
    raise ValueError(name)


def unwrap(v):
    if isinstance(v, tuple) and v and v[0] in ('n', 'b'):
        return v[1]
    return v


# ------------------------------------------------------------ 統計
def lru_faults(pages, capacity):
    """ページ列に対する LRU キャッシュのミス回数。"""
    cache = []
    miss = 0
    for p in pages:
        if p in cache:
            cache.remove(p)
            cache.append(p)
        else:
            miss += 1
            cache.append(p)
            if len(cache) > capacity:
                cache.pop(0)
    return miss


def working_set(pages, window):
    """アクセス窓（window 回）ごとの相異なるページ数の最大。"""
    best = 0
    for i in range(0, max(1, len(pages) - window + 1), max(1, window // 4)):
        best = max(best, len(set(pages[i:i + window])))
    return best


def stats_for(name, result, expected, transitions, sim_transitions):
    pages64 = [a // 64 for a in trace]
    pages128 = [a // 128 for a in trace]
    crossings = sum(1 for a, b in zip(pages64, pages64[1:]) if a != b)
    tlb8_hit = 1 - lru_faults(pages64, 8) / max(1, len(pages64))
    return {
        'name': name, 'result': unwrap(result), 'expected': expected,
        'transitions': transitions, 'sim_transitions': sim_transitions,
        'cells': len(heap), 'accesses': len(trace),
        'footprint64': len(set(pages64)), 'footprint128': len(set(pages128)),
        'crossings': crossings, 'tlb8_hit': tlb8_hit,
        'faults128f': lru_faults(pages64, 128),
        'faults64f': lru_faults(pages64, 64), 'faults32f': lru_faults(pages64, 32),
        'faults16f': lru_faults(pages64, 16),
        'ws10k': working_set(pages64, 10000), 'ws1k': working_set(pages64, 1000),
    }


# ------------------------------------------------------- 大きめの題材
EXTRA = [
    ("(fib 15) via letrec",
     ['letrec', [['fib', ['lambda', ['n'],
                          ['if', ['=', 'n', 0], 0,
                           ['if', ['=', 'n', 1], 1,
                            ['+', ['fib', ['-', 'n', 1]],
                                  ['fib', ['-', 'n', 2]]]]]]]],
      ['fib', 15]], 610),
    ("build 300 + sum (dotted lists)",
     ['letrec',
      [['build', ['lambda', ['n'],
                  ['if', ['=', 'n', 0], 0,
                   ['cons', 'n', ['build', ['-', 'n', 1]]]]]],
       ['sum', ['lambda', ['xs'],
                ['if', ['atom?', 'xs'], 0,
                 ['+', ['car', 'xs'], ['sum', ['cdr', 'xs']]]]]]],
      ['sum', ['build', 300]]], 45150),
    ("build 200 + reverse + sum",
     ['letrec',
      [['build', ['lambda', ['n'],
                  ['if', ['=', 'n', 0], 0,
                   ['cons', 'n', ['build', ['-', 'n', 1]]]]]],
       ['rev', ['lambda', ['xs', 'acc'],
                ['if', ['atom?', 'xs'], 'acc',
                 ['rev', ['cdr', 'xs'], ['cons', ['car', 'xs'], 'acc']]]]],
       ['sum', ['lambda', ['xs'],
                ['if', ['atom?', 'xs'], 0,
                 ['+', ['car', 'xs'], ['sum', ['cdr', 'xs']]]]]]],
      ['sum', ['rev', ['build', 200], 0]]], 20100),
]


def run_one(name, expr, expected):
    global heap, trace
    heap = []
    trace = []
    from secd_sim import SECD as SimSECD
    code = compile_expr(expr, [], [('STOP',)])
    sim = SimSECD(code)
    sim_result = sim.run()
    sim_total = sum(sim.counts.values())
    code_heap = code_to_heap(code)
    m = HeapSECD(code_heap)
    result = m.run()
    total = sum(m.counts.values())
    st = stats_for(name, result, expected, total, sim_total)
    st['sim_result'] = sim_result
    return st


def main():
    rows = []
    ok = True
    for name, expr, expected in TESTS + EXTRA:
        st = run_one(name, expr, expected)
        match = (st['result'] == expected and st['sim_result'] == expected
                 and st['transitions'] == st['sim_transitions'])
        if not match:
            ok = False
        st['match'] = match
        rows.append(st)
    hdr = (f"{'program':38s} {'遷移':>7s} {'セル':>6s} {'アクセス':>8s} "
           f"{'頁@64':>5s} {'頁@128':>6s} {'跨ぎ':>6s} {'TLB8':>6s} "
           f"{'F128':>5s} {'F64':>5s} {'F32':>5s} {'F16':>5s} {'WS10k':>5s} {'WS1k':>4s} {'検算':>4s}")
    print(hdr)
    for st in rows:
        print(f"{st['name']:38s} {st['transitions']:7d} {st['cells']:6d} "
              f"{st['accesses']:8d} {st['footprint64']:5d} {st['footprint128']:6d} "
              f"{st['crossings']:6d} {st['tlb8_hit'] * 100:5.1f}% "
              f"{st['faults128f']:5d} {st['faults64f']:5d} {st['faults32f']:5d} {st['faults16f']:5d} "
              f"{st['ws10k']:5d} {st['ws1k']:4d} {'OK' if st['match'] else 'FAIL':>4s}")
    print("ALL MATCH" if ok else "SOME MISMATCH")
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
