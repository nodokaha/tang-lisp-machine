# SECD ネイティブ Lisp マシン — M1＋M2＋M3＋M4＋M5

設計の権威は `../LISP-CPU-DESIGN.md` と `../LISP-CPU-SECD.md`、
意味論のゴールデンは `../secd_sim.py`。M1 は遷移エンジンと
UART イメージロード、M2 は SD カードからの起動、M3 は GC
（mark-sweep の回路化）、M5 は call/cc（CC 命令）と
dynamic-wind（ライブラリ層）。M4 は SDRAM 裏付けの
ページングヒープ（論理 2MB、`../LISP-CPU-PAGING.md`）。

## ファイル

| ファイル | 役割 |
|---|---|
| `secd_cpu.v` | SECD 遷移エンジン本体（S/E/C/D＋作業レジスタ、fetch→decode→execute の FSM、遷移カウンタ、PRINT プリンタ内蔵、M3 で GC とサプライ式アロケータ、M5 で CC 命令と継続 invoke、set-car! を追加）。M4 でヒープアクセスは全て `secd_pager` 経由の論理アドレス（18 ビット）に |
| `secd_pager.v` | M4 のページング層。ページテーブル（4,096×32bit）＋128 フレームの BSRAM キャッシュ＋8 エントリ TLB＋CLOCK 置換。フォルトはエンジンのストールとして解決し、SDRAM へフィル／書き戻し。GC 用マークビット（SDRAM 予約領域）の専用エンジンと、TLHS ロード用の無フィル割り当て経路も持つ |
| `sdram_ctrl.v` | SDRAM コントローラ（`../hw-tests/sdram/` の実機検証済み版を複写。50MHz、CAS 3、自動リフレッシュ、64MB 全域） |
| `sdram_model.v` | Verilator 用 SDRAM ピンレベルモデル（`../hw-tests/sdram/` から複写、プロトコル検査付き）。`tb_top.v` 経由で SoC 検証に使う |
| `tb_top.v` | 検証用ラッパ。SoC トップ（dut）＋SDRAM ピンモデルを 1 モジュールに束ねる |
| `build_soc.sh` / `secd.cst` | M4 の合成レシピ（デュアルパーパスピン解放フラグ付き）とピン制約（tang_sd.cst＋SDRAM ピンの統合） |
| `uart.v` | 115200 8N1 UART（`../lisp-sd/soc.v` の UART 部を部品化） |
| `tlhs_sink.v` | TLHS イメージのバイト列→ヒープ書き込み（ヘッダ解釈＋ペイロード組立＋チェックサム）。M2 で部品化し、UART／SD の両経路で共用 |
| `sd_boot.v` | M2 の SD ブートローダ。SPI 初期化（CMD0/8/ACMD41/58）→FAT32 マウント→ルートの `SECDIMG.BIN` を FAT チェーンで辿ってシンクへ直通。セクタはバッファせずストリーム解釈 |
| `secd_top.v` | SoC トップ。リセット後はまず SD 起動を試し、失敗したら UART 転送待ちにフォールバック。実行→STOP で転送待ちへ。M4 で SDRAM ピンと統計行（STOP 後に `FAULTS <n> WB <n>` を UART 出力、`PRINT_STATS`）を追加 |
| `IMAGE.md` | イメージ形式 TLHS と値・命令の符号化 |
| `export_image.py` | sim のコンパイラで式→TLHS イメージ（.bin／.hex） |
| `golden.py` | sim からゴールデン値（結果・遷移数・PRINT）を生成 |
| `tb_main.cpp` / `run_tests.py` | CPU 単体の Verilator 検証（`RESULTS.md` の M1 表を出す）。M4 で tb_main にワードレベルの SDRAM モデル（C++）を内蔵 |
| `run_m4_tests.py` | M4 の検証。大規模テスト（10 万セルのリスト構築＋合計、生存 5 万セルを保ったまま総確保が論理ヒープを大きく超える GC ヘビー）を 128／16 フレーム両構成で回し、SoC トップの統計行も確認。実機用イメージ `build/m4_hw.bin` の生成もここ |
| `tb_soc.cpp` | トップの UART 越し end-to-end 検証（カードなし→フォールバック込み） |
| `tb_sd.cpp` / `run_m2_tests.py` | M2 の検証。SD カードの SPI バイトレベルモデル＋実カード形状の FAT32 イメージで起動とフォールバックを確認 |
| `run_gc_tests.py` | M3 の検証。総確保量がヒープを超えるプログラム群（golden.py の GC_TESTS）を GC カウンタ付きで確認。真の枯渇テスト（RTL のみ）も含む |
| `prelude.py` | M5 のライブラリ層。プログラムを letrec で包み、winders を持つ call-with-current-continuation と dynamic-wind を提供 |
| `run_cc_tests.py` | M5 の検証。raw call/cc（golden.py の CC_TESTS）と dynamic-wind（WIND_TESTS、PRINT トレースで順序確認） |
| `make_sd_image.py` | 実カードと同じ形状（LBA 2048／spc=16／fat_begin=5304／data_begin=34816）の FAT32 イメージ生成 |
| `tb_dbg.cpp` | sd_boot の状態遷移トレース用（デバッグ道具） |
| `soc.fs` / `soc.bin` | 合成済みビットストリーム（SRAM 用。git 管理外） |

## 検証

```
python3 run_tests.py     # M1：11 テスト＋PRINT スモーク
python3 run_m2_tests.py  # M2：SD 起動とフォールバック＋複合順序 6 ケース
python3 run_gc_tests.py  # M3：GC テスト 4 件＋枯渇テスト 1 件
python3 run_cc_tests.py  # M5：call/cc 6 件＋dynamic-wind 4 件
python3 run_m4_tests.py  # M4：大規模 2 件×2 構成＋SoC 統計行（長時間）
```

M1 の合格条件（設計書の検証計画 1・2）：全テストで ①最終 S の
先頭値 ②PRINT 出力 ③遷移カウンタ（STOP 込み）が sim と一致
すること。**全 12 件一致**（詳細は `RESULTS.md`）。PRINT の
形の追加確認（リスト、ドット対、nil、負数、入れ子、大きな数、
0）も全一致。M1 は実機確認も済み（SRAM 書き込みで fib 10
→ "55"、RESULTS.md の実機確認の節）。

M2 の合格条件：**全 4 ケース一致**（RESULTS.md の M2 の節）。

- A SD 起動：SECDIMG.BIN（fib 10＋PRINT）から起動し "55"、
  遷移数 2,879 がゴールデンと一致
- B ファイルなし → UART フォールバックで t12 が "42"
- C 破損イメージ（チェックサム不一致）→ 同上
- D カードなし → 同上（フォールバックまで 21,924,034
  サイクル ≒ 50MHz で 0.44 秒）

トップの UART end-to-end（`tb_soc.cpp`）も、正常イメージで
"42"、1 バイト壊したイメージで '!' を確認済み。

M3 の合格条件：**全 5 件一致**（RESULTS.md の M3 の節）。

- g01 ゴミを cons して捨てるループ（総確保 ~37k セル）：
  結果・遷移数が一致し、GC 4 回
- g02 深い非末尾再帰の各段でゴミを作る（総確保 ~78k セル）：
  一致し、GC 10 回。D の鎖が GC を跨いで正しく辿れている
- g03 churn の後で letrec の循環環境を使う：一致し、GC 3 回
- g04 1,000 セルの生存リストを GC を跨いで構築：一致し、GC 5 回
- g05 生存集合が育ち続けるプログラム（RTL のみ）：GC 21 回の
  後、真の枯渇で err ハルト（ハングしない）

