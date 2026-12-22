#!/usr/bin/env python3
"""SECD マシンのホスト側シミュレータ（叩き台）。

位置づけ: LISP-CPU-SECD.md の「順番」の 1 段目と 2 段目。
  1. SECD エミュレータで機械を模倣する（ここではホスト側 Python 版。
     TangLisp 版を書く前に、命令の意味とコンパイラの形を確かめる）
  2. 遷移カウンタで熱い所を測る（どの命令が何回走り、LD が何ホップ辿るか）
  3. 測った結果で仕様を凍結する（まだ先）

命令セットは LISP-CPU-SECD.md の叩き台どおり。DUM／RAP は当初
未決定だったが、2026-11-27 の計測（Z コンビネータ経由では呼び出し
1回あたり AP／RTN が4回になる）を受けて清涼が「入れて測り直す」
と決めたため実装した。再帰は letrec（DUM／RAP）でも Y コンビネータ
でも書ける（比較のため両方のテストを残す）。TAP は 2026-11-27 午後に
計測のために実装した（未決定事項の判断材料。TAP_ENABLED=False で
旧来の AP／RTN 経由の動作に戻せる）。末尾位置の適用は TAP で D を
経由せず、末尾位置の if は SELT（JOIN を積まない分岐）で受ける。
call/cc は M5 で追加した：CC 命令が継続コードを引数に取り、
(S E C D) のスナップショットを値として捕獲する。継続の適用は
AP／TAP の中で行う。dynamic-wind はライブラリ層（secd/prelude.py）
が raw 継続の上に載せる。

使い方: python3 secd_sim.py
"""

# TAP を使うか。False にすると末尾位置でも AP／SEL／JOIN の旧来形
# になり、TAP の効果だけを差し引いて測れる。
TAP_ENABLED = True

# ---------------------------------------------------------------- 値
# 値は Python のまま: int, bool, None(=nil), list(cons セルの代わり),
# ('closure', code, env) がクロージャ。シンボルは str。
NIL = None


def is_true(v):
    return v is not False and v is not NIL


# ------------------------------------------------------- コンパイラ
# compile(expr, env, code) -> 命令列（リスト）。env はフレーム（名前の
# リスト）のリスト。古典的な Lispkit 流の後置コンパイル。
#
# 式の形: 数値 | シンボル | (quote v) | (if c t e)
#        | (lambda (x...) body) | (let ((x v)...) body)
#        | (letrec ((x v)...) body)
#        | (f a1 a2 ...)   ※ f は式。プリミティブは名前で呼ぶ
# プリミティブ: + - * / = < car cdr cons atom? null?

PRIMS = {
    '+': 'ADD', '-': 'SUB', '*': 'MUL', '/': 'DIV', '=': 'EQ',
    '<': 'LT', 'atom?': 'ATOM', 'null?': 'NULL?', 'set-car!': 'SETCAR',
    'getchar': 'GETCHAR', 'putchar': 'PUTCHAR',
    'sdcs': 'SDCS', 'sdfast': 'SDFAST', 'sdbyte': 'SDBYTE',
}
# car/cdr/cons は PRIM ではなく専用命令 (CAR/CDR/CONS) へ。


def lookup(name, env):
    for i, frame in enumerate(env):
        for j, var in enumerate(frame):
            if var == name:
                return (i, j)
    raise NameError(f"unbound variable: {name}")


