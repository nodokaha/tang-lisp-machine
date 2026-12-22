# TangLisp v2+SD（Stage 3b + 3c + load／バイト配列）

TangLisp v2（`../lisp/lisp.c`）に SD／FAT32 読み取りを統合したファーム。
SoC は `../sd/` の SPI 追加版（MMIO 0x03000000、ピンは `../SD-PMOD.md`：
Digilent PmodMicroSD を Dock 右端スロット、SCK=C11／MOSI=D11／MISO=B11／CS=G11）。

## 起動時の動作

1. バナー「TangLisp v2+SD」
2. 環境（シンボル／プリミティブ）を初期化
3. SD 処理：
   - SD 初期化（CMD0/8/55/41/58、fw_sd.c の実績コード）
   - ブロック0 を MBR としてパーティション種別と開始 LBA を表示
     （種別 0x0B/0x0C = FAT32、0x07 は exFAT 系の可能性。パーティションが
     無くブロック0 自体が BPB のスーパーフロッピー形式にも対応）
   - BPB の OEM 名が "EXFAT" なら exFAT と明示表示して SD 処理を中止
   - FAT32 としてマウントできたらルートディレクトリの一覧
     （8.3名＋サイズ）を表示。LFN（attr 0x0F）・削除エントリ・
     ボリュームラベルはスキップ
   - `AUTOEXEC.LSP` があれば読み込んで（上限 2048 バイト）、
     トップレベル式を順に評価し、結果を `AUTOEXEC> ` 接頭辞つきで表示。
     define した関数はそのまま REPL で使える
   - SD が無い／失敗した場合はその旨を表示して通常 REPL に入る
4. 通常 REPL

Stage 3b 時点では読み取り専用。Stage 3c で HEAPIMG.BIN への
上書き保存だけ書き込みを解禁した（下記）。

## Stage 3c：ヒープイメージの保存／復元

REPL で育てた環境（関数・変数の定義）を SD に保存し、次回起動時に
そのまま復元する。Lisp マシンの「昨日の続き」。

- プリミティブ `(save)`：現在のヒープ状態をルートの `HEAPIMG.BIN`
  に書き込む。成功すると `t` を返す
- 起動時：環境初期化のあと `HEAPIMG.BIN` を検査し、ヘッダのマジック
  とチェックサムが正しければ復元して「HEAPIMG restored」と表示し、
  **AUTOEXEC は実行しない**。不正・不在なら従来どおり AUTOEXEC 経路
- 復元後はフリーリスト再構築のため GC を 1 回走らせる

### HEAPIMG.BIN の作り方（事前準備が必須）

ファーム側は FAT のアロケーションもディレクトリエントリの新規作成も
しない。**既存ファイルのクラスタチェーンを辿って上書きするだけ**。
そのため、カードのルートに必要サイズのゼロファイルを PC 側で
あらかじめ置いておくこと。

- 必要サイズ：**12,288 バイト**（24 ブロック、同梱のゼロファイル）
  - ヘッダ 1 ブロック（512 バイト）
  - ペイロードはセル数で変わる（3c 時：11,288 バイト／23 ブロック。
    現在の 950 セル版：9,256 バイト／19 ブロック）。ファイルが
    必要分より大きい分には問題ない（先頭から上書きするだけ）
- このディレクトリに同梱の `HEAPIMG.BIN`（12,288 バイトのゼロ）が
  そのまま使える。自作するなら `dd if=/dev/zero of=HEAPIMG.BIN bs=512 count=24`
- ファイルが小さい／無い場合は `(save)` がエラーを表示し、起動時は
  イメージなしとして AUTOEXEC 経路に落ちる

### イメージフォーマット

先頭ブロックがヘッダ（リトルエンディアン）：

| オフセット | 内容 |
|---|---|
| 0 | マジック `"TLHP"` |
| 4 | バージョン（1） |
| 8 | ヒープ使用セル数 |
| 12 | シンボル数（nsyms） |
| 16 | genv の値 |
| 20 | ペイロードのチェックサム（全バイトの単純合計） |
| 24 | ペイロードバイト数（11,288） |