M5 の合格条件：**全 10 件一致**（RESULTS.md の M5 の節）。

- c01 深い再帰からの脱出、c02 同じ継続を 3 回呼ぶ
  multi-shot、c03 別の動的文脈からの invoke、c04 末尾位置の
  call/cc、c05 継続が GC を跨いで生きる（GC 3 回）、
  c06 PRINT スモーク。いずれも結果・遷移数・PRINT が一致
- w01〜w04 dynamic-wind：通常フロー（入れ子）、脱出時の
  after、再突入時の before 再実行、入れ子からの脱出の
  after 順序を PRINT トレース（'13542'／'12'／'1212'／
  '1342'）で確認し、結果・遷移数も一致

M4 の合格条件：**全 5 件一致**（RESULTS.md の M4 の節）。
ページングが意味論的に不可視であること（M1／M2／M3／M5 の
全スイートが従来どおり一致）＋大規模テストでの新規確認。

- m4a 100,000 セルのリスト構築＋合計：128 フレーム／
  16 フレーム両構成で結果・遷移数がゴールデンと一致し、
  フォルト・書き戻しとも > 0、GC 15 回
- m4b 生存 ~50,000 セルを保持して大量確保（GC 23 回、
  枯渇なし）：両構成で一致
- top SoC トップ（SDRAM ピンモデル付き）で実機用イメージ
  （~50,000 セル＋PRINT）を UART 実行：TX が "50000" の
  後に統計行 `FAULTS <n> WB <n>`（両方 > 0）を含み、
  遷移数 1,450,034 がゴールデンと一致

なお GC／CC スイート（M3／M5）は、M3 当時のアロケータ
条件（8,192 セル）を再現するため、同一 RTL の
HCELLS=8192 構成で回している（大規模構成は M1＋M4 で
検証）。M2 スイートは統計行を切った構成（PRINT_STATS=0）
で従来の TX 形状のまま確認し、統計行そのものは M4 の
top テストで検証する。

## 合成

M4 からは `build_soc.sh`（secd.cst 使用）。**GW5A の
デュアルパーパスピン解放が必須**：付けないと B2
（SDRAM DQ12、D08/I2C-SDA 兼用）が常時 1 に張り付く。

```
./build_soc.sh
# 中身：
yosys -p 'read_verilog secd_cpu.v secd_pager.v uart.v tlhs_sink.v sd_boot.v sdram_ctrl.v secd_top.v; synth_gowin -top top -json build/soc/soc.json'
nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
  --vopt cst=secd.cst --vopt i2c_as_gpio --vopt sspi_as_gpio \
  --json build/soc/soc.json --write build/soc/soc_pnr.json --freq 50
gowin_pack -d GW5A-25A --cpu_as_gpio --mspi_as_gpio --sspi_as_gpio \
  --i2c_as_gpio --ready_as_gpio --done_as_gpio --reconfign_as_gpio \
  -o build/soc/soc.fs build/soc/soc_pnr.json   # --jtag_as_gpio は付けない
python3 ../fs2bin.py build/soc/soc.fs   # ../top.bin に出るので soc.bin へ移す
```

結果（2026-11-29、M4）：

- LUT4 14,987/23,040（65%）、DFF 5,078（22%）
- **BSRAM 37/56（66%）** — 128 フレームのキャッシュ＋
  ページテーブルが収まり、設計書の標準 128 フレームで出荷
- **最大周波数 52.78MHz**（配線後、目標 50MHz で PASS）
- soc.bin 868,464 バイト（MD5 `f1840c6677cee9b21d365a22309adf7c`）、
  soc.fs MD5 `57f07e66842bc26d9f6c3dab6ef7dea8`

結果（2026-11-29、M5）：

- LUT4 8,024/23,040（34%）、DFF 3,511（15%）
- **BSRAM 33/56（58%）** — car／cdr 各 8,192×32 のヒープ分に、
  GC のマークビット RAM（8,192×1）が +1 ブロック
- **最大周波数 86.37MHz**（配線後、目標 50MHz で PASS）
- soc.bin 855,144 バイト（MD5 `f173ffc65cb0b1b28cd4c200e45be1f3`）、
  soc.fs MD5 `45b146d16cfec695f0798563bce6e8b4`

（M3 実機デバッグ修正後：LUT4 7,750、DFF 3,437、BSRAM 33/56、
85.08MHz、soc.bin MD5 `95c3525551a0ef79e5dba768bb65a8af`）

（M3 当初：LUT4 7,703、DFF 3,436、BSRAM 33/56、70.13MHz、
soc.bin MD5 `6bcec039680852fdc0c7b42872f97db7`）

（M2 の結果：LUT4 6,645、DFF 3,123、BSRAM 32/56、64.68MHz、
soc.bin MD5 `989691d587213397c0ad7e7eae533817`）

## 実装上の判断と注意

- **乗算・除算は逐次演算**。組み合わせ回路の 32×32 乗算と
  32 ビット除算では 6.91MHz まで落ちたため、PRIM の MUL は
  shift-add 32 回、DIV と PRINT の 10 進変換は共用の逐次除算
  32 回に置き換えた（遷移数は不変、サイクルだけ増える）。
- **MULT36X36 は使わない**。yosys が推論した MULT36X36 は
  GW5A-25 では配置できなかった（実機の DSP は 12×12／27×18 系）。
- **SD ブートでも乗算を使わない**。クラスタ→LBA の乗算は、
  FAT の spc が常に 2 の冪であることを使ってシフトに置換
  （2 の冪でない spc は弾く）。nfats×fatsz は累算で求める。
  32×8 の乗算をそのまま書くと MULT18X18 に推論されて
  配置できなかった。
- **PRINT スタックはレジスタ実装**（`(* mem2reg *)`）。GW5A
  Version A には分散 RAM が無く、RAM16SDP4 は配置できない
  （TangLisp のレジスタファイルと同じ罠）。
- DIV の意味論：ハードは 0 方向への切捨て、sim は床除算。
  負の被除数でのみ差が出る（テスト範囲外）。0 除算は 0。
- ATOM は「cons でないこと」。sim ではクロージャが tuple の
  ため atom? が真になるが、ハードではクロージャも cons なので
  偽になる（テスト範囲外。M1 では値としてのクロージャを
  atom? にかけるプログラムは対象外とする）。
- **確保は「サプライ」方式**（M3）。命令境界でフリーリスト→
  バンプの順に最大 5 セル（1 命令の最大確保数。M3 までは
  AP の 4、M5 で CC の 5 に拡張）を補充しておき、各命令は
  サプライから消費する。命令が終わるたびに残量（サプライ＋
  フリーリスト＋バンプ残）を数え、5 未満なら GC を回して
  から次命令へ進む。この規律で GC の根は S/E/C/D の 4 つ
  だけで足り、作業レジスタ T0〜T3 を根に数えなくてよい。
  なお閾値変更で GC の発動回数はわずかに変わる（g05 は
  20 回→21 回）。遷移数には影響しない。