def compile_expr(expr, env, code, tail=False):
    """expr をコンパイルし、code の前に置いた命令列を返す。

    tail=True は「この式の値がそのまま呼び出し元の戻り値になる」
    末尾位置。TAP_ENABLED のときだけ有効で、適用は TAP、if は
    SELT（JOIN なし）になる。引数や条件など末尾でない部分は
    tail=False でコンパイルする。
    """
    tail = tail and TAP_ENABLED
    if isinstance(expr, int) and not isinstance(expr, bool):
        return [('LDC', expr)] + code
    if isinstance(expr, str):
        return [('LD', lookup(expr, env))] + code
    if not isinstance(expr, list) or not expr:
        raise SyntaxError(f"bad expr: {expr!r}")
    head = expr[0]
    if head == 'quote':
        return [('LDC', expr[1])] + code
    if head == 'call/cc':
        # (call/cc f) は LDC NIL; (CC . 継続コード); CONS; f; AP/TAP
        # とコンパイルする。CC は f の評価前に走るが、継続コードは
        # このフォームの継続（code）そのものなので、コンパイラが
        # 静的に引数として渡せる。CC はスタック先頭の nil の下を
        # スナップショットし、継続値を積む。CONS がそれを引数
        # リスト (cont) にし、通常の適用で f に渡る。
        c = [(('TAP' if tail else 'AP'),)] + code
        c = compile_expr(expr[1], env, c)
        c = [('CONS',)] + c
        c = [('CC', code)] + c
        return [('LDC', NIL)] + c
    if head == 'print':
        # テスト用のトレース出力。(print x) は x を評価して PRINT。
        # PRINT は S を変えないので、値はそのまま式の値になる。
        return compile_expr(expr[1], env, [('PRINT',)] + code)
    if head == 'if':
        _, c, t, e = expr
        if tail:
            # 分岐の先はそのまま外の継続（code＝RTN へ直行）なので、
            # JOIN を積む必要がない。SELT は D に何も積まない。
            ct = compile_expr(t, env, code, tail=True)
            cf = compile_expr(e, env, code, tail=True)
            return compile_expr(c, env, [('SELT', ct, cf)])
        ct = compile_expr(t, env, [('JOIN',)])
        cf = compile_expr(e, env, [('JOIN',)])
        return compile_expr(c, env, [('SEL', ct, cf)] + code)
    if head == 'lambda':
        _, params, body = expr
        body_code = compile_expr(body, [params] + env, [('RTN',)],
                                 tail=True)
        return [('LDF', body_code)] + code
    if head == 'let':
        _, bindings, body = expr
        names = [b[0] for b in bindings]
        vals = [b[1] for b in bindings]
        # ((lambda names body) v...) へ desugar
        return compile_expr([[ 'lambda', names, body ]] + vals, env, code,
                            tail=tail)
    if head == 'letrec':
        _, bindings, body = expr
        names = [b[0] for b in bindings]
        vals = [b[1] for b in bindings]
        # DUM; LDF 本体関数; LDC NIL; 束縛値...; CONS...; RAP。
        # 束縛値と本体は、名前のフレームが先頭に来る環境でコンパイル
        # する（実行時には DUM が置いた空フレームがその位置に来て、
        # RAP が中身を束縛値の列で埋める）。
        rec_env = [names] + env
        body_code = compile_expr(body, rec_env, [('RTN',)], tail=True)
        # 末尾位置の letrec は RAP ではなく TRAP（D を積まない RAP）。
        # 本体ラムダの RTN がそのまま呼び出し元の D へ戻る。
        c = [(('TRAP' if tail else 'RAP'),)] + code
        c = [('LDF', body_code)] + c
        # 引数リストの構築は通常の適用と同じ向き（前に足していく
        # ので、実行順は逆向きになり、リストは名前の順に並ぶ）。
        for v in vals:
            c = compile_expr(v, rec_env, [('CONS',)] + c)
        c = [('LDC', NIL)] + c
        return [('DUM',)] + c
    # 関数適用: 引数を逆順に cons でリスト化し、最後に関数を積んで AP
    args = expr[1:]
    fn = expr[0]
    if isinstance(fn, str) and fn in ('car', 'cdr') and len(args) == 1:
        c = [(fn.upper(),)] + code
        for a in args:
            c = compile_expr(a, env, c)
        return c
    if isinstance(fn, str) and fn == 'cons' and len(args) == 2:
        c = [('CONS',)] + code
        for a in args:
            c = compile_expr(a, env, c)
        return c
    if isinstance(fn, str) and fn == 'getchar' and len(args) == 0:
        # 0 引数プリミティブ（C3b の文字入力）。引数を積まずに
        # PRIM 命令だけを置く。
        return [('PRIM', 'GETCHAR', 0)] + code
    if isinstance(fn, str) and fn in PRIMS and len(args) in (1, 2):
        # プリミティブは専用命令へ（引数は左から順に積む）
        return _prim_compile(fn, args, env, code)
    # 実行順は: LDC NIL; a_n; CONS; …; a_1; CONS; fn; AP/TAP。
    # compile_expr は前に足すので、末尾から組み立てる。
    # 末尾位置なら TAP（D を積まない）で、呼び出し元の D へ直接戻る。
    c = compile_expr(fn, env, [(('TAP' if tail else 'AP'),)] + code)
    for a in args:
        c = compile_expr(a, env, [('CONS',)] + c)
    return [('LDC', NIL)] + c