続くブロックにセル配列・シンボル名バッファ（symtab）・usedbits の
生バイト列をこの順で書く。

### 制約（重要）

- セルもシンボルも**生ポインタ値を含む**ため、イメージが有効なのは
  **同一バイナリ・同一メモリ配置**のときだけ。ファームを再ビルド
  したらイメージは作り直すこと（ペイロードサイズ不一致やチェック
  サム不一致で自動的に無視されるが、配置が変わると検出できない
  場合もあるので過信しない）
- SD 書き込みは CMD24 の単一ブロック書き込みのみ。データ応答
  トークン（下位 5 ビット `00101` = accepted）を確認し、書き込み
  完了まで busy（MISO = 0x00）を上限付きでポーリングする
- SD が無い環境でも REPL は従来どおり使える（`(save)` は失敗を
  表示して `()` を返す）

### ホスト検証（3c、実施済み）

`hosttest/make_fat32.py` に HEAPIMG.BIN（12,288 バイト、クラスタ
5〜10 のチェーン、ゼロ埋め）を追加し、ホスト版の SD 低レイヤにも
イメージファイルへの書き込み（`sd_write_block`）を実装して
2 セッション検証：

- セッション1：起動（HEAPIMG はゼロ＝無効なので AUTOEXEC 実行）
  → `(define myvar 123)`、`(define (square x) (* x x))`、
  `(square 9)` → 81、`(save)` → `save: heap image written` で成功
- セッション2：再起動 → `HEAPIMG restored` と表示され AUTOEXEC は
  実行されず、定義なしで `(fib 10)` → 55、`myvar` → 123、
  `(square 9)` → 81 がそのまま使えた
- 負テスト：ペイロードの 1 バイトを壊したイメージでは
  `HEAPIMG: checksum mismatch` を出して AUTOEXEC 経路に落ちた

## (load) と バイト配列（2026-11-22 追加、PROG35 で実機検証済み）

- `(load LIB.LSP)`：ルートディレクトリの任意ファイルを読み込んで
  評価する特殊形式（名前は評価されないシンボルリテラル、大文字小文字
  不問、8.3 形式）。`(load 'LIB.LSP)` のクォート形も可。最後の式の
  値を返す。AUTOEXEC からも呼べる（バッファは AUTOEXEC 用と別）。
  制約：ファイル上限 1,279 バイト（PROG42 で撤廃、下記）、
  load の入れ子は不可（エラーになる）
- バイト配列：`(make-bytes n [fill])` / `bytes-ref` / `bytes-set!` /
  `bytes-length` / `bytes?`。タグ 4 の値で、512 バイトの静的アリーナ
  から 8 バイト境界で bump 確保（回収なし）。SD 1 ブロック分の
  バッファが作れるのが狙いで、将来 Lisp でドライバを書く土台。
  制約：アリーナはヒープイメージに含まれないため、バイト配列の
  中身は `(save)`／復元を跨がない（束縛自体は復元される）
- ヒープイメージの版を 1 → 2 に上げた（メモリ配置が変わったため。
  旧イメージは自動で無視され AUTOEXEC 経路に落ちる）

## ハードウェアプリミティブと Lisp 製 SD ドライバ（2026-11-22 追加）

Lisp から直接ハードウェアを触るためのプリミティブを追加した：

- `(peek addr)` / `(poke addr val)`：32bit MMIO アクセス
  （アドレスも値も fixnum の範囲内が前提。UART=0x02000000、
  SPI=0x03000000）
- `(spi-cs 0/1)` / `(spi-fast 0/1)` / `(spi-byte n)`：SPI マスタを
  バイト単位で駆動し、受信バイトを返す
- `(ash n k)` / `(logand a b)` / `(logior a b)`：ビット演算
  （コマンド引数のバイト分割などに必須だった）

その実証として、SD ドライバ自体を TangLisp で書いた
`SDREAD.LSP`（同梱、1,254 バイト）を用意した。CMD0→CMD8→
CMD55/ACMD41 の初期化と CMD17 のブロック読みを全部 Lisp で
行い、ブロック0 のブート署名（510→85、511→170）と
パーティション種別（450→12）を表示する。