- **call/cc（M5）は CC 命令＋AP／TAP 内 invoke**。
  `(call/cc f)` は `LDC NIL; (CC . 継続コード); CONS; f;
  AP/TAP` とコンパイルする。継続コードはフォームの継続
  そのもので、コンパイラが静的に知っているため、CC は
  f の評価前に走っても正確なスナップショットを捕れる。
  継続値は `(MARK . (S . (E . (C . D))))` の cons 鎖で、
  MARK＝(255<<3)|6 はソースのデータから作れない prim
  タグ値。AP／TAP は関数セルの car が MARK なら継続と
  判別する（クロージャの car はコードポインタ）。invoke
  は引数リストの先頭を値として S／E／C／D を復元する
  （引数なしは nil、余分な引数は無視。Scheme のエラー
  仕様とは異なる寛容な定義）。CC は 1 遷移、invoke は
  AP／TAP の 1 遷移として数え、sim と定義を一致させた。
- **set-car!（M5）** は dynamic-wind 専用機構ではなく、
  対の car を書き換える汎用プリミティブ（R7RS base の
  set-car!）。言語に set! が無いため、ライブラリ層が
  可変状態（箱）を持つにはこれが要る。dynamic-wind の
  winders は prelude.py の箱に入り、機械側に winders の
  仕組みは無い。
- **dynamic-wind（M5）はライブラリ層だけ**。prelude.py が
  プログラムを letrec で包み、`call-with-current-continuation`
  （winders を持つラッパ。raw の call/cc は特殊形式で名前が
  塞がっているため正式名の方）と `dynamic-wind` を提供
  する。古典的な方式：捕獲時に winders を記録し、invoke
  時に共通末尾まで after を畳み、そこから before を開く。
  フレームには単調増加の serial を付け、sim の構造等値な
  `=` とハードのポインタ等値な `=` で共通末尾の探索結果が
  ずれないようにした。プリルード内で raw call/cc を直接
  使うと winders は追随しない（raw の契約）。
- **GC（M3）**：マークはポインタ反転法（Deutsch–Schorr–
  Waite）。反転リンクはポインタの下位 3 ビットにタグ `100`
  を付けた形で表す（通常値では現れない）。マークビットは
  専用の 8,192×1 RAM。スイープは [1, HP) の線形走査で
  フリーリストを組み直す。GC は遷移カウンタを進めない。
  実行回数と最終回の回収セル数は CPU の `gc_count` /
  `gc_freed` 出力で観測できる（tb_main が表示）。GC 後も
  足りなければ真の枯渇として err ハルト。開始時にマーク
  ビットを全消去する（約 8k サイクル、実行ごとに 1 回）。
  サプライ配列も `(* mem2reg *)` が要る（PRINT スタックと
  同じ Version A の罠）。
- SD ブートの簡略化：exFAT の OEM 名チェックは省略した
  （BPB の妥当性検査で実質弾かれる）。FAT エントリがセクタ
  境界をまたぐ場合（オフセット 509〜511）にも対応済み。
- RESULTS.md の運用：`run_tests.py` が M1 表を再生成し、
  実機確認・M2 の節は保持する。`run_m2_tests.py` は M2 の
  節を、`run_gc_tests.py` は M3 の節を、`run_cc_tests.py`
  は M5 の節を差し替える。実行順は run_tests.py →
  run_m2_tests.py → run_gc_tests.py → run_cc_tests.py。
- M3 の実機確認は RESULTS.md の「M3 実機確認」の節のとおり
  済み。M5 の実機確認はまだ（ビットストリームまで）。

## C1 オンボードコンパイラ（2026-11-30）

- `COMP.LSP`：secd_sim.py の compile_expr を TangLisp の
  サブセットへ移植したコンパイラ。(compile e) が Python 版と
  同じ形の象徴コード列を返す。
- 工夫2点：①fixnum 判定は prim が無いので (eq? v (+ v 0)) で
  代用（タグ付き表現の往復で数だけが不変）。②TangLisp の
  クロージャは定義時点より前の名前しか見えないため、相互再帰
  するコンパイラ関数はスタブ define → set! で実装を差し込む
  （SCR.LSP の sclf と同じ型）。全フォーム 384 文字制限内。
- 検証は `comp_diff.py`（ホスト版 TangLisp で COMP.LSP を実行
  し、Python 版の出力とバイト単位で突き合わせ）：secd_sim
  TESTS 11本＋追加10本＋CC テスト6本の **27/27 一致**。
  dynamic-wind の4本はプリルード込みで1フォームに収まらず
  未検証（プログラムを define 単位に分ける C2 の範囲）。
- 次は C2：イメージ（TLHS）書き出しの Lisp 化。

## C2 イメージ書き出しの Lisp 化（2026-11-30）

- `IMG.LSP`：export_image.py と同じセル配置（割当順・シンボル
  インターン順まで一致）で TLHS イメージを組み立てる。
  セルはアリーナ上の imgbuf へ直接書く（Lisp 側にセルリストを
  持つとヒープが足りない）。(img-init) で確保してから (emit
  code)。上限は imgbuf 2,024 バイト（189 セル）。
- 検証 `img_diff.py`：TESTS 11＋追加3＋CC 6＋GC 4 の
  **24/24 イメージが Python 版とバイト単位で一致**。
  ただし COMP+IMG 同居の1セッション形はヒープが足りず、
  実績は2セッション形（コンパイル→codepack でコードを
  チャンク define 化→IMG 単独セッションで emit）。
- SD への書き出しはリレー方式が正解になった：セッション1が
  アリーナへ emit してバイト列をテキストで出し、セッション2
  （`IMGWB.LSP`）が (bput N) フォームで受けたバイト列を
  SECDIMG.BIN へ書く（既存ファイルのチェーンへ上書き＋
  サイズ更新。ファイル作成・チェーン確保はしない）。
  理由は2つ：①IMG+IMGSD 同居はシンボル表（192）もヒープ
  （2,560 セル）も超える ②バイト列をリストで運ぶと1バイト
  1セルで溢れる（(bput N) フォームは評価後に捨てられるので
  ヒープを食わない）。統合シンク版 `IMGSD.LSP` は将来用に
  残してある。
- 検証 `img_sd_check.py`：ホスト FAT イメージ上で fib の
  イメージをリレー書き出しし、抽出した SECDIMG.BIN が
  Python 版とバイト単位で一致。
- 実機での全経路も確認済み（2026-12-01 夜、スマホ SSH 回復後）：
  実カード（実 SYS.LSP 常駐）で ①COMP.LSP が fib をコンパイル
  → コード列が Python 版と一致 ②IMG.LSP が emit → イメージ
  1,184 バイトが Python 版とバイト単位で一致（MD5 d89d2b84…）
  ③IMGWB.LSP が SECDIMG.BIN へ書き込み → CATALL で読み戻して
  バイト一致 ④SECD 設計が SD 起動 → `55`＋`FAULTS 51 WB 0`
  （M4 期のゴールデンと一致）。駆動はスマホ側 lisp_server への
  行単位クライアント `phone/c2_client.py`（継続プロンプト
  `... ` を見て次行を送るのが肝）。

## C3a プログラム単位のコンパイル（2026-12-01〜12-04）

- `prog.py`：プログラム本文（トップレベルの define 列＋本体式）を
  単一の letrec へ変換してから従来のコンパイラへ渡す。糖衣 define
  の展開、複数本体の逐次化（予約名 %seq のネスト let）、
  stub+set! の統合（ラムダへの set! は define の値と置換）、
  再定義は最後の定義が勝つ。本文の最後の式の値がプログラムの値。
- v1 の制限（letrec の意味論そのまま）：束縛の初期化式は束縛順の
  逆順にダミー環境で評価されるため、自己完結（quote・定数・
  バッファ確保など）でなければならない。他の名前への参照は
  関数本体（呼び出し時）なら自由。
