#!/usr/bin/env python3
"""ゴールデン値の生成（../secd_sim.py が意味論の権威）。

各テストについて、結果・遷移総数（STOP を含む sum(counts)）・
PRINT 出力を返す。PRINT は sim 本体に無いので、step を差し替えた
サブクラスで数える（意味論は足さない：S の先頭を記録するだけ）。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..'))
import secd_sim  # noqa: E402
import prelude  # noqa: E402


def format_value(v, depth=0):
    """sim の値を表示文字列にする（RTL の PRINT と同じ形）。"""
    if v is None:
        return "()"
    if v is True:
        return "t"
    if v is False:
        return "f"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return v
    if isinstance(v, tuple):
        if v and v[0] == 'cont':
            return "#<continuation>"
        return "#<closure>"
    if isinstance(v, list):
        if depth >= 16:
            return "..."
        parts = []
        while isinstance(v, list):
            parts.append(format_value(v[0], depth + 1))
            v = v[1]
        if v is not None:
            parts.append(".")
            parts.append(format_value(v, depth + 1))
        return "(" + " ".join(parts) + ")"
    return "?"


class PrintSECD(secd_sim.SECD):
    def __init__(self, code):
        super().__init__(code)
        self.printed = []

    def step(self):
        if self.c and self.c[0][0] == 'PRINT':
            self.c.pop(0)
            self.counts['PRINT'] = self.counts.get('PRINT', 0) + 1
            self.printed.append(format_value(self.s[0]))
            self.max_d = max(self.max_d, len(self.d))
            return True
        return super().step()


def golden_for(expr, continuation):
    code = secd_sim.compile_expr(expr, [], continuation)
    m = PrintSECD(code)
    result = m.run()
    return {
        'result': result,
        'result_fmt': format_value(result),
        'transitions': sum(m.counts.values()),
        'counts': dict(m.counts),
        'print': "".join(m.printed),
    }


# ------------------------------------------------------------- GC テスト
# M3 用。sim 側に GC は無いので、ここで得るのは「GC が無くても
# 成り立つはずの結果と遷移数」。RTL は総確保量が 8,192 セルを
# 大きく超えるこれらのプログラムを、GC を回しながら同じ結果・
# 同じ遷移数で完走しなければならない。
GC_TESTS = [
    # ゴミを cons して捨てる末尾再帰ループ（総確保 ~37k セル）
    ("gc churn loop (discard conses)",
     ['letrec',
      [['loop', ['lambda', ['n', 'acc'],
                 ['if', ['=', 'n', 0], 'acc',
                  ['loop', ['-', 'n', 1],
                   ['+', 'acc',
                    ['car', ['cons', 'n',
                            ['cons', ['*', 'n', 2], ['quote', None]]]]]]]]]],
      ['loop', 1500, 0]],
     1125750),
    # 深い非末尾再帰の各段でゴミを作る（総確保 ~78k セル）。
    # 途中経過は D（ダンプ）の中に生きているので、GC が D の
    # 鎖を正しく辿れないと結果が壊れる。
    ("gc deep recursion (garbage per level)",
     ['letrec',
      [['mk', ['lambda', ['n'],
               ['if', ['=', 'n', 0], ['quote', None],
                ['cons', 'n', ['mk', ['-', 'n', 1]]]]]],
       ['f', ['lambda', ['n'],
              ['if', ['=', 'n', 0], 0,
               ['+', ['car', ['mk', 20]], ['f', ['-', 'n', 1]]]]]]],
      ['f', 200]],
     4000),
    # churn の後で letrec の循環環境（even?/odd? の相互再帰）を
    # 使う。RAP で書き換えられたフレームが GC を跨いで生きる。
    ("gc letrec cycle survives",
     ['letrec',
      [['even?', ['lambda', ['n'],
                  ['if', ['=', 'n', 0], 1, ['odd?', ['-', 'n', 1]]]]],
       ['odd?', ['lambda', ['n'],
                 ['if', ['=', 'n', 0], 0, ['even?', ['-', 'n', 1]]]]],
       ['churn', ['lambda', ['n', 'acc'],
                  ['if', ['=', 'n', 0], 'acc',
                   ['churn', ['-', 'n', 1],
                    ['+', 'acc',
                     ['car', ['cons', 'n', ['quote', None]]]]]]]]],
      ['+', ['churn', 1500, 0], ['even?', 100]]],
     1125751),
    # 大きな生存リスト（1,000 セル）を GC を跨いで構築し合計する
    ("gc big live list",
     ['letrec',
      [['mk', ['lambda', ['n'],
               ['if', ['=', 'n', 0], ['quote', None],
                ['cons', 'n', ['mk', ['-', 'n', 1]]]]]],
       ['sum', ['lambda', ['xs', 'acc'],
                ['if', ['null?', 'xs'], 'acc',
                 ['sum', ['cdr', 'xs'], ['+', 'acc', ['car', 'xs']]]]]]],
      ['sum', ['mk', 1000], 0]],
     500500),
]


def golden_gc_for(expr, continuation):
    """GC テスト用ゴールデン（ステップ上限を広げて実行）。"""
    code = secd_sim.compile_expr(expr, [], continuation)
    m = PrintSECD(code)
    result = m.run(3000000)
    return {
        'result': result,
        'result_fmt': format_value(result),
        'transitions': sum(m.counts.values()),
        'counts': dict(m.counts),
        'print': "".join(m.printed),
    }


def all_gc_golden():
    out = []
    for i, (name, expr, expected) in enumerate(GC_TESTS):
        g = golden_gc_for(expr, [('STOP',)])
        assert g['result'] == expected, (name, g['result'], expected)
        out.append({'slug': f"g{i + 1:02d}", 'name': name, **g})
    return out


# ------------------------------------------------------------- CC テスト
# M5 用（raw call/cc）。エントリは
# (名前, 式, 期待結果, PRINT 付き継続を使うか, GC 最低回数)。
# GC 最低回数は c05（継続が GC を跨いで生きる）だけ 1。
_CHURN = ['lambda', ['n', 'acc'],
          ['if', ['=', 'n', 0], 'acc',
           ['churn', ['-', 'n', 1],
            ['+', 'acc', ['car', ['cons', 'n', ['quote', None]]]]]]]

CC_TESTS = [
    # 深い再帰からの早期脱出（エスケープのみ）。(k 999) は
    # 末尾位置なので TAP 経由の invoke も通る。
    ("cc escape from deep recursion",
     ['call/cc',
      ['lambda', ['k'],
       ['letrec',
        [['f', ['lambda', ['n'],
                ['if', ['=', 'n', 0], ['k', 999],
                 ['+', 1, ['f', ['-', 'n', 1]]]]]]],
        ['f', 100]]]],
     999, False, 0),
    # multi-shot：同じ継続を 3 回呼び、通るたびにカウンタが
    # 進む。継続は (k . n) の対に自分自身を入れて持ち回る。
    ("cc multi-shot (same continuation 3 times)",
     ['let', [['x', ['call/cc', ['lambda', ['k'],
                                 ['k', ['cons', 'k', 0]]]]]],
      ['if', ['<', ['cdr', 'x'], 2],
       [['car', 'x'], ['cons', ['car', 'x'], ['+', ['cdr', 'x'], 1]]],
       ['cdr', 'x']]],
     2, False, 0),
    # 別の動的文脈（別の関数の内側）から保存した継続を呼ぶ。
    ("cc invoked from another dynamic context",
     ['letrec',
      [['invoke2', ['lambda', ['p'],
                    [['car', 'p'],
                     ['cons', ['car', 'p'], ['+', ['cdr', 'p'], 1]]]]]],
      ['let', [['x', ['call/cc', ['lambda', ['k'], ['cons', 'k', 0]]]]],
       ['if', ['<', ['cdr', 'x'], 3], ['invoke2', 'x'],
        ['*', ['cdr', 'x'], 10]]]],
     30, False, 0),
    # 末尾位置の call/cc（CC＋TAP の組）。末尾再帰で深く潜って
    # から末尾の call/cc で抜ける。
    ("cc in tail position",
     ['letrec',
      [['f', ['lambda', ['n'],
              ['if', ['=', 'n', 0],
               ['call/cc', ['lambda', ['k'], ['k', 77]]],
               ['f', ['-', 'n', 1]]]]]],
      ['f', 5000]],
     77, False, 0),
    # 継続が GC を跨いで生きる：k をフレームに残したまま
    # churn で GC を起こし、その後に k を呼ぶ。
    ("cc continuation survives GC",
     ['letrec', [['churn', _CHURN]],
      ['+', 1, ['call/cc',
                ['lambda', ['k'],
                 ['let', [['u', ['churn', 1500, 0]]], ['k', 41]]]]]],
     42, False, 1),
    # PRINT スモーク（c01 と同じ式を PRINT 付き継続で）
    ("cc escape + PRINT",
     ['call/cc',
      ['lambda', ['k'],
       ['letrec',
        [['f', ['lambda', ['n'],
                ['if', ['=', 'n', 0], ['k', 999],
                 ['+', 1, ['f', ['-', 'n', 1]]]]]]],
        ['f', 100]]]],
     999, True, 0),
]

# ------------------------------------------------------------- WIND テスト
# M5 用（ライブラリ層）。エントリは (名前, user 式, 期待結果,
# 期待 PRINT トレース)。user 式は prelude.wrap で包んでから
# コンパイルする。before は 1/3、after は 2/4 を print する
# 約束で、トレースは数字の列になる。
WIND_TESTS = [
    # 通常フロー（入れ子）：before1 before2 中身 after2 after1
    ("wind normal nested flow",
     ['dynamic-wind',
      ['lambda', [], ['print', 1]],
      ['lambda', [],
       ['dynamic-wind',
        ['lambda', [], ['print', 3]],
        ['lambda', [], ['print', 5]],
        ['lambda', [], ['print', 4]]]],
      ['lambda', [], ['print', 2]]],
     5, '13542'),
    # wound 領域から継続で脱出：after が走ってから跳ぶ
    ("wind escape runs after",
     ['call-with-current-continuation',
      ['lambda', ['escape'],
       ['dynamic-wind',
        ['lambda', [], ['print', 1]],
        ['lambda', [], ['escape', 7]],
        ['lambda', [], ['print', 2]]]]],
     7, '12'),
    # 保存した継続で wound 領域へ再突入：before がもう一度
    # 走り、出るときに after ももう一度走る
    ("wind re-entry runs before again",
     ['let',
      [['x', ['dynamic-wind',
              ['lambda', [], ['print', 1]],
              ['lambda', [],
               ['call-with-current-continuation',
                ['lambda', ['k'], ['cons', 'k', 0]]]],
              ['lambda', [], ['print', 2]]]]],
      ['if', ['<', ['cdr', 'x'], 1],
       [['car', 'x'], ['cons', ['car', 'x'], ['+', ['cdr', 'x'], 1]]],
       99]],
     99, '1212'),
    # 入れ子の内側から外側の外へ脱出：after は内→外の順
    ("wind escape from nested runs afters inside-out",
     ['call-with-current-continuation',
      ['lambda', ['escape'],
       ['dynamic-wind',
        ['lambda', [], ['print', 1]],
        ['lambda', [],
         ['dynamic-wind',
          ['lambda', [], ['print', 3]],
          ['lambda', [], ['escape', 8]],
          ['lambda', [], ['print', 4]]]],
        ['lambda', [], ['print', 2]]]]],
     8, '1342'),
]


def golden_cc_for(expr, continuation):
    """CC／WIND テスト用ゴールデン（ステップ上限を広げて実行）。"""
    code = secd_sim.compile_expr(expr, [], continuation)
    m = PrintSECD(code)
    result = m.run(3000000)
    return {
        'result': result,
        'result_fmt': format_value(result),
        'transitions': sum(m.counts.values()),
        'counts': dict(m.counts),
        'print': "".join(m.printed),
    }


def all_cc_golden():
    out = []
    for i, (name, expr, expected, use_print, gc_min) in enumerate(CC_TESTS):
        cont = [('PRINT',), ('STOP',)] if use_print else [('STOP',)]
        g = golden_cc_for(expr, cont)
        assert g['result'] == expected, (name, g['result'], expected)
        if use_print:
            assert g['print'] == str(expected), (name, g['print'])
        out.append({'slug': f"c{i + 1:02d}", 'name': name, 'expr': expr,
                    'cont': cont, 'gc_min': gc_min, **g})
    for i, (name, uexpr, expected, trace) in enumerate(WIND_TESTS):
        expr = prelude.wrap(uexpr)
        g = golden_cc_for(expr, [('STOP',)])
        assert g['result'] == expected, (name, g['result'], expected)
        assert g['print'] == trace, (name, g['print'], trace)
        out.append({'slug': f"w{i + 1:02d}", 'name': name, 'expr': expr,
                    'cont': [('STOP',)], 'gc_min': 0, **g})
    return out


def all_golden():
    """11 テスト＋PRINT スモーク（テスト1に PRINT を挟んだもの）。"""
    out = []
    for i, (name, expr, expected) in enumerate(secd_sim.TESTS):
        g = golden_for(expr, [('STOP',)])
        assert g['result'] == expected, (name, g['result'], expected)
        out.append({'slug': f"t{i + 1:02d}", 'name': name, **g})
    name, expr, _ = secd_sim.TESTS[0]
    g = golden_for(expr, [('PRINT',), ('STOP',)])
    out.append({'slug': 't12', 'name': name + " + PRINT", **g})
    return out


if __name__ == '__main__':
    for g in all_golden():
        print(f"{g['slug']} {g['name']}: result={g['result_fmt']} "
              f"trans={g['transitions']} print={g['print']!r}")


# ------------------------------------------------------------- M4 テスト
# M4 用（ページング）。sim にはページングも GC も無いので、ここで
# 得るのは「論理ヒープが無限でも成り立つはずの結果と遷移数」。
# RTL は 2MB 論理ヒープ＋128 フレーム（および 16 フレーム構成）
# で、退避・書き戻しを起こしながら同じ結果・同じ遷移数を返さ
# なければならない。
_MK1 = ['lambda', ['n', 'acc'],
        ['if', ['=', 'n', 0], 'acc',
         ['mk', ['-', 'n', 1], ['cons', 1, 'acc']]]]
_SUM = ['lambda', ['xs', 'acc'],
        ['if', ['null?', 'xs'], 'acc',
         ['sum', ['cdr', 'xs'], ['+', 'acc', ['car', 'xs']]]]]

M4_TESTS = [
    # 100,000 セルのリストを作って合計する（要素は全部 1）。
    # 作業集合は ~1,600 ページで、128 フレームでも 16 フレーム
    # でも退避・書き戻しが大量に起きる。
    ("m4 big list build + sum (100k cells)",
     ['letrec', [['mk', _MK1], ['sum', _SUM]],
      ['sum', ['mk', 100000, ['quote', None]], 0]],
     100000),
    # 生存 50,000 セルを保持したまま末尾再帰ループでゴミを
    # 作り続ける（総確保 ~800k セル）。GC が複数回発火して
    # 生存リストを守り、枯渇せずに合計 50,000 を返すこと。
    ("m4 gc heavy (800k allocs, 50k live)",
     ['letrec',
      [['mk', _MK1], ['sum', _SUM],
       ['spin', ['lambda', ['live', 'n', 'g'],
                 ['if', ['=', 'n', 0], ['sum', 'live', 0],
                  ['spin', 'live', ['-', 'n', 1],
                   ['cons', 'n', ['cons', 'n', ['quote', None]]]]]]]],
      ['spin', ['mk', 50000, ['quote', None]], 150000,
       ['quote', None]]],
     50000),
]


def golden_m4_for(expr, continuation):
    """M4 テスト用ゴールデン（ステップ上限を大きく広げる）。"""
    code = secd_sim.compile_expr(expr, [], continuation)
    m = PrintSECD(code)
    result = m.run(200000000)
    return {
        'result': result,
        'result_fmt': format_value(result),
        'transitions': sum(m.counts.values()),
        'counts': dict(m.counts),
        'print': "".join(m.printed),
    }


def all_m4_golden():
    out = []
    for i, (name, expr, expected) in enumerate(M4_TESTS):
        g = golden_m4_for(expr, [('STOP',)])
        assert g['result'] == expected, (name, g['result'], expected)
        out.append({'slug': f"m4{chr(ord('a') + i)}", 'name': name, **g})
    return out


# 実機テスト用イメージ（~50,000 セルのリストを作って合計を PRINT）
M4_HW_EXPR = ['letrec', [['mk', _MK1], ['sum', _SUM]],
              ['sum', ['mk', 50000, ['quote', None]], 0]]