ホスト検証は、ホスト版の SD 低レイヤに **SPI バイトレベルの
SD カードエミュレータ**（CMD0/8/55/41/58/17/24 対応、イメージ
ファイル裏付け）を追加して実施：`(load SDREAD.LSP)` で
初期化＋読み取りが成功し、期待値どおりの出力を確認した。

**実機検証も完了（PROG36、2026-11-22）**：カードルートに
SDREAD.LSP（1,252 バイト）を置いて書き込み、UART テスト
6/6 通過。`(load SDREAD.LSP)` が実カードを Lisp ドライバで
初期化してブロック0を読み、t / 85 / 170 / 12 / 12 を表示。
peek/poke 経由でなく SPI プリミティブだけで本物のカードが
読めた。あわせて ash / logior / fib の継続動作も確認。
なお IMG_VERSION を 3 に上げたため、PROG35 で保存した
v2 イメージはこの起動では復元されず AUTOEXEC 経路になった
（仕様どおり）。

なお容量：text 15,193 + bss 16,068 = 31,261 バイト
（スタック約 1.5KB）。バイト配列アリーナは「512 バイトの
ブロック＋ヘッダ」が入るよう 528 バイトに拡大（当初の 512 では
ヘッダ分が溢れて make-bytes 512 が失敗した）。ヒープイメージの
版は 3 に更新。

### 実機検証（PROG35）

- 書き込み成功（STATUS 0x70026020、DONE=1、CRC_ERR=0）
- 起動1回目：旧 v1 イメージを正しく拒否して AUTOEXEC 実行
  （55／2000／42）
- REPL：`(load AUTOEXEC.LSP)` → 42、`(load NOPE.LSP)` →
  `ERR: load: file not found`、バイト配列の作成・読み書き・長さ・
  範囲外エラーすべて期待どおり
- `(save)` で v2 イメージを書き、再書き込み後の起動2回目で復元を
  確認（fib／count が定義なしで動作し、AUTOEXEC では定義されない
  変数 `b` の束縛が残っていた）

## 容量のやりくり（32KB RAM）

- ファーム規模（load／バイト配列版）：text 14,661 + bss 16,052 =
  30,713 バイト（スタック約 2.0KB）。text が 3c 比で増えた主因は
  コンパイラ差（下記）＋ load／バイト配列の実装分
- ファーム規模（3c）：text 12,525 + bss 17,076 = 29,601 バイト
  （スタック約 3.1KB。3b 時点では text 10,633 + bss 17,036 = 27,669）
- v2 からの変更：`-Os` ビルド（v2 は -O2）、ヒープ 1,400 → 1,200 →
  950 セル、ルートスタック 1,024 → 512、AUTOEXEC／load バッファ
  1,280 バイト ×2

## ホスト検証（実施済み）

`hosttest/make_fat32.py` で MBR 付き FAT32 イメージを自作
（dosfstools／mtools が VM に無いため。種別 0x0C、開始 LBA 2048、
ルートに AUTOEXEC.LSP と DUMMY.TXT、LFN・削除・ボリュームラベルの
エントリも混ぜてある）。`hosttest/make_host_sd.py` で lisp_sd.c の
SD 低レイヤ（`SDLOW_BEGIN`〜`END`）をイメージファイル読みに差し替えた
ホスト版をビルドし、以下を確認：

- パーティション種別 0x0C の表示、FAT32 パラメータ解析
- ルート一覧に AUTOEXEC.LSP（184バイト）と DUMMY.TXT のみ表示
- AUTOEXEC 実行：`(fib 10)` → 55、末尾再帰 `(count 2000 0)` → 2000、
  `(+ 40 2)` → `AUTOEXEC> 42`
- 実行後も REPL が使え、AUTOEXEC の define が残っている
- SD イメージが無い場合：`SD: unavailable` を出して REPL に入る
- exFAT イメージ（種別 0x07＋OEM "EXFAT"）：検出を明示して REPL に入る

## ビルド