- 検証 `run_prog_check.py`（sim）：dynamic-wind の prelude 束縛を
  プログラム本文として組み立てると `prelude.wrap` と構造一致し、
  結果・遷移数もゴールデン一致。プログラムケース p1〜p7
  （相互再帰、値 define、stub+set!、糖衣＋複数本体、副作用列、
  alist 検索、プログラム版 fib）も全通過。p7 は遷移数 2,879 で
  TESTS[7] と一致（変換結果が同じ letrec 形になるため）。
- 検証 `run_prog_tests.py`（Verilator）：wind 4本＋p1〜p7 の
  11/11 が sim と一致。
- 実機全経路も確認済み（2026-12-01〜12-04）：プログラム版 fib を
  ①基板上 COMP.LSP でコンパイル（ホスト prog.py の変換結果を
  単一 letrec として送る）→ コード列が Python 版と一致
  ②IMG.LSP が emit → 1,184 バイト MD5 d89d2b84… で一致
  ③IMGWB.LSP が SECDIMG.BIN へ書き込み（戻り値 1184）
  ④SECD 設計が SD 起動 → `55`＋`FAULTS 51 WB 0`（ゴールデン一致）。
  ③はスマホ側転送の凍結（深夜帯の Android プロセス凍結と
  termux-usb 許可切れ）で数日越しになった。教訓：長いセッションは
  スマホが起きている時間帯に。抜き差し後は `termux-usb -r` の
  許可ダイアログが要る（JTAG は通ってもサーバーだけ
  Permission denied になることがある）。

## C3b-1 文字入出力 prim（2026-12-04）

自己ホストへの第一段：SECD 機械に文字の入出力を付けた。

- prim 9 GETCHAR（0 引数）：UART の受信バイトを fixnum で返す。
  バイトが無ければ機械は新設状態 S_PRIM_GC で待つ（ページ
  フォルトと同じ「エンジンのストール」）。取り込みは in_ack で
  通知し、トップが実行中（T_RUN）だけ受信保持レジスタを
  CPU へつなぐ。sim では入力が尽きたら -1（EOF の代わり）。
- prim 10 PUTCHAR（1 引数）：引数の下位バイトを PRINT の送信
  機構（S_P_EMIT）で 1 文字出し、戻り値は引数そのまま。
- コンパイラ側：`(getchar)` は引数を積まず PRIM だけを置く
  特別扱い（secd_sim.py）。export_image の PRIMIDS と基板側
  COMP.LSP の PRIMT／IMG.LSP の PRM にも番号 9/10 を追加済み。
- 検証：`run_io_check.py`（sim：putchar、EOF までのエコー、
  prog 経由のエコー、数字合計）全通過。`run_io_tests.py`
  （Verilator トップ：UART 転送でエコープログラムを載せ、
  起動後に "Hiq" を送る）→ TX `Hi2FAULTS 1 WB 0`。
  回帰は M1/M2/GC/CC/prog の各スイート全通過（M4 スイートは
  3.76 億サイクルの m4a が長く、記録時点で実行中）。
- 合成：LUT4 14,632（63%）、BSRAM 37/56、Fmax 50.89MHz PASS。
  soc.bin MD5 11c2e6b6…。
- 実機確認（2026-12-04）：新 soc.bin を JTAG で SRAM へ。
  SD 起動の fib は従来どおり `55`＋`FAULTS 51 WB 0`、続けて
  UART 転送のエコープログラムへ "Hiq" を送ると
  `Hi2FAULTS 1 WB 0` ── Verilator のゴールデンと完全一致。
- 残り：C3b-2＝SECD 言語で書くリーダ（prog.py のパーサと
  差分検証）、C3b-3＝評価器つき REPL。入力は 1 バイト保持で
  FIFO が無いので、対話側はペーシング前提（TangLisp と同じ）。

## C3b-2 SECD 言語で書いたリーダ（2026-12-04）

- `reader.py` の READER_TEXT が本体：getchar から1式を読む
  プログラム。表現は、数＝fixnum、シンボル＝文字コードの
  リスト（fib なら (102 105 98)）、リスト＝通常のリスト、
  'x＝(quote x)（quote も文字コード列）、EOF＝*eof* の
  文字コード列。機械にシンボルの interning は無いので、
  この表現が C3b-3 の評価器との契約になる。1文字先読みは
  PEND ボックス（set-car!）で実現。規則は prog.py の
  リーダに合わせた（数値判定は「任意の - ＋数字列」に制限）。
- デバッグで確定した言語の性質：**cons と prim・適用の
  引数は右から左に評価される**。副作用のある引数を cons に
  直接書くと順序が崩れる（read-list が無限再帰した）。
  順序が要る場所は let で1つずつ受けること。
- 検証 `run_reader_check.py`：prog.py のパーサとの差分
  18ケース全通過（コメント、quote、入れ子、ドット対、
  EOF、複数フォームの先頭のみ、など）。
- 検証 `run_io_tests.py`（Verilator トップ）：入力
  "(define (f x) (* x x))" → 印字
  `((100 101 102 105 110 101) ((102) (120)) ((42) (120) (120)))`
  ＋`FAULTS 89 WB 0`。⚠️ 受信は1バイト保持で FIFO が無い
  ため、読み手の処理が1バイト時間を超えると取りこぼす
  （無ペーシング送信では "(def" だけ読んで閉じ括弧と
  誤認した）。TB はバイト間 100,000 サイクルのギャップ、
  実機送信は 30ms/バイトのペーシングで模した。対話入力は
  ペーシング前提、という C3b-1 の制約の具体化。
- 実機確認（2026-12-04）：SD 起動 fib のゴールデンの後、
  UART 転送のリーダプログラムが同じ入力を読み、印字と
  統計（FAULTS 89 WB 0）まで Verilator と完全一致。
- 残り：C3b-3＝評価器つき REPL（read→eval→print の輪）。

## C3b-3 評価器つき REPL（2026-12-04）

- `eval.py` の EVAL_TEXT が本体：C3b-2 のリーダ表現のまま
  動くメタ循環評価器。特殊形式は quote/if/lambda/define/
  set!/let/begin。prim はデータとして環境に登録
  （*prim* タグ＋番号）。クロージャは *closure* タグ付き
  リスト。define は名前を返す。大域環境は GENV ボックスで、
  クロージャ生成時の環境に無くても現在値で引ける
  （トップレベルの相互再帰のため）。解釈系 call/cc は v1
  では無し。MAIN は (install-prims) の後に (repl)。
  `quit` という素のシンボルで STOP する（実機では EOF で
  終われないので帯域内の合図が要る）。
- 検証 `run_repl_check.py`（sim）：18 ケース全通過
  （解釈系 fib 10→55、相互再帰、クロージャ＋set! の
  カウンタ、shadow、/0 ガード、quit の後ろは評価しない、
  など）。
- 検証 Verilator：CPU 単体（tb_repl、in_ack ハンドシェイク
  給電）で fib 定義→(fib 7)→(quote quit)→quit の全行が
  sim と一致（243,394 遷移、GC 1回、HALT）。トップ
  （tb_io、UART 経由）でも `(102 105 98)`／`13`／
  `FAULTS 9854 WB 8127` で通過。
- 実機確認（2026-12-04）：SD 起動 fib のゴールデンの後、
  UART 転送の REPL イメージで `(102 105 98)`、`13`、
  `FAULTS 9854 WB 8127`。統計まで Verilator と完全一致。
  **SECD 機の上で read→eval→print の輪が回った**
  （評価は解釈系。コンパイラ移植は C3c）。
