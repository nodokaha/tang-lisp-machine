#!/usr/bin/env python3
"""C3a: プログラム単位のコンパイル。

プログラム（トップレベルフォームの列）を、単一の letrec 式へ
変換してから既存の compile_expr に渡す。prelude.wrap が
dynamic-wind 用に確立した「全部入り letrec で包む」方式の
一般化。

変換規則（v1）:
- (define (f a...) b1 b2...) は糖衣として
  (define f (lambda (a...) b1 b2...)) に展開する。
- lambda の複数ボディは ダミー束縛の let で直列化する
  （最後の式が値になる）。
- (define n 0) のスタブに対する (set! n (lambda ...)) は
  束縛へのマージとして扱い、set! フォームは消える
  （COMP.LSP / IMG.LSP のスタブ＋set! 方式の取り込み）。
  それ以外のトップレベル set! は v1 ではエラー。
- 同じ名前の再定義は最後の定義が勝つ（前の定義は捨てる）。
- define でないフォームは本体として順に評価し、最後の
  フォームの値がプログラムの値になる。
- 束縛の初期化式は letrec の意味論どおりダミー環境で
  評価される（実行順は定義の逆順）。初期化式が他の
  トップレベル名を参照してはいけない（quote や定数、
  make-bytes のような自己完結した式だけ）。関数本体が
  実行時に名前を参照するのは自由。
"""
import re
import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..'))
import secd_sim  # noqa: E402

SEQ = '%seq'


# ------------------------------------------------ reader

_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<comment>;[^\n]*)
  | (?P<lp>\()
  | (?P<rp>\))
  | (?P<quote>')
  | (?P<atom>[^\s()'";]+)
""", re.VERBOSE)


def _tokens(text):
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise SyntaxError(f'reader: bad char at {pos}: '
                              f'{text[pos:pos + 20]!r}')
        pos = m.end()
        kind = m.lastgroup
        if kind in ('ws', 'comment'):
            continue
        yield kind, m.group()


def _atom(tok):
    try:
        return int(tok)
    except ValueError:
        return tok


def parse_all(text):
    """プログラムテキスト -> フォームのリスト。
    値の表現は secd_sim と同じ（list / str / int / None）。"""
    toks = list(_tokens(text))
    pos = 0

    def parse_one():
        nonlocal pos
        if pos >= len(toks):
            raise SyntaxError('reader: unexpected end of input')
        kind, tok = toks[pos]
        pos += 1
        if kind == 'lp':
            elems = []
            while True:
                if pos >= len(toks):
                    raise SyntaxError('reader: unbalanced (')
                if toks[pos][0] == 'rp':
                    pos += 1
                    break
                elems.append(parse_one())
            return elems if elems else None
        if kind == 'rp':
            raise SyntaxError('reader: unbalanced )')
        if kind == 'quote':
            return ['quote', parse_one()]
        return _atom(tok)

    forms = []
    while pos < len(toks):
        forms.append(_normalize(parse_one()))
    return forms


def _quote_convert(v):
    """quote の中身を式形式のリストから sim の値表現
    （[car, cdr] の対ツリー）へ変換する。"""
    if isinstance(v, list):
        out = None
        for e in reversed(v):
            out = [_quote_convert(e), out]
        return out
    return v


def _normalize(form):
    if isinstance(form, list) and form:
        if form[0] == 'quote' and len(form) == 2:
            return ['quote', _quote_convert(form[1])]
        return [_normalize(e) for e in form]
    return form


def render(v):
    """sim 形式の値/式 -> Lisp テキスト（基板へ送る用）。"""
    if v is None:
        return '()'
    if v is True:
        return 't'
    if v is False:
        return 'f'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return '(' + ' '.join(render(e) for e in v) + ')'
    raise ValueError(f'render: {v!r}')


# ------------------------------------------------ transform

def _is_lambda(v):
    return isinstance(v, list) and len(v) >= 3 and v[0] == 'lambda'


def _sequence(forms):
    """式の列を値が最後の式になる単一式へ直列化する。"""
    if not forms:
        return ['quote', None]
    if len(forms) == 1:
        return forms[0]
    return ['let', [[SEQ, forms[0]]], _sequence(forms[1:])]


def _fix_lambda(v):
    """(lambda (params) b1 b2...) の複数ボディを直列化する。"""
    if _is_lambda(v) and len(v) > 3:
        return ['lambda', v[1], _sequence(v[2:])]
    return v


def transform(forms):
    """フォームの列 -> 単一の letrec 式。"""
    defines = {}   # name -> value expr
    order = []     # names in first-definition order
    body = []

    def add_define(name, value):
        if name not in defines:
            order.append(name)
        defines[name] = _fix_lambda(value)

    for form in forms:
        if not isinstance(form, list) or not form:
            body.append(form)
            continue
        head = form[0]
        if head == 'define':
            target = form[1]
            if isinstance(target, list):
                # (define (f a...) b1 b2...)
                name = target[0]
                lam = ['lambda', target[1:]] + form[2:]
                add_define(name, lam)
            else:
                if len(form) != 3:
                    raise SyntaxError(f'define needs one value: '
                                      f'{render(form)[:60]}')
                add_define(target, form[2])
        elif head == 'set!':
            name = form[1]
            value = form[2] if len(form) == 3 else None
            if name in defines and _is_lambda(value):
                # スタブ＋set! のマージ
                defines[name] = _fix_lambda(value)
            else:
                raise SyntaxError(
                    f'top-level set! only merges into a define '
                    f'with a lambda value: {render(form)[:60]}')
        else:
            body.append(form)
    bindings = [[name, defines[name]] for name in order]
    main = _sequence(body)
    if not bindings:
        return main
    return ['letrec', bindings, main]


def compile_program(forms, continuation):
    """フォームの列 -> SECD コード列（compile_expr の出力）。"""
    expr = transform(forms)
    return secd_sim.compile_expr(expr, [], continuation), expr


def compile_program_text(text, continuation):
    return compile_program(parse_all(text), continuation)