```
riscv64-unknown-elf-gcc -march=rv32i -mabi=ilp32 -Os -fno-builtin \
  -nostdlib -T link.ld crt0.S lisp_sd.c -o fw.elf
riscv64-unknown-elf-objcopy -O binary fw.elf fw.bin
# fw.bin をバイトレーン分割して fw0..3.hex（各 8192 行）
export PATH=~/workspace/oss-cad/oss-cad-suite/bin:$PATH
yosys -p 'read_verilog -DPICORV32_REGS=picorv32_regs_ff picorv32.v regs_ff.v soc.v; synth_gowin -top top -json soc.json'
nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
  --vopt cst=tang_sd.cst --json soc.json --write soc_pnr.json
gowin_pack -d GW5A-25A -o soc.fs soc_pnr.json
python3 ../fs2bin.py soc.fs   # 出力は ../top.bin に固定なので soc.bin へコピー
```

soc.bin は 808,552 バイト、MD5 `4b76572c452271957377cee3a186e53c`
（SPI プリミティブ版、PROG36・実機検証済み。fs ヘッダの IDCODE
0x0001281b を確認済み。PROG35 版は `e993cacfe0729bde0400f07da7ba2b10`、
3c 版は `022568d6e00cd35da59af7a04f758d1b`）

PROG40（(dump) プリミティブ、IMG_VERSION 8、NCELLS 288）:
soc.bin MD5 `db4f88c77e5e8efc3aa300aed1714ae9`、soc_flash.bin MD5
`73bf644873d9b98b32c6e5d9e461bb11`。text 21,325 + data 4 + bss 9,076
= 30,405、スタック余裕 2,363B。SRAM 実機検証済み（(dump) で生きた
世界を UART へ流し、チェックサム・束縛まで確認）。2026-11-25 に
フラッシュ焼き込み完了（VERIFY OK、単体起動＋(dump) 確認済み）。

PROG41（64KB RAM 化＋ルートスタック修正＋Lisp SD ライタ対応、
IMG_VERSION 12、NCELLS 2560 / NSYMS 192 / NROOTS 1024）:
soc.bin MD5 `1013aa2ff52c5cc540ca3b0c2201c864`、soc_flash.bin MD5
`1a110be931dd6e6040743251135eaf0f`。text 21,449 + data 4 + bss 33,076
= 54,529、スタック余裕 11,007B。変更点3つ。(1) SoC の RAM を
32KB→64KB（BSRAM 32/56 ブロック、99.45MHz PASS）。ヒープ不足で
ライブラリ常駐も SDREAD 級ドライバも載らなかった問題を解消。
(2) **ルートスタック溢れの無言破壊を修正**：旧版は push_root が
溢れると根を黙って捨て、深い非末尾再帰（目安40段超）でヒープが
静かに壊れた（PROG40 も該当）。溢れはエラーにし、eval 入口の
ガードと評価深度上限（EVAL_DEPTH_MAX 64、暫定値）を追加。
(3) SD 書き込みは C でなく **Lisp ドライバ**（card/SDW1〜6.LSP、
SDREAD の対。SPI プリミティブ越しに FAT32 へ新規作成・置換）。
ホスト検証済み（作成・置換ともバイト一致、C 側 (dir)/(load) と
相互運用、SDREAD 回帰 t/85/170/12/12）。SYS.LSP は fold 中心の
全末尾再帰版に刷新。SRAM 実機検証はこれから。