- デバッグの教訓2つ（どちらも機械でなく検証系のバグ）：
  ①CPU 単体 TB が in_ack をクロックエッジの後に読んで
  位相がずれ、バイトの二重取り／取りこぼしをした
  （エッジ前の組合せ値で判定するのが正解）。
  ②トップ TB の応答待ちマーカーは、応答の改行が「前式の
  末尾空白を読み捨てる前」に出るため、次の式の先頭バイト
  が1バイト保持レジスタの空き待ちで落ちた（'quit' が
  'uit' になった）。マーカー後に 300,000 サイクルの
  セトルを入れて解消。実機の対話送信（携帯スクリプト）
  でも応答後に 0.5 秒のセトルを入れた。人間の手打ちでは
  自然に起きる間。
- 残り：C3c＝コンパイラの SECD 言語への移植（REPL が
  解釈でなくコンパイルして走る形）、または OS 段。

## C3c-1 SECD 言語で書いたコンパイラ（2026-12-04）

- `compsecd.py` の COMPS_TEXT が本体：compile_expr の移植
  （C1 の COMP.LSP が下敷き）。入力はリーダ表現（シンボル＝
  文字コード列）で、出力は記号コード層（命令名・prim 名も
  文字コード列）。(compile e) は STOP 継続付きで Python 版
  compile_expr(e, [], [(STOP,)]) と同じ形を返す。
- 言語都合の差分3つ：①set! が無い代わりにプログラム単位の
  letrec で相互再帰（スタブ不要）②list prim が無いので
  cons の連鎖で組む ③**0引数 getchar の特例を cprim に
  実装**（Python は (PRIM GETCHAR 0)。COMP.LSP は 0 引数を
  全部一般適用へ落としていて、C1 のコーパスに無かったため
  潜んでいた差分）。
- 印字は putchar 製の prv（深さ制限なし、ゴールデン形式と
  同一表記）。機械 PRINT は入れ子16段で「...」に丸めるため、
  wind のコード（16段超）が切れるのが理由。
- 検証 `run_comp_check.py`（sim 差分）：TESTS 11＋EXTRA 10
  ＋CC 6＋**wind 4**＋IO 3 の **34/34 全通過**。wind は
  C1（TangLisp）ではフォーム長制限で運べなかった分で、
  プログラム経由なら全部載る。比較は両側ともテキスト経由
  （parse_all の正規化で quote 定数をペア木に揃える）。
  ハーネス側の正規化が1つ要った：引数0個の lambda は
  parse_all が () を None と読むため [] へ直す（機械側は
  None フレーム＝空フレームとして自然に扱う）。
- 検証 Verilator（run_io_tests の comp ケース）：fib の
  letrec を読んでコンパイル結果 642 バイトを印字、
  sim ゴールデンとバイト一致＋`FAULTS 1008 WB 813`。
- 実機確認（2026-12-04）：SD 起動 fib のゴールデンの後、
  UART 転送のコンパイラが同じ入力をコンパイルし、
  **642 バイト完全一致＋統計も 1008/813 で Verilator と
  一致**。SECD 機の上で、読み→コンパイル→印字までが
  閉じた（評価器 REPL の C3b-3 と対になる部品）。
- 残り：C3c-2＝数値エンコード＋イメージ書き出しも機械の
  上へ（putchar でバイト列を出し、ホストが受けて TLHS
  として再投入すれば「コンパイルしたものをそのまま実行」
  まで閉じる）、または OS 段。

## C3c-2 全部を SECD 機の上で（2026-12-04〜12-07）

目標は「読み→変換→コンパイル→エンコード→SD 書き込み→
そのイメージで起動」を全部 SECD 機にやらせること
（TangLisp は経路に入らない）。

- **C3c-2a SD prim**：SDCS(11)／SDFAST(12)／SDBYTE(13) を
  追加。`sd_spi.v` は sd_boot のバイトエンジンの複製
  （低速 div62／高速 div6、CS は外出し）。トップでピン
  mux：boot 完了までは sd_boot が SD ピンを所有し、
  以後は CPU エンジンが所有する。
- **C3c-2b 部品の移植**：`sd_model.py`（SPI SD モデル、
  CMD0/8/55/41/58/16/17/24）、`sdstack.py`（IMGWB の
  SECD 言語版）、`imgsecd.py`（IMG.LSP エンコーダの移植、
  export_image と 11/11 バイト一致）、`transform.py`
  （prog.transform の移植、差分 6/6）。
- **sim チェーン全通過**：チェーン（リーダ＋sdstack＋
  compsecd＋imgsecd＋transform）が fib プログラム文を
  読み、1,080 バイトを参照とバイト一致で書き、その
  イメージが 55 を印字。チェーンイメージ 98,368B／
  used 12,232 セル／sim 526,175 遷移。
- **RTL の失敗2件（どちらもテストベンチ側が原因）**：
  ①`tlhs_sink.v` の M1 時代の上限（used_cells 8,192）が
  12,232 セルのチェーンイメージを黙って弾いていた →
  上限を HCELLS へ引き上げ、カウンタ幅も拡張。
  ②入力バイトの取りこぼし：UART は1バイト保持のみで
  FIFO が無く、GC／ページングで読者が止まる間に来た
  バイトが消える（先頭トークン "define" が "ine" に
  なって発散）。gap=5,000,000 で **CHAIN RTL: ALL PASS**
  （書かれた 1,080 バイトが参照と完全一致）。
  実機でも入力は間隔を空けること。
- **合成**：nextpnr の seed 振りで seed 5 が Fmax
  51.22MHz PASS（他に 1/2/4 も PASS）。soc.bin MD5
  `5aa35867…`。
- **実機確認（2026-12-07）**：seed5 の soc を JTAG 投入。
  チェーンイメージを TLHS 転送し、fib プログラム文を
  100ms/文字で投入 → 捕捉 `1080FAULTS 49406 WB 38598`
  （機上コンパイル＋SD 書き込み 1,080 バイト完了）。
  再コンフィグで、その自作イメージが SD 起動して
  **`55FAULTS 44 WB 0`** を印字。読み→コンパイル→
  書き込み→起動→実行の全経路が実機で閉じた。
- 残り：OS 段、または SOUND（音響化、保留中。設計は
  SOUND.md）。

## 標準ブート（コンパイラ常駐）実機完了（2026-12-13）

- 設計：SD の `SECDIMG.BIN` にコンパイラ環境（102,064B、
  12,694 セル）を常駐させ、`PROG.BIN` を出力先にする。
  プログラム文を UART で送ると、機上コンパイル→
  `PROG.BIN` へ書き込み→FAT ディレクトリエントリの
  名前交換→サイズと `777` を印字。次回コンフィグで
  コンパイル済みプログラムが SD 起動する。復旧は
  コンパイラを TLHS 転送して `(swap)` を送るだけ。
  実装は sdstack.py（emit-to／swap-names）＋
  run_boot_check.py、コミット 7304a3a。
- **実機で発覚したページャのバグ**：ロード受け口が
  1段バッファで、エンジンがページ追い出し中
  （E_WB_OP 等）に届いたセルを黙って落としていた。
  12,694 セル中 213 セル脱落（初脱落は全128フレームが
  埋まる 8,193 セル目）し、穴あきヒープで起動して
  `FAULTS 6 WB 6` で即停止。UART 転送はセル間隔が
  長く、小イメージは追い出し域に入らないため潜伏。
  修正（9c9d7a0）：受け口を FIFO 化し、overflow 時は
  CPU を起動せず UART 待ちへ戻す（検出の二重化）。
  実測の最大滞留は 2 セル。深さ1の負テストで
  overflow 検出・起動拒否を確認。