def _prim_compile(fn, args, env, code):
    # 実行順は a_n … a_1 の順に積み、a_1 が top に来る。
    # PRIM は top から pop するので vals[0] が第1引数になる。
    c = [('PRIM', PRIMS[fn], len(args))] + code
    for a in args:
        c = compile_expr(a, env, c)
    return c


# ------------------------------------------------------- SECD マシン
def _snap_d(d):
    """ダンプのスナップショット（継続捕獲用）。

    Python のリストは破壊的に触られる（step が C を pop する等）
    ので、フレームの S と C はコピーして持ち、捕獲した継続が
    後からの実行で壊れないようにする。E は RAP の書き換えを
    共有するのが意味論なので、フレーム列だけコピーして中身の
    環境は共有する。ハード側はヒープセルが不変なのでこの
    コピーは不要で、意味論だけ合わせるための sim 側の都合。
    """
    out = []
    for fr in d:
        if len(fr) == 2:            # ('join', c)
            out.append(('join', list(fr[1])))
        else:                       # (s, e, c)
            s, e, c = fr
            out.append((list(s), e, list(c)))
    return out


def is_cont(v):
    return isinstance(v, tuple) and len(v) == 5 and v[0] == 'cont'


class SECD:
    def __init__(self, code):
        self.s = []       # スタック（先頭が top）
        self.e = []       # 環境：フレームのリスト
        self.c = list(code)
        self.d = []       # ダンプ：(s, e, c) の退避列
        self.counts = {}  # 命令ごとの遷移回数
        self.ld_hops = []  # LD のフレーム段数 i の記録
        self.max_d = 0     # D（ダンプ）の最大深さ。末尾再帰で
        # 伸びるかどうかが TAP の効果の見分けになる。
        self.input = []    # GETCHAR の入力バイト列（先頭から消費）
        self.out_chars = []  # PUTCHAR の出力バイト列
        self.sd_cs = False   # SDCS の状態（カードモデル用）
        self.sd_fast = False  # SDFAST の状態
        self.sd_hook = None  # SDBYTE の交換先（カードモデル）

    def sd_exchange(self, b):
        """SDBYTE の 1 バイト交換。モデルが無ければ MISO=1。"""
        if self.sd_hook is not None:
            return self.sd_hook(b, self.sd_cs)
        return 0xFF

    def step(self):
        instr = self.c.pop(0)
        op = instr[0]
        self.counts[op] = self.counts.get(op, 0) + 1
        if op == 'LDC':
            self.s.insert(0, instr[1])
        elif op == 'LD':
            i, j = instr[1]
            self.ld_hops.append(i)
            self.s.insert(0, self.e[i][j])
        elif op == 'LDF':
            self.s.insert(0, ('closure', instr[1], self.e))
        elif op == 'DUM':
            # 空のフレームを E の先頭に置く。フレームはリストのまま
            # 共有され、後の RAP が中身を書き換える（rplaca 相当）。
            self.e = [[]] + self.e
        elif op == 'RAP':
            closure = self.s.pop(0)
            args = self.s.pop(0)
            code, env = closure[1], closure[2]
            frame = []
            while isinstance(args, list):
                frame.append(args[0])
                args = args[1]
            # env の先頭が DUM の置いた空フレームのはず。新しい
            # フレームを作らず、中身だけを束縛値で置き換える。
            # こうすると束縛値のクロージャ群が同じフレームを
            # 共有し、自分自身（と相互再帰の相方）が見える。
            dummy = env[0]
            dummy[:] = frame
            self.d.append((self.s, self.e, self.c))
            self.s = []
            self.e = env
            self.c = list(code)
        elif op == 'CC':
            # 継続の捕獲。スタック先頭はコンパイラが積んだ nil で、
            # 継続の S はその下。継続コードは命令の引数（この
            # フォームの継続そのもの）。継続値は
            # ('cont', S, E, C, D) の組で表す（ハードでは
            # (MARK . (S . (E . (C . D)))) の cons 鎖）。
            snap_s = list(self.s[1:])
            cont = ('cont', snap_s, list(self.e), list(instr[1]),
                    _snap_d(self.d))
            self.s.insert(0, cont)
        elif op == 'AP':
            closure = self.s.pop(0)
            args = self.s.pop(0)
            if is_cont(closure):
                self._invoke(closure, args)
                self.max_d = max(self.max_d, len(self.d))
                return True
            code, env = closure[1], closure[2]
            self.d.append((self.s, self.e, self.c))
            self.s = []
            # 引数は cons ペアの連鎖 ([a1, [a2, NIL]]) で来るので
            # フレーム用に平らなリストへ直す。
            frame = []
            while isinstance(args, list):
                frame.append(args[0])
                args = args[1]
            self.e = [frame] + env
            self.c = list(code)
        elif op == 'TAP':
            # 末尾適用：AP と同じくクロージャと引数リストを取るが、
            # D に何も積まず、現在の S／E／C を捨てて差し替える。
            # 呼び出し元のフレームはもう要らないので、被呼び出し側の
            # RTN がそのまま呼び出し元の D へ戻る。D の深さが
            # 末尾再帰で伸びないのが要点。
            closure = self.s.pop(0)
            args = self.s.pop(0)
            if is_cont(closure):
                self._invoke(closure, args)
                self.max_d = max(self.max_d, len(self.d))
                return True
            code, env = closure[1], closure[2]
            self.s = []
            frame = []
            while isinstance(args, list):
                frame.append(args[0])
                args = args[1]
            self.e = [frame] + env
            self.c = list(code)
        elif op == 'TRAP':
            # 末尾位置の letrec 用 RAP：RAP と同じく DUM の空フレーム
            # の中身を束縛値で置き換えるが、D に積まない。
            closure = self.s.pop(0)
            args = self.s.pop(0)
            code, env = closure[1], closure[2]
            frame = []
            while isinstance(args, list):
                frame.append(args[0])
                args = args[1]
            dummy = env[0]
            dummy[:] = frame
            self.s = []
            self.e = env
            self.c = list(code)
        elif op == 'RTN':
            result = self.s.pop(0)
            s, e, c = self.d.pop()
            self.s = [result] + s
            self.e, self.c = e, c
        elif op == 'SEL':
            cond = self.s.pop(0)
            # SEL は制御列 C だけを退避する（S・E は退避しない。
            # 分岐の計算結果は S に残らなければならない）。
            # D には AP/RTN 用の三つ組と区別できる印をつけて積む。
            self.d.append(('join', self.c))
            self.c = list(instr[1] if is_true(cond) else instr[2])
        elif op == 'SELT':
            # 末尾位置の分岐：分岐先のコードが外の継続（RTN）を
            # すでに含んでいるので、JOIN 用の退避を積まない。
            # 分岐先の RTN がそのまま呼び出し元の D へ戻る。
            cond = self.s.pop(0)
            self.c = list(instr[1] if is_true(cond) else instr[2])
        elif op == 'JOIN':
            _, c = self.d.pop()
            self.c = c
        elif op == 'CONS':
            # cons セルは [car, cdr] のペア。真のリスト (1 2) は
            # [1, [2, NIL]]、ドットペア (1 . 2) は [1, 2] になる。
            a = self.s.pop(0)
            b = self.s.pop(0)
            self.s.insert(0, [a, b])
        elif op == 'CAR':
            self.s.insert(0, self.s.pop(0)[0])
        elif op == 'CDR':
            self.s.insert(0, self.s.pop(0)[1])
        elif op == 'PRIM':
            _, name, n = instr
            vals = [self.s.pop(0) for _ in range(n)]
            if name == 'GETCHAR':
                # 入力が尽きたら -1（EOF の代わり）。実機では
                # バイトが来るまで機械が待つ。
                v = self.input.pop(0) if self.input else -1
                self.s.insert(0, v)
            elif name == 'PUTCHAR':
                self.out_chars.append(vals[0] & 0xFF)
                self.s.insert(0, vals[0])
            elif name == 'SDCS':
                self.sd_cs = vals[0] != 0
                self.s.insert(0, vals[0])
            elif name == 'SDFAST':
                self.sd_fast = vals[0] != 0
                self.s.insert(0, vals[0])
            elif name == 'SDBYTE':
                self.s.insert(0, self.sd_exchange(vals[0] & 0xFF))
            else:
                self.s.insert(0, apply_prim(name, vals))
        elif op == 'STOP':
            return False
        else:
            raise ValueError(f"unknown instruction: {instr!r}")
        self.max_d = max(self.max_d, len(self.d))
        return True

    def _invoke(self, cont, args):
        """継続の呼び出し。引数リストの先頭を値とし、捕獲した
        S／E／C／D を復元する（S は (値 . 捕獲時の S)）。
        引数が無い場合は nil、余分な引数は無視する（Scheme では
        エラーだが、この機械では寛容に定義する）。
        スナップショットは multi-shot のためにコピーして使う。
        """
        v = args[0] if isinstance(args, list) else NIL
        _, ss, ee, cc, dd = cont
        self.s = [v] + list(ss)
        self.e = list(ee)
        self.c = list(cc)
        self.d = _snap_d(dd)

    def run(self, limit=100000):
        n = 0
        while self.c and n < limit:
            if not self.step():
                break
            n += 1
        if n >= limit:
            raise RuntimeError("step limit exceeded")
        return self.s[0] if self.s else NIL

    def report(self):
        total = sum(self.counts.values())
        lines = [f"  total transitions: {total}"]
        for op, n in sorted(self.counts.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {op}: {n}")
        if self.ld_hops:
            hops = sum(self.ld_hops)
            lines.append(
                f"  LD: {len(self.ld_hops)}回, フレーム辿り合計 {hops}ホップ, "
                f"最大 {max(self.ld_hops)}段")
        lines.append(f"  D 最大深さ: {self.max_d}")
        return "\n".join(lines)


def apply_prim(name, vals):
    if name == 'ADD':
        return vals[0] + vals[1]
    if name == 'SUB':
        return vals[0] - vals[1]
    if name == 'MUL':
        return vals[0] * vals[1]
    if name == 'DIV':
        return vals[0] // vals[1]
    if name == 'EQ':
        return vals[0] == vals[1]
    if name == 'LT':
        return vals[0] < vals[1]
    if name == 'ATOM':
        return not isinstance(vals[0], list)
    if name == 'NULL?':
        return vals[0] is NIL
    if name == 'SETCAR':
        # 対の car を書き換え、対自体を返す。ライブラリ層が
        # 箱（可変セル）を作るための汎用プリミティブ。
        vals[0][0] = vals[1]
        return vals[0]
    raise ValueError(name)


# ------------------------------------------------------------- テスト
# 正格評価（引数を先に評価する）では素の Y は (x x) を無限に展開する
# ため、eta 展開した Z コンビネータを使う。
Z = ['lambda', ['f'],
     [['lambda', ['x'],
       ['f', ['lambda', ['y'], [['x', 'x'], 'y']]]],
      ['lambda', ['x'],
       ['f', ['lambda', ['y'], [['x', 'x'], 'y']]]]]]

FIB_BODY = ['lambda', ['fib'],
            ['lambda', ['n'],
             ['if', ['=', 'n', 0], 0,
              ['if', ['=', 'n', 1], 1,
               ['+', ['fib', ['-', 'n', 1]],
                     ['fib', ['-', 'n', 2]]]]]]]

FACT_BODY = ['lambda', ['fact'],
             ['lambda', ['n'],
              ['if', ['=', 'n', 0], 1,
               ['*', 'n', ['fact', ['-', 'n', 1]]]]]]

FACT_LAMBDA = ['lambda', ['n'],
               ['if', ['=', 'n', 0], 1,
                ['*', 'n', ['fact', ['-', 'n', 1]]]]]

FIB_LAMBDA = ['lambda', ['n'],
              ['if', ['=', 'n', 0], 0,
               ['if', ['=', 'n', 1], 1,
                ['+', ['fib', ['-', 'n', 1]],
                      ['fib', ['-', 'n', 2]]]]]]

TESTS = [
    ("((lambda (x) (+ x 1)) 41)", [['lambda', ['x'], ['+', 'x', 1]], 41], 42),
    ("(car (cons 1 2))", ['car', ['cons', 1, 2]], 1),
    ("(cdr (cons 1 2))", ['cdr', ['cons', 1, 2]], 2),
    ("(let ((x 3) (y 4)) (* x y))",
     ['let', [['x', 3], ['y', 4]], ['*', 'x', 'y']], 12),
    ("(fact 5) via Z", [[Z, FACT_BODY], 5], 120),
    ("(fib 10) via Z", [[Z, FIB_BODY], 10], 55),
    ("(fact 5) via letrec",
     ['letrec', [['fact', FACT_LAMBDA]], ['fact', 5]], 120),
    ("(fib 10) via letrec",
     ['letrec', [['fib', FIB_LAMBDA]], ['fib', 10]], 55),
    ("(even? 10) via letrec (mutual)",
     ['letrec',
      [['even?', ['lambda', ['n'],
                  ['if', ['=', 'n', 0], 1, ['odd?', ['-', 'n', 1]]]]],
       ['odd?', ['lambda', ['n'],
                 ['if', ['=', 'n', 0], 0, ['even?', ['-', 'n', 1]]]]]],
      ['even?', 10]], 1),
    # 末尾再帰：再帰呼び出しが lambda 本体の if の分岐先＝末尾位置。
    # TAP ありなら D の深さが伸びず、AP／RTN もほぼ消えるはず。
    ("(sum 100) tail-recursive via letrec",
     ['letrec',
      [['sum', ['lambda', ['n', 'acc'],
                ['if', ['=', 'n', 0], 'acc',
                 ['sum', ['-', 'n', 1], ['+', 'acc', 'n']]]]]],
      ['sum', 100, 0]], 5050),
    ("(fact 10) tail-recursive via letrec",
     ['letrec',
      [['f', ['lambda', ['n', 'acc'],
              ['if', ['=', 'n', 0], 'acc',
               ['f', ['-', 'n', 1], ['*', 'acc', 'n']]]]]],
      ['f', 10, 1]], 3628800),
]


def run_with(expr, tap):
    """TAP の on/off を切り替えて1本実行し、(結果, マシン) を返す。"""
    global TAP_ENABLED
    old = TAP_ENABLED
    TAP_ENABLED = tap
    try:
        code = compile_expr(expr, [], [('STOP',)])
        m = SECD(code)
        return m.run(), m
    finally:
        TAP_ENABLED = old


def main():
    ok = True
    for name, expr, expected in TESTS:
        code = compile_expr(expr, [], [('STOP',)])
        m = SECD(code)
        got = m.run()
        status = "OK " if got == expected else "FAIL"
        if got != expected:
            ok = False
        print(f"[{status}] {name} => {got} (expected {expected})")
        print(m.report())
    # TAP の効果の切り分け：末尾再帰2本を TAP あり／なしで比べる。
    # TAP なしでも結果は同じになるはず（最適化の有無だけの差）。
    print("--- TAP on/off comparison (tail-recursive programs) ---")
    for name, expr, expected in TESTS[-2:]:
        got_on, m_on = run_with(expr, True)
        got_off, m_off = run_with(expr, False)
        total_on = sum(m_on.counts.values())
        total_off = sum(m_off.counts.values())
        print(f"{name}: TAP on => {got_on}, total {total_on}, "
              f"AP {m_on.counts.get('AP', 0)}, TAP {m_on.counts.get('TAP', 0)}, "
              f"RTN {m_on.counts.get('RTN', 0)}, D max {m_on.max_d}")
        print(f"{name}: TAP off => {got_off}, total {total_off}, "
              f"AP {m_off.counts.get('AP', 0)}, RTN {m_off.counts.get('RTN', 0)}, "
              f"D max {m_off.max_d}")
        if got_on != expected or got_off != expected:
            ok = False
            print("  MISMATCH: expected", expected)
    print("ALL OK" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