PROG42（読み取りのストリーム化、IMG_VERSION 12 のまま＝世界
フォーマット不変）: soc.bin MD5 `5203e98df3d2db1f7a6e2a30c3b66c85`、
soc_flash.bin MD5 `93cd7217635f206a50a391fae0128e6b`。text 22,057
+ data 4 + bss 34,168 = 56,229、スタック余裕 9,307B。BSRAM
32/56、99.45MHz PASS（SoC は無変更）。変更は読み取り側だけ：
(load) とブート経路（CONFIG／SYS／AUTOEXEC）がファイルを
丸ごと 1,280 バイトのバッファへ読むのをやめ、パーサの読み取り
位置に追随してクラスタチェーンから補充するスライディング
ウィンドウ（1,280 バイト窓＋512 バイトブロック、ブート用と
load 用の 2 系統）に替えた。パーサの文字読みは skip_ws／
parse_list／parse_val に集中し先読み最大 1 文字・後戻りなし
だったので、補充フックはその数カ所で足りた。**ファイル
サイズの上限は撤廃**（残る実質制限は 1 式が窓に収まること
程度で、通常のソースでは当たらない）。入れ子の load は
従来どおり不可。ホスト検証は hosttest/run_regression.py で
全通過：ブート（55／2000／42、SYS の sys-marker 777）、
PRATT.LSP（1,970 バイト）の (load) と検査、BIG.LSP
（約4,760 バイト、3 クラスタ、2,600 文字コメントを含む）の
(load) 内蔵チェック、SDW の (recv-file) 作成＋バイト一致、
save／restore／delete-file、深い再帰（50 は通り 100 は
eval too deep で REPL は生存）。SRAM 実機検証はこれから。
なおホスト検証の小物：run_regression.py の入力はパイプでなく
ファイル経由にすること（パイプだとホスト UART エミュレーション
が回転して止まらないことがあった）。