- **合成の壁2つ**：①FIFO 配列が分散 RAM
  （RAM16SDP4）に推論され、Version A 実機に無く配置
  失敗 → `(* mem2reg *)` でレジスタ化。②深さ32の
  レジスタ FIFO は利用率上限で配置失敗 → 深さ8へ
  （滞留実測2の4倍の余裕）。seed 振りで seed5 が
  Fmax 50.73MHz PASS、soc.bin MD5 `0ab69504…`
  （868,465B、コミット e914a6e）。
- **実機確認（2026-12-13）**：新 soc を JTAG 投入 →
  SD 起動した常駐コンパイラへ fib 文を投入 → 捕捉
  `1080777F…`（コンパイル＋書き込み＋名前交換）。
  再コンフィグで fib が SD 起動し `55FAULTS 44 WB 0`。
  復旧（TLHS＋`(swap)`）で `777FAULTS 48177`、
  再コンフィグ後は無音（コンパイラ常駐・入力待ち）。
  標準ブートの一巡が実機で閉じた。カードは標準配置
  （SECDIMG=コンパイラ、PROG=fib）で終了。

## OS段：常駐モニタ＋最小FS（O1〜O4、2026-12-13〜12-20）

- O2（66e488b）：再配置ローダ（loadsecd.py）＋Lisp 製 SECD
  インタプリタ（interpsecd.py、全19オペコード）。
  FAT 上のイメージをロードして実行でき、共有・循環も
  保存する。sim で7プログラム連続実行＋破壊・不存在の
  失敗検出まで ALL PASS。
- O1（6fe2d26）：FS 拡充（fsops.py：fs-list／fs-create／
  fs-delete／fs-free）。FAT32 専用。確保は「集めてから
  書く」ので失敗時にカード無変更、削除はチェーン検証
  後に解放、FAT 両面更新。5ジオメトリで ALL PASS。
- O3（944c9d9）：モニタ統合（monitorsecd.py）。
  `mon>` プロンプト、`(ls)`／`(run NAME)`／
  `(save NAME)`／`(rm NAME)`／`(free)` に加え、
  `(swap)` と素プログラム投入の互換を維持。
  SECDIMG.BIN／PROG.BIN への save・rm はガード。
  常駐イメージは 214,808B／26,787セル。sim・RTL
  （TLHS 投入経由）とも ALL PASS。
- **SD 起動の壁**：sd_boot.v の `strm_cnt` が17ビットで、
  128KiB 以上のイメージは巻き戻って magic 再武装に
  落ち、SD 起動できなかった。32ビットへ拡張
  （5a71d15）し、モニタ 214,808B の SD 起動＋
  `(run fib)` → `55` を RTL 確認。再合成は
  seed1=54.49MHz PASS、新 soc.bin 875,117B
  MD5 `64e1c58a…`。
- **O4 実機完了（2026-12-20）**：カード再準備
  （SECDIMG.BIN=モニタ 214,808B、FIB.BIN=1,072B、
  PROG.BIN=256KB 作業領域。旧コンパイラは退避済み）
  ＋新 soc.bin を JTAG 投入。SD 起動したモニタが
  実機で `(ls)` 一覧と `(run fib)` → `55` を返した。
  教訓：最初の `mon>` プロンプトは USB claim 前に
  出て取り逃がす。ホスト側はプロンプト待ちで固まらず、
  コマンドを送って応答で同期すること。
- **(free) の落とし穴と修正（2026-12-21未明、3f8a21c）**：
  実カード（15GB、FAT 約3,500セクタ）で `(free)` が
  46分以上無応答だった。原因は fs-free が `rd` で
  セクタをリスト化（1セクタ 1,024セル確保）しながら
  FAT 全体を走査し、GC＋ページングで潰れていたこと。
  sdbyte 直読みのストリーミング数え（確保ゼロ）に
  置換し、sim（run_fs_check／run_monitor_check）
  ALL PASS、352セクタ形状で遷移 13.58M→4.74M
  （結果一致）。新モニタイメージ 216,464B／
  26,994セル MD5 `c783c0ec…`。実機反映は
  SECDIMG.BIN 差し替え＋再 JTAG が要る（未実施）。
- **(free) 実機と FSInfo 化（2026-12-22〜23）**：
  ストリーミング版を実機へ入れ `(free)` は完走したが
  900 秒超（空き 1,888,561 クラスタ）。バイト単位の
  Lisp 走査自体が遅い。fs-free は FSInfo のキャッシュ
  空き数を署名検証して使う形に変更（1f9fa66、不明時は
  走査＋書き戻し、create/delete で増減）。
- **UART 取りこぼしとエコー（2026-12-23未明）**：
  `(save seed)` で約 3KB のプログラムを送ると実機だけ
  ERR／無応答（sim は成功）。reader/GC 中に次の文字が
  来て 1 バイト保持レジスタが溢れるのが本命。モニタの
  プログラム収集中だけ文字エコーを有効化し（88a9c22）、
  ホストはエコーを待って 1 文字ずつ送る
  （phone/monitor_tail7.py）。新モニタ 223,096B／
  MD5 `c5095388…`（FSInfo＋エコー）。
- **SD ブリッジ（2026-12-23未明、bb61796）**：
  カードを抜かずにセクタ読み書きするデバッグ用
  bitstream（sd_bridge.v、UART 'I/R/W/P'）。ホスト側
  phone/sd_bridge_host.py＋phone/fat_replace.py で
  FAT32 ファイル差し替え＋FSInfo 更新まで行う
  （sim イメージで検証済み）。実機確認は未実施。

## モニタ次候補の設計メモ：(eval) とプログラム引数（2026-12-28、(eval) 実装済み）

実装前の比較メモ。数値は現行ソースからの実測か、
推測と明記した見積もりのどちらか。実機確認は未実施。

- **現行の関係（前提）**：常駐イメージは
  reader＋sdstack＋compsecd＋imgsecd＋transform＋
  fsops＋interpsecd＋loadsecd＋MON_TEXT の連結
  （monitorsecd.full_text）。現行ビルドは
  **237,208B／29,587セル**（full_text から build して
  実測、build/monitor_hw.bin と一致）。論理ヒープ上限は
  262,144セル（ld-load が used の上限として弾く値）。
  eval.py の EVAL_TEXT は常駐イメージに入っていない。
- **save 経路**：mon-collect がフォーム列を読み、
  transform（define 群を letrec 化＋本体を直列化）→
  comp（環境 ()、STOP 継続）で**記号コード層**
  （命令名・prim 名も文字コード列）→ emit-img が
  EOPC／EPRM 表で数値化し、SYMT（t=0、f=1 から
  interning）付きで TLHS バイト列化 → fs-create＋
  emit-to でカードへ。
- **run 経路**：(run NAME) は引数ちょうど1個
  （mon-arg）。ld-load が TLHS を検証・再配置して
  iv のタグ付き値にし、初期状態 (S E C D) を返す
  （D が nil でないイメージは拒否。現行イメージは
  S=E=D=nil）。iv-exec が数値オペコード
  （0〜18 の19種、prim 0〜13 の14種）を解釈し、
  結果を iv-print で印字する。プログラム側に引数を
  受け取る経路は無い。(getchar) は iv-prim の
  pid 9 からホスト UART へ直結で、リーダの PEND
  （1文字先読み）も ECHO（収集中だけ有効）も経由
  しない。
