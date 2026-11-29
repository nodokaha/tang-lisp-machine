#!/usr/bin/env python3
"""SECD のライブラリ層プリルード（M5）。

raw な call/cc（機械層、特殊形式）の上に、winders リストを
持つ user 向け call/cc ラッパと dynamic-wind を載せる。
プログラム全体を1つの letrec で包み、束縛として提供する。

設計メモ：
- 言語に set! が無いので、可変状態は set-car! プリミティブで
  作る「箱」（car が中身の cons セル）に持つ。winders-box の
  car が現在の winders リスト。
- winders のフレームは (before . (after . (serial . nil)))。
  serial は単調増加の番号で、フレームごとに構造的にも相異なる
  ことを保証する（sim の = が構造等値、ハードの = がポインタ
  等値という差を、common-tail の探索で吸収するため）。
- 規則：自分の before／after が走っている間、そのフレームは
  *winders* に入っていない（入るときは before の後で積み、
  出るときは先に外してから after を走らせる）。
- user 向けラッパは R7RS の正式名 call-with-current-continuation
  とする。raw の call/cc は特殊形式で名前が塞がっているため。
  プリルードの世界では raw call/cc を直接使うと winders が
  追随しない（raw はそういうもの、という契約）。
"""

NILQ = ['quote', None]

BINDINGS = [
    # 箱：car が現在の winders リスト（内側のフレームが先頭）
    ['winders-box', ['cons', NILQ, NILQ]],
    # 箱：car が次のフレーム serial
    ['serial-box', ['cons', 0, NILQ]],
    ['lst-len',
     ['lambda', ['xs', 'acc'],
      ['if', ['null?', 'xs'], 'acc',
       ['lst-len', ['cdr', 'xs'], ['+', 'acc', 1]]]]],
    ['lst-drop',
     ['lambda', ['xs', 'n'],
      ['if', ['=', 'n', 0], 'xs',
       ['lst-drop', ['cdr', 'xs'], ['-', 'n', 1]]]]],
    # 2つの winders リストの共通の末尾（同一セル列）を返す。
    # 長さを揃えてから並進し、= で一致した所が共通末尾。
    ['common-tail',
     ['lambda', ['a', 'b'],
      ['let', [['la', ['lst-len', 'a', 0]], ['lb', ['lst-len', 'b', 0]]],
       ['common-walk',
        ['lst-drop', 'a', ['if', ['<', 'la', 'lb'], 0, ['-', 'la', 'lb']]],
        ['lst-drop', 'b', ['if', ['<', 'lb', 'la'], 0, ['-', 'lb', 'la']]]]]]],
    ['common-walk',
     ['lambda', ['x', 'y'],
      ['if', ['=', 'x', 'y'], 'x',
       ['common-walk', ['cdr', 'x'], ['cdr', 'y']]]]],
    ['frame-after',
     ['lambda', ['fr'], ['car', ['cdr', 'fr']]]],
    # old から common まで、外側へ向けて after を走らせる
    # （内側のフレームから順）。箱は先に外してから after を呼ぶ。
    ['wind-out',
     ['lambda', ['w', 'common'],
      ['if', ['=', 'w', 'common'], 0,
       ['let', [['u', ['set-car!', 'winders-box', ['cdr', 'w']]]],
        ['let', [['u2', [['frame-after', ['car', 'w']]]]],
         ['wind-out', ['cdr', 'w'], 'common']]]]]],
    # target の common より先（内側）を、外側から順に集める
    ['collect-rev',
     ['lambda', ['w', 'common', 'acc'],
      ['if', ['=', 'w', 'common'], 'acc',
       ['collect-rev', ['cdr', 'w'], 'common',
        ['cons', ['car', 'w'], 'acc']]]]],
    # フレーム列（外側から順）について before を走らせてから積む
    ['wind-in',
     ['lambda', ['frames'],
      ['if', ['null?', 'frames'], 0,
       ['let', [['u', [['car', ['car', 'frames']]]]],
        ['let', [['u2', ['set-car!', 'winders-box',
                         ['cons', ['car', 'frames'],
                          ['car', 'winders-box']]]]],
         ['wind-in', ['cdr', 'frames']]]]]]],
    # 現在の winders から target へ移動する：共通末尾まで
    # after を畳み、そこから before を開く。最後に箱は target
    # と一致する（wind-in が同じフレームを同じ順で積み直す）。
    ['wind-travel',
     ['lambda', ['target'],
      ['let', [['old', ['car', 'winders-box']]],
       ['let', [['common', ['common-tail', 'old', 'target']]],
        ['let', [['u', ['wind-out', 'old', 'common']]],
         ['wind-in', ['collect-rev', 'target', 'common', NILQ]]]]]]],
    # user 向け call/cc。捕獲時の winders を覚えたラッパ継続を
    # 渡し、invoke 時はまず wind-travel で移動してから raw
    # 継続へ跳ぶ。
    ['call-with-current-continuation',
     ['lambda', ['f'],
      ['call/cc',
       ['lambda', ['k'],
        ['let', [['wcap', ['car', 'winders-box']]],
         ['f', ['lambda', ['v'],
                ['let', [['u', ['wind-travel', 'wcap']]],
                 ['k', 'v']]]]]]]]],
    ['dynamic-wind',
     ['lambda', ['before', 'thunk', 'after'],
      ['let', [['u', ['before']]],
       ['let', [['n', ['car', 'serial-box']]],
        ['let', [['u2', ['set-car!', 'serial-box', ['+', 'n', 1]]]],
         ['let', [['u3', ['set-car!', 'winders-box',
                          ['cons',
                           ['cons', 'before',
                            ['cons', 'after', ['cons', 'n', NILQ]]],
                           ['car', 'winders-box']]]]],
          ['let', [['v', ['thunk']]],
           ['let', [['u4', ['set-car!', 'winders-box',
                            ['cdr', ['car', 'winders-box']]]]],
            ['let', [['u5', ['after']]],
             'v']]]]]]]]],
]


def wrap(user_expr):
    """user の式をプリルードの letrec で包んだ式を返す。"""
    return ['letrec', BINDINGS, user_expr]