PROG43（name83 プリミティブ追加、IMG_VERSION 12 のまま）:
soc.bin MD5 `b58be83523077b0e0d32198a2091f56a`、soc_flash.bin
MD5 `98754045355b4082222deae7f58dde21`。text 22,277 + data 4
+ bss 34,168 = 56,449、スタック余裕 9,087B。BSRAM 32/56、
99.45MHz PASS（SoC は無変更）。変更は prim 36 `name83` の
追加だけ：(name83 'SYS.LSP) が詰めた 11 バイト FAT 名を
数値リストで返す（変換は既存の world_name83 を再利用）。
Lisp 側ドライバ（dscan 等）は名前をバイト列で扱うため、
シンボルから橋渡しする口が無く、(cat (quote SYS.LSP)) の
ような名前指定ができなかった。prim は末尾追加なので既存の
番号と世界フォーマットは不変、と当時は考えた（下記の訂正を
参照）。CAT.LSP の cat がシンボルと
バイト列の両方を受け付けるようになった。ホスト検証：
name83 の変換結果、名前指定の cat（SYS／PRATT を逐語出力）、
回帰 A／B／C／D 全通過。実機検証はこれから（アプリ Flash で
焼いて、起動後に SDWALL2＋CAT.LSP を打ち込み、(cat
(quote SYS.LSP)) で確認）。

訂正と復旧（2026-11-29、実機で発生）：「世界フォーマット
不変」は誤りだった。text が +220B 増えた分だけ BSS 配置が
ずれ、cells は 0x8af0（PROG42）→0x8bd0（PROG43）、symtab
と bytes_arena も一律 +0xE0。世界ファイルは絶対アドレスを
含むため、PROG42 で保存した世界は版番号チェック（12 の
まま）を素通りし、restore 後の GC がずれたアドレスを辿って
ハングした。教訓：**コード変更で text サイズが変わる
ビルドでは IMG_VERSION を必ず上げる**。恒久対策はリンカ
スクリプトでヒープ領域のアドレスを固定すること（PROG44
候補）。復旧は、W1.BIN（PROG42 の世界）のポインタ類
（セル／シンボル／バイト配列／genv）を +0xE0 再配置し
チェックサムを再計算した W1F.BIN をカードに作り、PROG43
で restore 成功・動作確認済み（sys-marker 777、dscan で
SYS.LSP を正しく発見、buf も有効）。転送は
card/XFER-W1F.LSP（SDW7 形式）。ついでに判明した仕様：
prim の束縛は世界の一部（genv に保存される）ため、古い
世界を restore すると、その世界では新しい prim
（name83）が見えない。実機の recv-begin は実カードだと
30秒以上かかる（FAT 走査）ので、転送系のタイムアウトは
長めに取ること。

PROG44：版の同一性を自動化した（実装済み）

IMG_VERSION は人が宣言する番号で、実レイアウト（リンカが
決める BSS 配置、定数、prim 表）とズレうる。上の事故は
そのズレが原因。PROG44 では互換の判定を宣言から計算へ
移す（Guix の derivation ハッシュと同じ発想：同一性は
内容から導出される）。3 層で守る。

1. **レイアウト指紋**：ビルド時に、互換を決める入力全部
   （cells／symtab／usedbits／markbits／bytes_arena／roots
   のアドレスとサイズ、NCELLS／NSYMS／NROOTS、struct Cell
   の大きさ、ペイロードの構成順）からハッシュを計算し、
   layout_id.h として生成してファームに埋める。材料は
   リンク後の fw.elf のシンボル表から機械的に抜くので、
   宣言と実物のズレが原理的に起きない（ビルドは「リンク→
   抽出→ヘッダ生成→再リンク」の 2 段にする）。世界には
   ヘッダの空き（オフセット 28）に layout_id を刻み、
   restore は不一致を "layout mismatch" と明示して弾く。
   IMG_VERSION は形式そのものの世代（ヘッダ構造や
   ペイロード構成の変更）にだけ使い、text の増減では
   上げない、が新しい規則になる。
   prim 表は指紋に入れず、別に照合する：世界の genv に
   ある prim 束縛について、シンボル名がファーム側の
   同じ番号の prim 名と一致するか restore 時に検査する。
   末尾追加だけなら旧世界はそのまま通り、並べ替えや
   削除は名前の不一致で検出できる。
2. **配置ピン留め**：ヒープ領域を link.ld の専用セクション
   で固定アドレスに置く（lisp_sd.c 側は section 属性）。
   コードの増減で配置が動かなくなるので、バグ修正程度の
   変更では指紋が変わらず、世界が生き続ける。第一候補は
   PROG43 の現行アドレス（cells 0x8bd0、symtab 0x6fd0、
   bytes_arena 0x5c58 等）をそのまま固定し、W1F／T2 を
   生かすこと。各領域の成長余白とスタック上限（STACK_PAINT
   の実測が前提）は実装時に確定する。
3. **restore 側の安全網**：mark() にセル番号の範囲ガードを
   入れ、範囲外はエラーとして解けるようにする。restore は
   コピー後に上限付きの検証歩行をしてから GC に入る。
   万一すり抜けた破損世界でも、無限ループでなく明示
   エラー（最悪でも「リセットが必要」）で止まる。

移行：PROG44 の指紋を持たない旧世界は legacy として
弾かれる。生かしたい世界は、変換ツール（今回の W1F 変換を
一般化した relocate.py：旧配置と新配置の対応からポインタを
付け替える）で layout_id を刻み直す。実装の合格条件は
ホスト検証で：①コードだけの変更では指紋不変＋相互
restore 可、②NCELLS 変更で指紋が変わり旧世界が明示
エラーで弾かれる（REPL は生存）、③1 バイト壊した世界が
ハングせず弾かれる、④回帰 A〜D 全通過。

**PROG44 実装結果（2026-11-30）**：上記の3層を実装した。
ビルドは build_fw.sh（2段リンク：pass1 のシンボル表から
gen_layout_id.py が指紋を生成し、pass2 で埋め込んで検証）。
配置ピン留めは PROG43 の現行アドレスではなく、link.ld で
0x7800 から連続した専用ブロックに置く形を選んだ（markbits
0x7800／usedbits 0x7A00／bytes_arena 0x7C00／symtab 0x8000／
roots 0x9000／cells 0xA000、各領域に成長余白付き。浮動 .bss
との混在はリンク順依存で壊れやすいため）。その代わり旧世界
（W1F／T2）は legacy となり、relocate.py（prog42／prog43
プリセット、合成世界で検証済み）で v13 に変換して生かす。
IMG_VERSION は 13 に上げた（ヘッダ offset 28 の意味が
「常に0」から「指紋」に変わる形式変更のため。旧ファームが
新世界を版番号で明示的に弾ける利点もある）。restore は
コピー後に heap_validate（全 used セルのポインタ範囲検査）
と prim_table_check（genv の prim 束縛を名前で照合）を通し、
失敗時は init_env で更地に戻して REPL を生かす。mark() にも
範囲ガードを入れた。**LAYOUT_ID 0x6c6abfde**、fw.elf text
23,129＋bss 5,348（ヒープブロック 0x7800–0xF000 は別枠、
スタックは 0xF000–0x10000 の 4KB を構造で確保）。BSRAM
32/56、99.45MHz PASS。soc.bin MD5
`f8e497a1d12546a759562878ff60d9d8`、soc_flash.bin MD5
`06beb7deacc5523bed948ec3b7e3d681`。ホスト検証は合格条件
①〜④＋チェックサム保存型の野性ポインタ破損（W1 事件の形）
の拒否まで全通過（hosttest/run_prog44_check.py）、回帰
A〜D・ブートストラップ・転送・SCR も全通過。実機確認は
F3 と統合したビルドでまとめて行う。

**焼き込み前の配置調整（2026-11-30、F3 統合時）**：F3 の
実測でバイトアリーナ（528B）が画面グリッド（600B）＋LCD
フォント（760B）＋SD バッファ（512B）の共存に不足したため、
BYTES_ARENA_SIZE を 2032 に拡張し、symtab を 0x8400 へ
ずらして吸収した。**LAYOUT_ID は 0xf00f5d90**（この版が
初焼き込みの対象）。fw.elf text は 23,129 のまま（LCD
ポートは soc.v 側のみ、C はアリーナ定数だけ変更）。soc.bin
MD5 `85a5f7925f23a8e7fbd04db26728db67`、soc_flash.bin
MD5 `0e4a89642633bdd7a13b5ebaf98a8598`。

追記（2026-11-30 08:0x）：版違いの世界の restore が無言で
-1 を返し、実機で「読み込めた」と誤認したため、版チェックにも
`HEAPIMG: version mismatch -- ignoring image` の名前つき拒否を
追加した（layout／checksum の拒否と同形式）。コードだけの変更で
LAYOUT_ID は 0xf00f5d90 のまま不変、ホスト受け入れ（PROG44
a/b/c/c2）再通過。この版が初焼き込みの対象：soc.bin MD5
`02af9c8c15ad73ccd103184b92aec361`、soc_flash.bin MD5
`c8e8a498ee978a2da0f6cd8a921d5446`。

コンパイラ注意：RISC-V ツールチェーンは VM 入れ替えで消える。
現在のものは `apt install gcc-riscv64-unknown-elf`（13.2.0、
再取得に約11分）。以前のツールチェーンより -Os の text が約2KB
大きいので、容量計算はこの版基準にすること。

## 実機手順（PROG35 で実施済み）

1. PmodMicroSD を Dock 右端に挿し、カード（FAT32）を入れる。
   カードのルートに `AUTOEXEC.LSP` と `HEAPIMG.BIN`（12,288 バイト、
   同梱のもの）を置いておく
2. Termux ホームに top.bin（= ここの soc.bin）と jtag35.py /
   run-jtag35.sh を置く。USB デバイス番号は 001/002 と 001/003 を
   行き来するので、毎回 `termux-usb -l` で確認し、その番号で
   `termux-usb -r` してから `termux-usb -e ~/run-jtag35.sh <device>`
3. UART テストは lisp_test35.py（load／バイト配列／save）、
   再書き込み後は lisp_test35b.py（復元後の fib／count）と
   lisp_test35c.py（復元の証拠に `(bytes? b)`）を使う

## フラッシュ焼き込み（2026-11-22）

PROG36 はコンフィグフラッシュにも焼き込み済みで、電源投入だけで
TangLisp が起動する。フラッシュ用イメージは `soc_flash.bin`
（`python3 ../fs2flash.py soc.fs soc_flash.bin` で生成。JTAG 用の
soc.bin と違いビット反転なし）。焼き込みはスマホ側
`flash_write6.py`＋`run-flashwrite6.sh`（top.bin として
soc_flash.bin を置く）。手順と罠の詳細は ../LISP-MACHINE.md と
~/TOOLS.md の Tang 節。