- **共通の制約**：どの方式でもエラー処理は弱い。
  iv は非関数の適用を ()、atom の car/cdr を 0、
  0除算を 0 として黙って進み、無限ループからは
  モニタへ戻れない（割り込みが無い）。GC はホスト
  機械の S/E/C/D が根で、iv の値もモニタ側変数から
  辿れる間だけ生きる。逆に「define の永続化」は
  環境を根として保持し続けることと同義で、削除の
  手段が無い限り単調に溜まる。

### (eval FORM...) の方式比較

構文案は (eval FORM...)（cdr をフォーム列として
transform に渡す）で、define と使用を1コマンドに
書ける形。(eval) 単独は ERR とするか () を返すか
未決（下記）。

- **案A EVAL_TEXT 統合**：eval.py のメタ循環評価器を
  full_text に足し、(ev フォーム列 GENV) を回す。
  サイズ増は **+2,376セル／+19,008B**（full_text＋
  EVAL_TEXT を build して実測。256,216B になる。
  dispatch・install-prims 初期化・結果印字の糊は
  含まないので下限）。重複 define（sym=?、
  S-QUOTE／S-IF／S-LAMBDA／S-DEFINE）は transform の
  後勝ちでセルは増えないが、EVAL_TEXT の写しを
  抱える保守の二重化は残る。利点は define／set! が
  GENV に永続し、相互再帰（大域フォールバック
  lookup）や begin、値としての prim（car を関数
  として渡せる）が使える REPL らしい手触り。欠点は
  意味論が保存プログラムとずれること：letrec と
  解釈系 call/cc が無く、偽は () のみ（f シンボルは
  真）、未束縛変数は黙って 0、set-car! や SD prim が
  無い代わりに eq?／print がある。結果印字も iv-print
  と別系統が要る（compsecd の prv 流用可だが、
  シンボルは文字コード列、クロージャは構造そのまま
  出る）。GC 面では GENV が根として残り、再定義でも
  旧エントリがリストに残る（lookup は新しい方を
  先に見つけるだけ）ので、定義のたびに漏れる。
- **案B comp→数値コード変換→iv-run（推奨）**：
  フォーム列を save と同じ transform＋comp に通し、
  記号コードを iv のコード鎖へ変換して iv-run する。
  変換器は imgsecd の enc-instr／enc-val と同型の
  構造再帰で、出力先がバイト列でなく iv-newpair の
  鎖になるだけ。EOPC／EPRM 表と eopnum／eprmnum／
  esymv は既に常駐しているので再利用でき、LDC 定数
  のシンボル interning も SYMT／esymix を流用できる
  （esymix の戻り値 (+ (* i 8) 2) から添字を逆算。
  変換前に SYMT を t/f へ戻すのは emit-img と同じ。
  次の save が emit-img で戻すので汚染は残らない）。
  引数の形は iv-step の読み方に合わせる：LD は
  (i . j)、PRIM は (prim番号 . 引数個数)、SEL／SELT は
  (then鎖 . else鎖) のドット対、LDF／CC は部分コード
  鎖、LDC は定数値（fixnum そのまま、() は nil、
  印字可能 fixnum 列は esymv 判定でシンボルとして
  iv-mksym、それ以外は iv-newpair の木。引用した
  印字可能数値リストがシンボルと区別できないのは
  emit-img と同じ曖昧さ）。サイズ増は**推測で
  +600〜1,200セル（4.8〜9.6KB）**（変換器8〜12
  define 程度、ソース1.5〜2.5k文字と見積もり、
  案A実測の 0.39セル/文字を掛けた）。実装量は
  3案で中。意味論は save／run と完全に同一
  （letrec、call/cc、set-car!、SD prim、f が偽）で、
  結果印字も iv-print 共通。SD 書き込みが無いので
  カード無し・満杯でも使える。define は1コマンドの
  中だけ生き、次回の eval には残らないのが最大の
  弱点。エラー面では、変換器が eopnum／eprmnum の
  ()（未知の命令・prim 名）と、未束縛変数で lkup が
  () を返して壊れた形になる LD を検出して ERR に
  できる（Python 版コンパイラは未束縛で例外だが、
  compsecd は黙って壊れたコードを出すので、ここは
  変換器側の検証が必須）。ただし (if) のような
  壊れたフォームで comp 自体が落ちるかは未確認で、
  事前検証の要否は sim で確かめる（下記）。
  永続化が欲しくなったら第2段として、定義名リストと
  フレーム箱をモニタ側ボックスに保持し、次回 comp の
  環境を (旧定義名...) にして、成功後に新定義を
  フレームへ追記する「セッション環境」が考えられる。
  その場合は SYMT も保持しないと、旧定義が掴んだ
  シンボル添字と新変換の添字が衝突する。保持した
  フレームとクロージャは GC の根として残り続け、
  削除手段が無い点は案Aの GENV と同じ。エラー時に
  部分更新を残さないため、追記は iv-run 成功後に
  まとめて行う形が要る。
- **案C 一時ファイルへ save して run**：mon-save2 相当で
  フォーム列を一時名（例 TMP.BIN）へ書き、ld-load＋
  iv-exec し、後で消す。サイズ増は**推測で
  +100〜300セル**と最小（dispatch と mon-eval 数
  define。mon-save2 がサイズを印字するので、流用
  するなら印字抑制への手直しが要る）。意味論と
  define の寿命は案Bと同じ。欠点は eval のたびに
  FAT 書き込み（作成・削除・FSInfo 更新）が走る
  こと：遅く、カード摩耗と失敗面（満杯、カード
  無し、一時名とユーザーファイルの衝突、エラー時の
  残骸）が増える。一時名は SECDIMG／PROG と同じく
  ガード対象に足す必要がある。壊れたフォームでは
  emit-img が壊れたイメージを書き、チェックサムは
  通ってしまう点も案Bより悪い。常用 eval には
  向かないが、案B実装前の試作と、案Bの結果を
  照合するオラクル（同じフォーム列を save／run
  した結果との一致確認）としては価値がある。
- **推奨は案B**。理由は、eval で試した断片がそのまま
  save して同じ意味で動くこと（案Aは方言が増える）、
  変換表と印字を既存部品で賄えて増分が案Aの半分
  以下と見積もれること、SD に触らないこと。
  define 永続化は第1段では入れず、必要が実感
  できたらセッション環境を第2段で足す。

### プログラム引数渡しの方式比較

構文案は (run NAME ARG...)。ARG は評価せず、
リーダ表現のままリテラルとして渡す（quote 不要。
(+ 1 2) と書けばリストそのものが渡る）。

- **案A getchar キュー**：現状キューは存在しないので、
  iv 側に IV-INQ ボックスを足し、iv-prim の pid 9 が
  キュー優先で読み、空ならホスト getchar へ落ちる
  形にする。モニタは ARG 列をテキスト（空白区切り＋
  終端）へ直列化して積む。サイズ増は**推測で
  +200〜400セル**。既存の getchar プログラムが
  そのまま引数を受け取れ、単体起動時はホストが
  打ち込む stdin と同じ経路になるのが利点。欠点は
  プログラム側に数値・シンボルのパーサが毎回要る
  こと（リーダは保存プログラムに入っていない）、
  終端プロトコル（長さ前置か改行か）の取り決めが
  要ること、プログラムが読み残すと次の run を
  汚染するので iv-exec 後にモニタが必ずキューを
  空にすること。PEND／ECHO を経由しない点は現行の
  getchar と同じで、対話入力の取りこぼし対策には
  ならない。
- **案B argv フレーム注入（推奨）**：mon-save の comp
  環境を () から ((argv))（argv 1個のフレーム）に
  変え、プログラムは argv を通常の変数として参照
  する。mon-run は ARG 列を iv の値へ変換し
  （数値は fixnum、() は nil、リストは iv-newpair の
  木、シンボルは文字コード列のリスト）、ld-load の
  返した状態の E の先頭に argv フレーム箱を足して
  iv-exec する。define があるプログラムでは defines
  フレームが0番、argv が1番になり、define 参照の
  LD 添字は従来と変わらない（argv を使わない
  プログラムのコードが従来と一致するかは sim で
  確認する）。旧イメージも余分なフレームを無視して
  そのまま走るはずで、(run fib 99) のような旧
  プログラムへの引数は黙って捨てられる。サイズ増は
  **推測で、案B eval の変換器と値変換を共有すれば
  +150〜350セル、単独なら +300〜500セル**。
  専用ボックス／グローバルだけではプログラム側に
  読む経路が無い（保存プログラムの letrec フレーム
  からモニタのボックスは見えない）ので、ボックス案は
  実質「(argv) prim の新設」とセットになる：prim 14 を
  足せば受け取りは一番綺麗だが、compsecd の PRIMT と
  0引数特例、EPRM、iv-prim、sim、RTL の prim デコード
  まで触り、再合成が要る。argv フレーム注入は RTL
  無変更で済む。弱点は単体 SD 起動：イメージの
  初期 E は nil なので、argv を参照するプログラムを
  単体起動すると LD が空フレームを引いて壊れる。
  対策は当面「argv プログラムはモニタ専用」と
  明記すること（素プログラム投入の mon-bare は
  従来どおり環境 () でコンパイルするので、argv
  参照は未束縛になる）。恒常対策として emit-img の
  ヘッダ E に ((()))（argv=() の1フレーム）を
  書く手もあるが、全保存イメージに2セル増え、
  バイト一致ゴールデンの更新が要るので、必要に
  なってから。シンボル引数が文字コード列で届く点も
  注意：プログラム内の (quote fib) は iv シンボル
  （添字）で、argv の (102 105 98) とは eq でも
  構造でも一致しない。シンボル名はイメージに
  入っていない（添字だけ）ので、モニタ側で正しい
  添字に変換する術が無く、文字コード列が正直な
  受け渡しになる。GC 面では argv の値は実行中 E から
  辿れて生き、終了後は捨てられて回収される。
- **案C イメージ末尾への埋め込み／サイドカー**：
  ld-load は used セル以降のスラックを読まず、
  ディレクトリサイズが 512+used*8 以上あれば
  通るので、末尾に引数データを置くこと自体は
  ローダを壊さない。しかし fsops に部分書き込みが
  無く、引数を変えるたびイメージ全体の削除＋再作成
  になる（失敗すればプログラム自体を失う）。
  NAME.ARG のようなサイドカーファイル＋ローダが
  読んで E フレームへ入れる形なら永続的な既定引数に
  なるが、ファイル管理とローダ変更が増え、受け取り
  経路は結局案Bの argv フレームが要る。当面は不採用。
  現行のままホストが run 後に UART へ打ち込む手も
  実装ゼロで使えるが、プロンプト同期とエコー無し・
  1バイト保持の取りこぼしが付きまとう。
- **受け取り作法（案B）**：argv は引数のリスト。
  無引数は () なので (null? argv) で既定値に倒す。
  例：(define (fib n) ...) の後に本体
  (fib (if (null? argv) 10 (car argv))) と書けば
  (run fib) で55、(run fib 20) で6765。シンボル
  引数は文字コード列として比較する小さな等値
  ヘルパをプログラム側に置く。引数の個数上限は
  設けず、コマンドフォームがヒープに載る範囲。
- **推奨は案B**。理由は、構造化された値がそのまま
  渡りプログラム側パーサが不要なこと、RTL と
  イメージ形式を変えずに済むこと、eval 案Bの
  変換器と部品を共有できること。

### sim 検証手順案

- run_monitor_check.py の形式（セッションを流して
  putchar 列を完全一致で assert、最終 FAT 状態を
  ホスト側で確認）にセッションを追加する。
- eval：四則・define＋使用を同一コマンドで・
  letrec fib・call/cc・quote したシンボル／リストの
  印字・set-car!。未束縛変数と壊れたフォーム
  （(eval)、(eval (if)) など）で ERR になりループが
  続くこと。define が次回 eval に残らないことを
  第1段の仕様として assert する。eval 前後で FAT が
  無変更なこと（SD に触らない確認）。同じフォーム列を
  save／run した結果と一致すること（案Cをオラクルに
  する差分）。変換器単体では、comp のコーパス
  （run_comp_check のケース）を変換して iv-run し、
  全19オペコード・全14 prim、SEL／SELT／LDF／CC の
  入れ子、LDC のシンボル／ペア定数を踏む。
- 引数：argv 版 fib を save し、(run fib) で55、
  (run fib 20) で6765。シンボル・入れ子リスト引数の
  印字。旧 FIB.BIN へ (run fib 99) して55のまま
  （後方互換）。(run missing 1) で ERR＋ループ継続。
  getchar プログラムと併用し、引数消費後の stdin が
  従来どおり読めること。argv を使わないプログラムの
  save バイト列が従来ゴールデンと一致すること
  （comp 環境変更の影響確認）。
- イメージサイズは build_image のセル数を記録し、
  既存モニタ検証の全セッション回帰を回す。遷移数は
  fib のような再帰ケースで案A／案B／save-run の
  比較材料として記録する（速度差は未測定）。

### 未決事項

- (eval) 単独と、フォーム列が define だけの場合の
  戻り値（transform の seq-of は () を返す）。
- define 永続化（セッション環境）を第2段で入れるか。
- argv プログラムの単体起動を、ヘッダ E 書き込みで
  支えるかモニタ専用のままにするか。
- シンボル引数の文字コード列という受け渡しで
  足りるか（文字列らしい印字・比較ヘルパを
  プログラム側作法として用意するか）。

### (eval) 実装済み（2026-12-28、案B）

推奨案Bで実装した。変換器は MON_TEXT 内の
ev-val／ev-instr／ev-code（imgsecd の enc-instr と
同型の構造再帰、出力は iv-newpair の鎖）。SYMT は
変換前に t/f へ戻し、esymix の戻り値から添字を
逆算して iv-mksym する。未知の命令・prim 名と、
未束縛変数で壊れた LD（引数不足）は EV-ERR 箱で
検出して ERR。(eval) 単独も ERR。define は
1コマンド内だけ生きる（セッション環境は未実装）。
(help) の一覧にも eval を追加した。

- 実測：新モニタ **246,856B／30,793セル**、
  MD5 `9b5c03b93afe3598981471f2d42476cf`。
  増分は **+9,648B／+1,206セル**で、見積もり
  +600〜1,200セルの上限をわずかに超えた。
- sim検証：run_monitor_check.py に session6 を追加
  （(+ 1 2)→3、lambda 適用→49、define＋使用→81、
  cons リスト→(1 2)、if→10、未束縛変数→ERR、
  (eval)→ERR、直後の (run fib)→55）。既存
  session1〜5 と gps1／eliza／planir の check も
  ALL PASS。
- 実機確認は未実施。新モニタのカード反映後に
  (eval (+ 1 2)) 等で sim 出力と一致するか確認する。
  壊れたフォーム（(if) 等）で comp 自体が落ちる
  可能性は未検証のまま残る。
